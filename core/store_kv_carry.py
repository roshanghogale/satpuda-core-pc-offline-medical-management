"""The per-customer settings a mode switch must carry: regular medicines and GSTINs.

Both are kept as store settings -- ``regular_meds:<id>`` and ``customer_gst:<id>`` -- in
the store's own ``settings`` table Offline and the server's key-value settings Online.
The switch carried the bills, medicines and customers but not these: going Offline the
server's lists stayed on the server (download_store_for_offline pulls with
replace_local, which leaves settings alone), and going Online a list made Offline was
never sent -- either way the shop's lists vanished the moment the mode changed
(3 Oct 2026). These two calls move them with the rest of the store.
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

# ws_margin_*: the wholesale rate margins (core/wholesale_mode.py). business_mode is the retired
# same-store switch (wholesale is a separate store now); still carried, read by nothing.
# profile_bank_*: the shop's bank details (core/pharmacy_profile_io.BANK_KV).
# profile_bill_*: the bill heading, Tax Invoice or Bill of Supply (core/bill_heading.py).
# doctor_margin_rules: the Doctor Margin Report's rules (core/doctor_margin_rules.py).
# doctor_margin_reports: its saved reports (core/doctor_margin_saved.py).
# app_login: the store's App Login, a salted hash (core/login_prefs.py).
# low_stock_* / near_expiry_* / customer_due_min_* / reorder_default_qty: the alert thresholds and
# the reorder default (core/shop_alert_settings.py).
# page_summary_prefs: what each page's summary shows (core/page_summary_prefs.py).
PREFIXES = ("regular_meds:", "customer_gst:", "gst_filed:", "business_mode", "ws_margin_",
            "profile_bank_", "profile_bill_", "doctor_margin_rules", "doctor_margin_reports", "app_login",
            "low_stock_", "near_expiry_", "customer_due_min_amount", "customer_due_min_days",
            "reorder_default_qty", "page_summary_prefs")


def _carried(name: str) -> bool:
    return any(str(name or "").startswith(p) for p in PREFIXES)


def pull_to_local(conn) -> int:
    """Server -> this PC's settings table (before working Offline). Returns rows written."""
    from core import server_api as api
    from core.desktop_settings_service import _setting_set
    from core.server_live import _token
    from core.store_images import _kv_rows

    res = api._request("GET", "/api/sync/settings/kv", token=_token(), timeout=60)
    if not isinstance(res, dict) or not res.get("ok"):
        raise RuntimeError("server settings could not be read")
    n = 0
    for row in _kv_rows(res.get("data")):
        name = str(row.get("name") or "")
        if _carried(name) and str(row.get("value") or "").strip():
            _setting_set(conn, name, str(row.get("value")))
            n += 1
    conn.commit()
    return n


def push_from_local(conn) -> int:
    """This PC's settings table -> the server (when its Offline work goes Online). Returns rows sent."""
    from core.desktop_settings_service import _ensure_settings_table
    from core.server_live import push_settings_kv

    _ensure_settings_table(conn)
    n = 0
    where = " OR ".join("name LIKE ?" for _ in PREFIXES)
    for name, value in conn.execute(
        f"SELECT name, value FROM settings WHERE {where}", tuple(p + "%" for p in PREFIXES)
    ).fetchall():
        if _carried(name) and str(value or "").strip():
            push_settings_kv(str(name), str(value))
            n += 1
    return n


def try_pull(conn) -> dict[str, Any]:
    try:
        return {"ok": True, "rows": pull_to_local(conn)}
    except Exception as exc:
        log.warning("carry settings down: %s", exc)
        return {"ok": False, "error": str(exc)}


def try_push(conn) -> dict[str, Any]:
    try:
        return {"ok": True, "rows": push_from_local(conn)}
    except Exception as exc:
        log.warning("carry settings up: %s", exc)
        return {"ok": False, "error": str(exc)}
