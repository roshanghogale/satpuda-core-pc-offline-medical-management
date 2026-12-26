"""Desktop API wrappers for Sales — reuses classic billing/calc logic (no duplicate math)."""
from __future__ import annotations

import contextlib
import os
import threading
from datetime import date, datetime
from typing import Any, Optional

from core.request_memo import per_request

# The engine serves requests on a ThreadingHTTPServer, so an autosave tick can
# arrive while F7/F8 is saving or printing the same bill. Autosave now writes a
# REAL bill, so an interleave would print a half-finished one. Every writer of
# an in-progress sale takes this first.
_SALE_WRITE_LOCK = threading.RLock()

# Clear (discard_autosave) takes the sale write lock at once, but a Tauri tick asks about its
# Bill Date before it takes the lock, which can wait on the store for 15 s. A Clear that landed
# in that wait deleted the bill and dropped the form's record, and the tick then saved the
# cleared sale as a new bill: the same number again, the stock off again, and a record for the
# recovery prompt. Every tick and every Clear takes a number from one sequence; a tick whose
# form was cleared after it took its number writes nothing. Memory only: no tick outlives the
# engine it runs in.
_FORM_SEQ_LOCK = threading.Lock()
_FORM_SEQ = 0
_FORMS_CLEARED: dict[str, int] = {}
_FORMS_CLEARED_KEEP = 256


@contextlib.contextmanager
def _sale_writing(conn):
    """The sale write lock, and on an error the bill's half-done writes rolled back BEFORE the
    lock is let go. The engine has one connection for every request: rolled back after the
    lock, another request's commit (a print, the next tick) could make the half bill permanent
    first."""
    with _SALE_WRITE_LOCK:
        try:
            yield
        except BaseException:
            try:
                conn.rollback()
            except Exception:
                pass
            raise


def _next_form_seq() -> int:
    global _FORM_SEQ
    with _FORM_SEQ_LOCK:
        _FORM_SEQ += 1
        return _FORM_SEQ


def _note_form_cleared(token: str) -> None:
    tok = str(token or "").strip()
    if not tok:
        return
    seq = _next_form_seq()
    with _FORM_SEQ_LOCK:
        _FORMS_CLEARED[tok] = seq
        extra = len(_FORMS_CLEARED) - _FORMS_CLEARED_KEEP
        if extra > 0:
            for old in sorted(_FORMS_CLEARED, key=_FORMS_CLEARED.__getitem__)[:extra]:
                _FORMS_CLEARED.pop(old, None)


def _form_cleared_since(token: str, seq: int) -> bool:
    tok = str(token or "").strip()
    if not tok:
        return False
    with _FORM_SEQ_LOCK:
        return _FORMS_CLEARED.get(tok, 0) > seq


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _safe_int(v: Any, default: int = 0) -> int:
    try:
        if v is None or v == "":
            return default
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _parse_bill_date(raw: Any) -> date:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    s = str(raw or "").strip()
    if not s:
        return date.today()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "")[:19]).date()
    except Exception:
        return date.today()


def _sale_rounding_amount(
    medicines: list,
    disc_pct: float,
    disc_rs: float | None,
    body: dict[str, Any],
    *,
    default_auto: bool = True,
) -> float:
    """Nearest-rupee adjustment, same as classic billing.calculate_total."""
    from core.calc_engine import auto_round, calc_bill_summary

    auto = bool(body.get("auto_rounding", default_auto))
    if auto:
        pre = calc_bill_summary(medicines, disc_pct, 0, discount_rs=disc_rs)
        return round(auto_round(pre["pre_round_total"]), 2)
    return round(_safe_float(body.get("rounding")), 2)


def _fmt_location(raw: Any) -> str:
    if raw is None:
        return ""
    return str(raw).strip()


def _has_pharmacy_profile(conn) -> bool:
    try:
        from core.pharmacy_profile_io import has_pharmacy_profile

        return has_pharmacy_profile(conn)
    except Exception:
        try:
            row = conn.execute("SELECT 1 FROM pharmacy_profile LIMIT 1").fetchone()
            return bool(row)
        except Exception:
            return False


def _medicine_row(conn, medicine_id: int) -> Optional[dict[str, Any]]:
    try:
        from core.sync_prefs import is_online_mode

        if is_online_mode():
            from core.online_catalog import medicine_by_id

            m = medicine_by_id(medicine_id)
            if m:
                return {
                    "id": int(m.get("id") or m.get("local_id") or medicine_id),
                    "name": str(m.get("name") or ""),
                    "batch": str(m.get("batch_no") or m.get("batch") or ""),
                    "expiry": str(m.get("expiry_date") or m.get("expiry") or ""),
                    "stock": _safe_float(m.get("stock_qty") or m.get("stock")),
                    "type": str(m.get("type") or ""),
                    "unit": str(m.get("unit") or "1"),
                    "mrp": _safe_float(m.get("mrp")),
                    "rate": _safe_float(m.get("rate")),
                    "gst_percent": _safe_float(m.get("gst_percent")),
                    "schedule": str(m.get("schedule") or ""),
                    "location": _fmt_location(m.get("location")),
                    "created_at": str(m.get("created_at") or ""),
                }
    except Exception:
        pass

    cols = {
        r[1]
        for r in conn.execute("PRAGMA table_info(medicines)").fetchall()
    }
    select = [
        "id",
        "name",
        "COALESCE(batch_no,'')",
        "COALESCE(expiry_date,'')",
        "COALESCE(stock_qty,0)",
        "COALESCE(type,'')",
        "COALESCE(unit,'1')",
        "COALESCE(mrp,0)",
        "COALESCE(rate,0)",
    ]
    keys = ["id", "name", "batch", "expiry", "stock", "type", "unit", "mrp", "rate"]
    if "gst_percent" in cols:
        select.append("COALESCE(gst_percent,0)")
        keys.append("gst_percent")
    if "schedule" in cols:
        select.append("COALESCE(schedule,'')")
        keys.append("schedule")
    if "location" in cols:
        select.append("COALESCE(location,'')")
        keys.append("location")
    if "created_at" in cols:
        select.append("COALESCE(created_at,'')")
        keys.append("created_at")
    row = conn.execute(
        f"SELECT {', '.join(select)} FROM medicines WHERE id=?",
        (int(medicine_id),),
    ).fetchone()
    if not row:
        return None
    out = {keys[i]: row[i] for i in range(len(keys))}
    out["id"] = int(out["id"])
    out["stock"] = _safe_float(out.get("stock"))
    out["mrp"] = _safe_float(out.get("mrp"))
    out["rate"] = _safe_float(out.get("rate"))
    out["gst_percent"] = _safe_float(out.get("gst_percent"))
    out["schedule"] = str(out.get("schedule") or "")
    out["location"] = _fmt_location(out.get("location"))
    return out


@per_request
def list_medicine_names(
    conn,
    q: str = "",
    *,
    limit: int = 40,
    bill_date: Any = None,
    reserved: Optional[dict[str, float]] = None,
    editing: bool = False,
) -> dict[str, Any]:
    """
    Step-1 medicine names (aggregated stock) for two-step picker.
    ``editing``: an old bill is being edited -- every batch in stock is listed, also one that
    came in after the bill date (owner, 14 Nov 2026: a shop enters old purchase bills late
    and adds their medicines to old sale bills). A NEW back-dated bill keeps that check.
    Mirrors classic TwoStepMedicineCombo name list.
    ``reserved`` maps medicine id → qty already on this bill (stock shown is reduced).
    Out-of-stock and expired batches are excluded from the Sales dropdown.
    """
    from core.batch_visibility import medicine_existed_sql, sale_expiry_check

    not_for_sale = sale_expiry_check(editing=editing)
    as_of = _parse_bill_date(bill_date)
    reserved = reserved or {}
    # Sales picker: never list zero/negative available or expired stock.
    show_zero = False

    try:
        from core.sync_prefs import is_online_mode

        if is_online_mode():
            from core.online_catalog import search_medicine_names

            # Online Sales: type-to-filter from warm catalog (not a 10k UI dump).
            qn = (q or "").strip()
            lim = max(int(limit or 40), 400 if qn else 250)
            return {
                "names": search_medicine_names(
                    q,
                    limit=lim,
                    show_zero=False,
                    as_of=as_of,
                    reserved=reserved,
                    arrival_check=not editing,
                )
            }
    except Exception:
        pass

    q = (q or "").strip()
    limit = max(1, min(int(limit or 40), 100))

    def _reserved_for(mid: int) -> float:
        return _safe_float(reserved.get(str(mid), reserved.get(mid, 0)))

    cols = {
        r[1]
        for r in conn.execute("PRAGMA table_info(medicines)").fetchall()
    }
    # A batch with nothing on the shelf is never listed (avail = stock - reserved <= 0 below),
    # so it is left out here, before the order and the limit. Shrihari Medical: 3,214 of
    # 64,032 batches had stock; the 320 best-ordered rows were mostly empty ones, so "pan"
    # listed 2 medicines of the dozens in stock, and a name could show part of its stock.
    where = ["stock_qty > 0"]
    params: list[Any] = []
    if "is_hidden" in cols:
        where.append("COALESCE(is_hidden,0)=0")
    if q:
        where.append("name LIKE ?")
        params.append(f"%{q}%")
    if "created_at" in cols and not editing:
        # Last: a sub-query per batch (its first purchase), so it runs on the fewest rows.
        where.append(medicine_existed_sql())
        params.append(as_of.isoformat())

    select = [
        "id",
        "name",
        "COALESCE(batch_no,'')",
        "COALESCE(expiry_date,'')",
        "COALESCE(stock_qty,0)",
        "COALESCE(unit,'1')",
        "COALESCE(mrp,0)",
        "COALESCE(type,'')",
    ]
    keys = ["id", "name", "batch", "expiry", "stock", "unit", "mrp", "type"]
    if "schedule" in cols:
        select.append("COALESCE(schedule,'')")
        keys.append("schedule")

    # Names that START with what was typed first, then a word starting with it,
    # then the rest -- alphabetical inside each group. Plain alphabetical put
    # AMOXY and BECOSULES above MECOVET when the shop typed "m".
    from core.name_search_rank import order_by_sql, prefix_range_sql

    _order_sql, _order_params = order_by_sql("name", q)
    base_sql = f"SELECT {', '.join(select)} FROM medicines WHERE {' AND '.join(where)}"
    # The rows are read best match first, every batch of one name together, and reading stops
    # once ``limit`` names are complete: an empty search reads a few dozen rows of the name
    # index, never the whole table. Each listed name has all its batches added up (the old
    # fixed row limit could cut a name's batches part way). Names that start with what was
    # typed come first and are read on their own through the name index (5 lakh batches:
    # "p" 318 ms -> a few ms); the other matches are read only when they are not enough.
    # Together the two reads give exactly the rows, in exactly the order, of the one query.
    reads: list[tuple[str, list[Any]]] = []
    prefix = prefix_range_sql("name", q) if q else None
    if prefix:
        p_sql, p_params, not_p_sql, not_p_params = prefix
        reads.append((f"{base_sql} AND {p_sql} ORDER BY name COLLATE NOCASE, id ASC",
                      params + p_params))
        reads.append((f"{base_sql} AND {not_p_sql} ORDER BY {_order_sql}, id ASC",
                      params + not_p_params + _order_params))
    else:
        reads.append((f"{base_sql} ORDER BY {_order_sql}, id ASC", params + _order_params))

    by_name: dict[str, dict[str, Any]] = {}
    for sql, sql_params in reads:
        if len(by_name) >= limit:
            break
        try:
            found = conn.execute(sql, sql_params)
        except Exception:
            return {"names": []}
        try:
            for row in found:
                d = {keys[i]: row[i] for i in range(len(keys))}
                name = (d.get("name") or "").strip()
                if not name:
                    continue
                if len(by_name) >= limit and name not in by_name:
                    break
                exp = str(d.get("expiry") or "")
                try:
                    if exp and not_for_sale(exp, as_of):
                        continue
                except Exception:
                    pass
                mid = int(d["id"])
                stock = _safe_float(d.get("stock"))
                avail = max(0.0, stock - _reserved_for(mid))
                if avail <= 0:
                    continue
                cur = by_name.get(name)
                if not cur:
                    by_name[name] = {
                        "name": name,
                        "stock": avail,
                        "mrp": _safe_float(d.get("mrp")),
                        "unit": d.get("unit") or "1",
                        "type": d.get("type") or "",
                        "schedule": str(d.get("schedule") or ""),
                        "batch_count": 1,
                    }
                else:
                    cur["stock"] = _safe_float(cur["stock"]) + avail
                    cur["batch_count"] = int(cur.get("batch_count") or 0) + 1
                    if _safe_float(d.get("mrp")) > 0 and not cur.get("mrp"):
                        cur["mrp"] = _safe_float(d.get("mrp"))
        finally:
            # Stopped early: let the read go now, not when the cursor is collected.
            found.close()

    names = list(by_name.values())
    if not show_zero:
        names = [n for n in names if _safe_float(n.get("stock")) > 0]
    # Best match first, as read. The list used to be sorted A-Z again here, which put
    # "ABD PAD" above every PA... medicine when the shop typed "pa" -- the very order
    # core/name_search_rank.py exists to stop.
    return {"names": names[:limit]}


