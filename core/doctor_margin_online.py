"""The Doctor reports (core/doctor_margin_saved.py) on an Online store (owner, 4 Nov 2026).

An Online PC keeps the store's bills on the server, so every Doctor Margin mode on the PC had
nothing to read: no bills, no medicines, no doctors. The server hands over the period's doctor
bills with what the report reads of them (GET /api/store/reports/doctor-margin/books, ids are
this PC's ids) and the New report box's lists (.../options). The rows go into a SQLite in
memory with the columns the Offline report reads, and the very same report runs over it -- one
calculation, the same figures Online and Offline.

A period is read once and kept 60 seconds, so changing the doctor, the report or the view on
the screen does not fetch it again.
"""
from __future__ import annotations

import sqlite3
import threading
import time
import urllib.parse
from typing import Any

KEEP_SECONDS = 60.0

_lock = threading.Lock()
_cache: dict[tuple[str, str, str], tuple[float, sqlite3.Connection]] = {}

_SCHEMA = """
CREATE TABLE sales (id INTEGER PRIMARY KEY, bill_no TEXT, bill_date TEXT, customer_name TEXT,
                    customer_id INTEGER, doctor_name TEXT, total_amount REAL,
                    deleted INTEGER DEFAULT 0, is_autosave INTEGER DEFAULT 0);
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE sales_items (id INTEGER PRIMARY KEY, sale_id INTEGER, medicine_id INTEGER, qty REAL,
                          cost_price REAL, rate REAL, amount REAL, item_discount REAL);
CREATE TABLE medicines (id INTEGER PRIMARY KEY, name TEXT, type TEXT, batch_no TEXT, unit TEXT,
                        mrp REAL, rate REAL, deleted INTEGER DEFAULT 0);
CREATE TABLE sales_returns (id INTEGER PRIMARY KEY, sale_id INTEGER, deleted INTEGER DEFAULT 0);
CREATE TABLE sales_return_items (id INTEGER PRIMARY KEY, return_id INTEGER, medicine_id INTEGER, qty REAL);
CREATE TABLE purchases (id INTEGER PRIMARY KEY, deleted INTEGER DEFAULT 0, is_autosave INTEGER DEFAULT 0);
CREATE TABLE purchase_items (id INTEGER PRIMARY KEY, purchase_id INTEGER, medicine_id INTEGER, qty REAL,
                             free_qty REAL, rate REAL, type TEXT);
CREATE INDEX si_sale ON sales_items(sale_id);
CREATE INDEX pi_med ON purchase_items(medicine_id);
"""


def _get(path: str, timeout: float = 120.0) -> Any:
    from core import server_api as api
    from core.server_live import _token

    res = api._request("GET", path, token=_token(), timeout=timeout)
    if not isinstance(res, dict) or not res.get("ok"):
        msg = res.get("error") if isinstance(res, dict) else ""
        raise RuntimeError(msg or "Server varun Doctor Margin chi mahiti ali nahi.")
    return res.get("data") or {}


def _store_key() -> str:
    try:
        from core import store_manager

        return str(store_manager.get_active_db_path() or "")
    except Exception:
        return ""


