"""Bookkeeping tables and change-capture triggers in the local store database.

Every synced table gets AFTER INSERT / UPDATE / DELETE triggers that note the changed record in
``of_dirty``; line tables note their parent document. ``medicines`` notes stock movements in
``of_stock_journal`` (the delta, whatever code path moved it) and notes the record itself only
when something other than stock changed. Capture is switched off (``of_flags.capture = '0'``)
while the PC writes changes it pulled from the server, so other devices' work is never sent
back as this PC's own.
"""
from __future__ import annotations

import re
import sqlite3

# collection -> local table (they share names on the PC)
COLLECTIONS = (
    "customers",
    "suppliers",
    "doctors",
    "medicines",
    "general_products",
    "sales",
    "purchases",
    "customer_payments",
    "supplier_payments",
    "sales_returns",
    "purchase_returns",
    "stock_disposals",
    "pending_orders",
    "racks",
    "sections",
    "boxes",
    # The cash register (core/cash_register.py): the opening / counted cash of a day and the
    # typed expense lines. The bills' own cash is never stored twice.
    "cash_days",
    "cash_expenses",
)

# line table -> (parent collection, parent id column)
LINE_TABLES = {
    "sales_items": ("sales", "sale_id"),
    "purchase_items": ("purchases", "purchase_id"),
    "sales_return_items": ("sales_returns", "return_id"),
    "purchase_return_items": ("purchase_returns", "return_id"),
}

# Settings rows that belong to the shop (all devices), not to one PC.
# ws_margin_*: the wholesale rate margins (core/wholesale_mode.py). business_mode is the retired
# same-store switch (wholesale is a separate store now); still carried, read by nothing.
# profile_bank_*: the shop's bank details (core/pharmacy_profile_io.BANK_KV) -- the server's
# profile has no columns for them, so they travel as settings rows.
# profile_bill_*: the bill heading, Tax Invoice or Bill of Supply (core/bill_heading.py).
# low_stock_* / near_expiry_*: the alert thresholds, one per medicine type (core/shop_alert_settings.py).
SHOP_WIDE_SETTING_PREFIXES = (
    "regular_meds:", "customer_gst:", "gst_filed:", "ws_margin_", "profile_bank_",
    "profile_bill_", "low_stock_", "near_expiry_",
)
# doctor_margin_rules: the Doctor Margin Report's rules (core/doctor_margin_rules.py);
# doctor_margin_rules_recalc: the periods recalculated, so the server's report follows them.
# bill_logo_image / bill_signature_image / home_banner_image: the shop's pictures as data: URIs
# (core/store_images.py) -- Online they travel through the same settings rows; offline-first
# they go up and come down with every other shop-wide row (25 Oct 2026).
# app_login: the store's App Login, a salted hash, never the password (core/login_prefs.py) --
# the same username and password on every PC of the store, checked with no internet (25 Oct 2026).
# customer_due_min_amount / customer_due_min_days / reorder_default_qty: the Alerts screen's due
# filter and the reorder default -- the same on every PC and the phone (core/shop_alert_settings.py).
# page_summary_prefs: what each page's summary shows, one row for the shop (core/page_summary_prefs.py).
# doctor_margin_reports: the Doctor Margin Report's saved reports (core/doctor_margin_saved.py).
# Villages are NOT here: they already travel shop-wide in the dropdowns singleton.
SHOP_WIDE_SETTING_NAMES = ("billing_layout_prefs", "business_mode", "doctor_margin_rules",
                           "doctor_margin_rules_recalc", "doctor_margin_reports",
                           "bill_logo_image", "bill_signature_image", "home_banner_image",
                           "app_login",
                           "customer_due_min_amount", "customer_due_min_days", "reorder_default_qty",
                           "page_summary_prefs")