@per_request
def list_batches_for_name(
    conn,
    name: str,
    *,
    bill_date: Any = None,
    reserved: Optional[dict[str, float]] = None,
    include_zero_stock: bool = False,
    editing: bool = False,
) -> dict[str, Any]:
    """Batches for a medicine name (classic step-2 picker data).
    ``editing``: as list_medicine_names (an old bill being edited lists every batch in stock).

    Expired and out-of-stock (after reserved) batches are hidden unless
    ``include_zero_stock`` is explicitly True.
    """
    from core.batch_visibility import medicine_existed_sql, sale_expiry_check

    not_for_sale = sale_expiry_check(editing=editing)
    name = (name or "").strip()
    if not name:
        return {"name": "", "batches": []}

    # Sales dropdown: hide OOS by default (ignore prefs that would show zeros).
    show_zero = bool(include_zero_stock)
    as_of = _parse_bill_date(bill_date)
    reserved = reserved or {}

    try:
        from core.sync_prefs import is_online_mode

        if is_online_mode():
            from core.online_catalog import batches_for_name

            # Catalog returns raw stock; apply reserved + expiry like offline SQLite path.
            raw = batches_for_name(name, include_zero=True, as_of=as_of, arrival_check=not editing)
            batches: list[dict[str, Any]] = []
            for b in raw:
                mid = int(b.get("id") or 0)
                stock = _safe_float(b.get("stock"))
                avail = stock - _safe_float(
                    reserved.get(str(mid), reserved.get(mid, 0))
                )
                exp = str(b.get("expiry") or "")
                try:
                    if exp and not_for_sale(exp, as_of):
                        continue
                except Exception:
                    pass
                if avail <= 0 and not show_zero:
                    continue
                row = dict(b)
                row["stock"] = stock
                row["available"] = max(0.0, avail)
                batches.append(row)
            return {
                "name": name,
                "batches": batches,
                "as_of": as_of.isoformat(),
            }
    except Exception as exc:
        try:
            import logging

            logging.getLogger(__name__).warning(
                "online list_batches_for_name(%r): %s", name, exc
            )
        except Exception:
            pass

    cols = {
        r[1]
        for r in conn.execute("PRAGMA table_info(medicines)").fetchall()
    }
    where = ["UPPER(TRIM(name))=UPPER(TRIM(?))"]
    params: list[Any] = [name]
    if "is_hidden" in cols:
        where.append("COALESCE(is_hidden,0)=0")
    if "created_at" in cols and not editing:
        where.append(medicine_existed_sql())
        params.append(as_of.isoformat())

    select = [
        "id",
        "name",
        "COALESCE(batch_no,'')",
        "COALESCE(expiry_date,'')",
        "COALESCE(stock_qty,0)",
        "COALESCE(type,'')",
        "COALESCE(unit,'1')",
        "COALESCE(mrp,0)",
        "COALESCE(rate,0)",
    ]
    keys = ["id", "name", "batch", "expiry", "stock", "type", "unit", "mrp", "rate"]
    if "gst_percent" in cols:
        select.append("COALESCE(gst_percent,0)")
        keys.append("gst_percent")
    if "schedule" in cols:
        select.append("COALESCE(schedule,'')")
        keys.append("schedule")
    if "location" in cols:
        select.append("COALESCE(location,'')")
        keys.append("location")

    order = "expiry_date ASC, id ASC"
    try:
        from core.sales_medicine_prefs import BATCH_NEWEST_FIRST, load_batch_sort_order

        if load_batch_sort_order() == BATCH_NEWEST_FIRST:
            order = "expiry_date DESC, id DESC"
    except Exception:
        pass

    rows = conn.execute(
        f"SELECT {', '.join(select)} FROM medicines "
        f"WHERE {' AND '.join(where)} ORDER BY {order}",
        params,
    ).fetchall()

    batches: list[dict[str, Any]] = []
    for row in rows:
        d = {keys[i]: row[i] for i in range(len(keys))}
        mid = int(d["id"])
        stock = _safe_float(d.get("stock"))
        avail = stock - _safe_float(reserved.get(str(mid), reserved.get(mid, 0)))
        exp = str(d.get("expiry") or "")
        expired = False
        try:
            expired = bool(exp and not_for_sale(exp, as_of))
        except Exception:
            expired = False
        if expired:
            continue
        if avail <= 0 and not show_zero:
            continue
        batches.append(
            {
                "id": mid,
                "name": d.get("name") or name,
                "batch": d.get("batch") or "",
                "expiry": exp,
                "stock": stock,
                "available": max(0.0, avail),
                "type": d.get("type") or "",
                "unit": d.get("unit") or "1",
                "mrp": _safe_float(d.get("mrp")),
                "rate": _safe_float(d.get("rate")),
                "gst_percent": _safe_float(d.get("gst_percent")),
                "schedule": str(d.get("schedule") or ""),
                "location": _fmt_location(d.get("location")),
            }
        )
    return {"name": name, "batches": batches, "as_of": as_of.isoformat()}


@per_request
def build_line(conn, body: dict[str, Any]) -> dict[str, Any]:
    """
    Build one sales line using classic rate/stock/expiry rules.
    Body: medicine_id, qty, medicine_discount, bill_date, reserved (optional),
          doctor_name, customer_name (for schedule checks).
    """
    from core.batch_visibility import is_expired_as_of, sale_expiry_check
    from core.layout_config import is_strip_count_type, parse_tablets_per_stripe
    from core.margin_utils import (
        check_item_discount_loss,
        enrich_medicine_margin_fields,
        line_net_margin,
        margin_loss_warning_enabled,
    )

    medicine_id = _safe_int(body.get("medicine_id"))
    if medicine_id <= 0:
        return {"ok": False, "error": "Select a medicine batch."}

    qty = _safe_int(body.get("qty"))
    if qty <= 0:
        return {"ok": False, "error": "Please enter a valid quantity."}

    med = _medicine_row(conn, medicine_id)
    if not med:
        return {"ok": False, "error": "Medicine not found."}

    doctor = str(body.get("doctor_name") or "").strip()
    customer = str(body.get("customer_name") or "").strip()
    if med.get("schedule") and not doctor:
        try:
            from core.billing_layout_prefs import schedule_requires_doctor
            needs_doc = schedule_requires_doctor(med.get("schedule"))
        except Exception:
            needs_doc = True
        if needs_doc:
            return {
                "ok": False,
                "error": "Please select a doctor for scheduled medicines.",
                "code": "doctor_required",
            }
    if med.get("schedule") and not customer:
        return {
            "ok": False,
            "error": "Scheduled medicine requires a customer name.",
            "code": "customer_required",
        }

    bill_date = _parse_bill_date(body.get("bill_date"))
    from core.sale_availability import batch_existed_on

    # Online too: the catalogue rows carry no created_at, so this used to pass every
    # batch there. core.sale_availability asks the store instead.
    # An old bill being edited may take a batch that came in after its date (list_medicine_names).
    editing = _safe_int(body.get("editing_sale_id")) > 0 or bool(body.get("editing"))
    if not editing and not batch_existed_on(conn, medicine_id, bill_date, created_at=med.get("created_at")):
        return {
            "ok": False,
            "error": (
                f"{med['name']} was added after {bill_date.isoformat()}. "
                "It cannot be sold on this bill date."
            ),
            "code": "not_available_yet",
        }
    try:
        if med.get("expiry") and is_expired_as_of(str(med["expiry"]), bill_date):
            return {
                "ok": False,
                "error": f"{med['name']} expired on {med['expiry']}.",
                "code": "expired",
            }
        if med.get("expiry") and sale_expiry_check(editing=editing)(str(med["expiry"]), bill_date):
            return {
                "ok": False,
                "error": (
                    f"{med['name']} is in its expiry month ({med['expiry']}). The setting "
                    '"Hide medicines in their expiry month" stops its sale.'
                ),
                "code": "expired",
            }
    except Exception:
        pass

    reserved_map = body.get("reserved") or {}
    reserved_qty = _safe_float(
        reserved_map.get(str(medicine_id), reserved_map.get(medicine_id, 0))
    )
    available = med["stock"] - reserved_qty
    if available <= 0:
        return {
            "ok": False,
            "error": f"{med['name']} is fully reserved in this bill.",
            "code": "out_of_stock",
        }
    if qty > available:
        return {
            "ok": False,
            "error": f"Only {int(available)} units available.",
            "code": "insufficient_stock",
        }

    med_type = med.get("type") or ""
    unit_value = med.get("unit") or "1"
    list_mrp = _safe_float(med.get("mrp"))
    purchase_rate = _safe_float(med.get("rate"))

    if is_strip_count_type(med_type):
        try:
            ups = parse_tablets_per_stripe(unit_value)
            rate = list_mrp / ups
        except (ValueError, ZeroDivisionError):
            rate = list_mrp
    else:
        rate = list_mrp

    base = round(qty * rate, 2)
    from core.billing_layout_prefs import (
        ITEM_DISCOUNT_PERCENT,
        convert_item_discount_input_to_rupees,
        load_item_discount_mode,
    )

    mode = load_item_discount_mode()
    if body.get("disc_pct") is not None and _safe_float(body.get("disc_pct")) > 0:
        med_disc_rs = convert_item_discount_input_to_rupees(
            _safe_float(body.get("disc_pct")), base, mode=ITEM_DISCOUNT_PERCENT
        )
    else:
        med_disc_rs = convert_item_discount_input_to_rupees(
            _safe_float(body.get("medicine_discount")), base, mode=mode
        )
    amount = round(base - med_disc_rs, 2)

    # A qty / discount edit on a line already on the bill is rebuilt here, and the
    # Sales page sends that line's gst_percent so the rate it was sold at stays. A
    # new line, or one moved to another batch, takes the medicine's rate today.
    kept_gst = body.get("gst_percent")
    kept_gst = _safe_float(kept_gst) if kept_gst not in (None, "") else None

    line = {
        "id": med["id"],
        "name": med["name"],
        "batch": med.get("batch") or "",
        "expiry": med.get("expiry") or "",
        "qty": qty,
        "rate": round(rate, 4),
        "amount": amount,
        "original_amount": base,
        "medicine_discount": med_disc_rs,
        "schedule": med.get("schedule") or "",
        "type": med_type,
        "display_type": med_type or "N/A",
        "gst_percent": kept_gst if kept_gst is not None else (med.get("gst_percent") or 0),
        "location": med.get("location") or "",
        "unit": unit_value,
        "mrp": list_mrp,
    }
    enrich_medicine_margin_fields(line, list_mrp, purchase_rate, med_type, unit_value)
    line["margin"] = round(line_net_margin(line), 2)
    line["margin_pct"] = round(float(line.get("margin_pct") or 0), 2)

    warnings: list[str] = []
    if margin_loss_warning_enabled():
        bad, msg = check_item_discount_loss(line)
        if bad and msg:
            warnings.append(msg)

    return {"ok": True, "line": line, "warnings": warnings, "available": available}