def books_to_sqlite(data: dict[str, Any]) -> sqlite3.Connection:
    """The server's books as a SQLite the Offline report reads unchanged."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript(_SCHEMA)

    def f(v: Any) -> float:
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    conn.executemany(
        "INSERT OR REPLACE INTO sales (id, bill_no, bill_date, customer_name, customer_id, doctor_name, total_amount) "
        "VALUES (?,?,?,?,?,?,?)",
        [(int(s["id"]), str(s.get("bill_no") or ""), str(s.get("bill_date") or "")[:10],
          str(s.get("customer_name") or ""), s.get("customer_id"), str(s.get("doctor_name") or ""),
          f(s.get("total_amount"))) for s in data.get("sales") or []],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO customers (id, name) VALUES (?,?)",
        [(int(c["id"]), str(c.get("name") or "")) for c in data.get("customers") or []],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO sales_items (id, sale_id, medicine_id, qty, cost_price, rate, amount, item_discount) "
        "VALUES (?,?,?,?,?,?,?,?)",
        [(int(i["id"]), int(i.get("sale_id") or 0), int(i.get("medicine_id") or 0), f(i.get("qty")),
          f(i.get("cost_price")), f(i.get("rate")), f(i.get("amount")), f(i.get("item_discount")))
         for i in data.get("sales_items") or []],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO medicines (id, name, type, batch_no, unit, mrp, rate, deleted) VALUES (?,?,?,?,?,?,?,?)",
        [(int(m["id"]), str(m.get("name") or ""), str(m.get("type") or ""), str(m.get("batch_no") or ""),
          str(m.get("unit") or "1"), f(m.get("mrp")), f(m.get("rate")), 1 if m.get("deleted") else 0)
         for m in data.get("medicines") or []],
    )
    for n, r in enumerate(data.get("returns") or [], start=1):
        conn.execute("INSERT INTO sales_returns (id, sale_id) VALUES (?,?)", (n, int(r.get("sale_id") or 0)))
        conn.execute("INSERT INTO sales_return_items (id, return_id, medicine_id, qty) VALUES (?,?,?,?)",
                     (n, n, int(r.get("medicine_id") or 0), f(r.get("qty"))))
    # One live purchase holds every line: the report only asks that a line's purchase is live.
    conn.execute("INSERT INTO purchases (id) VALUES (1)")
    conn.executemany(
        "INSERT OR REPLACE INTO purchase_items (id, purchase_id, medicine_id, qty, free_qty, rate, type) "
        "VALUES (?,?,?,?,?,?,?)",
        [(int(p["id"]), 1, int(p.get("medicine_id") or 0), f(p.get("qty")), f(p.get("free_qty")), f(p.get("rate")),
          str(p.get("type") or "")) for p in data.get("purchase_items") or []],
    )
    conn.commit()
    return conn


def books_conn(from_date: str, to_date: str) -> sqlite3.Connection:
    """The period's books from the server, as a SQLite (kept KEEP_SECONDS)."""
    key = (_store_key(), str(from_date), str(to_date))
    now = time.monotonic()
    with _lock:
        for k in [k for k, (t, _c) in _cache.items() if now - t > KEEP_SECONDS]:
            _cache.pop(k, None)
        hit = _cache.get(key)
        if hit:
            return hit[1]
    q = urllib.parse.urlencode({"from": from_date, "to": to_date})
    conn = books_to_sqlite(_get(f"/api/store/reports/doctor-margin/books?{q}"))
    with _lock:
        _cache[key] = (time.monotonic(), conn)
    return conn


def forget() -> None:
    """Drop the kept periods (a report saved, a bill changed elsewhere)."""
    with _lock:
        _cache.clear()


def options() -> dict[str, Any]:
    """The New report box's lists, as core.doctor_margin_report.report_options gives them."""
    from core.doctor_margin import _u16

    data = _get("/api/store/reports/doctor-margin/options", timeout=60.0)
    doctors = sorted({str(d).strip() for d in data.get("doctors") or [] if str(d).strip()}, key=_u16)
    # The PC's medicine types first, then the ones the store's medicines use (as Offline).
    try:
        from core.layout_config import get_med_types

        configured = [str(t).strip() for t in get_med_types()]
    except Exception:
        configured = []
    in_use = sorted((str(t).strip() for t in data.get("types") or []), key=lambda t: t.lower())
    types: list[str] = []
    seen: set[str] = set()
    for t in configured + in_use:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            types.append(t)
    return {
        "doctors": doctors,
        "types": types,
        "medicines": [{"name": str(m.get("name") or ""), "type": str(m.get("type") or "")}
                      for m in data.get("medicines") or [] if str(m.get("name") or "").strip()],
    }


def products(med_type: str = "", find: str = "") -> dict[str, Any]:
    """A medicine's batches for the pick list (the server's rules pick list, the same shape)."""
    q = urllib.parse.urlencode({"type": med_type or "", "find": find or ""})
    data = _get(f"/api/store/reports/doctor-margin/products?{q}", timeout=60.0)
    return {"ok": True, "type": med_type, "products": list(data.get("products") or [])}
