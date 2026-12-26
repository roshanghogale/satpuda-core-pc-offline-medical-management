"""Noted changes -> numbered events -> the server.

``build_events`` turns what the triggers noted (of_dirty, of_stock_journal) into events in
of_events, numbered 1, 2, 3 ... after the last number the server confirmed. The record is
copied into the event when the event is made, with the same builders the bulk "Push to server"
uses, so a resend is byte-for-byte the same event. Masters go first, then documents, then one
stock event with every stock movement since the last one.

``apply_push_answer`` records what the server did with each event. An event stays until the
server has it (applied, flagged or quarantined -- all three are kept on the server); nothing is
ever deleted on this side.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Optional

from core.offline_first.schema import meta_get, meta_set

log = logging.getLogger(__name__)

ORDER = (
    "customers", "suppliers", "doctors", "medicines", "general_products",
    "racks", "sections", "boxes",
    "sales", "purchases", "customer_payments", "supplier_payments",
    "sales_returns", "purchase_returns", "stock_disposals", "pending_orders",
    "cash_days", "cash_expenses",
    "pharmacy_profile", "settings", "dropdowns", "shelf_settings",
)
# One document per store, no id of its own (noted under local_id 0).
# dropdowns (villages, medicine types, schedules) and shelf_settings ("Show shelf location"):
# Online pushes them on save (sync_coordinator.after_villages_saved / after_shelf_settings_saved)
# and offline-first pulls them, but offline-first never SENT them -- a village added on one PC
# reached neither the phone nor the other PCs (25 Oct 2026). The hooks now note them here.
SINGLETONS = ("pharmacy_profile", "settings", "dropdowns", "shelf_settings")
_ORDER_SQL = "CASE collection " + " ".join(
    f"WHEN '{c}' THEN {i}" for i, c in enumerate(ORDER)
) + f" ELSE {len(ORDER)} END"

MAX_EVENTS_PER_BUILD = 300


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_doc(conn: sqlite3.Connection, collection: str, local_id: int) -> Optional[dict]:
    """The record as the server expects it, or None when it no longer exists locally."""
    from core import server_sync as ss
    from core import server_entity_sync as fb

    if collection == "pharmacy_profile":
        row = conn.execute("SELECT * FROM pharmacy_profile ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        cols = [d[0] for d in conn.execute("SELECT * FROM pharmacy_profile LIMIT 0").description]
        doc = dict(zip(cols, row))
        doc.pop("id", None)
        doc.pop("logo_path", None)
        return doc
    if collection == "settings":
        row = conn.execute("SELECT name, value FROM settings WHERE id=?", (int(local_id),)).fetchone()
        return {"name": row[0], "value": row[1]} if row else None
    if collection == "dropdowns":
        from core.server_live import dropdowns_doc

        return dropdowns_doc(conn)
    if collection == "shelf_settings":
        from core.server_live import shelf_settings_doc

        return shelf_settings_doc(conn)
    if collection in ("racks", "sections", "boxes"):
        build = {"racks": fb.build_rack_payload, "sections": fb.build_section_payload,
                 "boxes": fb.build_box_payload}[collection]
        doc = build(conn, int(local_id))
        if doc:
            doc = dict(doc)
            doc["id"] = int(local_id)
        return doc
    if collection in ("cash_days", "cash_expenses"):
        from core import cash_register

        return cash_register.build_doc(conn, collection, int(local_id))
    docs = ss._build_docs(conn, collection, ids=[int(local_id)])
    return docs[0] if docs else None


def _never_left_this_pc(conn: sqlite3.Connection, collection: str, local_id: int) -> bool:
    """A record of this PC's own id range that no event ever carried and the server never
    sent: nobody else can hold it."""
    try:
        base = int(meta_get(conn, "id_base", 0) or 0)
        top = int(meta_get(conn, "id_max", 0) or 0)
    except (TypeError, ValueError):
        return False
    if not base or not (base < int(local_id) <= top):
        return False
    if conn.execute("SELECT 1 FROM of_events WHERE collection=? AND local_id=? LIMIT 1",
                    (collection, int(local_id))).fetchone():
        return False
    if conn.execute("SELECT 1 FROM of_versions WHERE collection=? AND local_id=? LIMIT 1",
                    (collection, int(local_id))).fetchone():
        return False
    return True


def _next_seq(conn: sqlite3.Connection) -> int:
    top = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM of_events").fetchone()[0]
    server = int(meta_get(conn, "server_last_seq", 0) or 0)
    return max(int(top or 0), server) + 1


def build_events(conn: sqlite3.Connection, install_id: str) -> int:
    """Turn noted changes into events. Call inside the worker's write transaction."""
    made = 0
    rows = conn.execute(
        f"SELECT collection, local_id, op FROM of_dirty ORDER BY {_ORDER_SQL}, at LIMIT ?",
        (MAX_EVENTS_PER_BUILD,),
    ).fetchall()
    for collection, local_id, op in rows:
        doc = None
        if op != "delete":
            doc = build_doc(conn, collection, int(local_id))
            if doc is None and collection not in SINGLETONS:
                op = "delete"
            elif doc is None:
                # A settings row saved twice before this ran: INSERT OR REPLACE gave the second
                # save a new row id (noted on its own), and the first id names nothing now.
                # Sent as an event with no document, the server refused the WHOLE push ("doc
                # required") -- every later save of this PC stuck behind it for good.
                conn.execute("DELETE FROM of_dirty WHERE collection=? AND local_id=?", (collection, local_id))
                continue
        if op == "delete":
            if collection in SINGLETONS or _never_left_this_pc(conn, collection, int(local_id)):
                # Made and deleted here before a sync (a bill saved and deleted at once): the
                # server never had it, and a delete event only came back flagged
                # "delete_missing" -- a warning for nothing in the sync status.
                conn.execute("DELETE FROM of_dirty WHERE collection=? AND local_id=?", (collection, local_id))
                continue
            doc = {"id": int(local_id)}
        if collection in SINGLETONS:
            ver = None
        else:
            v = conn.execute(
                "SELECT version FROM of_versions WHERE collection=? AND local_id=?",
                (collection, int(local_id)),
            ).fetchone()
            ver = int(v[0]) if v else 0
            if isinstance(doc, dict) and install_id:
                # The event is THIS PC's write. The record's own device_id column names
                # whoever wrote the row before (an import, the old online id, the download),
                # and the server keeps the doc's device_id as the last writer: a second edit
                # of the same record before the next pull then read as another device's clash
                # ("concurrent_edit" on a one-PC shop, live store 149, 23 Oct 2026).
                doc["device_id"] = str(install_id)
        seq = _next_seq(conn)
        event = {
            "seq": seq,
            "event_uuid": f"pc-{uuid.uuid4().hex}",
            "op": op,
            "collection": collection,
            "doc": doc,
            "base_version": ver,
            "device_time": _now(),
        }
        if ver:
            # The lines this change started from: lets the server put stock straight when another
            # device's copy of the bill / return was replaced meanwhile (server clashRules.js).
            # Older servers ignore it.
            from core.offline_first import deleted_ahead

            base = deleted_ahead.base_lines(conn, collection, int(local_id))
            if base is not None:
                event["base_lines"] = base
        conn.execute(
            "INSERT INTO of_events (seq, event_uuid, collection, op, local_id, base_version, payload, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (seq, event["event_uuid"], collection, op, int(local_id), ver,
             json.dumps(event, default=str), event["device_time"]),
        )
        conn.execute("DELETE FROM of_dirty WHERE collection=? AND local_id=?", (collection, local_id))
        made += 1

    journal = conn.execute(
        "SELECT id, medicine_id, delta FROM of_stock_journal WHERE event_seq IS NULL ORDER BY id LIMIT 2000"
    ).fetchall()
    if journal:
        seq = _next_seq(conn)
        # The op ids carry the event's own random id: a journal numbered from 1 again (a
        # reinstalled PC on a fresh store file) must never repeat an op id the server already
        # holds -- the server keeps ONE movement per op id and drops a repeat as a resend.
        # A real resend sends this stored event as it is, with the same ids.
        event_uuid = f"pc-{uuid.uuid4().hex}"
        ops = [
            {"op_uuid": f"{event_uuid}:j{jid}", "medicine_id": int(mid), "op": "adjust", "qty_delta": int(delta)}
            for jid, mid, delta in journal
        ]
        event = {
            "seq": seq,
            "event_uuid": event_uuid,
            "op": "stock",
            "collection": "stock_operations",
            "stock_ops": ops,
            "device_time": _now(),
        }
        conn.execute(
            "INSERT INTO of_events (seq, event_uuid, collection, op, local_id, base_version, payload, created_at) "
            "VALUES (?,?,?,?,NULL,NULL,?,?)",
            (seq, event["event_uuid"], "stock_operations", "stock", json.dumps(event), event["device_time"]),
        )
        last = journal[-1][0]
        conn.execute(
            "UPDATE of_stock_journal SET event_seq=? WHERE event_seq IS NULL AND id <= ?", (seq, last),
        )
        made += 1
    return made