@per_request
def calc_sale(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Preview bill + payment totals using calc_engine."""
    from core.calc_engine import calc_bill_summary, calc_payment_result
    from core.margin_utils import (
        check_overall_discount_loss,
        margin_loss_warning_enabled,
    )

    items = body.get("items") or []
    if not isinstance(items, list):
        items = []

    medicines = []
    for it in items:
        if not isinstance(it, dict):
            continue
        medicines.append(
            {
                "id": it.get("id"),
                "amount": _safe_float(it.get("amount")),
                "medicine_discount": _safe_float(
                    it.get("medicine_discount", it.get("disc", 0))
                ),
                "qty": _safe_float(it.get("qty")),
                "rate": _safe_float(it.get("rate")),
                "original_amount": _safe_float(
                    it.get("original_amount", _safe_float(it.get("qty")) * _safe_float(it.get("rate")))
                ),
                # list_mrp / purchase_rate / margin_div: without them the
                # overall-discount loss check read every line's margin as
                # MRP x qty (purchase rate 0) and never warned.
                **{
                    k: it.get(k)
                    for k in (
                        "name", "batch", "type", "unit", "mrp",
                        "list_mrp", "purchase_rate", "margin_div",
                    )
                    if k in it
                },
            }
        )

    disc_pct = _safe_float(body.get("discount_pct"))
    disc_rs_raw = body.get("discount_rs")
    disc_rs = None if disc_rs_raw is None or disc_rs_raw == "" else _safe_float(disc_rs_raw)

    rounding = _sale_rounding_amount(
        medicines, disc_pct, disc_rs, body, default_auto=True
    )

    summary = calc_bill_summary(medicines, disc_pct, rounding, discount_rs=disc_rs)

    payment_mode = str(body.get("payment_mode") or "Cash").strip().lower()
    is_due = payment_mode == "due"
    cash = 0.0 if is_due else _safe_float(body.get("cash_paid"))
    online = 0.0 if is_due else _safe_float(body.get("online_paid"))

    prev_due = _safe_float(body.get("previous_due"))
    prev_credit = _safe_float(body.get("previous_credit"))
    customer_id = _safe_int(body.get("customer_id"))
    customer_name = str(body.get("customer_name") or body.get("customer") or "").strip()
    # Prefer live party balance (online catalog / SQLite) so Previous Due matches
    # Classic -- but NOT on the live totals preview.
    #
    # Resolving it Online re-pulls the customer table past its cache and then
    # reads thousands of sales, receipts and returns to run a FIFO allocation,
    # over the network, twice per call. On every keystroke that is seconds, and
    # it is why the totals trailed behind the row the shop had just edited. The
    # balance does not change with what is being typed: the page resolves it when
    # the customer is picked and sends it as previous_due, and the save path
    # recomputes it for real.
    want_party_due = not bool(body.get("skip_party_due"))
    try:
        from core.customer_service import get_customer_by_name
        from core.sync_prefs import is_online_mode

        found = None
        if not want_party_due:
            found = None
        elif customer_name:
            found = get_customer_by_name(
                conn, customer_name, force_refresh=bool(is_online_mode())
            )
        elif customer_id > 0:
            try:
                from core.sync_prefs import is_online_mode as _online

                if _online():
                    from core.online_catalog import find_customer_by_id

                    found = find_customer_by_id(customer_id)
            except Exception:
                found = None
            if not found:
                row = conn.execute(
                    "SELECT COALESCE(total_due,0), COALESCE(total_credit,0), "
                    "COALESCE(name,''), COALESCE(phone,''), COALESCE(address,'') "
                    "FROM customers WHERE id=?",
                    (customer_id,),
                ).fetchone()
                if row:
                    found = {
                        "total_due": row[0],
                        "total_credit": row[1],
                        "id": customer_id,
                        "name": row[2],
                        "phone": row[3],
                        "address": row[4],
                    }
        if found:
            prev_due = _safe_float(found.get("total_due", found.get("due")))
            prev_credit = _safe_float(
                found.get("total_credit", found.get("credit"))
            )
            try:
                # Only when the caller actually wants the live figure. This is a
                # second full pass over the customer's sales, receipts and
                # returns on top of the catalog pull just above -- six server
                # queries where the preview needs none.
                if want_party_due and is_online_mode():
                    from core.desktop_settings_service import (
                        online_customer_remaining_due,
                    )

                    live = online_customer_remaining_due(
                        _safe_int(found.get("id") or customer_id),
                        str(found.get("name") or customer_name or ""),
                    )
                    if live is not None:
                        prev_due = _safe_float(live)
                        if prev_due <= 0.01:
                            prev_credit = 0.0
            except Exception:
                pass
            if not customer_id:
                customer_id = _safe_int(found.get("id"))
    except Exception:
        if customer_id > 0:
            try:
                row = conn.execute(
                    "SELECT COALESCE(total_due,0), COALESCE(total_credit,0) "
                    "FROM customers WHERE id=?",
                    (customer_id,),
                ).fetchone()
                if row:
                    prev_due = _safe_float(row[0])
                    prev_credit = _safe_float(row[1])
            except Exception:
                pass

    # Returns ticked in the popup settle what the counter payment leaves unpaid (the save
    # does the same, core/return_credit.py). The bill's own figures are then those of
    # total - returns, and their credit is not "Credit Used" a second time.
    returns_used = 0.0
    if _safe_float(body.get("returns_total")) > 0:
        returns_used = round(min(
            _safe_float(body.get("returns_total")),
            max(0.0, round(_safe_float(summary["total_amount"]) - cash - online, 2)),
        ), 2)
    # A saved bill opened for edit: the returns already settled in it come off its total;
    # its previous credit was stored with them taken off already.
    settled = round(min(_safe_float(body.get("returns_settled")),
                        max(0.0, _safe_float(summary["total_amount"]))), 2)
    if settled > 0:
        returns_used = settled
        pay = calc_payment_result(
            round(_safe_float(summary["total_amount"]) - settled, 2), cash, online,
            prev_due, prev_credit,
        )
    elif returns_used > 0:
        pay = calc_payment_result(
            round(_safe_float(summary["total_amount"]) - returns_used, 2), cash, online,
            prev_due, round(max(0.0, prev_credit - returns_used), 2),
        )
    else:
        pay = calc_payment_result(
            summary["total_amount"], cash, online, prev_due, prev_credit
        )

    warnings: list[str] = []
    if margin_loss_warning_enabled() and medicines:
        bad, msg = check_overall_discount_loss(
            medicines, summary["discount_amount"]
        )
        if bad and msg:
            warnings.append(msg)

    return {
        "ok": True,
        "summary": summary,
        "payment": pay,
        "cash_paid": cash,
        "online_paid": online,
        "previous_due": prev_due,
        "previous_credit": prev_credit,
        "rounding": rounding,
        "is_due": is_due,
        "warnings": warnings,
        "gst_label": "Included in MRP",
        "returns_total": returns_used,
        "net_total": round(_safe_float(summary["total_amount"]) - returns_used, 2),
    }


def _normalize_medicines_for_save(items: list) -> list[dict[str, Any]]:
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        mid = _safe_int(it.get("id"))
        if mid <= 0 and not it.get("quick_add"):
            continue
        qty = _safe_int(it.get("qty"))
        rate = _safe_float(it.get("rate"))
        disc = _safe_float(it.get("medicine_discount", it.get("disc", 0)))
        amount = _safe_float(it.get("amount"))
        if amount <= 0 and qty > 0:
            amount = round(qty * rate - disc, 2)
        out.append(
            {
                "id": mid or None,
                "name": str(it.get("name") or it.get("medicine") or ""),
                "batch": str(it.get("batch") or ""),
                "expiry": str(it.get("expiry") or ""),
                "qty": qty,
                "rate": rate,
                "amount": amount,
                "original_amount": _safe_float(
                    it.get("original_amount", qty * rate)
                ),
                "medicine_discount": disc,
                "schedule": str(it.get("schedule") or ""),
                "type": str(it.get("type") or ""),
                "display_type": str(it.get("display_type") or it.get("type") or "N/A"),
                # A line with no rate stays blank (None -> NULL): an old bill's NULL
                # line used to be saved back as an exempt 0%.
                "gst_percent": (
                    None if it.get("gst_percent") in (None, "")
                    else _safe_float(it.get("gst_percent"))
                ),
                "location": str(it.get("location") or ""),
                "unit": str(it.get("unit") or "1"),
                "quick_add": bool(it.get("quick_add")),
                "mrp": _safe_float(it.get("mrp")),
            }
        )
    return out


def _discount_loss_messages(medicines: list, overall_discount: float) -> list[str]:
    from core.margin_utils import (
        check_item_discount_loss,
        check_overall_discount_loss,
        margin_loss_warning_enabled,
    )

    if not margin_loss_warning_enabled():
        return []
    msgs = []
    for med in medicines:
        bad, msg = check_item_discount_loss(med)
        if bad and msg:
            msgs.append(msg)
    bad, msg = check_overall_discount_loss(medicines, overall_discount)
    if bad and msg:
        msgs.append(msg)
    return msgs


def _save_discount_loss_messages(raw_items: list, overall_discount: float) -> list[str]:
    """Classic's validate_bill_discounts for a Tauri save, on the lines' real cost.

    _normalize_medicines_for_save keeps only what is stored, so list_mrp and
    purchase_rate were gone by the time the save checked for a loss: every
    line's margin read as MRP x qty and the warning never fired. The check runs
    on copies that keep the cost the screen holds. A line with no known cost (a
    resumed draft) is left out, as the screen's margin leaves it out."""
    lines = []
    for it in raw_items or []:
        if not isinstance(it, dict) or it.get("purchase_rate") in (None, ""):
            continue
        norm = _normalize_medicines_for_save([it])
        if not norm:
            continue
        line = dict(norm[0])
        for k in ("list_mrp", "purchase_rate", "margin_div"):
            if it.get(k) not in (None, ""):
                line[k] = it.get(k)
        lines.append(line)
    if not lines:
        return []
    return _discount_loss_messages(lines, overall_discount)


def _remember_doctor_online(name: str, phone: str) -> None:
    """Keep the doctor a sale names, with the number typed for them, on the server.

    Offline the bill save already does this (billing_service upserts the doctors
    table). Online the engine's database is an empty shell, and the sale carried
    the doctor's name on the bill row only: a new doctor never joined the list,
    and the number typed beside them was thrown away altogether. Best effort and
    off the counter's path -- a slow link must not hold up the bill.
    """
    doc_name = str(name or "").strip().upper()
    doc_phone = str(phone or "").strip()
    if not doc_name:
        return
    try:
        from core.sync_prefs import is_online_mode

        if not is_online_mode():
            return
    except Exception:
        return

    def _work():
        try:
            from core.online_catalog import doctors, patch_docs
            from core.server_crud import bump_meta, upsert_contact_online

            existing = next(
                (
                    d
                    for d in doctors() or []
                    if str(d.get("name") or "").strip().upper() == doc_name
                ),
                None,
            )
            if existing:
                if not doc_phone or str(existing.get("phone") or "").strip() == doc_phone:
                    return
                doc = bump_meta(dict(existing))
                doc["phone"] = doc_phone
            else:
                doc = {"name": doc_name, "phone": doc_phone, "registration_number": ""}
            did = upsert_contact_online("doctors", doc)
            doc["id"] = doc["local_id"] = did
            patch_docs("doctors", [doc])
        except Exception as exc:
            print(f"[sale] doctor {doc_name!r} not saved to the list: {exc}", flush=True)

    threading.Thread(target=_work, name="sale-doctor", daemon=True).start()


@per_request
def save_sale(conn, body: dict[str, Any]) -> dict[str, Any]:
    """
    Persist a sale using classic billing_service (counter merge + stock).
    """
    from core.billing_service import append_counter_sale_today, save_new_bill
    from core.customer_service import COUNTER_SALE, get_or_create_customer
    from core.sales_form_prefs import load_payment_mode_enabled

    if str(body.get("invoice_mode") or "").strip().lower() == "wholesale":
        # A wholesale tax invoice (core/wholesale_sale.py). Every other bill below.
        from core.wholesale_sale import save_sale as save_wholesale_sale

        return save_wholesale_sale(conn, body)
    if _safe_int(body.get("editing_sale_id")) > 0:
        from core.wholesale_sale import is_wholesale_sale

        if is_wholesale_sale(conn, _safe_int(body.get("editing_sale_id"))):
            return {"ok": False, "code": "wholesale_bill",
                    "error": "This is a wholesale tax invoice: edit it in wholesale mode."}

    if not _has_pharmacy_profile(conn):
        return {
            "ok": False,
            "error": "Please set up pharmacy profile in Settings first.",
            "code": "profile_required",
        }

    medicines = _normalize_medicines_for_save(body.get("items") or [])
    if not medicines:
        return {
            "ok": False,
            "error": "Please add medicines to the bill.",
            "code": "no_medicines",
        }

    # An edit may not take a line below what was already returned against the
    # bill, nor remove it: that refund was paid on those units.
    guard_id = _safe_int(body.get("editing_sale_id"))
    if guard_id > 0 and not _safe_int(body.get("autosave_sale_id")):
        from core.desktop_returns_service import edit_below_returned_error

        why = edit_below_returned_error(conn, "sale", guard_id, medicines, id_key="id")
        if why:
            return {"ok": False, "error": why, "code": "below_returned"}

    customer_name = str(body.get("customer_name") or "").strip()
    if not customer_name:
        customer_name = COUNTER_SALE
    phone = str(body.get("customer_phone") or "").strip()
    address = str(body.get("customer_address") or "").strip()
    doctor_name = str(body.get("doctor_name") or "").strip()
    doctor_phone = str(body.get("doctor_phone") or "").strip()

    has_scheduled = any(str(m.get("schedule") or "").strip() for m in medicines)
    if has_scheduled and customer_name.upper() == COUNTER_SALE:
        # empty → counter is ok only if they typed nothing; scheduled needs real name
        if not str(body.get("customer_name") or "").strip():
            return {
                "ok": False,
                "error": "Scheduled medicine requires a customer name.",
                "code": "customer_required",
            }
    try:
        from core.billing_layout_prefs import sale_requires_doctor
        needs_doc = sale_requires_doctor(medicines)
    except Exception:
        needs_doc = has_scheduled
    if needs_doc and not doctor_name:
        return {
            "ok": False,
            "error": "Scheduled medicine requires a doctor name.",
            "code": "doctor_required",
        }

    payment_mode = str(body.get("payment_mode") or "Cash").strip()
    mode_l = payment_mode.lower()
    if load_payment_mode_enabled() and mode_l not in ("cash", "due", ""):
        # Classic only allows Cash/Due when the field is enabled
        if mode_l not in ("cash", "due"):
            # Treat Online/UPI as Cash payment semantics (paid via cash/online fields)
            pass

    is_due = mode_l == "due"
    cash = 0.0 if is_due else _safe_float(body.get("cash_paid"))
    online = 0.0 if is_due else _safe_float(body.get("online_paid"))

    disc_pct_pre = _safe_float(body.get("discount_pct"))
    disc_rs_pre = _safe_float(body.get("discount_rs"))
    paid_in_full = False
    if not is_due and (cash + online) <= 0 and bool(body.get("pay_full")):
        paid_in_full = True
        # The counter finished the bill with Enter and never split the payment,
        # so the whole amount was taken in cash. The figure has to be worked out
        # HERE rather than sent from the screen: the screen's total comes from a
        # debounced preview, and a rounding or discount typed a moment before
        # Enter would not be in it yet -- the bill would then be banked for the
        # amount it had a fraction of a second earlier, leaving a phantom credit
        # or a due against someone who had paid in full.
        from core.calc_engine import calc_bill_summary

        _pre = calc_bill_summary(medicines, disc_pct_pre, 0, discount_rs=disc_rs_pre)
        _round = _sale_rounding_amount(
            medicines, disc_pct_pre, disc_rs_pre, body, default_auto=True
        )
        cash = round(_safe_float(_pre.get("pre_round_total")) + _round, 2)

    if not is_due and (cash + online) <= 0:
        return {
            "ok": False,
            "error": "Cash or Online amount must be greater than zero.",
            "code": "payment_required",
        }

    disc_pct = _safe_float(body.get("discount_pct"))
    disc_rs = _safe_float(body.get("discount_rs"))
    rounding = _sale_rounding_amount(
        medicines, disc_pct, disc_rs, body, default_auto=True
    )
    bill_date = _parse_bill_date(body.get("bill_date"))
    previous_due = _safe_float(body.get("previous_due"))

    if not (guard_id > 0 and not _safe_int(body.get("autosave_sale_id"))):
        # A back-dated bill may only carry batches the shop had on that day and that had
        # not expired by then. The picker checks a line when it is added, but the Bill
        # Date can be changed afterwards, so the save checks again. An edit of an
        # existing bill is left as it was sold.
        from core.sale_availability import lines_unavailable_on

        problems = lines_unavailable_on(conn, medicines, bill_date)
        if problems:
            return {
                "ok": False,
                "error": " ".join(problems),
                "code": "not_available_on_date",
                "messages": problems,
            }

    loss_msgs = _save_discount_loss_messages(body.get("items") or [], disc_rs)
    if loss_msgs and not body.get("confirm_discount_loss"):
        return {
            "ok": False,
            "need_confirm": True,
            "code": "discount_loss",
            "error": "Discount may cause a loss. Confirm to continue.",
            "messages": loss_msgs,
        }

    # The bill is saved as typed. Paid more than the bill and the old due together is only
    # pointed out (store 4 SCB1061: Rs 210 cash plus Rs 210 online on a Rs 210 bill).
    try:
        from core.calc_engine import calc_bill_summary
        from core.save_warnings import sale_warnings

        old_due = previous_due
        if (
            guard_id > 0
            and not _safe_int(body.get("autosave_sale_id"))
            and body.get("edit_previous_due") not in (None, "")
        ):
            old_due = _safe_float(body.get("edit_previous_due"))
        warnings = sale_warnings(
            total=calc_bill_summary(medicines, disc_pct, rounding, discount_rs=disc_rs)[
                "total_amount"
            ],
            cash_paid=cash,
            online_paid=online,
            previous_due=old_due,
        )
    except Exception:
        warnings = []

    try:
        with _sale_writing(conn):
            customer_id = get_or_create_customer(conn, customer_name, phone, address)
            editing_id = _safe_int(body.get("editing_sale_id"))
            autosave_id = _safe_int(body.get("autosave_sale_id"))
            merged_flag = False
            # Returns of this customer ticked in the popup (a new bill only): checked now,
            # before the bill exists -- once it is saved the clearing rule spends their open
            # credit on it oldest-first and they no longer read as open. Paid in full means
            # the net: the returns pay the rest.
            returns_plan: list = []
            if not (editing_id > 0 and not autosave_id) and body.get("apply_returns"):
                from core.sync_prefs import is_online_mode as _online_returns

                if not _online_returns():
                    from core.return_credit import plan_returns, plan_total

                    try:
                        returns_plan = plan_returns(
                            conn, "customer", customer_id, body.get("apply_returns"),
                            # an autosaved bill is already in the ledger: as it was before it
                            leave_out_bill=autosave_id if autosave_id > 0 else None,
                        )
                    except ValueError as exc:
                        return {"ok": False, "error": str(exc), "code": "returns_changed"}
                    if returns_plan and paid_in_full:
                        cash = round(max(0.0, cash - plan_total(returns_plan)), 2)

            if editing_id > 0 and not autosave_id:
                from core.billing_service import update_existing_bill

                # Offline-first / Offline: the bill may have been deleted (here in another
                # tab, or on another PC and pulled in as deleted=1) while this edit was open.
                # Saving it brought it back (deleted=0) and put its old lines' stock back a
                # second time -- the delete had already done that.
                try:
                    from core.sync_prefs import is_online_mode as _online_gone

                    _check_gone = not _online_gone()
                except Exception:
                    _check_gone = True
                if _check_gone:
                    _gone = conn.execute(
                        "SELECT COALESCE(deleted,0) FROM sales WHERE id=?", (editing_id,)
                    ).fetchone()
                    if not _gone or int(_gone[0] or 0):
                        return {
                            "ok": False,
                            "code": "bill_deleted",
                            "error": "This bill was deleted (here or on another computer). "
                                     "It was not saved; start a new bill instead.",
                        }
                    # Changed since this edit was opened: another PC's edit pulled in, a
                    # walk-in merged into the day's counter bill, another tab's save. The
                    # stale form replaced that change without a word (the stock followed the
                    # form, so only the other change was lost -- and nobody was told).
                    _stamp = str(body.get("edit_stamp") or "").strip()
                    if _stamp and _stamp != edit_stamp(conn, editing_id):
                        return {
                            "ok": False,
                            "code": "bill_changed",
                            "error": "This bill was changed (on another computer or in another tab) "
                                     "after you opened it. It was not saved -- open it again from "
                                     "Sales History and make your change on the bill as it is now.",
                        }

                snap_due = body.get("edit_previous_due")
                prev_for_edit = (
                    _safe_float(snap_due)
                    if snap_due is not None and snap_due != ""
                    else previous_due
                )
                # The number the edit answers with. Online the engine's SQLite is an
                # empty :memory: database, so reading it there found nothing and the
                # answer was the sale id ("Bill 37635 saved." for SCB1378). The server's
                # copy is read once and handed to the edit, which would read it anyway.
                bill_no = ""
                edit_doc = None
                try:
                    from core.sync_prefs import is_online_mode as _online_edit

                    online_edit = bool(_online_edit())
                except Exception:
                    online_edit = False
                if online_edit and editing_id < 0:
                    bill_no = "PENDING"
                elif online_edit:
                    try:
                        from core.server_crud import get_doc

                        edit_doc = get_doc("sales", int(editing_id)) or None
                    except Exception:
                        edit_doc = None
                    if edit_doc and str(edit_doc.get("bill_no") or "").strip():
                        from core.fy_serial import display_sales_bill_no

                        bill_no = display_sales_bill_no(str(edit_doc.get("bill_no")))
                if not bill_no:
                    row = conn.execute(
                        "SELECT bill_no FROM sales WHERE id=?", (editing_id,)
                    ).fetchone()
                    bill_no = row[0] if row else str(editing_id)
                update_existing_bill(
                    conn,
                    editing_id,
                    medicines,
                    discount_pct=disc_pct,
                    rounding=rounding,
                    cash_paid=cash,
                    online_paid=online,
                    customer_name=customer_name,
                    customer_phone=phone,
                    doctor_name=doctor_name,
                    previous_due=prev_for_edit,
                    discount_rs=disc_rs,
                    bill_date=bill_date,
                    existing_doc=edit_doc,
                )
                sale_id = editing_id
            elif autosave_id > 0 or body.get("autosave_token"):
                from core.autosave_bill import write_autosave_bill
                from core.autosave_session import own_session

                token = str(body.get("autosave_token") or "")
                live = own_session(token, autosave_id)
                # A token always finishes through the engine, live record or
                # not: a stale token must not reach finalize_autosave_bill,
                # which rewrites a real bill id (the day's counter bill) with
                # this form's lines; and a token whose first tick is still in
                # flight must leave a tombstone, or that tick opens bill two.
                if live is not None or token:
                    # The autosaved bill is already REAL. Saving is the last
                    # update of that same bill -- it must not take a second
                    # number, and a counter sale must not be added to the day
                    # bill a second time.
                    res = write_autosave_bill(
                        conn,
                        token=token or str(live.get("token") or ""),
                        sale_id=autosave_id,
                        customer_id=customer_id,
                        customer_name=customer_name,
                        customer_phone=phone,
                        customer_address=address,
                        medicines=medicines,
                        discount_pct=disc_pct,
                        discount_rs=disc_rs,
                        rounding=rounding,
                        cash_paid=cash,
                        online_paid=online,
                        doctor_name=doctor_name,
                        doctor_phone=doctor_phone,
                        previous_due=previous_due,
                        bill_date=bill_date,
                        final=True,
                    )
                    bill_no = res.get("bill_no") or ""
                    sale_id = int(res.get("sale_id") or 0)
                    merged_flag = bool(res.get("counter")) and not res.get("created")
                    autosave_id = 0
                else:
                    # An ASV draft written by a build from before autosave made
                    # real bills. Still finalise it the old way.
                    from core.billing_service import finalize_autosave_bill

                    bill_no, sale_id = finalize_autosave_bill(
                        conn,
                        autosave_id,
                        customer_id,
                        medicines,
                        disc_pct,
                        rounding,
                        cash,
                        online,
                        doctor_name,
                        doctor_phone,
                        customer_name,
                        phone,
                        previous_due,
                        discount_rs=disc_rs,
                        bill_date=bill_date,
                    )
            else:
                merged = append_counter_sale_today(
                    conn=conn,
                    customer_id=customer_id,
                    customer_name=customer_name,
                    medicines=medicines,
                    discount_pct=disc_pct,
                    discount_rs=disc_rs,
                    rounding=rounding,
                    cash_paid=cash,
                    online_paid=online,
                    doctor_name=doctor_name,
                    doctor_phone=doctor_phone,
                    previous_due=previous_due,
                    bill_date=bill_date,
                )
                if merged:
                    bill_no, sale_id = merged
                    merged_flag = True
                else:
                    bill_no, sale_id = save_new_bill(
                        conn=conn,
                        customer_id=customer_id,
                        medicines=medicines,
                        discount_pct=disc_pct,
                        discount_rs=disc_rs,
                        rounding=rounding,
                        cash_paid=cash,
                        online_paid=online,
                        doctor_name=doctor_name,
                        doctor_phone=doctor_phone,
                        previous_due=previous_due,
                        bill_date=bill_date,
                        # F7/F8 need a real bill number and id to print. Without this the
                        # Online path queues the sale and returns ("PENDING", a negative
                        # id), which the print step cannot resolve.
                        # Always try the direct server write in Online mode. It
                        # returns the REAL bill number, so the counter sees
                        # "Saved SCB9" instead of "Saved PENDING" and can tell the
                        # customer their bill number. It falls back to the queue by
                        # itself if the server is unreachable, so nothing is lost.
                        sync=True,
                    )

            if returns_plan and int(sale_id or 0) > 0:
                # The ticked returns pay what the counter did not: Return rows on the bill.
                from core.return_credit import settle_sale

                settle_sale(conn, customer_id, returns_plan, int(sale_id))

        try:
            from core.sync_prefs import is_online_mode

            online = bool(is_online_mode())
        except Exception:
            online = False
        if not online:
            row = conn.execute(
                "SELECT id FROM sales WHERE id=?", (int(sale_id),)
            ).fetchone()
            if not row:
                return {
                    "ok": False,
                    "error": f"Sale id {sale_id} was not written — try Save again.",
                }

        # Fresh customer balance for UI
        due = previous_due
        credit = 0.0
        try:
            crow = conn.execute(
                "SELECT COALESCE(total_due,0), COALESCE(total_credit,0) "
                "FROM customers WHERE id=?",
                (customer_id,),
            ).fetchone()
            if crow:
                due = _safe_float(crow[0])
                credit = _safe_float(crow[1])
        except Exception:
            pass

        sid = int(sale_id)
        # The bill's PDF, on a thread so the counter is not kept waiting -- unless the caller
        # is about to print this bill (print_sale with save_first): the print writes the very
        # same Bill_<no>.pdf itself, and two renders of one file at the same moment took each
        # other's HTML and PDF away (a blank bill, "PDF not found" -- offline-first, every
        # time; core/bill_output._one_renderer_per_file has the whole story).
        if not body.get("pdf_by_caller"):
            try:
                import threading

                threading.Thread(
                    target=lambda: _try_save_sale_pdf(conn, sid),
                    daemon=True,
                    name=f"sale-pdf-{sid}",
                ).start()
            except Exception:
                pass

        # Where the bill is being written. The PDF itself is produced on a
        # daemon thread whose return value nobody keeps, so the exact filename
        # cannot be promised here -- a merged or edited bill can change the
        # stem, and a long bill is split across _p1.._pN. The FOLDER is exact,
        # and it is the thing the counter actually asks: "where did it go?".
        # It is the RESOLVED folder, not the Settings string: a path from
        # another machine, or one that cannot be created, silently falls back
        # to Downloads, and pointing at a folder the bill is not in is worse
        # than saying nothing.
        # ...but only when there is going to BE a file. When the link to the
        # server is down, an online save falls back to the queue and hands back
        # bill_no "PENDING" with a negative id; the PDF thread then has nothing
        # to render from and quietly gives up. Naming a folder there sends the
        # counter to hunt for a bill that was never written -- worse than the
        # silence this replaces.
        # The bill goes in its day's folder, <save folder>\Bills\<YYYY-MM-DD> by the
        # bill date (core/bill_output._render_bill_files), so that is the folder named.
        pdf_dir = ""
        if int(sale_id) > 0 and str(bill_no).strip().upper() != "PENDING":
            try:
                from core.bill_save_prefs import resolve_bill_day_save_dir

                pdf_dir = resolve_bill_day_save_dir(bill_date)
            except Exception:
                pdf_dir = ""

        _remember_doctor_online(doctor_name, doctor_phone)
        return {
            "ok": True,
            "bill_no": bill_no,
            "sale_id": int(sale_id),
            "customer_id": int(customer_id),
            "merged_counter": merged_flag,
            "customer_due": due,
            "customer_credit": credit,
            "next_bill_hint": _next_hint(conn),
            # Reserved: it would mean "confirmed on disk", and nothing can set
            # it until the PDF thread reports back. Use pdf_dir instead.
            "pdf_path": None,
            "pdf_dir": pdf_dir,
            # Things that look mistyped. The bill is saved regardless.
            "warnings": warnings,
        }
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"ok": False, "error": f"Failed to save sale: {exc}"}