# The settings triggers carry the list above in their WHEN; a longer list is a new version.
# v10 (25 Oct 2026): the alert thresholds and the reorder default. A PC on v9 drops its v9
# triggers and makes the v10 ones when the store opens; nothing already there is noted again --
# the rows go up the next time they are saved on any device.
# v11 (25 Oct 2026): page_summary_prefs, what each page's summary shows. Same upgrade as v10.
# v12 (3 Nov 2026): doctor_margin_reports, the Doctor Margin Report's saved reports. Same upgrade.
_SETTINGS_TRIGGER_VERSION = "v12"
_RETIRED_SETTINGS_TRIGGERS = (
    "of_insert_settings", "of_update_settings", "of_insert_settings_v2", "of_update_settings_v2",
    "of_insert_settings_v3", "of_update_settings_v3",
    "of_insert_settings_v4", "of_update_settings_v4",
    "of_insert_settings_v5", "of_update_settings_v5",
    "of_insert_settings_v6", "of_update_settings_v6",
    "of_insert_settings_v7", "of_update_settings_v7",
    "of_insert_settings_v8", "of_update_settings_v8",
    "of_insert_settings_v9", "of_update_settings_v9",
    "of_insert_settings_v10", "of_update_settings_v10",
    "of_insert_settings_v11", "of_update_settings_v11",
)

# Medicine columns whose change is bookkeeping or stock, not an edit of the medicine itself.
_MEDICINE_NOT_AN_EDIT = {
    "stock_qty", "updated_at", "version", "sync_status", "synced_at", "device_id", "sync_state",
}

_BOOKKEEPING = {"updated_at", "version", "sync_status", "synced_at", "device_id", "sync_state"}

# Bills and parties: the figures a payment, a return or another bill of the party moves --
# the server's dues cascade (server-live partyDueCascade.js) works out the same fields from
# the bills and sends them back. A change of only these is not an edit of the record.
#
# Sending the whole bill for them was a lost edit (offline-first audit, 23 Oct 2026): a receipt
# on PC A re-cleared A's copy of a bill and sent that copy -- old lines and all -- while PC B
# had just edited the bill: B's edit was replaced on the server and on both PCs, and the bill
# no longer matched the stock B had put back. A party's phone edited on one PC was replaced
# the same way by the other PC's next bill for that party.
_NOT_AN_EDIT = {
    "medicines": _MEDICINE_NOT_AN_EDIT,
    "sales": _BOOKKEEPING | {"total_due", "due_amount", "account_cleared", "bill_cleared"},
    "purchases": _BOOKKEEPING | {"due_amount", "due", "total_due", "bill_cleared", "account_cleared"},
    "customers": _BOOKKEEPING | {"total_due", "total_credit", "last_updated"},
    "suppliers": _BOOKKEEPING | {"total_due", "total_credit"},
}

_TABLES = """
CREATE TABLE IF NOT EXISTS of_meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS of_flags (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS of_dirty (
    collection TEXT NOT NULL,
    local_id   INTEGER NOT NULL,
    op         TEXT NOT NULL,
    at         TEXT NOT NULL,
    PRIMARY KEY (collection, local_id)
);
CREATE TABLE IF NOT EXISTS of_stock_journal (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_id INTEGER NOT NULL,
    delta       INTEGER NOT NULL,
    at          TEXT NOT NULL,
    event_seq   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_of_journal_open ON of_stock_journal (event_seq, medicine_id);
CREATE TABLE IF NOT EXISTS of_events (
    seq          INTEGER PRIMARY KEY,
    event_uuid   TEXT NOT NULL UNIQUE,
    collection   TEXT NOT NULL,
    op           TEXT NOT NULL,
    local_id     INTEGER,
    base_version INTEGER,
    payload      TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',
    outcome      TEXT,
    flag_code    TEXT,
    flag_detail  TEXT,
    acked_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_of_events_status ON of_events (status, seq);
CREATE TABLE IF NOT EXISTS of_versions (
    collection TEXT NOT NULL,
    local_id   INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    PRIMARY KEY (collection, local_id)
);
CREATE TABLE IF NOT EXISTS of_id_counters (tbl TEXT PRIMARY KEY, next_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS of_number_blocks (
    kind          TEXT NOT NULL,
    fy_start_year INTEGER NOT NULL,
    from_serial   INTEGER NOT NULL,
    to_serial     INTEGER NOT NULL,
    next_serial   INTEGER NOT NULL,
    PRIMARY KEY (kind, fy_start_year, from_serial)
);
CREATE TABLE IF NOT EXISTS of_doc_counters (prefix TEXT PRIMARY KEY, next_no INTEGER NOT NULL);
-- The server's last copy of a bill as this PC knows it (core/offline_first/deleted_ahead.py).
CREATE TABLE IF NOT EXISTS of_doc_base (
    collection TEXT NOT NULL,
    local_id   INTEGER NOT NULL,
    body       TEXT NOT NULL,
    PRIMARY KEY (collection, local_id)
);
INSERT OR IGNORE INTO of_flags (k, v) VALUES ('capture', '1');
"""