# Stands in for an event that carries nothing the server can apply: the server keeps the number
# (an event can never just be dropped -- the numbers after it are already given out) and applies
# an empty settings bundle, i.e. nothing.
_FILLER_DOC = {"settings": []}


def mend_docless(ev: dict) -> bool:
    """Turn an event with no document into the filler, in place. True when it was one."""
    if not isinstance(ev, dict) or isinstance(ev.get("doc"), dict) or ev.get("op") == "stock"             or ev.get("collection") == "stock_operations":
        return False
    ev.update({"collection": "settings", "op": "upsert", "doc": dict(_FILLER_DOC), "base_version": None})
    return True


def repair_docless_events(conn: sqlite3.Connection) -> int:
    """Pending events an older build made with no document (see build_events): the server
    refuses the whole push over one of them, so this PC's sync was stuck behind it for good.
    Each becomes the no-op filler under its own number. Call inside the write transaction."""
    fixed = 0
    rows = conn.execute(
        "SELECT seq, payload FROM of_events WHERE status='pending' AND collection <> 'stock_operations'"
    ).fetchall()
    for seq, payload in rows:
        try:
            ev = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if not mend_docless(ev):
            continue
        conn.execute(
            "UPDATE of_events SET collection='settings', op='upsert', local_id=0, base_version=NULL, "
            "payload=? WHERE seq=?", (json.dumps(ev, default=str), seq),
        )
        fixed += 1
    return fixed