def _next_hint(conn) -> str:
    try:
        from core.desktop_pages_service import _next_sales_bill_hint

        return _next_sales_bill_hint(conn)
    except Exception:
        return ""


def recent_sales(conn, limit: int = 5) -> dict[str, Any]:
    from core.billing_service import fetch_recent_sales

    rows = fetch_recent_sales(conn, limit=limit) or []
    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append(r)
            continue
        try:
            out.append(
                {
                    "id": r[0],
                    "bill_no": r[1],
                    "bill_date": r[2],
                    "customer": r[3] if len(r) > 3 else "",
                    "total": _safe_float(r[4]) if len(r) > 4 else 0,
                }
            )
        except Exception:
            continue
    return {"ok": True, "sales": out}


def last_sale(conn) -> dict[str, Any]:
    from core.billing_service import fetch_last_sale_id

    sale_id = fetch_last_sale_id(conn)
    if not sale_id:
        return {"ok": False, "error": "No previous sale found.", "code": "not_found"}
    return load_sale(conn, int(sale_id))


def _returns_on_edit(conn, sale_id: int, medicines: list) -> dict[str, Any]:
    """The returns note and each line's returned qty for a bill opened to edit."""
    from core.desktop_returns_service import edit_returns_info

    return edit_returns_info(conn, "sale", int(sale_id), medicines, id_key="id")


def _returns_in_sale(conn, sale_id: int) -> list:
    try:
        from core.return_credit import returns_in_bill

        return returns_in_bill(conn, "customer", int(sale_id))
    except Exception:
        return []


def edit_stamp(conn, sale_id: int) -> str:
    """A short fingerprint of what an edit can change on a saved bill: its lines and its money
    (not the dues a payment or another bill moves). Handed out with the bill opened for edit and
    checked when the edit is saved (save_sale, code bill_changed). '' when the bill is not here."""
    import hashlib

    try:
        head = conn.execute(
            "SELECT bill_date, customer_id, COALESCE(doctor_name,''), COALESCE(total_amount,0), "
            "COALESCE(cash_paid,0), COALESCE(online_paid,0), COALESCE(discount,0), COALESCE(rounding,0) "
            "FROM sales WHERE id=?",
            (int(sale_id),),
        ).fetchone()
        if not head:
            return ""
        lines = conn.execute(
            "SELECT medicine_id, COALESCE(qty,0), COALESCE(rate,0), COALESCE(amount,0), "
            "COALESCE(item_discount,0) FROM sales_items WHERE sale_id=? AND COALESCE(deleted,0)=0",
            (int(sale_id),),
        ).fetchall()
    except Exception:
        return ""

    def _n(v) -> str:
        return f"{round(_safe_float(v), 2):.2f}"

    parts = [str(head[0] or "")[:10], str(int(head[1] or 0)), str(head[2] or "").strip().upper()]
    parts += [_n(v) for v in head[3:]]
    parts += sorted("|".join([str(int(l[0] or 0))] + [_n(v) for v in l[1:]]) for l in lines)
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


