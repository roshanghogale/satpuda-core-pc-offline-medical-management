"""Number blocks reserved on the server; per-device numbers for returns, payments and
write-offs. Sales bills (18 Nov 2026) and purchases (19 Nov 2026) no longer use blocks
(``NO_BLOCKS``): each is one series, the next number after the highest one the copy knows;
what follows about blocks holds only on a LAN Main / Counter PC (and for the blocks a device
still held, which are given back).

A block (for example sales 101-300 of FY 2026-27) is reserved while the PC is online; offline it
prints from the block, so two devices never print the same number. The worker tops blocks up
when fewer than half the numbers are left. If a block runs out while offline the PC carries on
from the highest number it knows (the old way) -- the server then keeps the bill whatever
happens: a clash is quarantined with the whole bill, never lost.

A block can also be overtaken on the server: a data import (live store 154, Oct 2026: SCB1..
SCB4607 while the PC held 1-200) or a restored backup puts bills inside numbers this PC still
holds. While online the worker asks the server now and then (``client.number_head``) whether the
numbers left in each block are still free, and drops a block that is not (``drop_taken``); the
top-up then reserves a fresh one, which the server starts after every number issued. Offline the
blocks are used as they are -- nothing better is possible, and the server quarantines a clash.
"""
from __future__ import annotations

import sqlite3

from core.offline_first.schema import meta_get

BLOCK_SIZE = {"sales": 200, "purchases": 50}
# Kinds no block is reserved for any more. Sales bills are ONE series again (owner, 18 Nov 2026:
# a PC printed SCB4171.. while the phone printed SCB4277..): a new bill takes the next number
# after the highest bill this copy knows, and the server moves the later of two clashing bills.
# Purchases followed (owner, 19 Nov 2026: a PC printed purchase 77 while the shop was at 129):
# a new purchase takes the next number after the highest purchase this copy knows, and the
# server moves the later of two clashing purchases (outbox._adopt_server_bill_no takes it).
NO_BLOCKS = frozenset({"sales", "purchases"})
_GIVE_BACK_KEY = "blocks_to_give_back"
_GIVE_BACK_TRIES = 50


def in_lan_role() -> bool:
    """This PC is a Main PC with counters or a Counter PC (core/lan/config.py): those bill at
    the same moment, so they keep the sales and purchase blocks (two copies must never print
    one number)."""
    try:
        from core.lan import config as lan_config

        return lan_config.role() in (lan_config.ROLE_MAIN, lan_config.ROLE_COUNTER)
    except Exception:
        return False


def no_block_kinds() -> frozenset:
    """The kinds this PC reserves no block for: sales and purchases, unless the PC is in a
    LAN role."""
    return frozenset() if in_lan_role() else NO_BLOCKS


def sales_from_blocks() -> bool:
    """True when a new sales bill is printed from this PC's sales block (LAN roles only)."""
    return "sales" not in no_block_kinds()


def purchases_from_blocks() -> bool:
    """True when a new purchase is numbered from this PC's purchase block (LAN roles only)."""
    return "purchases" not in no_block_kinds()


def reserved_kinds() -> dict[str, int]:
    """The kinds a block is still reserved for, with their size: none, except sales and
    purchases on a LAN Main / Counter PC."""
    skip = no_block_kinds()
    return {k: v for k, v in BLOCK_SIZE.items() if k not in skip}


def _pending_give_backs(conn: sqlite3.Connection) -> list[dict]:
    import json

    try:
        got = json.loads(meta_get(conn, _GIVE_BACK_KEY) or "[]")
    except (TypeError, ValueError):
        return []
    return [d for d in got if isinstance(d, dict)] if isinstance(got, list) else []