def _note_server_copy(conn: sqlite3.Connection, seq: int) -> None:
    """The server took this event: a bill's copy is now the server's last copy of it
    (core/offline_first/deleted_ahead.py)."""
    row = conn.execute(
        "SELECT collection, op, local_id, payload FROM of_events WHERE seq=?", (int(seq),)
    ).fetchone()
    if not row or row[1] != "upsert":
        return
    from core.offline_first import deleted_ahead

    if row[0] not in deleted_ahead.BASED:
        return
    try:
        deleted_ahead.note_base(conn, row[0], row[2], (json.loads(row[3]) or {}).get("doc"))
    except (TypeError, ValueError, sqlite3.Error):
        pass


RENUMBERED_KEY = "renumbered_bills"
_RENUMBERED_KEEP = 50


def _adopt_server_bill_no(conn: sqlite3.Connection, seq: int, result) -> Optional[dict]:
    """The server stored this PC's sales bill under another number: another device's bill
    reached it first with the same number (sales bills are one series, 18 Nov 2026). The local
    bill and its returns take the stored number, with capture off -- the server has it already.
    The move is kept in of_meta ``renumbered_bills`` (last 50) for a notice. Call inside the
    write transaction."""
    if not isinstance(result, dict):
        return None
    row = conn.execute(
        "SELECT collection, op, local_id FROM of_events WHERE seq=?", (int(seq),)
    ).fetchone()
    if not row or row[1] != "upsert" or row[2] is None:
        return None
    if row[0] == "purchases":
        return _adopt_server_purchase_no(conn, int(row[2]), result)
    if row[0] != "sales":
        return None
    new_no = str(result.get("bill_no") or "").strip()
    if not new_no:
        return None
    sale_id = int(row[2])
    cur = conn.execute("SELECT bill_no, bill_date FROM sales WHERE id=?", (sale_id,)).fetchone()
    if not cur:
        return None
    old_no = str(cur[0] or "")
    if old_no == new_no:
        return None
    from core.fy_serial import (
        display_sales_bill_no,
        fy_start_year_in_code,
        patch_sale_fy_fields,
    )

    flag = conn.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone()
    conn.execute("UPDATE of_flags SET v='0' WHERE k='capture'")
    try:
        try:
            conn.execute("UPDATE sales SET bill_no=? WHERE id=?", (new_no, sale_id))
        except sqlite3.IntegrityError as exc:
            # A bill already pulled here holds that number: leave this one as it is; the next
            # pull of this bill from the server writes it.
            log.warning("offline-first: bill %s was stored on the server as %s but that number "
                        "is taken here: %s", old_no, new_no, exc)
            return None
        when = cur[1]
        fy = fy_start_year_in_code(new_no)
        patch_sale_fy_fields(conn.cursor(), sale_id, new_no,
                             f"{fy}-04-01" if fy else (str(when or "")[:10] or None))
        ret_cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(sales_returns)")}
        if "bill_no" in ret_cols:
            conn.execute("UPDATE sales_returns SET bill_no=? WHERE sale_id=?", (new_no, sale_id))
    finally:
        conn.execute("UPDATE of_flags SET v=? WHERE k='capture'", (flag[0] if flag else "1",))
    sent_as = str(result.get("renumbered_from") or old_no)
    log.warning("offline-first: bill %s was stored on the server as %s (another device's bill had "
                "the number)", display_sales_bill_no(old_no), display_sales_bill_no(new_no))
    moved = {"sale_id": sale_id, "from": display_sales_bill_no(sent_as),
             "to": str(result.get("display_bill_no") or display_sales_bill_no(new_no)), "at": _now()}
    _note_renumbered(conn, moved)
    try:
        from core.sync_status import note_collection_change

        note_collection_change("sales")
    except Exception:
        pass
    return moved


