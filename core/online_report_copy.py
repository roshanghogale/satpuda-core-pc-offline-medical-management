"""Reports and exports on an Online PC (owner, 4 Nov 2026).

Online mode keeps no store database on the PC: the engine runs on an empty ``:memory:`` shell
and the screens ask the server. Every report worked out from the PC's own books therefore had
nothing to read -- the Doctor Margin reports, Accounts, the wholesale reports, the payment
report, several exports -- and either refused ("reads this PC's own books") or came out empty.

This keeps a READ-ONLY copy of the store's books for those reports, in its own file (never the
store's database, so the Online start-up checks never take it for unsent work):

  * made once, the way "Go Offline" copies a store (online_migrate.download_store_for_offline),
    in the background -- a big shop's copy takes a few minutes;
  * before each report, brought up to date with the changes since (the offline-first pull:
    one small request when nothing changed);
  * read by the very same report code Offline uses: while a report request runs, its thread
    sees this copy as the engine's connection and the PC as Offline (``reading()``).

Nothing is ever written back: the copy has no worker and pushes nothing. Saving (rules, saved
reports, settings) still goes to the server the Online way; the next report pulls it in.
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import time
from typing import Any, Optional

REFRESH_EVERY = 10.0           # seconds between two pulls for back-to-back report requests
READY_KEY = "online_report_copy_ready"

_tls = threading.local()
_lock = threading.Lock()
_pull_lock = threading.Lock()
_state: dict[str, Any] = {"building": None, "progress": "", "error": "", "last_pull": {}}


# ── where it lives ──────────────────────────────────────────────────────────────────────────

def _store_key() -> str:
    try:
        from core.store_manager import get_active_store_key

        return str(get_active_store_key() or "")
    except Exception:
        return ""


def copy_path(store_key: Optional[str] = None) -> str:
    from core.license_manager import _appdata_dir

    key = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in (store_key or _store_key()))
    return os.path.join(_appdata_dir(), "online_report_copy", f"{key or 'store'}.db") if key else ""


def is_ready(path: Optional[str] = None) -> bool:
    path = path or copy_path()
    if not path or not os.path.isfile(path):
        return False
    try:
        c = sqlite3.connect(path, timeout=10)   # the file is there (checked above)
        try:
            return bool(c.execute("SELECT 1 FROM of_meta WHERE k=?", (READY_KEY,)).fetchone())
        finally:
            c.close()
    except sqlite3.Error:
        return False


def status() -> dict[str, Any]:
    with _lock:
        return {"ready": is_ready(), "building": bool(_state["building"]), "progress": _state["progress"],
                "error": _state["error"]}


# ── making it ───────────────────────────────────────────────────────────────────────────────

def _set(**kw: Any) -> None:
    with _lock:
        _state.update(kw)


def _build(store_key: str) -> None:
    from core import online_migrate
    from core.offline_first import client, schema

    path = copy_path(store_key)
    tmp = path + ".part"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for p in (tmp, tmp + "-wal", tmp + "-shm"):
            if os.path.exists(p):
                os.remove(p)
        # The pull carries on from the server's head as it was BEFORE the copy: whatever
        # changes while the copy is written comes in with the first pull (written twice at
        # worst, never missed).
        head = int(client.head_revision())
        res = online_migrate.download_store_for_offline(
            db_path=tmp, preserve_sync_state=True,
            progress_cb=lambda msg, *a, **k: _set(progress=str(msg or "")),
        )
        if not res.get("ok"):
            raise RuntimeError(res.get("error") or "The copy could not be made.")
        conn = sqlite3.connect(tmp, timeout=30)
        try:
            schema.ensure_schema(conn)
            schema.meta_set(conn, "pull_cursor", head)
            try:
                page = client.changes(head, 1)
                schema.meta_set(conn, "wipe_generation", int(page.get("wipe_generation") or 0))
            except Exception:
                pass
            schema.meta_set(conn, READY_KEY, time.strftime("%Y-%m-%dT%H:%M:%S"))
            conn.commit()
        finally:
            conn.close()
        for p in (path, path + "-wal", path + "-shm"):
            if os.path.exists(p):
                os.remove(p)
        os.replace(tmp, path)
        _set(progress="", error="")
    except Exception as exc:
        _set(error=str(exc), progress="")
        print(f"[online-report-copy] {exc}", flush=True)
    finally:
        _set(building=None)


def start(store_key: Optional[str] = None) -> bool:
    """Begin making the copy in the background (once). True when it is already there."""
    key = store_key or _store_key()
    if not key:
        return False
    if is_ready(copy_path(key)):
        return True
    with _lock:
        if _state["building"]:
            return False
        _state.update(building=key, progress="Preparing the report copy…", error="")
    threading.Thread(target=_build, args=(key,), name="online-report-copy", daemon=True).start()
    return False


def forget(store_key: Optional[str] = None) -> None:
    """Remove the copy (a wiped store, another store's data): the next report makes it again."""
    path = copy_path(store_key)
    for p in (path, path + "-wal", path + "-shm"):
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


# ── keeping it up to date ──────────────────────────────────────────────────────────────────

def open_copy(path: Optional[str] = None) -> sqlite3.Connection:
    from core.offline_first.worker import HoldConnection

    conn = sqlite3.connect(path or copy_path(), timeout=30, check_same_thread=False, factory=HoldConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def refresh(*, force: bool = False) -> int:
    """The changes since the copy's cursor, written the way an offline-first PC writes them.
    Returns how many arrived; -1 when the store was wiped (the copy is dropped)."""
    from core.offline_first import client, pull
    from core.offline_first.schema import meta_get

    key = _store_key()
    now = time.monotonic()
    with _lock:
        last = _state["last_pull"].get(key, 0.0)
        if not force and now - last < REFRESH_EVERY:
            return 0
        _state["last_pull"][key] = now
    from core.offline_first.worker import HoldConnection, write_batch

    if not _pull_lock.acquire(timeout=120):
        return 0
    w = sqlite3.connect(copy_path(), timeout=30, check_same_thread=False, factory=HoldConnection,
                        isolation_level=None)
    got = 0
    try:
        w.execute("PRAGMA busy_timeout=30000")
        # Nothing is made in this copy, so nothing is waiting to go up: a row a report touched
        # must not hold back the server's newer copy of it.
        w.execute("DELETE FROM of_dirty")
        w.execute("DELETE FROM of_events WHERE status='pending'")
        w.execute("DELETE FROM of_stock_journal")   # no stock moves of its own either
        for _ in range(50):
            cursor = int(meta_get(w, "pull_cursor", 0) or 0)
            page = client.changes(cursor, 200)
            if int(page.get("wipe_generation") or 0) > int(meta_get(w, "wipe_generation", 0) or 0):
                w.close()
                w = None
                forget()
                start()
                return -1
            changes = page.get("changes") or []
            if not changes:
                break
            touched = pull.touched_medicines(changes)
            try:
                snap = client.stock(sorted(touched)) if touched else {"stock": []}
            except Exception:
                snap = {"stock": []}
            with write_batch(w, capture_paused=True):
                pull.apply_page(w, changes, to_revision=int(page.get("to_revision") or cursor))
                pull.set_stock_from_server(w, snap.get("stock") or [])
            got += len(changes)
            if not page.get("has_more"):
                break
    finally:
        if w is not None:
            w.close()
        _pull_lock.release()
    return got


# ── a report request on the copy ───────────────────────────────────────────────────────────

def active() -> bool:
    """This thread is answering a report from the copy (the PC is really Online)."""
    return getattr(_tls, "conn", None) is not None


def current_conn() -> Optional[sqlite3.Connection]:
    return getattr(_tls, "conn", None)


def mode_override() -> Optional[str]:
    """The sync mode this thread should see (core.sync_prefs): Offline while it reads the copy."""
    return "offline" if active() else None


@contextlib.contextmanager
def reading(conn: sqlite3.Connection):
    prev = getattr(_tls, "conn", None)
    _tls.conn = conn
    try:
        yield conn
    finally:
        _tls.conn = prev


# Requests answered from the copy on an Online PC: the reports worked out from the books and the
# page exports, and Cash & Expenses (whose writes go to the server at once). Saving rules, saved
# reports or a recalculation is not among them.
_GET_PATHS = (
    "/api/reports/doctor-margin/options", "/api/reports/doctor-margin/saved",
    "/api/reports/doctor-margin/rules", "/api/reports/doctor-margin/products",
    "/api/reports/wholesale", "/api/reports/wholesale/parties",
    "/api/export/options",
    "/api/reports/stock-ledger/options",
    # Best-selling products & their suppliers (core/top_selling_report.py).
    "/api/reports/top-selling",
    # Cash & Expenses: the register of a day / a month (core/cash_register.py).
    "/api/cash/day", "/api/cash/range",
)
_POST_PATHS = (
    "/api/reports/doctor-margin", "/api/reports/doctor-margin/export",
    "/api/reports/wholesale", "/api/reports/wholesale/export",
    "/api/export/run", "/api/settings/payments/report",
    "/api/reports/stock-ledger", "/api/reports/stock-ledger/export",
    "/api/accounts/export",
    # Cash & Expenses writes too: made on the copy and sent to the server at once
    # (cash_register.online_write; nothing is kept that the server does not take).
    "/api/cash/opening", "/api/cash/expense", "/api/cash/expense/delete", "/api/cash/close",
    "/api/cash/export",
)


# Requests that have a server way of their own while the copy is being made (Doctor reports read
# the server's books, the report by rules is the server's): they go on without waiting for it.
# The page exports had an Online way already (they ask the server): it serves until the copy is there.
_SOFT = {p for p in _GET_PATHS + _POST_PATHS
         if p.startswith("/api/reports/doctor-margin") or p.startswith("/api/export/")}


def wanted(method: str, path: str) -> bool:
    if method == "GET":
        return path in _GET_PATHS or path.startswith("/api/accounts/")
    if method == "POST":
        return path in _POST_PATHS
    return False


def really_online() -> bool:
    try:
        from core.sync_prefs import is_online_mode

        with no_override():
            return bool(is_online_mode())
    except Exception:
        return False


@contextlib.contextmanager
def no_override():
    prev = getattr(_tls, "conn", None)
    _tls.conn = None
    try:
        yield
    finally:
        _tls.conn = prev


def preparing_answer() -> dict[str, Any]:
    st = status()
    msg = ("This PC is Online: the reports need a copy of the shop's books on this PC, made once "
           "and kept up to date by itself. It is being made now")
    if st["progress"]:
        msg += f" ({st['progress']})"
    msg += ". Please open the report again in a minute."
    if st["error"]:
        msg = f"The copy of the shop's books for the reports could not be made: {st['error']}. Open the report again to retry."
    return {"ok": False, "online_report_copy": st, "error": msg}


@contextlib.contextmanager
def for_request(method: str, path: str):
    """Yields the copy's connection when this Online PC answers this request from the copy,
    else None. Raises NotReady while the copy is still being made."""
    if not wanted(method, path) or not really_online():
        yield None
        return
    if not is_ready():
        start()
        if path in _SOFT:
            yield None
            return
        raise NotReady()
    try:
        refresh()
    except Exception as exc:         # the server out of reach: the copy as it is
        print(f"[online-report-copy] refresh: {exc}", flush=True)
    if not is_ready():               # wiped meanwhile: being made again
        raise NotReady()
    conn = open_copy()
    try:
        with reading(conn):
            yield conn
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


class NotReady(Exception):
    pass