def retire_blocks(conn: sqlite3.Connection, kinds=None) -> list[dict]:
    """Every block of ``kinds`` this device still holds numbers in is used up here (next_serial
    past to_serial), so nothing is printed from it again and the number-head check no longer asks
    about it; what was left is queued to be given back to the server (``give_back_retired``).
    ``kinds`` defaults to ``no_block_kinds()``: nothing on a LAN Main / Counter PC.
    Call inside the write transaction."""
    import json

    from core.offline_first.schema import meta_set

    kinds = [str(k) for k in (no_block_kinds() if kinds is None else kinds)]
    if not kinds:
        return []
    marks = ",".join("?" * len(kinds))
    rows = conn.execute(
        "SELECT kind, fy_start_year, from_serial, next_serial, to_serial FROM of_number_blocks "
        f"WHERE kind IN ({marks}) AND next_serial <= to_serial ORDER BY kind, fy_start_year, from_serial",
        kinds,
    ).fetchall()
    retired = []
    for kind, fy, frm, nxt, to in rows:
        conn.execute(
            "UPDATE of_number_blocks SET next_serial=to_serial + 1 "
            "WHERE kind=? AND fy_start_year=? AND from_serial=?",
            (kind, int(fy), int(frm)),
        )
        retired.append({"kind": str(kind), "fy_start_year": int(fy), "from_serial": int(frm),
                        "next_serial": int(nxt), "to_serial": int(to)})
    if retired:
        queue = _pending_give_backs(conn)
        have = {(d.get("kind"), d.get("fy_start_year"), d.get("from_serial")) for d in queue}
        queue += [d for d in retired if (d["kind"], d["fy_start_year"], d["from_serial"]) not in have]
        meta_set(conn, _GIVE_BACK_KEY, json.dumps(queue))
    return retired


def give_back_retired(conn: sqlite3.Connection, release) -> int:
    """Give back the blocks ``retire_blocks`` queued (``release(kind, fy, from_serial,
    next_serial)`` = client.release_block), each once. A failure (offline, an older server) is
    tried again on a later call, at most ``_GIVE_BACK_TRIES`` times -- the server gives back a
    gone device's numbers by itself too. Talks to the server first, then writes the queue: the
    caller wraps nothing around it but commits afterwards (or runs it in autocommit)."""
    import json

    from core.offline_first.schema import meta_set

    queue = _pending_give_backs(conn)
    if not queue:
        return 0
    keep, sent = [], 0
    for d in queue:
        try:
            release(d["kind"], int(d["fy_start_year"]), int(d["from_serial"]), int(d["next_serial"]))
            sent += 1
        except Exception:
            d["tries"] = int(d.get("tries") or 0) + 1
            if d["tries"] < _GIVE_BACK_TRIES:
                keep.append(d)
    meta_set(conn, _GIVE_BACK_KEY, json.dumps(keep) if keep else None)
    return sent


def take_serial(conn: sqlite3.Connection, kind: str, fy_start_year: int):
    """Next serial from this device's blocks for ``kind`` / FY, or None when none is left."""
    row = conn.execute(
        "SELECT from_serial, next_serial, to_serial FROM of_number_blocks "
        "WHERE kind=? AND fy_start_year=? AND next_serial <= to_serial "
        "ORDER BY from_serial LIMIT 1",
        (kind, int(fy_start_year)),
    ).fetchone()
    if not row:
        return None
    frm, nxt, _to = int(row[0]), int(row[1]), int(row[2])
    conn.execute(
        "UPDATE of_number_blocks SET next_serial=? WHERE kind=? AND fy_start_year=? AND from_serial=?",
        (nxt + 1, kind, int(fy_start_year), frm),
    )
    return nxt


def remaining(conn: sqlite3.Connection, kind: str, fy_start_year: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(to_serial - next_serial + 1), 0) FROM of_number_blocks "
        "WHERE kind=? AND fy_start_year=? AND next_serial <= to_serial",
        (kind, int(fy_start_year)),
    ).fetchone()
    return int(row[0] or 0)


def add_block(conn: sqlite3.Connection, kind: str, fy_start_year: int, frm: int, to: int,
              next_serial: int | None = None) -> None:
    """A block this device holds; ``next_serial`` for one it already used part of (handed
    back by the server on registration). A number never goes backwards."""
    nxt = max(int(frm), int(next_serial or frm))
    conn.execute(
        "INSERT INTO of_number_blocks (kind, fy_start_year, from_serial, to_serial, next_serial) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(kind, fy_start_year, from_serial) "
        "DO UPDATE SET next_serial=MAX(next_serial, excluded.next_serial)",
        (kind, int(fy_start_year), int(frm), int(to), nxt),
    )


def ranges_left(conn: sqlite3.Connection, fy_start_year: int) -> dict[str, list[tuple[int, int]]]:
    """The numbers this device has not printed yet, per kind: {"sales": [(51, 200)], ...}."""
    out: dict[str, list[tuple[int, int]]] = {}
    for kind, nxt, to in conn.execute(
        "SELECT kind, next_serial, to_serial FROM of_number_blocks "
        "WHERE fy_start_year=? AND next_serial <= to_serial ORDER BY kind, from_serial",
        (int(fy_start_year),),
    ):
        out.setdefault(str(kind), []).append((int(nxt), int(to)))
    return out