def _set_purchase_no(conn: sqlite3.Connection, purchase_id: int, new_no: str, when) -> None:
    """Write a purchase's new number, its FY year + serial, and the number on its returns
    (purchase_returns link by purchase_id; a copy that keeps the number text too gets it).
    The caller turns capture off."""
    from core.fy_serial import fy_start_year_in_code, patch_purchase_fy_fields

    conn.execute("UPDATE purchases SET purchase_no=? WHERE id=?", (new_no, int(purchase_id)))
    fy = fy_start_year_in_code(new_no)
    patch_purchase_fy_fields(conn.cursor(), int(purchase_id), new_no,
                             f"{fy}-04-01" if fy else (str(when or "")[:10] or None))
    ret_cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(purchase_returns)")}
    if "purchase_no" in ret_cols:
        conn.execute("UPDATE purchase_returns SET purchase_no=? WHERE purchase_id=?",
                     (new_no, int(purchase_id)))


def _full_purchase_no(code: str, old_no: str, when) -> str:
    """'130' -> '130/FY2026-27' (the year of the number this PC had, else of the date)."""
    from core.fy_serial import (
        display_purchase_no,
        encode_purchase_no,
        fy_start_year_for_date,
        fy_start_year_in_code,
    )

    if fy_start_year_in_code(code):
        return code
    disp = display_purchase_no(code)
    if not disp.isdigit():
        return code
    fy = fy_start_year_in_code(old_no) or fy_start_year_for_date(str(when or "")[:10] or None)
    return encode_purchase_no(int(disp), fy)