_CAPTURE_ON = "(SELECT v FROM of_flags WHERE k='capture')='1'"
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"


def _mark(collection: str, id_expr: str, op: str) -> str:
    return (
        f"INSERT INTO of_dirty (collection, local_id, op, at) VALUES ('{collection}', {id_expr}, '{op}', {_NOW}) "
        f"ON CONFLICT(collection, local_id) DO UPDATE SET op=excluded.op, at=excluded.at;"
    )


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone())


def _edit_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """The columns whose change is an edit of the record (see _NOT_AN_EDIT)."""
    skip = _NOT_AN_EDIT.get(table, set())
    return [c for c in _columns(conn, table) if c not in skip and c != "id"]


def trigger_sql(conn: sqlite3.Connection) -> list[str]:
    """CREATE TRIGGER statements for the tables this store database has."""
    out: list[str] = []
    for table in COLLECTIONS:
        if not _table_exists(conn, table):
            continue
        if table == "medicines":
            cols = [c for c in _columns(conn, table) if c not in _MEDICINE_NOT_AN_EDIT and c != "id"]
            changed = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in cols) or "0"
            out += [
                f"CREATE TRIGGER IF NOT EXISTS of_ins_{table} AFTER INSERT ON {table} "
                f"WHEN {_CAPTURE_ON} BEGIN {_mark(table, 'NEW.id', 'upsert')} "
                f"INSERT INTO of_stock_journal (medicine_id, delta, at) "
                f"SELECT NEW.id, CAST(COALESCE(NEW.stock_qty,0) AS INTEGER), {_NOW} "
                f"WHERE COALESCE(NEW.stock_qty,0) <> 0; END;",
                f"CREATE TRIGGER IF NOT EXISTS of_upd_{table} AFTER UPDATE ON {table} "
                f"WHEN {_CAPTURE_ON} AND ({changed}) BEGIN {_mark(table, 'NEW.id', 'upsert')} END;",
                f"CREATE TRIGGER IF NOT EXISTS of_stock_{table} AFTER UPDATE OF stock_qty ON {table} "
                f"WHEN {_CAPTURE_ON} AND COALESCE(NEW.stock_qty,0) <> COALESCE(OLD.stock_qty,0) BEGIN "
                f"INSERT INTO of_stock_journal (medicine_id, delta, at) VALUES "
                f"(NEW.id, CAST(COALESCE(NEW.stock_qty,0) - COALESCE(OLD.stock_qty,0) AS INTEGER), {_NOW}); END;",
                f"CREATE TRIGGER IF NOT EXISTS of_del_{table} AFTER DELETE ON {table} "
                f"WHEN {_CAPTURE_ON} BEGIN {_mark(table, 'OLD.id', 'delete')} END;",
            ]
            continue
        edit_when = ""
        if table in _NOT_AN_EDIT:
            cols = _edit_columns(conn, table)
            edit_when = " AND (" + (" OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in cols) or "0") + ")"
        out += [
            f"CREATE TRIGGER IF NOT EXISTS of_ins_{table} AFTER INSERT ON {table} "
            f"WHEN {_CAPTURE_ON} BEGIN {_mark(table, 'NEW.id', 'upsert')} END;",
            f"CREATE TRIGGER IF NOT EXISTS of_upd_{table} AFTER UPDATE ON {table} "
            f"WHEN {_CAPTURE_ON}{edit_when} BEGIN {_mark(table, 'NEW.id', 'upsert')} END;",
            f"CREATE TRIGGER IF NOT EXISTS of_del_{table} AFTER DELETE ON {table} "
            f"WHEN {_CAPTURE_ON} BEGIN {_mark(table, 'OLD.id', 'delete')} END;",
        ]
    for line, (parent, col) in LINE_TABLES.items():
        if not _table_exists(conn, line):
            continue
        out += [
            f"CREATE TRIGGER IF NOT EXISTS of_ins_{line} AFTER INSERT ON {line} "
            f"WHEN {_CAPTURE_ON} AND NEW.{col} IS NOT NULL BEGIN {_mark(parent, f'NEW.{col}', 'upsert')} END;",
            f"CREATE TRIGGER IF NOT EXISTS of_upd_{line} AFTER UPDATE ON {line} "
            f"WHEN {_CAPTURE_ON} AND NEW.{col} IS NOT NULL BEGIN {_mark(parent, f'NEW.{col}', 'upsert')} END;",
            f"CREATE TRIGGER IF NOT EXISTS of_del_{line} AFTER DELETE ON {line} "
            f"WHEN {_CAPTURE_ON} AND OLD.{col} IS NOT NULL BEGIN {_mark(parent, f'OLD.{col}', 'upsert')} END;",
        ]
    if _table_exists(conn, "pharmacy_profile"):
        for ev in ("INSERT", "UPDATE"):
            out.append(
                f"CREATE TRIGGER IF NOT EXISTS of_{ev.lower()}_pharmacy_profile AFTER {ev} ON pharmacy_profile "
                f"WHEN {_CAPTURE_ON} BEGIN {_mark('pharmacy_profile', '0', 'upsert')} END;"
            )
    if _table_exists(conn, "settings"):
        # Shop-wide keys only (the same ones store_kv_carry moves between modes). The table
        # also holds this PC's own one-time migration markers, which must never reach
        # another device -- it would skip its own migration.
        shop_wide = " OR ".join(
            [f"NEW.name LIKE '{p}%'" for p in SHOP_WIDE_SETTING_PREFIXES]
            + [f"NEW.name = '{n}'" for n in SHOP_WIDE_SETTING_NAMES]
        )
        for ev in ("INSERT", "UPDATE"):
            out.append(
                f"CREATE TRIGGER IF NOT EXISTS of_{ev.lower()}_settings_{_SETTINGS_TRIGGER_VERSION} "
                f"AFTER {ev} ON settings "
                f"WHEN {_CAPTURE_ON} AND ({shop_wide}) BEGIN {_mark('settings', 'NEW.id', 'upsert')} END;"
            )
    return out


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create the bookkeeping tables and triggers (idempotent)."""
    conn.executescript(_TABLES)
    # Columns a newer build reads and writes (wholesale) exist before the triggers name them.
    try:
        from core.wholesale_schema import ensure_wholesale_columns

        ensure_wholesale_columns(conn)
    except Exception:
        pass
    # The cash register's tables exist before the triggers name them (an older store file).
    try:
        from core.cash_register import ensure_tables as ensure_cash_tables

        ensure_cash_tables(conn)
    except Exception:
        pass
    # Retired triggers (replaced by a narrower / wider version).
    for old in _RETIRED_SETTINGS_TRIGGERS:
        conn.execute(f"DROP TRIGGER IF EXISTS {old}")
    _drop_stale_update_triggers(conn)
    for stmt in trigger_sql(conn):
        conn.execute(stmt)
    conn.commit()


def _drop_stale_update_triggers(conn: sqlite3.Connection) -> None:
    """An update trigger that lists the columns counting as an edit (medicines, bills,
    parties) names them when it is made. A column added later (rate_a, rate_b, ... for
    wholesale) is not in it, so changing only that column would never reach the server; and a
    trigger from before a table got its list notes every update. Such a trigger is dropped
    and made again."""
    for table in _NOT_AN_EDIT:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (f"of_upd_{table}",)
        ).fetchone()
        if not row or not _table_exists(conn, table):
            continue
        sql = str(row[0] or "")
        if any(not re.search(rf"\bNEW\.{re.escape(c)}\b", sql) for c in _edit_columns(conn, table)):
            conn.execute(f"DROP TRIGGER IF EXISTS of_upd_{table}")


def drop_triggers(conn: sqlite3.Connection) -> None:
    """Remove the capture triggers (leaving offline-first)."""
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'of\\_%' ESCAPE '\\'"
    ).fetchall()]
    for n in names:
        conn.execute(f"DROP TRIGGER IF EXISTS {n}")
    conn.commit()


def unsent_work(conn: sqlite3.Connection) -> int:
    """How many changes on this file have not reached the server (0 when the file was never
    on offline-first)."""
    if not _table_exists(conn, "of_dirty"):
        return 0
    n = conn.execute("SELECT COUNT(*) FROM of_dirty").fetchone()[0]
    n += conn.execute("SELECT COUNT(*) FROM of_events WHERE status='pending'").fetchone()[0]
    n += conn.execute("SELECT COUNT(*) FROM of_stock_journal WHERE event_seq IS NULL").fetchone()[0]
    return int(n or 0)


def unsent_work_in_other_stores(open_store_key: str) -> list[tuple[str, int]]:
    """(store name, changes not sent) for every OTHER store on this PC whose file still holds
    offline-first work. Only the open store's worker sends: bills made in the wholesale store
    stay in its file after the switch to retail, and leaving offline-first then left them on
    this PC for good (an Online PC never reads that file) (Nov 2026)."""
    import os

    from core.store_manager import get_store_db_path, list_stores

    out: list[tuple[str, int]] = []
    for s in list_stores():
        key = str(s.get("store_key") or "")
        if not key or key == str(open_store_key or ""):
            continue
        path = get_store_db_path(key)
        if not path or not os.path.isfile(path):
            continue
        try:
            c = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True, timeout=5)
        except sqlite3.Error:
            continue
        try:
            n = unsent_work(c)
        except sqlite3.Error:
            n = 0
        finally:
            c.close()
        if n:
            out.append((str(s.get("display_name") or key), n))
    return out


# Tables whose sync_status the other modes read to find work that never reached the server.
_SYNC_STATUS_TABLES = ("sales", "purchases", "sales_returns", "purchase_returns", "customer_payments",
                       "supplier_payments", "medicines", "customers", "suppliers")


def clear_bookkeeping(conn: sqlite3.Connection) -> None:
    """Leaving offline-first (or switching to it again on a file that was on it before), with
    nothing unsent: the triggers go, so another mode does not note changes nobody will send,
    and the notes, events, journal and registration are cleared, so a later switch-over starts
    clean (an old journal row would be added to the server's stock a second time). Records
    are marked synced: everything on this file is on the server, and the other modes would
    otherwise treat offline-first's own records as work still to upload.

    Refuses while anything is unsent."""
    left = unsent_work(conn)
    if left:
        raise RuntimeError(f"{left} change(s) on this PC have not reached the server yet")
    drop_triggers(conn)
    for table in ("of_dirty", "of_stock_journal", "of_events", "of_versions", "of_id_counters",
                  "of_number_blocks", "of_doc_counters", "of_doc_base", "of_meta"):
        if _table_exists(conn, table):
            conn.execute(f"DELETE FROM {table}")
    if _table_exists(conn, "of_flags"):
        conn.execute("UPDATE of_flags SET v='1' WHERE k='capture'")
    for table in _SYNC_STATUS_TABLES:
        if _table_exists(conn, table) and "sync_status" in _columns(conn, table):
            conn.execute(
                f"UPDATE {table} SET sync_status='synced' WHERE COALESCE(sync_status,'synced') <> 'synced'"
            )
    conn.commit()


_BOOKKEEPING_TABLES = ("of_dirty", "of_stock_journal", "of_events", "of_versions", "of_id_counters",
                       "of_number_blocks", "of_doc_counters", "of_meta")


def forget_bookkeeping(conn: sqlite3.Connection) -> int:
    """A backup file restored on a PC that is NOT on offline-first (the restore is refused on
    one that is): the file's triggers, notes, events, number blocks and registration belong to
    the PC and the moment the backup was taken, not to this PC now.

    Left in place, the triggers went on noting every sale of the Offline till into notes no
    worker would ever send, and the file stayed "registered" with the other PC's device number
    and its unsent work -- so turning offline-first on later was refused for good ("N change(s)
    made on this PC in offline-first have not reached the server") over work that was never
    this PC's. The records themselves stay exactly as backed up (sync_status untouched: what
    the other modes upload is decided by them). Returns how many notes / events were dropped."""
    if not _table_exists(conn, "of_meta") and not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name LIKE 'of\\_%' ESCAPE '\\' LIMIT 1"
    ).fetchone():
        return 0
    dropped = unsent_work(conn)
    drop_triggers(conn)
    for table in _BOOKKEEPING_TABLES:
        if _table_exists(conn, table):
            conn.execute(f"DELETE FROM {table}")
    if _table_exists(conn, "of_flags"):
        conn.execute("UPDATE of_flags SET v='1' WHERE k='capture'")
    conn.commit()
    return dropped


class capture_paused:
    """Context manager: write pulled changes without noting them as this PC's own."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("UPDATE of_flags SET v='0' WHERE k='capture'")
        return self

    def __exit__(self, *exc):
        self.conn.execute("UPDATE of_flags SET v='1' WHERE k='capture'")
        return False


def meta_get(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT v FROM of_meta WHERE k=?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT INTO of_meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        (key, None if value is None else str(value)),
    )