def drop_taken(conn: sqlite3.Connection, fy_start_year: int, answer: dict) -> list[dict]:
    """Drop every block whose unprinted part holds a number some other bill already has on the
    server (``answer`` is GET /api/sync/v2/number-head). ``taken`` is the highest such number,
    so a block is dropped only when it reaches this device's next number -- a bill printed while
    the question was out moved that on, and the numbers below it are spent either way. A dropped
    block keeps its row, used up (next_serial past to_serial), so registration's open_blocks can
    never hand it back."""
    dropped = []
    for kind in BLOCK_SIZE:
        for rng in ((answer or {}).get(kind) or {}).get("ranges") or []:
            try:
                to, taken = int(rng["to"]), int(rng.get("taken") or 0)
            except (KeyError, TypeError, ValueError):
                continue
            if taken <= 0:
                continue
            row = conn.execute(
                "SELECT from_serial, next_serial FROM of_number_blocks "
                "WHERE kind=? AND fy_start_year=? AND to_serial=? AND next_serial <= to_serial",
                (kind, int(fy_start_year), to),
            ).fetchone()
            if not row or taken < int(row[1]):
                continue
            conn.execute(
                "UPDATE of_number_blocks SET next_serial=to_serial + 1 "
                "WHERE kind=? AND fy_start_year=? AND from_serial=?",
                (kind, int(fy_start_year), int(row[0])),
            )
            dropped.append({"kind": kind, "from_serial": int(row[0]), "next_serial": int(row[1]),
                            "to_serial": to, "taken": taken})
    return dropped


def check_with_server(conn: sqlite3.Connection, fy_start_year: int, ask) -> list[dict]:
    """Ask the server (``ask(fy, ranges)`` = client.number_head) about the numbers left and drop
    the blocks that are overtaken. The caller commits; nothing is asked when nothing is left."""
    left = ranges_left(conn, fy_start_year)
    if not left:
        return []
    return drop_taken(conn, fy_start_year, ask(int(fy_start_year), left))


# Where each running number is kept, so a new one never repeats one already in the store.
_DOC_NUMBER_COLUMNS = {
    "PAY": ("supplier_payments", "payment_no"),
    "SR": ("sales_returns", "return_no"),
    "PR": ("purchase_returns", "return_no"),
    "RO": ("pending_orders", "order_no"),
    "SD": ("stock_disposals", "disposal_no"),
}


def _highest_doc_number_used(conn: sqlite3.Connection, prefix: str, dev) -> int:
    """The highest n of '<prefix><dev>-n' already in the store. A data import (Shrihari, store
    154, Oct 2026) numbered the old supplier payments PAY1-1..PAY1-265 as if the shop's PC 1 had
    made them; PC 1's own counter then started at 1 and its first payment was refused with
    "UNIQUE constraint failed: supplier_payments.payment_no"."""
    where = _DOC_NUMBER_COLUMNS.get(prefix)
    if not where or not dev:
        return 0
    table, col = where
    head = f"{prefix}{dev}-"
    try:
        row = conn.execute(
            f"SELECT MAX(CAST(SUBSTR({col}, ?) AS INTEGER)) FROM {table} WHERE {col} LIKE ?",
            (len(head) + 1, head + "%"),
        ).fetchone()
    except sqlite3.Error:
        return 0
    return int(row[0] or 0) if row else 0


def doc_number(conn: sqlite3.Connection, prefix: str) -> str:
    """'SR3-17': the device's own running number for returns (SR/PR), supplier payments (SP),
    write-offs (SD) and reorders (PO), unique because the device number is in it."""
    dev = meta_get(conn, "device_no")
    row = conn.execute("SELECT next_no FROM of_doc_counters WHERE prefix=?", (prefix,)).fetchone()
    n = int(row[0]) if row else 1
    n = max(n, _highest_doc_number_used(conn, prefix, dev) + 1)
    conn.execute(
        "INSERT INTO of_doc_counters (prefix, next_no) VALUES (?, ?) "
        "ON CONFLICT(prefix) DO UPDATE SET next_no=excluded.next_no",
        (prefix, n + 1),
    )
    return f"{prefix}{dev}-{n}" if dev else f"{prefix}{n}"


def maybe_doc_number(conn: sqlite3.Connection, prefix: str):
    """doc_number() when this PC is on offline-first, else None (the caller's old way)."""
    try:
        from core.offline_first.runtime import is_active, registered

        if is_active() and registered(conn):
            return doc_number(conn, prefix)
    except Exception:
        return None
    return None