def _adopt_server_purchase_no(conn: sqlite3.Connection, purchase_id: int, result: dict) -> Optional[dict]:
    """The server stored this PC's purchase under another number (purchases are one series,
    19 Nov 2026): another device's purchase reached it first with the same number. The local
    purchase (and its returns, which follow by purchase_id) takes the stored number, with
    capture off -- the server has it already. Kept in ``renumbered_bills`` like a bill move."""
    from core.fy_serial import display_purchase_no

    got = str(result.get("purchase_no") or "").strip()
    if not got:
        return None
    cur = conn.execute("SELECT purchase_no, purchase_date FROM purchases WHERE id=?",
                       (int(purchase_id),)).fetchone()
    if not cur:
        return None
    old_no, when = str(cur[0] or ""), cur[1]
    if old_no.upper().startswith("APU"):
        return None                              # a draft keeps its draft number
    new_no = _full_purchase_no(got, old_no, when)
    if new_no == old_no:
        return None
    flag = conn.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone()
    conn.execute("UPDATE of_flags SET v='0' WHERE k='capture'")
    try:
        try:
            _set_purchase_no(conn, purchase_id, new_no, when)
        except sqlite3.IntegrityError as exc:
            # A purchase already pulled here holds that number: leave this one; the next
            # pull of this purchase from the server writes it.
            log.warning("offline-first: purchase %s was stored on the server as %s but that number "
                        "is taken here: %s", old_no, new_no, exc)
            return None
    finally:
        conn.execute("UPDATE of_flags SET v=? WHERE k='capture'", (flag[0] if flag else "1",))
    sent_as = str(result.get("renumbered_from") or old_no)
    log.warning("offline-first: purchase %s was stored on the server as %s (another device's "
                "purchase had the number)", display_purchase_no(old_no), display_purchase_no(new_no))
    moved = {"kind": "purchase", "purchase_id": int(purchase_id), "from": display_purchase_no(sent_as),
             "to": str(result.get("display_purchase_no") or display_purchase_no(new_no)), "at": _now()}
    _note_renumbered(conn, moved)
    try:
        from core.sync_status import note_collection_change

        note_collection_change("purchases")
    except Exception:
        pass
    return moved


def make_room_for_pulled_purchase(conn: sqlite3.Connection, purchase_id, purchase_no) -> Optional[dict]:
    """A pulled purchase is about to be written as ``purchase_no`` with INSERT OR REPLACE, and
    purchases.purchase_no is UNIQUE: a DIFFERENT local purchase holding that number would be
    deleted by it. That local purchase moves first to the next free local number (the highest
    this copy knows + 1), with capture off, and the move is kept for a notice. Its queued event
    may still carry the old number -- the server files it again and ``_adopt_server_purchase_no``
    takes the answer. Returns the move or None."""
    from core.fy_serial import allocate_purchase_number, display_purchase_no

    code = str(purchase_no or "").strip()
    try:
        pid = int(purchase_id or 0)
    except (TypeError, ValueError):
        return None
    if not code:
        return None
    row = conn.execute("SELECT id, purchase_date FROM purchases WHERE purchase_no=? AND id<>?",
                       (code, pid)).fetchone()
    if not row:
        return None
    local_id, when = int(row[0]), row[1]
    if code.upper().startswith("APU"):
        new_no = allocate_purchase_number(conn, None, prefix="APU")
    else:
        new_no = allocate_purchase_number(conn, str(when or "")[:10] or None)
    if not new_no or new_no == code:
        return None
    has_flags = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='of_flags'").fetchone()
    flag = conn.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone() if has_flags else None
    if has_flags:
        conn.execute("UPDATE of_flags SET v='0' WHERE k='capture'")
    try:
        _set_purchase_no(conn, local_id, new_no, when)
    finally:
        if has_flags:
            conn.execute("UPDATE of_flags SET v=? WHERE k='capture'", (flag[0] if flag else "1",))
    log.warning("offline-first: purchase %s here was moved to %s (a purchase from another device has "
                "the number)", display_purchase_no(code), display_purchase_no(new_no))
    moved = {"kind": "purchase", "purchase_id": local_id, "from": display_purchase_no(code),
             "to": display_purchase_no(new_no), "at": _now(), "why": "pulled"}
    _note_renumbered(conn, moved)
    return moved