@per_request
def load_sale(conn, sale_id: int) -> dict[str, Any]:
    """JSON form of load_sale_into_billing_page for Tauri edit/F10/F11."""
    from core.billing_service import load_sale_medicines
    from core.margin_utils import line_net_margin
    from core.sales_form_io import _enrich_med_from_db

    try:
        from core.sync_prefs import is_online_mode

        if is_online_mode():
            return _load_sale_online_json(conn, int(sale_id))
    except Exception as exc:
        print(f"[desktop_sales] online load failed: {exc}")

    from core.wholesale_sale import is_wholesale_sale

    if is_wholesale_sale(conn, sale_id):
        # A tax invoice keeps packs, free packs and rates without GST (core/wholesale_sale.py);
        # the retail form would turn its lines into loose units.
        return {"ok": False, "code": "wholesale_bill",
                "error": "This is a wholesale tax invoice: open it in wholesale mode."}

    cur = conn.cursor()
    cur.execute(
        """
        SELECT s.id, s.bill_no, s.customer_id, s.bill_date, s.total_amount,
               s.discount, s.amount_paid,
               COALESCE(s.cash_paid,0), COALESCE(s.online_paid,0),
               s.previous_due, s.total_due, s.due_amount, s.credit_amount,
               s.doctor_name, c.name, c.phone,
               COALESCE(s.previous_credit,0), COALESCE(c.address, ''),
               COALESCE(s.discount_pct,0), COALESCE(s.rounding,0),
               COALESCE(s.is_autosave,0)
        FROM sales s JOIN customers c ON s.customer_id=c.id
        WHERE s.id=?
        """,
        (int(sale_id),),
    )
    row = cur.fetchone()
    if not row:
        return {"ok": False, "error": "Sale not found.", "code": "not_found"}

    (
        sid,
        bill_no,
        customer_id,
        bill_date,
        _total,
        discount,
        _paid,
        cash_paid,
        online_paid,
        previous_due,
        _tdue,
        _due,
        _credit,
        doctor_name,
        customer_name,
        customer_phone,
        previous_credit,
        customer_address,
        discount_pct,
        rounding,
        is_autosave,
    ) = row

    medicines = load_sale_medicines(conn, sid)
    for med in medicines:
        _enrich_med_from_db(cur, med)
        try:
            from core.margin_utils import line_margin_percent

            med["margin"] = round(line_net_margin(med), 2)
            med["margin_pct"] = round(line_margin_percent(med), 2)
        except Exception:
            med["margin"] = 0.0
            med["margin_pct"] = 0.0
        if "original_amount" not in med:
            med["original_amount"] = round(
                _safe_float(med.get("qty")) * _safe_float(med.get("rate")), 2
            )

    cash_f = _safe_float(cash_paid)
    online_f = _safe_float(online_paid)
    payment_mode = "Due" if cash_f == 0 and online_f == 0 else "Cash"
    bill_dt = bill_date or ""
    if bill_dt and " " in str(bill_dt):
        bill_dt = str(bill_dt).split(" ")[0]

    return {
        "ok": True,
        "sale_id": int(sid),
        "bill_no": bill_no,
        "is_autosave": bool(is_autosave),
        "editing_sale_id": None if is_autosave else int(sid),
        "autosave_sale_id": int(sid) if is_autosave else None,
        # Checked when the edit is saved: a bill changed meanwhile is not overwritten.
        "edit_stamp": "" if is_autosave else edit_stamp(conn, int(sid)),
        **({} if is_autosave else _returns_on_edit(conn, int(sid), medicines)),
        # Returns settled in this bill: shown as Return rows while it is open (read only).
        "returns_in_bill": [] if is_autosave else _returns_in_sale(conn, int(sid)),
        "form": {
            "customer_name": customer_name or "",
            "customer_id": int(customer_id) if customer_id else None,
            "customer_phone": customer_phone or "",
            "customer_address": customer_address or "",
            "doctor_name": doctor_name or "",
            "doctor_phone": "",
            "bill_date": str(bill_dt or ""),
            "payment_mode": payment_mode,
            "cash_paid": cash_f,
            "online_paid": online_f,
            "discount_pct": _safe_float(discount_pct),
            "discount_rs": _safe_float(discount),
            "rounding": _safe_float(rounding),
            "previous_due": _safe_float(previous_due),
            "previous_credit": _safe_float(previous_credit),
            "items": medicines,
        },
        "edit_payment_snapshot": {
            "previous_due": _safe_float(previous_due),
            "previous_credit": _safe_float(previous_credit),
        },
    }


def _load_sale_online_json(conn, sale_id: int) -> dict[str, Any]:
    from core.billing_service import load_sale_medicines
    from core.margin_utils import enrich_medicine_margin_fields, line_net_margin, line_margin_percent
    from core.server_crud import get_doc
    from core.online_catalog import find_customer_by_id, medicine_by_id

    doc = get_doc("sales", int(sale_id)) or {}
    if not doc or doc.get("deleted"):
        return {"ok": False, "error": "Sale not found.", "code": "not_found"}

    customer_id = int(doc.get("customer_id") or 0)
    cust = find_customer_by_id(customer_id) or {}
    if not cust and customer_id:
        cust = get_doc("customers", customer_id) or {}

    medicines = load_sale_medicines(conn, sale_id)
    for med in medicines:
        mid = int(med.get("id") or 0)
        mp = medicine_by_id(mid) if mid else None
        if mp:
            list_mrp = float(mp.get("mrp") or med.get("rate") or 0)
            purchase_rate = float(mp.get("rate") or 0)
            enrich_medicine_margin_fields(
                med,
                list_mrp,
                purchase_rate,
                mp.get("type") or med.get("type"),
                mp.get("unit") or med.get("unit") or "1",
            )
            med["location"] = str(mp.get("location") or "").strip()
        try:
            med["margin"] = round(line_net_margin(med), 2)
            med["margin_pct"] = round(line_margin_percent(med), 2)
        except Exception:
            med["margin"] = 0.0
            med["margin_pct"] = 0.0
        if "original_amount" not in med:
            med["original_amount"] = round(
                _safe_float(med.get("qty")) * _safe_float(med.get("rate")), 2
            )

    cash_f = _safe_float(doc.get("cash_paid"))
    online_f = _safe_float(doc.get("online_paid"))
    payment_mode = "Due" if cash_f == 0 and online_f == 0 else "Cash"
    bill_dt = str(doc.get("bill_date") or "")
    if " " in bill_dt:
        bill_dt = bill_dt.split(" ")[0]
    is_autosave = bool(doc.get("is_autosave") or 0)
    sid = int(doc.get("id") or doc.get("local_id") or sale_id)
    previous_due = _safe_float(doc.get("previous_due"))
    previous_credit = _safe_float(doc.get("previous_credit"))

    return {
        "ok": True,
        "sale_id": sid,
        "bill_no": doc.get("bill_no") or "",
        "is_autosave": is_autosave,
        "editing_sale_id": None if is_autosave else sid,
        "autosave_sale_id": sid if is_autosave else None,
        **({} if is_autosave else _returns_on_edit(conn, sid, medicines)),
        "form": {
            "customer_name": cust.get("name") or doc.get("customer_name") or "",
            "customer_id": customer_id or None,
            "customer_phone": cust.get("phone") or doc.get("customer_phone") or "",
            "customer_address": cust.get("address") or doc.get("customer_address") or "",
            "doctor_name": doc.get("doctor_name") or "",
            "doctor_phone": "",
            "bill_date": bill_dt,
            "payment_mode": payment_mode,
            "cash_paid": cash_f,
            "online_paid": online_f,
            "discount_pct": _safe_float(doc.get("discount_pct")),
            "discount_rs": _safe_float(doc.get("discount")),
            "rounding": _safe_float(doc.get("rounding")),
            "previous_due": previous_due,
            "previous_credit": previous_credit,
            "items": medicines,
        },
        "edit_payment_snapshot": {
            "previous_due": previous_due,
            "previous_credit": previous_credit,
        },
    }


@per_request
def sales_runtime_prefs(conn=None) -> dict[str, Any]:
    """Autosave + print button labels/keys from Settings (same files as Tk)."""
    from core.autosave_prefs import (
        load_autosave_enabled,
        load_autosave_interval_seconds,
    )
    from core.bill_config import get_print_slot_key, load_bill_print_settings
    from core.billing_layout_prefs import load_billing_layout_prefs
    from core.sales_form_prefs import load_payment_mode_enabled, load_payment_mode_position
    from core.upi_prefs import (
        load_upi_id,
        load_upi_qr_amount_mode,
        load_upi_qr_enabled,
    )

    settings = load_bill_print_settings()
    slot1 = settings.get("print_slot_1") or {}
    slot2 = settings.get("print_slot_2") or {}
    billing_prefs = load_billing_layout_prefs()
    show_location = False
    if conn is not None:
        try:
            row = conn.execute(
                "SELECT show_location FROM shelf_settings LIMIT 1"
            ).fetchone()
            show_location = bool(row and row[0])
        except Exception:
            show_location = False
    out = {
        "ok": True,
        "autosave_enabled": load_autosave_enabled(),  # default False
        "autosave_interval_seconds": load_autosave_interval_seconds(),
        "payment_mode_enabled": load_payment_mode_enabled(),
        "payment_mode_position": load_payment_mode_position(),
        "item_discount_mode": str(billing_prefs.get("item_discount_mode") or "rupees"),
        "billing_show_item_discount": bool(
            billing_prefs.get("billing_show_item_discount", True)
        ),
        "billing_show_margin_column": bool(
            billing_prefs.get("billing_show_margin_column", True)
        ),
        "billing_show_total_margin": bool(
            billing_prefs.get("billing_show_total_margin", True)
        ),
        "billing_margin_loss_warning": bool(
            billing_prefs.get("billing_margin_loss_warning", True)
        ),
        "billing_margin_display_mode": str(
            billing_prefs.get("billing_margin_display_mode") or "rupees"
        ),
        "billing_margin_cost_with_gst": bool(
            billing_prefs.get("billing_margin_cost_with_gst", False)
        ),
        "show_location": show_location,
        "column_visibility": {},
        "upi_qr_enabled": load_upi_qr_enabled(),
        "upi_id": load_upi_id(),
        "upi_qr_amount_mode": load_upi_qr_amount_mode(),
        "print_slot_1": {
            "label": (slot1.get("label") if isinstance(slot1, dict) else None)
            or "Print Sales 1",
            "key": get_print_slot_key(settings, 1) or "F7",
            "paper_size": (slot1.get("paper_size") if isinstance(slot1, dict) else None)
            or "A5",
            "copies": (slot1.get("copies") if isinstance(slot1, dict) else None) or 2,
        },
        "print_slot_2": {
            "label": (slot2.get("label") if isinstance(slot2, dict) else None)
            or "Print Sales 2",
            "key": get_print_slot_key(settings, 2) or "F8",
            "paper_size": (slot2.get("paper_size") if isinstance(slot2, dict) else None)
            or "A6",
            "copies": (slot2.get("copies") if isinstance(slot2, dict) else None) or 1,
        },
        "medicine_types": _medicine_types(),
        "medicine_type_pack_defaults": _medicine_type_pack_defaults(),
        "cash_online_enter_action": str(
            settings.get("cash_online_enter_action") or "save_bill"
        ),
        "due_rounding_enter_action": str(
            settings.get("due_rounding_enter_action") or "save_bill"
        ),
    }
    try:
        from core.column_config import get_column_visibility, TABLE_COLUMNS

        vis = dict(get_column_visibility("billing") or {})
        for name, _ in TABLE_COLUMNS.get("billing") or []:
            if name not in vis:
                vis[name] = True
        out["column_visibility"] = vis
        # Settings -> Column Visibility -> "Billing — Medicine Search List".
        search = dict(get_column_visibility("billing_search") or {})
        for name, _ in TABLE_COLUMNS.get("billing_search") or []:
            if name not in search:
                search[name] = True
        out["search_column_visibility"] = search
    except Exception:
        pass
    return out


def _medicine_type_pack_defaults() -> dict[str, str]:
    """Per-type tablets-per-strip for the Quick Sale form's pack box."""
    try:
        from core.quick_sale_medicine import default_pack_for_type

        return {t: default_pack_for_type(t) for t in _medicine_types()}
    except Exception:
        return {}


def _medicine_types() -> list[str]:
    # The key is med_types. Reading "medicine_types" -- which load_layout has
    # never emitted -- meant Quick Sale always fell through to this literal, so
    # a shop that had added its own types could not pick one here. The fallback
    # also said "Other", which is not one of the app's types at all: a medicine
    # saved with it carries a value nothing else recognises.
    try:
        from core.layout_config import get_med_types

        types = list(get_med_types())
        if types:
            return [str(t) for t in types]
    except Exception:
        pass
    return ["Tablet", "Capsule", "Syrup", "Injection", "Powder", "Others"]


@per_request
def build_quick_sale_line(body: dict[str, Any]) -> dict[str, Any]:
    from core.quick_sale_medicine import (
        build_quick_sale_row,
        prepare_quick_sale_row_for_display,
    )

    name = str(body.get("name") or "").strip()
    batch = str(body.get("batch") or "").strip()
    med_type = str(body.get("type") or "Tablet").strip()
    qty = _safe_int(body.get("qty"))
    if not name:
        return {"ok": False, "error": "Medicine name is required.", "code": "name_required"}
    if not batch:
        return {"ok": False, "error": "Batch is required.", "code": "batch_required"}
    if qty <= 0:
        return {"ok": False, "error": "Please enter a valid quantity.", "code": "qty"}
    # A quick-sale line is a real sale line, so it goes through the same gate as
    # build_line. The rule lived only in the browser before, which meant it knew
    # nothing about the shop's setting and nothing about H1/X being different.
    # Fails closed: an unreadable preference means "doctor required".
    schedule = str(body.get("schedule") or "").strip()
    doctor = str(body.get("doctor_name") or "").strip()
    if schedule and not doctor:
        try:
            from core.billing_layout_prefs import schedule_requires_doctor

            needs_doc = schedule_requires_doctor(schedule)
        except Exception:
            needs_doc = True
        if needs_doc:
            return {
                "ok": False,
                "error": "Please select a doctor for scheduled medicines.",
                "code": "doctor_required",
            }
    rate = body.get("rate")
    mrp = _safe_float(body.get("mrp"))
    try:
        row = build_quick_sale_row(
            name,
            med_type,
            batch,
            qty,
            body.get("pack_size") or body.get("unit") or 1,
            mrp,
            rate=rate if rate not in (None, "") else None,
            schedule=schedule,
        )
        row = prepare_quick_sale_row_for_display(row)
        from core.margin_utils import line_margin_percent, line_net_margin

        row["margin"] = round(line_net_margin(row), 2)
        row["margin_pct"] = round(line_margin_percent(row), 2)
        return {"ok": True, "line": row}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@per_request
