"""History bill printing helpers (no Tk) — batch print + date-range lookup."""
from __future__ import annotations

import os
import tempfile
import time
from typing import Any


PRINT_ALL_SLOT = 2


def _why(exc) -> str:
    """A printer error in words the counter can act on (core.printer_manager)."""
    try:
        from core.printer_manager import explain_print_error

        return explain_print_error(exc)
    except Exception:
        return str(exc)


def _online_sales_for_print(
    from_iso: str, to_iso: str, schedule: str = ""
) -> list[dict[str, Any]]:
    """The same list, asked of the store server.

    Print All was completely dead in Online mode and nobody could see why. In
    that mode the engine keeps no business data of its own -- its database is an
    empty in-memory SQLite -- so the query below matched nothing, every time.
    The dialog opened, said "Print 0 bill(s)", and refused. Printing ONE bill
    kept working, which is what made it look like a printer problem: the
    single-bill path has an online fallback and this one never had.
    """
    from core.fy_serial import display_sales_bill_no
    from core.online_mutation_queue import merge_server_rows, overlay_sales_dicts
    from core import store_query_client as sq

    # The schedule filter goes to the SERVER, exactly as the history list
    # sends it. A server sale row carries no per-bill schedule aggregate, so
    # filtering one here would have quietly matched nothing at all.
    data = sq.list_sales(
        from_date=from_iso,
        to_date=to_iso,
        schedule=(schedule or "").strip(),
        limit=5000,
        include_total=False,
    )
    rows = merge_server_rows(
        list((data or {}).get("rows") or []),
        overlay_sales_dicts(),
        collection="sales",
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        # A draft the history list deliberately hides must not be printed, and
        # a deleted bill must not come back on paper.
        if r.get("deleted") or r.get("is_autosave"):
            continue
        # An edit this device has queued but not flushed still merges over the
        # server row. Printing it would put the OLD server copy on paper while
        # the picker showed the new total, and a leftover overlay is returned
        # whatever date window the server was asked for.
        pending = bool(r.get("pending")) or str(r.get("bill_no") or "").upper() == "PENDING"
        when = str(r.get("bill_date") or "")[:10]
        if from_iso and when and when < from_iso:
            continue
        if to_iso and when and when > to_iso:
            continue
        try:
            sid = int(r.get("id") or r.get("local_id") or 0)
        except (TypeError, ValueError):
            sid = 0
        # An unsynced bill used to be dropped in silence, so the picker showed
        # fewer bills than the list behind it and nothing said why. Show it, say
        # why, and refuse to tick it.
        reason = ""
        if sid <= 0:
            reason = "Not synced to the server yet"
        elif pending:
            # A queued edit sits over the server row: printing would put the
            # OLD server copy on paper while the picker showed the new total.
            reason = "Edited on this device, not yet synced"
        out.append(
            {
                "sale_id": sid,
                "bill_no": display_sales_bill_no(r.get("bill_no") or ""),
                "bill_date": str(r.get("bill_date") or "")[:10],
                "customer": str(r.get("customer_name") or ""),
                "total": float(r.get("total_amount") or 0),
                "printable": not reason,
                "reason": reason,
                "schedules": str(r.get("schedules") or r.get("bill_schedules") or ""),
                # A server sale row carries no per-bill schedule aggregate, so
                # "" here means NOT KNOWN, not "this bill has no schedule". The
                # picker used to print the second meaning on screen.
                "schedules_known": (
                    "schedules" in r or "bill_schedules" in r
                ),
            }
        )
    out.sort(key=lambda b: (b["bill_date"], b["sale_id"]))
    return out


def fetch_sales_for_print(
    conn,
    from_iso: str,
    to_iso: str,
    schedule: str = "",
    q: str = "",
    customer: str = "",
) -> list[dict[str, Any]]:
    """Sales in date range for Print All picker.

    q and customer narrow the same way the history list does, so the picker
    offers what the shop filtered down to rather than the whole date range.
    """
    if not from_iso or not to_iso:
        return []
    schedule = (schedule or "").strip()
    online = False
    try:
        from core.sync_prefs import is_online_mode

        online = bool(is_online_mode())
    except Exception:
        online = False
    def _narrow(bills: list[dict[str, Any]]) -> list[dict[str, Any]]:
        term = (q or "").strip().lower()
        cust = (customer or "").strip().lower()
        out = bills
        if term:
            out = [
                b for b in out
                if term in str(b.get("bill_no") or "").lower()
                or term in str(b.get("customer") or "").lower()
            ]
        if cust:
            out = [b for b in out if cust in str(b.get("customer") or "").lower()]
        return out

    if online:
        try:
            return _narrow(_online_sales_for_print(from_iso, to_iso, schedule))
        except Exception as exc:
            # Never fall through to the local query here: in this mode that
            # database is empty, so it would report "no bills in the range" for
            # what is really a broken link to the server -- which is exactly
            # how this bug hid for so long.
            raise RuntimeError(
                f"Could not reach the server for the bill list: {exc}"
            ) from exc
    # "Non-Scheduled" is a real choice meaning "no schedule code on any line",
    # not a code to match -- the history list and the old picker both read it
    # that way, and comparing it as a token selects nothing.
    sched_sql = ""
    sched_params: list[Any] = []
    if schedule:
        if schedule == "Non-Scheduled":
            line_cond = "TRIM(COALESCE(m.schedule,'')) = ''"
        else:
            line_cond = "m.schedule = ?"
            sched_params.append(schedule)
        sched_sql = (
            "AND EXISTS (SELECT 1 FROM sales_items si "
            "JOIN medicines m ON m.id = si.medicine_id "
            f"WHERE si.sale_id = s.id AND {line_cond})"
        )
    cur = conn.cursor()
    cur.execute(
        """
        SELECT s.id, s.bill_no, s.bill_date,
               COALESCE(NULLIF(TRIM(c.name), ''), s.customer_name, ''),
               s.total_amount,
               (SELECT GROUP_CONCAT(DISTINCT NULLIF(TRIM(m.schedule), ''))
                FROM sales_items si
                JOIN medicines m ON m.id = si.medicine_id
                WHERE si.sale_id = s.id) AS bill_schedules
        FROM sales s
        LEFT JOIN customers c ON s.customer_id = c.id
        WHERE COALESCE(s.deleted, 0) = 0
          AND COALESCE(s.is_autosave, 0) = 0
          AND date(s.bill_date) >= date(?) AND date(s.bill_date) <= date(?)
          {sched_sql}
        ORDER BY s.bill_date ASC, s.created_at ASC
        """.format(sched_sql=sched_sql),
        (from_iso, to_iso, *sched_params),
    )
    out: list[dict[str, Any]] = []
    for r in cur.fetchall():
        out.append(
            {
                "sale_id": int(r[0]),
                "bill_no": r[1],
                "bill_date": r[2],
                "customer": r[3],
                "total": float(r[4] or 0),
                "schedules": r[5] or "",
                # GROUP_CONCAT really does know: "" here means non-scheduled.
                "schedules_known": True,
                "printable": True,
                "reason": "",
            }
        )
    return _narrow(out)


def save_bills_pdf(
    conn,
    sale_ids: list[int],
    *,
    paper: str = "A6",
    slot: int = PRINT_ALL_SLOT,
    db_path: str | None = None,
    copy_label: str = "",
    bill_format: str | None = None,
) -> tuple[str, list[str]]:
    """Print All's "Save PDF" (owner, 17 Oct 2026): the same pages Print would send,
    as ONE PDF in the shop's Exports folder instead of on paper, named with the save time
    (Bills_A5_3_2026-10-19_14-32.pdf). Returns (path, failures). No HTML is left behind.

    A5 / A4 are the very sheets print_bills_batch builds; A6 is each bill's own PDF, the
    one its Print makes. A dot matrix shop gets the standard pages: a PDF of printer
    codes is no use to anyone.
    """
    import pypdfium2 as pdfium

    from core.bill_config import (
        apply_print_bill_layout,
        get_bill_format,
        get_print_slot_settings,
        load_bill_print_settings,
    )
    from core.bill_output import (
        _load_sale_data,
        _try_pdf_via_browser,
        discard_html_after_pdf,
        save_bill_pdf_pages,
    )
    from core.saved_files import dated_path, remember, reports_dir, safe_filename

    paper_u = (paper or "A6").upper()
    base = dict(load_bill_print_settings())
    slot_settings = get_print_slot_settings(base, slot)
    slot_settings["paper_size"] = paper_u
    slot_settings["bill_copies"] = 1
    if bill_format in ("a6", "a5"):
        # The Print All dialog's own Bill size, over the button's.
        slot_settings["bill_format"] = bill_format
    render_settings = apply_print_bill_layout(slot_settings, print_slot_copies=1)
    render_settings["paper_size"] = paper_u
    render_settings["copy_footer_label"] = str(copy_label or "").strip()

    failures: list[str] = []
    parts: list[str] = []
    temps: list[str] = []
    if paper_u != "A6":
        # Wholesale GST invoices are never mixed with retail bills on a sheet: two of them
        # to an A4 sheet, one to an A5 (core/wholesale_sale.py). (A6 makes each bill's own
        # PDF, which knows it.)
        sale_ids, ws_ids = _split_wholesale(conn, sale_ids)
        for chunk in _wholesale_chunks(ws_ids):
            try:
                html_path, pdf_path = _wholesale_pdf(conn, chunk, render_settings, db_path)
                temps += [html_path, pdf_path]
                parts.append(pdf_path)
            except Exception as exc:
                failures.append(f"Wholesale bills [{', '.join(str(x) for x in chunk[:4])}]: {exc}")
    if paper_u == "A6":
        for sale_id in sale_ids:
            try:
                over = dict(base)
                over.update(render_settings)
                pages = save_bill_pdf_pages(
                    conn, sale_id, settings_override=over, print_slot=slot, db_path=db_path,
                )
                got = [pdf for _html, pdf in pages if pdf]
                if not got:
                    raise RuntimeError("PDF could not be created (install Edge or Chrome).")
                parts.extend(got)
            except Exception as exc:
                failures.append(f"Sale {sale_id}: {_why(exc)}")
    else:
        from bill_templates.classic import render_classic_bill_html_multi

        for chunk in _chunk_sale_ids_for_print(sale_ids, paper_u, get_bill_format(render_settings)):
            try:
                contexts = [
                    _load_sale_data(conn, sid, settings_override=render_settings)[1] for sid in chunk
                ]
                html = render_classic_bill_html_multi(contexts, render_settings)
                fd, html_path = tempfile.mkstemp(suffix=".html", prefix="save_bills_")
                os.close(fd)
                pdf_path = html_path.replace(".html", ".pdf")
                temps += [html_path, pdf_path]
                with open(html_path, "w", encoding="utf-8") as fh:
                    fh.write(html)
                if not _try_pdf_via_browser(html_path, pdf_path):
                    raise RuntimeError("PDF could not be created (install Edge or Chrome).")
                discard_html_after_pdf(html_path, pdf_path)
                parts.append(pdf_path)
            except Exception as exc:
                label = ", ".join(str(x) for x in chunk[:4])
                failures.append(f"Bills [{label}]: {exc}")
    if not parts:
        for t in temps:
            try:
                os.remove(t)
            except OSError:
                pass
        return "", failures or ["No bill could be turned into a PDF."]

    out_path = dated_path(os.path.join(reports_dir(), safe_filename(f"Bills_{paper_u}_{len(sale_ids)}.pdf")))
    merged = pdfium.PdfDocument.new()
    try:
        for part in parts:
            src = pdfium.PdfDocument(part)
            try:
                merged.import_pages(src)
            finally:
                src.close()
        merged.save(out_path)
    finally:
        merged.close()
        for t in temps:
            try:
                os.remove(t)
            except OSError:
                pass
    return remember(out_path), failures


def _split_wholesale(conn, sale_ids: list[int]) -> tuple[list[int], list[int]]:
    """(other bills, wholesale tax invoices) of a Print All list, each in its order.
    Online a wholesale store's bills are asked of the server (is_wholesale_bill)."""
    from core.wholesale_sale import is_wholesale_bill

    rest: list[int] = []
    ws: list[int] = []
    for sid in sale_ids:
        (ws if conn is not None and is_wholesale_bill(conn, sid) else rest).append(sid)
    return rest, ws


# Wholesale invoices per printed document (ten A4 sheets of two).
WHOLESALE_PER_JOB = 20


def _wholesale_chunks(ws_ids: list[int]) -> list[list[int]]:
    ids = [int(x) for x in ws_ids]
    return [ids[i:i + WHOLESALE_PER_JOB] for i in range(0, len(ids), WHOLESALE_PER_JOB)]


def _wholesale_pdf(conn, sale_ids: list[int], settings: dict,
                   db_path: str | None) -> tuple[str, str]:
    """(html, pdf) temporary files of these wholesale invoices: two to an A4 portrait sheet
    on an A4 Print All, one A5 landscape page each on A5 (core/bill_output)."""
    from core.bill_output import wholesale_invoices_pdf

    # Print All's own paper, not the button's wholesale paper: the shop picked it for this run.
    paper = str((settings or {}).get("paper_size") or "").strip().upper()
    settings = {**(settings or {}), "wholesale_paper": "A4" if paper == "A4" else "A5"}
    return wholesale_invoices_pdf(conn, sale_ids, settings, db_path=db_path)


def _remove_later(paths) -> None:
    """Delete a printed job's temporary files once the spooler has had time to read them."""
    paths = [p for p in paths or () if p]
    if not paths:
        return

    def _work() -> None:
        time.sleep(60)
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass

    import threading

    threading.Thread(target=_work, name="ws-invoice-cleanup", daemon=True).start()


def _chunk_sale_ids_for_print(sale_ids: list[int], paper: str,
                              bill_format: str = "a6") -> list[list[int]]:
    from core.bill_config import print_all_bills_per_page

    per = print_all_bills_per_page(paper, bill_format)
    ids = [int(x) for x in sale_ids]
    return [ids[i : i + per] for i in range(0, len(ids), per)]


def _dot_matrix_mode() -> bool:
    try:
        from core.printer_manager import PrinterManager

        return bool(PrinterManager.is_dot_matrix_mode())
    except Exception:
        return False


# One bill's job must leave the Windows queue before the next is sent.
DOT_MATRIX_BILL_WAIT_SEC = 90.0


def print_bills_dot_matrix_one_by_one(
    conn,
    sale_ids: list[int],
    *,
    slot: int = PRINT_ALL_SLOT,
    db_path: str | None = None,
) -> tuple[int, list[str]]:
    """Print All on a dot matrix: every bill exactly as its own Print, one at a time.

    Each bill goes through the single-bill dot matrix print (same slot, same saved
    settings -- no Print All paper or layout laid over them), as its own job: init,
    top margin, the bill, the feed to the next slip. Then the app waits for that job to
    leave the queue and sends the printer a reset (ESC @: margin, pitch, line spacing,
    page length) of its own, so the next bill starts from the printer's defaults and
    sets its own margin and position again. Nothing is joined into one document.

    A bill that cannot be printed stops the run: the bills after it would come out at
    the wrong place on the paper (or not at all), so they are listed as not printed.
    """
    from core.bill_output import _print_bill_dot_matrix_with_slot
    from core.printer_manager import PrinterManager

    def _log(msg: str, level: str = "INFO") -> None:
        try:
            from core.print_log import print_log

            print_log(msg, level=level)
        except Exception:
            pass

    ids = [int(x) for x in sale_ids]
    printer = PrinterManager.resolve_dot_matrix_printer(
        PrinterManager.get_printer_for_slot(slot)
    )
    # A queue drawn through the Windows driver (GDI) is not sent ESC/P at all.
    try:
        send_reset = not PrinterManager.should_use_dot_matrix_gdi(printer)
    except Exception:
        send_reset = True
    _log(
        f'print_all dot_matrix one-by-one bills={len(ids)} slot={slot} '
        f'printer="{printer}" reset={send_reset}'
    )
    printed = 0
    failures: list[str] = []
    for i, sale_id in enumerate(ids):
        why = ""
        try:
            _print_bill_dot_matrix_with_slot(
                conn, sale_id, slot, db_path=db_path, fallback_to_html=False,
            )
        except Exception as exc:
            why = f"Sale {sale_id}: {exc}"
        if not why:
            printed += 1
            stuck = PrinterManager.wait_for_print_queue(
                printer, timeout=DOT_MATRIX_BILL_WAIT_SEC
            )
            if stuck:
                why = f"After sale {sale_id}: {stuck}"
            elif send_reset:
                try:
                    PrinterManager.reset_dot_matrix(printer)
                    _log(f'print_all dot_matrix reset after sale_id={sale_id}')
                except Exception as exc:
                    why = f"Printer reset after sale {sale_id}: {exc}"
        if why:
            failures.append(why)
            rest = ids[i + 1:]
            if rest:
                failures.append(
                    f"Stopped: {len(rest)} bill(s) after it were not printed "
                    f"(sale {', '.join(str(x) for x in rest[:8])}"
                    + (", ..." if len(rest) > 8 else "")
                    + ")."
                )
            _log(f'print_all dot_matrix stopped: {why}', level="ERROR")
            break
    return printed, failures


def print_bills_batch(
    conn,
    sale_ids: list[int],
    *,
    paper: str = "A6",
    slot: int = PRINT_ALL_SLOT,
    hwnd_owner: int = 0,
    settings_override: dict | None = None,
    db_path: str | None = None,
    copy_label: str = "",
    bill_format: str | None = None,
) -> tuple[int, list[str]]:
    """Print many sales bills — same logic as Tk sales_history_actions.

    copy_label ("Customer Copy" / "Store Copy") is printed under each bill, outside its
    border, on the standard (HTML) print only; a dot matrix slip has no room for it.
    """
    if sale_ids and _dot_matrix_mode():
        # A dot matrix prints slips, one bill each: A5/A4 "bills per sheet" would
        # be one continuous document running every bill into the next.
        return print_bills_dot_matrix_one_by_one(
            conn, sale_ids, slot=slot, db_path=db_path
        )
    from core.bill_config import (
        apply_print_bill_layout,
        get_bill_format,
        get_print_slot_settings,
        load_bill_print_settings,
    )
    from core.bill_output import (
        _load_sale_data,
        _try_pdf_via_browser,
        discard_html_after_pdf,
        print_bill_with_slot,
    )
    from core.printer_manager import PrinterManager

    if not sale_ids:
        return 0, []

    paper_u = (paper or "A6").upper()
    base = dict(load_bill_print_settings())
    if settings_override:
        base.update(settings_override)
    slot_settings = get_print_slot_settings(base, slot)
    slot_settings["paper_size"] = paper_u
    slot_settings["bill_copies"] = 1
    if bill_format in ("a6", "a5"):
        # The Print All dialog's own Bill size, over the button's.
        slot_settings["bill_format"] = bill_format
    render_settings = apply_print_bill_layout(slot_settings, print_slot_copies=1)
    render_settings["paper_size"] = paper_u
    render_settings["copy_footer_label"] = str(copy_label or "").strip()
    printer = PrinterManager.get_printer_for_slot(slot)
    failures: list[str] = []
    pages = 0

    if paper_u == "A6":
        for sale_id in sale_ids:
            try:
                print_bill_with_slot(
                    conn,
                    sale_id,
                    slot,
                    hwnd_owner=hwnd_owner,
                    # The batch's OWN resolved settings, not the caller's -- which
                    # is None on every desktop Print All. Without it each bill was
                    # re-resolved from the slot on disk, so a slot set to A5 with
                    # two copies quietly produced two slips on A5 while the dialog
                    # said "A6 — one bill per sheet". This is the same flat dict
                    # the A5/A4 branch below already feeds to _load_sale_data;
                    # a nested {"print_slot_N": ...} would NOT survive, because
                    # bill_output resolves the slot from disk before applying it.
                    settings_override=render_settings,
                    # A bill that does not print is listed in failures, never a hidden
                    # print window (same rule as Print Sales 1 / 2, 4 Dec 2026).
                    dialog_fallback=False,
                )
                pages += 1
            except Exception as exc:
                failures.append(f"Sale {sale_id}: {_why(exc)}")
            time.sleep(0.35)
        return pages, failures

    from bill_templates.classic import render_classic_bill_html_multi

    sale_ids, ws_ids = _split_wholesale(conn, sale_ids)
    for chunk in _wholesale_chunks(ws_ids):
        # Wholesale GST invoices: two to an A4 sheet, one to an A5 sheet.
        files: tuple[str, ...] = ()
        try:
            files = _wholesale_pdf(conn, chunk, render_settings, db_path)
            PrinterManager.print_pdf_silently(files[1], printer, copies=1)
            pages += 1
        except Exception as exc:
            failures.append(f"Wholesale bills [{', '.join(str(x) for x in chunk[:4])}]: {exc}")
        _remove_later(files)
    for chunk in _chunk_sale_ids_for_print(sale_ids, paper_u, get_bill_format(render_settings)):
        tmp_files: list[str] = []
        try:
            contexts = []
            for sale_id in chunk:
                _, ctx, _ = _load_sale_data(
                    conn, sale_id, settings_override=render_settings
                )
                contexts.append(ctx)
            html = render_classic_bill_html_multi(contexts, render_settings)
            fd, html_path = tempfile.mkstemp(suffix=".html", prefix="batch_bills_")
            os.close(fd)
            pdf_path = html_path.replace(".html", ".pdf")
            tmp_files = [html_path, pdf_path]
            with open(html_path, "w", encoding="utf-8") as fh:
                fh.write(html)
            if not _try_pdf_via_browser(html_path, pdf_path):
                raise RuntimeError("Could not create PDF for batch print.")
            discard_html_after_pdf(html_path, pdf_path)
            PrinterManager.print_pdf_silently(pdf_path, printer, copies=1)
            pages += 1
        except Exception as exc:
            label = ", ".join(str(x) for x in chunk[:4])
            failures.append(f"Bills [{label}]: {exc}")
        # Temporary files of this sheet: they used to stay in %TEMP% for ever.
        _remove_later(tmp_files)
        time.sleep(0.35)
    return pages, failures