def _note_renumbered(conn: sqlite3.Connection, moved: dict) -> None:
    """Keep a bill move in of_meta ``renumbered_bills`` (last 50), when the copy has of_meta."""
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='of_meta'").fetchone():
            return
        try:
            kept = json.loads(meta_get(conn, RENUMBERED_KEY) or "[]")
            if not isinstance(kept, list):
                kept = []
        except (TypeError, ValueError):
            kept = []
        kept.append(moved)
        meta_set(conn, RENUMBERED_KEY, json.dumps(kept[-_RENUMBERED_KEEP:]))
    except sqlite3.Error as exc:
        log.warning("offline-first: noting a moved bill: %s", exc)


def make_room_for_pulled_bill(conn: sqlite3.Connection, sale_id, bill_no) -> Optional[dict]:
    """A pulled sale (server or LAN handover) is about to be written as ``bill_no`` with
    INSERT OR REPLACE, and sales.bill_no is UNIQUE: a DIFFERENT local sale holding that number
    would be deleted by it. That local sale is moved first to the next free local number
    (the highest this copy knows + 1), with capture off, and the move is kept for a notice.
    An event of it already queued may still carry the old number -- the server files it again
    on push and ``_adopt_server_bill_no`` takes the server's answer. Returns the move or None."""
    import re

    code = str(bill_no or "").strip()
    try:
        sid = int(sale_id or 0)
    except (TypeError, ValueError):
        return None
    if not code:
        return None
    row = conn.execute("SELECT id, bill_date FROM sales WHERE bill_no=? AND id<>?", (code, sid)).fetchone()
    if not row:
        return None
    local_id, when = int(row[0]), row[1]
    from core.fy_serial import allocate_bill_number, display_sales_bill_no, patch_sale_fy_fields

    m = re.match(r"[A-Za-z]+", code)
    prefix = m.group(0).upper() if m else "SCB"
    new_no = allocate_bill_number(conn, prefix, bill_date=(str(when or "")[:10] or None))
    if not new_no or new_no == code:
        return None
    has_flags = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='of_flags'").fetchone()
    flag = conn.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone() if has_flags else None
    if has_flags:
        conn.execute("UPDATE of_flags SET v='0' WHERE k='capture'")
    try:
        conn.execute("UPDATE sales SET bill_no=? WHERE id=?", (new_no, local_id))
        patch_sale_fy_fields(conn.cursor(), local_id, new_no, str(when or "")[:10] or None)
        ret_cols = {str(c[1]) for c in conn.execute("PRAGMA table_info(sales_returns)")}
        if "bill_no" in ret_cols:
            conn.execute("UPDATE sales_returns SET bill_no=? WHERE sale_id=?", (new_no, local_id))
    finally:
        if has_flags:
            conn.execute("UPDATE of_flags SET v=? WHERE k='capture'", (flag[0] if flag else "1",))
    log.warning("offline-first: bill %s here was moved to %s (a bill from another device has the number)",
                display_sales_bill_no(code), display_sales_bill_no(new_no))
    moved = {"sale_id": local_id, "from": display_sales_bill_no(code), "to": display_sales_bill_no(new_no),
             "at": _now(), "why": "pulled"}
    _note_renumbered(conn, moved)
    return moved


_RETURN_PARTY = {"sales_returns": ("sales_return_items", "customer_id"),
                 "purchase_returns": ("purchase_return_items", "supplier_id")}