def autosave_sale(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Autosave a REAL bill and keep updating that same one.

    The first tick creates a saved bill; every later tick updates it, so no
    second bill and no second bill number. A counter sale goes into the day's
    single counter bill instead. Respects the settings enable flag.
    """
    from core.autosave_bill import write_autosave_bill
    from core.autosave_prefs import load_autosave_enabled
    from core.customer_service import COUNTER_SALE, get_or_create_customer

    # Taken before anything can wait: a Clear of this form after this point stops this tick.
    started = _next_form_seq()
    token = str(body.get("autosave_token") or "").strip()

    if not load_autosave_enabled() and not body.get("force"):
        return {"ok": True, "skipped": True, "reason": "autosave_disabled"}

    medicines = _normalize_medicines_for_save(body.get("items") or [])
    # Skip drafts that only have unresolved quick-add lines (need id)
    medicines = [m for m in medicines if m.get("id")]
    if not medicines:
        return {"ok": True, "skipped": True, "reason": "nothing_to_save"}

    # Don't autosave while editing a real bill
    if _safe_int(body.get("editing_sale_id")) > 0 and not _safe_int(
        body.get("autosave_sale_id")
    ):
        return {"ok": True, "skipped": True, "reason": "editing_real_sale"}

    customer_name = str(body.get("customer_name") or "").strip() or COUNTER_SALE
    phone = str(body.get("customer_phone") or "").strip()
    address = str(body.get("customer_address") or "").strip()
    doctor_name = str(body.get("doctor_name") or "").strip()
    doctor_phone = str(body.get("doctor_phone") or "").strip()
    disc_pct = _safe_float(body.get("discount_pct"))
    disc_rs = _safe_float(body.get("discount_rs"))
    rounding = _sale_rounding_amount(
        medicines, disc_pct, disc_rs, body, default_auto=True
    )
    cash = _safe_float(body.get("cash_paid"))
    online = _safe_float(body.get("online_paid"))
    previous_due = _safe_float(body.get("previous_due"))
    bill_date = _parse_bill_date(body.get("bill_date"))

    # Asked before the sale write lock is taken, as save_sale does. For a past date the answer
    # can wait on the store (15 s, and again a minute later when the store failed); asked under
    # the lock, F7 on every other tab -- today's bills too -- waited behind this tick.
    try:
        from core.sale_availability import lines_unavailable_on

        date_problems = lines_unavailable_on(conn, medicines, bill_date)
    except Exception as exc:
        # A check that fails outright hides nothing, as at save.
        print(f"[autosave] bill date check failed: {exc}")
        date_problems = []

    try:
        with _sale_writing(conn):
            if _form_cleared_since(token, started):
                # The form was cleared (Clear, or its tab closed) while this tick waited on the
                # date check. Its bill and its record went on purpose: write nothing, and hand
                # back no bill or token for the blank form to take up.
                return {"ok": True, "skipped": True, "reason": "form_cleared"}
            customer_id = get_or_create_customer(conn, customer_name, phone, address)
            res = write_autosave_bill(
                conn,
                token=token,
                sale_id=_safe_int(body.get("autosave_sale_id")),
                customer_id=customer_id,
                customer_name=customer_name,
                customer_phone=phone,
                customer_address=address,
                medicines=medicines,
                discount_pct=disc_pct,
                discount_rs=disc_rs,
                rounding=rounding,
                cash_paid=cash,
                online_paid=online,
                doctor_name=doctor_name,
                doctor_phone=doctor_phone,
                previous_due=previous_due,
                bill_date=bill_date,
                bill_date_problems=date_problems,
            )
        if res.get("held"):
            # Nothing was written: a line on this form cannot be sold on its Bill Date. The
            # form itself is kept, and F7 names the lines as before.
            return {
                "ok": True,
                "skipped": True,
                "reason": "not_available_on_date",
                "messages": list(res.get("problems") or []),
                "autosave_token": res.get("token") or "",
            }
        return {
            "ok": True,
            "autosave_sale_id": int(res.get("sale_id") or 0),
            "autosave_token": res.get("token") or "",
            "bill_no": res.get("bill_no") or "",
            "counter": bool(res.get("counter")),
            "updated": not res.get("created"),
            "real_bill": True,
        }
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        from core.autosave_bill import AutosaveBillDiscarded

        if isinstance(exc, AutosaveBillDiscarded):
            # Not a failure to retry: the tab says why nothing is saved from it any more.
            return {"ok": False, "code": "bill_discarded", "error": str(exc)}
        return {"ok": False, "error": f"Autosave failed: {exc}"}


def list_autosave_sessions(conn, body: dict[str, Any]) -> dict[str, Any]:
    """In-progress bills this device owns, for a form that just reopened.

    The engine answers, not the browser. Autosave writes a REAL bill on the
    first tick, so "which bill does this tab own" is money, and money cannot
    live only in a React state variable that a crash takes with it -- nor only
    in localStorage, which a cleared profile or a different UI (the Tk page
    shares this engine) cannot read. The durable record is already on disk;
    this hands it out.
    """
    from core.autosave_bill import list_recoverable

    try:
        return {"ok": True, "sessions": list_recoverable()}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "sessions": []}


def resume_autosave(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Give a reopened tab its in-progress bill back, token and all."""
    from core.autosave_bill import resume_autosave_bill

    token = str(body.get("autosave_token") or body.get("token") or "")
    sale_id = _safe_int(body.get("autosave_sale_id") or body.get("sale_id"))
    if not token and sale_id <= 0:
        return {"ok": False, "code": "gone", "error": "No sale to resume."}
    try:
        with _SALE_WRITE_LOCK:
            res = resume_autosave_bill(conn, token=token, sale_id=sale_id)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if not res.get("ok"):
        return res
    form = res.get("form") or {}
    return {
        "ok": True,
        "autosave_token": res.get("token") or "",
        "autosave_sale_id": int(res.get("sale_id") or 0),
        "bill_no": res.get("bill_no") or "",
        "counter": bool(res.get("counter")),
        "form": {
            "customer_name": form.get("customer_name") or "",
            "customer_phone": form.get("customer_phone") or "",
            "customer_address": form.get("customer_address") or "",
            "doctor_name": form.get("doctor_name") or "",
            "doctor_phone": form.get("doctor_phone") or "",
            "bill_date": form.get("bill_date") or res.get("bill_date") or "",
            "payment_mode": "Cash",
            "cash_paid": _safe_float(form.get("cash_paid")),
            "online_paid": _safe_float(form.get("online_paid")),
            "discount_pct": _safe_float(form.get("discount_pct")),
            "discount_rs": _safe_float(form.get("discount_rs")),
            "rounding": _safe_float(form.get("rounding")),
            "previous_due": _safe_float(form.get("previous_due")),
            "previous_credit": 0.0,
            "items": _normalize_medicines_for_save(form.get("medicines") or []),
        },
    }


def discard_autosave(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Abandon the in-progress autosaved bill.

    A counter sale only gives back the lines THIS form put in the day bill --
    the rest of the day's counter sales stay. A normal sale's bill is removed
    through the same path History's delete uses, so stock and the customer's
    balance come back.
    """
    from core.autosave_bill import discard_autosave_bill

    sale_id = _safe_int(body.get("autosave_sale_id") or body.get("sale_id"))
    token = str(body.get("autosave_token") or "")
    if sale_id <= 0 and not token:
        return {"ok": True, "deleted": False}
    try:
        with _SALE_WRITE_LOCK:
            # Under the lock: a tick that already holds it finishes first and this Clear removes
            # what it wrote; a tick still waiting on its date check writes nothing afterwards.
            _note_form_cleared(token)
            return discard_autosave_bill(conn, token=token, sale_id=sale_id)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@per_request
def print_sale(conn, body: dict[str, Any], *, db_path: str | None = None) -> dict[str, Any]:
    """
    Print using the same Python path as Tk BillingPage:
      F7/F8 → print_bill_with_slot  (settings: silent / dialog / dot-matrix)
      F9    → print_bill_silent_with_slot
    UPI QR and slot paper/copies/printers come from bill_print + printer settings.
    """
    from core.bill_output import _is_dot_matrix_printer_mode
    from core.store_manager import get_active_db_path

    slot = _safe_int(body.get("slot") or 1)
    if slot not in (1, 2):
        slot = 1
    # mode: "slot" = classic F7/F8; "silent" = classic F9 reprint
    mode = str(body.get("mode") or "").strip().lower()
    if not mode:
        mode = "silent" if body.get("silent") else "slot"
    sale_id = _safe_int(body.get("sale_id"))
    if sale_id <= 0:
        # The Sales page carries the id of a bill open for Edit under its own
        # name. Without this, printing an unchanged edited bill had nothing to
        # print by and answered "No sale to print."
        sale_id = _safe_int(body.get("editing_sale_id"))
    bill_no = str(body.get("bill_no") or "")

    # Optional: save first then print (F7/F8) — same as Tk _print_sales_slot
    warnings: list = []
    saved_now = False
    if body.get("save_first") or (sale_id <= 0 and body.get("items")):
        # The print below writes the bill's PDF; the save must not start a second one.
        saved = save_sale(conn, {**body, "sync_save": True, "pdf_by_caller": True})
        if saved.get("need_confirm"):
            return saved
        if not saved.get("ok"):
            return saved
        sale_id = int(saved["sale_id"])
        bill_no = str(saved.get("bill_no") or bill_no)
        warnings = list(saved.get("warnings") or [])
        saved_now = True
        if body.get("defer_print") and sale_id > 0 and _prints_without_dialog(mode):
            # The counter gets the saved bill back now and prints it with a second call
            # (sale_id, just_saved): making the PDF and the spooler took 3-10 s, all of it
            # before the next bill could start. Only when no print dialog can come up -- a
            # dialog is the counter's to answer, so that print still happens here.
            return {
                "ok": True,
                "deferred": True,
                "sale_id": sale_id,
                "bill_no": bill_no,
                "slot": slot,
                "mode": mode,
                "dot_matrix": bool(_is_dot_matrix_printer_mode()),
                "pdf_dir": saved.get("pdf_dir") or "",
                "next_bill_hint": saved.get("next_bill_hint") or "",
                "merged_counter": bool(saved.get("merged_counter")),
                "customer_due": saved.get("customer_due"),
                "customer_credit": saved.get("customer_credit"),
                "warnings": warnings,
            }
    elif body.get("just_saved"):
        # The second call of a deferred Save & Print: this bill was saved a moment ago and its
        # PDF record is made here, as when the save and the print were one call.
        saved_now = True

    if sale_id <= 0:
        return {"ok": False, "error": "No sale to print.", "code": "no_sale"}

    path = db_path
    try:
        from core.sync_prefs import is_online_mode

        if is_online_mode():
            path = None
        elif not path:
            path = get_active_db_path()
    except Exception:
        path = db_path or get_active_db_path()
    try:
        # Under the sale write lock: the engine's one connection is shared by every request,
        # and a deferred print runs while the counter may already be saving the next bill --
        # a commit here in the middle of that save would make half of it permanent.
        with _SALE_WRITE_LOCK:
            try:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            except Exception:
                pass
            try:
                conn.commit()
            except Exception:
                pass
        row = conn.execute(
            "SELECT id, bill_no FROM sales WHERE id=?", (int(sale_id),)
        ).fetchone()
        if row and not bill_no:
            # A print from Sales History sends only the sale id: name the bill by its
            # number in a failure, not by the id (4 Dec 2026).
            from core.fy_serial import display_sales_bill_no

            bill_no = display_sales_bill_no(str(row[1] or ""))
        if not row:
            try:
                from core.sync_prefs import is_online_mode
                from core.server_crud import get_doc

                if not (is_online_mode() and get_doc("sales", int(sale_id))):
                    return {
                        "ok": False,
                        "error": f"Sale id {sale_id} not found after save.",
                        "code": "not_found",
                    }
            except Exception:
                return {
                    "ok": False,
                    "error": f"Sale id {sale_id} not found after save.",
                    "code": "not_found",
                }

        used_dot_matrix = bool(_is_dot_matrix_printer_mode())
        # One bill at a time to the printer: two deferred prints of bills saved back to back
        # come out in the order they were saved, not interleaved.
        if not _PRINT_LOCK.acquire(timeout=_PRINT_LOCK_WAIT_S):
            raise RuntimeError(
                "the previous bill is still printing (or a print window is open behind the app). "
                "Close it, check the printer, then print again."
            )
        try:
            html_path, pdf_path = _print_now(conn, sale_id, slot, mode, path)
        finally:
            _PRINT_LOCK.release()

        if saved_now and not pdf_path:
            # A dot-matrix slip leaves no file. The bill's PDF record (the one a plain save
            # writes) is made now, after the print, so the two never overlap.
            try:
                import threading

                threading.Thread(
                    target=lambda: _try_save_sale_pdf(conn, int(sale_id)),
                    daemon=True,
                    name=f"sale-pdf-{int(sale_id)}",
                ).start()
            except Exception:
                pass

        return {
            "ok": True,
            "sale_id": sale_id,
            "bill_no": bill_no,
            "slot": slot,
            "mode": mode,
            "dot_matrix": used_dot_matrix,
            "html_path": html_path,
            "pdf_path": pdf_path,
            # A bill long enough to split writes Bill_X_p1.pdf .. _pN.pdf and
            # pdf_path is the LAST sheet, so naming it alone told the counter
            # the first pages had not been saved. Send the folder as well and
            # let the screen show that instead when there is more than one.
            "pdf_dir": os.path.dirname(pdf_path) if pdf_path else "",
            "next_bill_hint": _next_hint(conn),
            "cleared": bool(body.get("save_first")),
            # What the save pointed out (F7/F8 save first); the bill is saved and printed.
            "warnings": warnings,
        }
    except Exception as exc:
        try:
            from core.printer_manager import explain_print_error

            why = explain_print_error(exc)
        except Exception:
            why = str(exc)
        return {
            "ok": False,
            "error": f"Bill {bill_no or sale_id} print failed: {why}",
            "sale_id": sale_id,
            "bill_no": bill_no,
            "code": "print_failed",
        }


_PRINT_LOCK = threading.Lock()
# A print never waits on the one before it for ever: it fails with a reason instead.
_PRINT_LOCK_WAIT_S = 90


def _print_now(conn, sale_id: int, slot: int, mode: str, path):
    from core.bill_output import print_bill_silent_with_slot, print_bill_with_slot

    if mode == "silent":
        # Classic F9 — still routes to dot-matrix when Settings say so
        return print_bill_silent_with_slot(conn, sale_id, slot, db_path=path)
    # Classic F7/F8 — PrinterManager + bill_print_settings decide everything
    return print_bill_with_slot(conn, sale_id, slot, hwnd_owner=0, db_path=path, dialog_fallback=False)


def _prints_without_dialog(mode: str) -> bool:
    """True when printing this bill cannot open a print dialog (dot-matrix, F9 silent, or
    silent printing switched on), so it can run after the counter has its answer."""
    try:
        from core.bill_output import _is_dot_matrix_printer_mode

        if mode == "silent" or _is_dot_matrix_printer_mode():
            return True
        from core.printer_manager import PrinterManager

        return bool(PrinterManager.load_settings().get("silent_print_enabled", True))
    except Exception:
        return False


def _forget_autosave_session_for(sale_id: int) -> None:
    """A deleted bill can no longer be resumed -- stop offering it.

    Without this, deleting an unfinished bill from History leaves its session
    record behind, and every restart asks the operator about a bill that is not
    there any more. The reverse mistake (dropping the record while the bill
    lives) is the one that orphans money, so this only ever runs on a delete
    that actually happened.
    """
    try:
        from core.autosave_session import drop_session, list_open_sessions

        for rec in list_open_sessions():
            if int(rec.get("sale_id") or 0) == int(sale_id):
                drop_session(rec.get("token"))
    except Exception as exc:
        print(f"[autosave] session cleanup after delete: {exc}")


def _payments_naming_bill(conn, sale_id: int) -> list[str]:
    """Live customer payments whose allocations name this bill: 'receipt R12 of 25-10-2026 ₹50'.
    Read from this PC's copy (Offline / offline-first); Online payments carry no allocations."""
    try:
        from core.bill_clearing import clean_allocations

        cols = {r[1] for r in conn.execute("PRAGMA table_info(customer_payments)").fetchall()}
        if "allocations" not in cols:
            return []
        rno = "COALESCE(receipt_no,'')" if "receipt_no" in cols else "''"
        rows = conn.execute(
            f"SELECT id, payment_date, amount, {rno}, allocations FROM customer_payments "
            "WHERE COALESCE(deleted,0)=0 AND allocations IS NOT NULL AND allocations LIKE ?",
            (f"%{int(sale_id)}%",),
        ).fetchall()
    except Exception:
        return []
    out = []
    for pid, pdate, amount, receipt, alloc in rows:
        if any(int(a.get("bill_id") or 0) == int(sale_id) for a in clean_allocations(alloc)):
            d = str(pdate or "")[:10]
            dmy = f"{d[8:10]}-{d[5:7]}-{d[0:4]}" if len(d) == 10 else d
            name = f"receipt {receipt}" if str(receipt or "").strip() else "payment"
            out.append(f"{name} of {dmy} ₹{float(amount or 0):.2f}")
    return out


def _payment_label(pdate: Any, amount: Any, receipt: Any) -> str:
    d = str(pdate or "")[:10]
    dmy = f"{d[8:10]}-{d[5:7]}-{d[0:4]}" if len(d) == 10 else d
    name = f"receipt {receipt}" if str(receipt or "").strip() else "payment"
    return f"{name} of {dmy} ₹{float(amount or 0):.2f}"


_PAYMENTS_PAGE = 5000  # storeQuery.js caps a page at 5000
_PAYMENTS_MAX_PAGES = 200


def _store_customer_payments_since(floor: str) -> list[dict]:
    """Every live customer payment on the store dated on or after `floor` ("" = all).

    Keyset on the date, as desktop_returns_service._list_returns_complete walks returns: a
    FULL page proves only the days after its oldest one, so the next page asks again `to`
    that day. Raises when the list cannot be read to the end."""
    from core import store_query_client as sq

    out: dict[Any, dict] = {}
    to = ""
    for _ in range(_PAYMENTS_MAX_PAGES):
        data = sq.list_customer_payments(limit=_PAYMENTS_PAGE, from_date=floor, to_date=to)
        if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
            raise RuntimeError("the store's payment list could not be read")
        rows = [r for r in data["rows"] if isinstance(r, dict)]
        for r in rows:
            out.setdefault(_safe_int(r.get("id") or r.get("local_id")) or f"row{len(out)}", r)
        if len(rows) < _PAYMENTS_PAGE:
            return list(out.values())
        days = sorted(str(r.get("payment_date") or "")[:10] for r in rows)
        oldest = days[0] if days else ""
        if len(oldest) != 10 or (to and oldest >= to):
            raise RuntimeError("more store payments on one day than one page holds")
        to = oldest
    raise RuntimeError("the store's payment list did not come to an end")


def _sale_blockers_online(sale_id: int) -> tuple[str | None, list[str]]:
    """Online: (number of a live sales return on this bill or None, payments naming it).

    Read from the store -- returns to the bill's date (_list_returns_complete), customer
    payments whose `allocations` name the bill -- plus this PC's own returns and payments still
    waiting in the upload queue. Raises when the store cannot be read to the end.

    A payment this PC takes Online carries no allocations (Sales History "pay" sends only the
    bill number as its reference and the store clears bills oldest-first), so only payments
    written with allocations -- by the phone or an offline-first PC -- can name a bill here.
    """
    from core.bill_clearing import clean_allocations
    from core.online_mutation_queue import bill_row_sale_id, pending_rows, queued_bill_row

    ids = {int(sale_id)}
    # A bill whose own row has not landed (a temporary id, or its bill row still queued) is
    # not on the store yet: no device but this PC has seen it, so nothing there can name it.
    on_store_bill = sale_id > 0 and queued_bill_row(sale_id) is None
    if sale_id < 0:
        try:
            server_id = int(bill_row_sale_id(sale_id) or 0)
        except Exception:
            server_id = 0
        if server_id > 0:
            ids.add(server_id)

    def names_bill(alloc: Any) -> bool:
        return any(int(a.get("bill_id") or 0) in ids for a in clean_allocations(alloc))

    ret_no: str | None = None
    held: list[str] = []
    for r in pending_rows(collection="sales_returns") or []:
        p = r.get("payload") or {}
        if str(r.get("op") or "").lower() == "delete" or not isinstance(p, dict):
            continue
        if _safe_int(p.get("sale_id")) in ids:
            lid = _safe_int(r.get("local_id"))
            ret_no = str(p.get("return_no") or "") or (f"SR{abs(lid)}" if lid else "(queued)")
            break
    for r in pending_rows(collection="customer_payments") or []:
        p = r.get("payload") or {}
        if str(r.get("op") or "").lower() == "delete" or not isinstance(p, dict):
            continue
        if names_bill(p.get("allocations")):
            held.append(_payment_label(p.get("payment_date"), p.get("amount"), p.get("receipt_no")))

    if not on_store_bill:
        return ret_no, held  # never reached the store: nothing there can name it
    on_store = [int(sale_id)]

    from core.desktop_returns_service import _list_returns_complete, _returns_floor
    from core.server_crud import get_doc

    dates: list[Any] = []
    for i in on_store:
        doc = get_doc("sales", i) or {}
        dates += [doc.get("bill_date"), doc.get("created_at")]
    floor = _returns_floor(*dates)
    if ret_no is None:
        for row in _list_returns_complete("sales_returns", floor):
            if _safe_int(row.get("sale_id")) not in ids:
                continue
            if row.get("deleted") not in (None, False, 0, "0", "false", "False", ""):
                continue
            ret_no = str(row.get("return_no") or "") or f"#{_safe_int(row.get('id'))}"
            break
    for row in _store_customer_payments_since(floor):
        if row.get("deleted") not in (None, False, 0, "0", "false", "False", ""):
            continue
        if names_bill(row.get("allocations")):
            held.append(_payment_label(row.get("payment_date"), row.get("amount"), row.get("receipt_no")))
    return ret_no, held


def delete_saved_sale(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Permanently delete a saved sales bill and restore stock."""
    sale_id = _safe_int(body.get("sale_id"))
    if sale_id == 0:
        return {"ok": False, "error": "Invalid sale id."}
    try:
        from core.sync_prefs import is_online_mode as _is_online

        _online = bool(_is_online())
    except Exception:
        _online = False
    # Online the sqlite here is an empty shell: the two checks below read the store (and this
    # PC's upload queue) instead. A store that cannot be read refuses, nothing changed.
    _store_returns: str | None = None
    held: list[str] = []
    if _online:
        try:
            _store_returns, held = _sale_blockers_online(sale_id)
        except Exception as exc:
            return {
                "ok": False,
                "code": "online_unavailable",
                "error": (
                    "Bill was NOT deleted: its sales returns and payments could not be read from "
                    f"the server ({exc or 'server unreachable'}). Nothing was changed."
                ),
            }
    # A bill with a sales return: deleting it gave every line's stock back, the returned
    # units a second time (owner audit, 25 Oct 2026). The return goes first.
    if _online:
        _ret = (_store_returns,) if _store_returns is not None else None
    else:
        try:
            _ret = conn.execute(
                "SELECT return_no FROM sales_returns WHERE sale_id=? AND COALESCE(deleted,0)=0 LIMIT 1",
                (sale_id,),
            ).fetchone()
        except Exception:
            _ret = None
    if _ret:
        return {"ok": False, "error": f"This bill has sales return {_ret[0] or ''}. Delete the return first, then the bill.".replace("return  ", "return ")}
    # A payment taken against this bill (Sales History "pay", or bills ticked in Payments)
    # names it in its allocations. Deleting the bill left that receipt behind as the
    # customer's credit -- the dues of the party changed with no bill to show why (audit,
    # 25 Oct 2026). As with a return: the payment goes first (or is kept on purpose).
    if not _online:
        held = _payments_naming_bill(conn, sale_id)
    if held:
        return {
            "ok": False,
            "code": "bill_has_payments",
            "error": (
                f"A payment was taken against this bill ({', '.join(held[:3])}"
                f"{' …' if len(held) > 3 else ''}). Delete that payment in Payments first, "
                "then the bill."
            ),
        }
    _forget_autosave_session_for(sale_id)

    try:
        from core.sync_prefs import is_online_mode

        if is_online_mode():
            from core.online_mutation_queue import enqueue, cancel_matching

            if sale_id < 0:
                from core.online_mutation_queue import bill_row_sale_id

                server_id = bill_row_sale_id(sale_id)
                if server_id <= 0:
                    cancel_matching(collection="sales", local_id=sale_id)
                    return {"ok": True, "sale_id": sale_id, "queued": True}
                # This bill's balance and stock are on the server; only its row waits in
                # the queue. Cancelling that row left both there with no bill. The row
                # lands first, then a real delete takes the balance and stock back.
                sale_id = server_id
            enqueue(
                collection="sales",
                op="delete",
                payload={"sale_id": sale_id, "id": sale_id},
                local_id=sale_id,
            )
            return {"ok": True, "sale_id": sale_id, "queued": True}
    except Exception as exc:
        return {"ok": False, "error": f"Failed to delete bill: {exc}"}

    try:
        from core.online_guard import ensure_can_mutate
        ensure_can_mutate()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "code": "online_unavailable"}

    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT customer_id FROM sales WHERE id=? AND COALESCE(deleted,0)=0",
            (sale_id,),
        )
        row = cursor.fetchone()
        if not row:
            return {"ok": False, "error": "Bill not found or already deleted."}
        customer_id = row[0]

        cursor.execute(
            "SELECT medicine_id, qty FROM sales_items WHERE sale_id=?",
            (sale_id,),
        )
        sale_lines = cursor.fetchall()
        medicine_ids = [int(med_id) for med_id, _ in sale_lines if med_id]
        for med_id, qty in sale_lines:
            restore_qty = abs(float(qty or 0))
            cursor.execute(
                "UPDATE medicines SET stock_qty=stock_qty+?, is_hidden=0 WHERE id=?",
                (restore_qty, med_id),
            )

        cursor.execute("DELETE FROM sales_items WHERE sale_id=?", (sale_id,))
        cursor.execute("DELETE FROM sales WHERE id=?", (sale_id,))
        conn.commit()

        if customer_id:
            from core.customer_service import recalculate_customer_due

            recalculate_customer_due(conn, customer_id)

        from core.sync_coordinator import after_sale_deleted

        after_sale_deleted(conn, sale_id, customer_id, medicine_ids)
        return {"ok": True, "sale_id": sale_id}
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"ok": False, "error": f"Failed to delete bill: {exc}"}


def list_print_all_candidates(conn, body: dict[str, Any]) -> dict[str, Any]:
    from core.history_print import fetch_sales_for_print

    from_iso = str(body.get("from") or body.get("from_date") or "").strip()
    to_iso = str(body.get("to") or body.get("to_date") or "").strip()
    if not from_iso or not to_iso:
        return {"ok": False, "error": "From and To dates are required."}
    try:
        bills = fetch_sales_for_print(
            conn,
            from_iso,
            to_iso,
            str(body.get("schedule") or "").strip(),
            q=str(body.get("q") or "").strip(),
            customer=str(body.get("customer") or "").strip(),
        )
    except Exception as exc:
        # "0 bills" and "could not ask" are different answers, and the shop was
        # only ever shown the first one.
        return {"ok": False, "error": str(exc)}
    # Due status, Medicine and Batch are not in the bill query above. They used to be
    # named "not applied" -- so "Due Only" printed every bill. Now the Sales History
    # list itself is asked with the same filters and only its bills are kept: one rule
    # for what is "due" on the screen and on paper, Online (FIFO dues) and Offline
    # alike (owner, 17 Oct 2026).
    unapplied: list[str] = []
    due = str(body.get("due") or "").strip()
    medicine = str(body.get("medicine") or "").strip()
    batch = str(body.get("batch") or "").strip()
    if due or medicine or batch:
        from core import desktop_pages_service as pages

        try:
            hist = pages.list_sales_history(
                conn,
                q=str(body.get("q") or "").strip(),
                from_date=from_iso,
                to_date=to_iso,
                medicine=medicine,
                batch=batch,
                customer=str(body.get("customer") or "").strip(),
                due=due,
                schedule=str(body.get("schedule") or "").strip(),
            )
        except Exception as exc:
            return {"ok": False, "error": f"Could not apply the Due / Medicine / Batch filter: {exc}"}
        if hist.get("server_error"):
            return {"ok": False, "error": f"Could not apply the Due / Medicine / Batch filter: {hist['server_error']}"}
        keep = {int(x) for x in (hist.get("row_ids") or []) if str(x).lstrip("-").isdigit()}
        bills = [b for b in bills if int(b.get("sale_id") or 0) in keep]
    try:
        from core.bill_output import _is_dot_matrix_printer_mode

        dot_matrix = bool(_is_dot_matrix_printer_mode())
    except Exception:
        dot_matrix = False
    try:
        from core.bill_config import get_bill_format, get_print_slot_settings, load_bill_print_settings
        from core.history_print import PRINT_ALL_SLOT

        bill_format = get_bill_format(get_print_slot_settings(load_bill_print_settings(), PRINT_ALL_SLOT))
    except Exception:
        bill_format = "a6"
    return {
        "ok": True,
        "bills": bills,
        "count": len(bills),
        "unapplied_filters": unapplied,
        # The dialog shows "one bill at a time" instead of the bills-per-sheet choice.
        "dot_matrix": dot_matrix,
        # Print Sales 2's bill size: A5 bills go two to an A4 sheet, one to an A5 page.
        "bill_format": bill_format,
    }


def print_all_sales(conn, body: dict[str, Any]) -> dict[str, Any]:
    from core.history_print import PRINT_ALL_SLOT, fetch_sales_for_print, print_bills_batch

    from_iso = str(body.get("from") or body.get("from_date") or "").strip()
    to_iso = str(body.get("to") or body.get("to_date") or "").strip()
    paper = str(body.get("paper") or "A6").strip().upper() or "A6"
    slot = _safe_int(body.get("slot") or PRINT_ALL_SLOT)
    if slot not in (1, 2):
        slot = PRINT_ALL_SLOT
    # Print All's copy dropdown (owner, 17 Oct 2026): none / customer / store. The words are
    # the shop's own, from Bill Print Style (owner, 18 Oct 2026), e.g.
    # "Store copy : For Record Purpose Only".
    from core.bill_config import copy_label_text

    copy_label = copy_label_text(str(body.get("copy_label") or ""))
    # Print All's Bill size (owner, 31 Oct 2026): "a6" / "a5"; absent = the button's own.
    raw_format = str(body.get("bill_format") or "").strip().lower()
    bill_format = raw_format if raw_format in ("a6", "a5") else None

    raw_ids = body.get("sale_ids")
    if isinstance(raw_ids, list) and raw_ids:
        sale_ids = [_safe_int(x) for x in raw_ids if _safe_int(x) > 0]
        dropped = len(raw_ids) - len(sale_ids)
        if dropped:
            # Silently printing fewer bills than the shop ticked is how a day's
            # bills go missing without anyone noticing.
            return {
                "ok": False,
                "error": (
                    f"{dropped} of the {len(raw_ids)} selected bill(s) have not "
                    "reached the server yet and cannot be printed. Sync first."
                ),
            }
    elif from_iso and to_iso:
        try:
            sale_ids = [
                b["sale_id"] for b in fetch_sales_for_print(conn, from_iso, to_iso)
            ]
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    else:
        return {"ok": False, "error": "Provide sale_ids or a date range."}

    if not sale_ids:
        return {"ok": False, "error": "No bills to print in the selected range."}

    dot_matrix = False
    db_path = None
    try:
        from core.bill_output import _is_dot_matrix_printer_mode
        from core.store_manager import get_active_db_path
        from core.sync_prefs import is_online_mode

        dot_matrix = bool(_is_dot_matrix_printer_mode())
        # The same store file a single bill's Print reads (print_sale).
        db_path = None if is_online_mode() else get_active_db_path()
    except Exception:
        pass

    if body.get("save_pdf"):
        # Print All's "Save PDF": the same pages, one PDF in the reports folder.
        from core.history_print import save_bills_pdf
        from core.saved_files import describe

        saved, failures = save_bills_pdf(
            conn, sale_ids, paper=paper, slot=slot, db_path=db_path, copy_label=copy_label,
            bill_format=bill_format,
        )
        if not saved:
            return {"ok": False, "error": "\n".join(failures) or "Could not save the PDF.",
                    "failures": failures}
        out = describe(saved, f"Saved {len(sale_ids) - len(failures)} bill(s) as one PDF.")
        out.update({"total": len(sale_ids), "failures": failures, "saved": True})
        if failures:
            out["message"] += f" {len(failures)} could not be added."
        return out

    pages, failures = print_bills_batch(
        conn, sale_ids, paper=paper, slot=slot, db_path=db_path, copy_label=copy_label,
        bill_format=bill_format,
    )
    ok = not failures
    if dot_matrix:
        msg = (
            f"Printed {pages} of {len(sale_ids)} bill(s) on dot matrix, one by one "
            "(printer reset after each bill)."
        )
        if failures:
            msg += " Stopped on a problem."
    else:
        msg = f"Printed {pages} page(s) for {len(sale_ids)} bill(s)."
        if failures:
            msg += f" {len(failures)} failed."
    out = {
        "ok": ok,
        "pages": pages,
        "total": len(sale_ids),
        "failures": failures,
        "message": msg,
        "dot_matrix": dot_matrix,
    }
    if failures:
        # An ok:False with no "error" reaches the page as a bare "HTTP 400",
        # taking the count and every failure line with it -- so a half-printed
        # batch told the shop nothing about which bills to chase.
        out["error"] = msg
        out["code"] = "print_partial"
    return out


def _try_save_sale_pdf(conn, sale_id: int) -> str | None:
    try:
        from core.bill_output import save_bill_pdf_only
        from core.store_manager import get_active_db_path

        _, pdf_path = save_bill_pdf_only(
            conn, sale_id, db_path=get_active_db_path()
        )
        return pdf_path or None
    except Exception:
        return None


def save_bill_pdf(conn, sale_id: int) -> dict[str, Any]:
    sid = _safe_int(sale_id)
    if sid <= 0:
        return {"ok": False, "error": "sale_id required"}
    try:
        from core.bill_output import save_bill_pdf_a6

        _, pdf_path = save_bill_pdf_a6(conn, sid)
        if not pdf_path:
            return {
                "ok": False,
                "error": "PDF could not be created. Install Edge or Chrome.",
            }
        from core.saved_files import describe, remember

        out = describe(remember(pdf_path))
        out["pdf_path"] = pdf_path
        return out
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_bill_preview(conn, sale_id: int) -> dict[str, Any]:
    sid = _safe_int(sale_id)
    if sid <= 0:
        return {"ok": False, "error": "sale_id required"}
    try:
        from core.bill_config import (
            apply_a5_portrait_bill_layout,
            load_bill_print_settings,
            render_bill_html,
        )
        from core.bill_output import _load_sale_data

        # Preview what Print Sales 1 will actually do, not a fixed A5 portrait:
        # the slot decides paper, halves and copies, so the preview and the
        # paper disagreed for any shop that had changed a slot.
        from core.bill_config import (
            apply_print_bill_layout,
            get_print_slot_settings,
        )

        slot_settings = get_print_slot_settings(load_bill_print_settings(), 1)
        from core import wholesale_sale

        if wholesale_sale.is_wholesale_bill(conn, sid):
            paper = wholesale_sale.invoice_paper(slot_settings)
            inv = wholesale_sale.invoice_context(conn, sid)
            from bill_templates.wholesale_invoice import render_wholesale_invoice_html

            return {
                "ok": True,
                "bill_no": inv["bill_no"],
                "html": render_wholesale_invoice_html(inv, paper=paper),
                "template": "wholesale",
            }
        # bill_copies, NOT copies. get_print_slot_settings deliberately leaves
        # "copies" as the PAGE copies and puts the slot's bill copies in
        # "bill_copies" -- reading the wrong one made the preview show one
        # half-sheet while F7 printed two copies on the sheet.
        try:
            slot_copies = int(slot_settings.get("bill_copies") or 1)
        except (TypeError, ValueError):
            slot_copies = 1
        settings = apply_print_bill_layout(
            slot_settings, print_slot_copies=slot_copies
        )
        bill_no, ctx, _items = _load_sale_data(conn, sid, settings_override=settings)
        html = render_bill_html(ctx, settings)
        return {
            "ok": True,
            "bill_no": bill_no or ctx.bill_no,
            "html": html,
            "template": settings.get("template", "classic"),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_bill_details(conn, sale_id: int) -> dict[str, Any]:
    sid = _safe_int(sale_id)
    if sid <= 0:
        return {"ok": False, "error": "sale_id required"}

    try:
        from core.sync_prefs import is_online_mode

        if is_online_mode():
            from core.billing_service import load_sale_medicines
            from core.fy_serial import display_sales_bill_no
            from core.online_catalog import find_customer_by_id
            from core.server_crud import get_doc

            doc = get_doc("sales", sid) or {}
            if not doc or doc.get("deleted"):
                return {"ok": False, "error": "Bill not found."}
            customer_id = int(doc.get("customer_id") or 0)
            cust = find_customer_by_id(customer_id) if customer_id else {}
            if not cust and customer_id:
                cust = get_doc("customers", customer_id) or {}
            medicines = load_sale_medicines(conn, sid) or []
            items = [
                {
                    "name": m.get("name") or "",
                    "batch": m.get("batch") or "",
                    "type": m.get("type") or m.get("display_type") or "",
                    "qty": float(m.get("qty") or 0),
                    "rate": float(m.get("rate") or 0),
                    "gst_percent": float(m.get("gst_percent") or 0),
                    "amount": float(m.get("amount") or 0),
                }
                for m in medicines
            ]
            bill_no = display_sales_bill_no(doc.get("bill_no") or "") or (
                doc.get("bill_no") or ""
            )
            ws_extra: dict[str, Any] = {}
            if str(doc.get("invoice_mode") or "").strip().lower() == "wholesale":
                # A tax invoice reads in packs at its rate without GST, with its free packs
                # and its tax header -- as the Offline answer below (core/wholesale_sale.py
                # reads the bill from the server Online).
                from core import wholesale_sale

                ws_online = wholesale_sale.load_sale(conn, sid)
                if ws_online.get("ok"):
                    items = [
                        {"name": it["name"], "batch": it["batch"], "type": it["type"],
                         "qty": float(it["qty"]), "free": float(it["free"]),
                         "rate": float(it["rate"]),
                         "gst_percent": float(it["gst_percent"]),
                         "taxable": float(it["taxable"]), "amount": float(it["amount"])}
                        for it in ws_online["items"]
                    ]
                    ws_extra = {k: ws_online[k] for k in (
                        "buyer_gstin", "buyer_dl", "place_of_supply", "due_date", "transport",
                        "lr_no", "eway_bill_no", "taxable_total", "cgst_total", "sgst_total",
                        "igst_total")}
                    ws_extra["invoice_mode"] = "wholesale"
            return {
                **ws_extra,
                "ok": True,
                "sale_id": sid,
                "bill_no": bill_no,
                "bill_date": doc.get("bill_date") or "",
                "customer": (cust or {}).get("name")
                or doc.get("customer_name")
                or "",
                "phone": (cust or {}).get("phone") or "",
                "doctor": doc.get("doctor_name") or "",
                "total_amount": float(doc.get("total_amount") or 0),
                "discount": float(doc.get("discount") or 0),
                "amount_paid": float(doc.get("amount_paid") or 0),
                "cash_paid": float(doc.get("cash_paid") or 0),
                "online_paid": float(doc.get("online_paid") or 0),
                "previous_due": float(doc.get("previous_due") or 0),
                "due_amount": float(doc.get("due_amount") or 0),
                "credit_amount": float(doc.get("credit_amount") or 0),
                "total_due": float(doc.get("total_due") or 0),
                "items": items,
            }
    except Exception as exc:
        print(f"[desktop sales] online bill details: {exc}")

    cur = conn.cursor()
    cur.execute(
        """
        SELECT s.bill_no, s.bill_date, c.name, COALESCE(c.phone,''),
               COALESCE(s.doctor_name,''), s.total_amount, s.discount,
               s.amount_paid, COALESCE(s.cash_paid,0), COALESCE(s.online_paid,0),
               COALESCE(s.previous_due,0), COALESCE(s.due_amount,0),
               COALESCE(s.credit_amount,0), COALESCE(s.total_due,0)
        FROM sales s
        JOIN customers c ON s.customer_id = c.id
        WHERE s.id=? AND COALESCE(s.deleted,0)=0
        """,
        (sid,),
    )
    row = cur.fetchone()
    if not row:
        return {"ok": False, "error": "Bill not found."}
    from core import wholesale_sale

    ws = wholesale_sale.load_sale(conn, sid) if wholesale_sale.is_wholesale_sale(conn, sid) else None
    cur.execute(
        """
        SELECT COALESCE(m.name, ''), COALESCE(m.batch_no,''), COALESCE(m.type,''),
               si.qty, si.rate, COALESCE(si.gst_percent,0), si.amount
        FROM sales_items si
        LEFT JOIN medicines m ON si.medicine_id = m.id
        WHERE si.sale_id=?
        """,
        (sid,),
    )
    items = [
        {
            "name": r[0],
            "batch": r[1],
            "type": r[2],
            "qty": float(r[3] or 0),
            "rate": float(r[4] or 0),
            "gst_percent": float(r[5] or 0),
            "amount": float(r[6] or 0),
        }
        for r in cur.fetchall()
    ]
    if ws and ws.get("ok"):
        # A tax invoice reads in packs at its rate without GST, with its free packs.
        items = [
            {"name": it["name"], "batch": it["batch"], "type": it["type"],
             "qty": float(it["qty"]), "free": float(it["free"]), "rate": float(it["rate"]),
             "gst_percent": float(it["gst_percent"]), "taxable": float(it["taxable"]),
             "amount": float(it["amount"])}
            for it in ws["items"]
        ]
    # Returns settled in this bill (core/return_credit.py): Return rows after the items.
    try:
        from core.return_credit import returns_in_bill, returns_total

        rets = returns_in_bill(conn, "customer", sid)
    except Exception:
        rets = []
    rets_total = returns_total(rets) if rets else 0.0
    extra: dict[str, Any] = {}
    if ws and ws.get("ok"):
        extra = {k: ws[k] for k in (
            "buyer_gstin", "buyer_dl", "place_of_supply", "due_date", "transport", "lr_no",
            "eway_bill_no", "taxable_total", "cgst_total", "sgst_total", "igst_total")}
        extra["invoice_mode"] = "wholesale"
    return {
        **extra,
        "ok": True,
        "sale_id": sid,
        "returns_in_bill": rets,
        "returns_total": rets_total,
        "net_total": round(float(row[5] or 0) - rets_total, 2),
        "bill_no": row[0],
        "bill_date": row[1],
        "customer": row[2],
        "phone": row[3],
        "doctor": row[4],
        "total_amount": float(row[5] or 0),
        "discount": float(row[6] or 0),
        "amount_paid": float(row[7] or 0),
        "cash_paid": float(row[8] or 0),
        "online_paid": float(row[9] or 0),
        "previous_due": float(row[10] or 0),
        "due_amount": float(row[11] or 0),
        "credit_amount": float(row[12] or 0),
        "total_due": float(row[13] or 0),
        "items": items,
    }