def _keep_deleted(conn: sqlite3.Connection, seq: int, refresh: set) -> Optional[dict]:
    """The server took this return but holds it DELETED (its bill was deleted on another
    device, or the return itself was): marked deleted here too, as a pulled delete would, with
    capture off (the server has it already). Its stock is set from the server's figure (it put
    the return's stock back), so the medicines go to ``refresh``."""
    row = conn.execute("SELECT collection, local_id FROM of_events WHERE seq=?", (int(seq),)).fetchone()
    if not row or row[0] not in _RETURN_PARTY or row[1] is None:
        return None
    collection, lid = str(row[0]), int(row[1])
    lines_table, party_col = _RETURN_PARTY[collection]
    for (mid,) in conn.execute(f"SELECT DISTINCT medicine_id FROM {lines_table} WHERE return_id=?", (lid,)).fetchall():
        if mid:
            refresh.add(int(mid))
    party = conn.execute(f"SELECT {party_col} FROM {collection} WHERE id=?", (lid,)).fetchone()
    conn.execute("DELETE FROM of_doc_base WHERE collection=? AND local_id=?", (collection, lid))
    conn.execute("UPDATE of_flags SET v='0' WHERE k='capture'")
    try:
        conn.execute(f"UPDATE {collection} SET deleted=1 WHERE id=?", (lid,))
    finally:
        conn.execute("UPDATE of_flags SET v='1' WHERE k='capture'")
    if party and party[0]:
        try:
            if collection == "sales_returns":
                from core.customer_service import recalculate_customer_due

                recalculate_customer_due(conn, int(party[0]), commit=False, sync=False)
            else:
                from core.purchase_service import recalculate_supplier_due

                recalculate_supplier_due(conn, int(party[0]))
        except Exception:
            pass
    try:
        from core.sync_status import note_collection_change

        note_collection_change(collection)
        note_collection_change("medicines")
    except Exception:
        pass
    return {"collection": collection, "id": lid, "action": "kept_deleted"}


def pending_events(conn: sqlite3.Connection, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        "SELECT payload FROM of_events WHERE status='pending' ORDER BY seq LIMIT ?", (limit,),
    ).fetchall()
    return [json.loads(r[0]) for r in rows]


def renumber_pending(conn: sqlite3.Connection, start: int) -> None:
    """The server holds numbers up to start - 1 already (a restored or reset PC): move this
    PC's unsent events after them, in the same order. Call inside the write transaction."""
    rows = conn.execute(
        "SELECT seq, payload FROM of_events WHERE status='pending' ORDER BY seq"
    ).fetchall()
    if not rows:
        return
    # Out of the way first (seq is the primary key), then into place.
    offset = 10 ** 12
    conn.execute("UPDATE of_stock_journal SET event_seq = event_seq + ? WHERE event_seq IN "
                 "(SELECT seq FROM of_events WHERE status='pending')", (offset,))
    conn.execute("UPDATE of_events SET seq = seq + ? WHERE status='pending'", (offset,))
    n = int(start)
    for old_seq, payload in rows:
        ev = json.loads(payload)
        ev["seq"] = n
        conn.execute("UPDATE of_events SET seq=?, payload=? WHERE seq=?", (n, json.dumps(ev, default=str), old_seq + offset))
        conn.execute("UPDATE of_stock_journal SET event_seq=? WHERE event_seq=?", (n, old_seq + offset))
        n += 1


def apply_push_answer(conn: sqlite3.Connection, answer: dict) -> dict:
    """Record the server's answer to a push. Returns {'refresh_medicines': set, 'renumber_from': n|None}."""
    out = {"refresh_medicines": set(), "renumber_from": None, "seq_conflict": False, "kept_deleted": []}
    for r in answer.get("results") or []:
        seq = int(r.get("seq") or 0)
        outcome = str(r.get("outcome") or "")
        if outcome == "seq_conflict":
            out["seq_conflict"] = True
            continue
        if outcome not in ("applied", "flagged", "quarantined", "duplicate", "duplicate_uuid"):
            continue
        stored = r.get("stored_outcome") if outcome == "duplicate" else None
        conn.execute(
            "UPDATE of_events SET status='sent', outcome=?, flag_code=?, flag_detail=?, acked_at=? WHERE seq=?",
            (stored or outcome, r.get("flag_code"), r.get("flag_detail"), _now(), seq),
        )
        if (stored or outcome) in ("applied", "flagged", "duplicate_uuid"):
            _note_server_copy(conn, seq)
        if (stored or outcome) in ("applied", "flagged"):
            moved = _adopt_server_bill_no(conn, seq, r.get("result"))
            if moved:
                out.setdefault("renumbered", []).append(moved)
        # The server put stock straight for a clash (another device's copy replaced, a return of
        # a deleted bill): this PC's figure for those medicines is taken from the server again.
        for fix in r.get("stock_fix") or []:
            try:
                out["refresh_medicines"].add(int(fix.get("medicine_id") or 0))
            except (TypeError, ValueError, AttributeError):
                pass
        out["refresh_medicines"].discard(0)
        if r.get("kept_deleted"):
            out["kept_deleted"].append(_keep_deleted(conn, seq, out["refresh_medicines"]))
        if outcome in ("duplicate", "duplicate_uuid"):
            for (mid,) in conn.execute(
                "SELECT DISTINCT medicine_id FROM of_stock_journal WHERE event_seq=?", (seq,)
            ).fetchall():
                out["refresh_medicines"].add(int(mid))
    last = answer.get("last_seq")
    if last is not None:
        meta_set(conn, "server_last_seq", int(last))
    missing = answer.get("missing_from")
    if missing is not None:
        out["renumber_from"] = int(missing)
    elif out["seq_conflict"] and last is not None:
        out["renumber_from"] = int(last) + 1
    return out


def pending_stock_by_medicine(conn: sqlite3.Connection) -> dict[int, int]:
    """Stock movements of this PC the server does not have yet, per medicine."""
    rows = conn.execute(
        "SELECT medicine_id, SUM(delta) FROM of_stock_journal "
        "WHERE event_seq IS NULL OR event_seq IN (SELECT seq FROM of_events WHERE status='pending') "
        "GROUP BY medicine_id"
    ).fetchall()
    out = {int(m): int(d or 0) for m, d in rows}
    # A Main PC on the LAN: what its counters handed over and the server does not have yet is
    # in this copy's stock too (core/lan/bridge.py).
    try:
        from core.lan.bridge import pending_relay_stock

        for mid, delta in pending_relay_stock(conn).items():
            out[mid] = out.get(mid, 0) + delta
    except Exception:
        pass
    return out


# Flags the shop has nothing to look at: a customer / supplier whose record two PCs sent at
# about the same time only because each one's bill moved the party's due -- the server works
# the due out again from the bills (its dues cascade), so neither copy is lost -- and a
# delete of something the server never had. Counted, "Sync: N to check" stayed up for good
# on any shop with two PCs billing the same party (offline-first audit, 23 Oct 2026).
_NOTHING_TO_CHECK = (
    "(collection IN ('customers','suppliers') AND COALESCE(flag_code,'') = 'concurrent_edit')"
    " OR COALESCE(flag_code,'') = 'delete_missing'"
)


def counts(conn: sqlite3.Connection) -> dict:
    """For the status line: what is waiting, what was flagged."""
    row = conn.execute(
        "SELECT "
        " (SELECT COUNT(*) FROM of_dirty),"
        " (SELECT COUNT(*) FROM of_events WHERE status='pending'),"
        " (SELECT COUNT(*) FROM of_stock_journal WHERE event_seq IS NULL),"
        " (SELECT COUNT(*) FROM of_events WHERE status='sent' AND outcome IN ('flagged','quarantined')"
        f"  AND NOT ({_NOTHING_TO_CHECK}))"
    ).fetchone()
    return {"noted": int(row[0]), "waiting": int(row[1]), "stock_moves_waiting": int(row[2]),
            "flagged": int(row[3])}
