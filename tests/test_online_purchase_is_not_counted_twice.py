"""A purchase paid fully online must not give its supplier a credit (store 4, 17 Dec 2026).

Copying purchases from the server to an offline-first PC wrote an online-paid purchase with the
same amount as cash too. Made-up shop only.
"""
import sqlite3

import pytest

from core import db_setup, server_entity_sync
from core.due_fifo import purchase_entry_split
from core.purchase_service import get_supplier_due, recalculate_supplier_due


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setattr("core.sync_prefs.is_online_mode", lambda: False)
    monkeypatch.setattr(server_entity_sync, "_offline_first_applying", lambda: True)
    c = sqlite3.connect(":memory:")
    db_setup.initialise(c)
    c.execute("INSERT INTO suppliers (id, name) VALUES (1, 'ZZ TEST AGENCY')")
    c.commit()
    yield c
    c.close()


def _pull(conn, pid, total, cash, online, paid=None):
    paid = cash + online if paid is None else paid
    res = server_entity_sync.sync_down_doc(conn, "purchases", str(pid), {
        "id": pid, "purchase_no": f"{pid}/FY2026-27", "supplier_id": 1,
        "supplier_name": "ZZ TEST AGENCY", "purchase_date": "2026-05-01",
        "total_amount": total, "final_amount": total, "amount_paid": paid,
        "amount_paid_at_entry": paid, "cash_paid_at_entry": cash,
        "online_paid_at_entry": online, "items": [], "version": 1})
    assert res == "applied"


def _split(conn, pid):
    return conn.execute("SELECT cash_paid_at_entry, online_paid_at_entry FROM purchases WHERE id=?",
                        (pid,)).fetchone()


@pytest.mark.parametrize("given, want", [
    ((0, 1000, 1000, 1000), (0, 1000)),       # online only
    ((1000, 0, 1000, 1000), (1000, 0)),       # cash only
    ((400, 600, 1000, 1000), (400, 600)),     # both
    ((500, 500, 1000, 1000), (500, 500)),     # both, half and half
    ((0, 0, 1000, 1000), (1000, 0)),          # old row, no split: cash
    ((0, 0, 0, 700), (700, 0)),
    ((0, 0, 0, 0), (0, 0)),
    ((None, None, None, None), (0, 0)),
    ((1000, 1000, 1000, 1000), (0, 1000)),    # stored twice by the older build
])
def test_split(given, want):
    assert purchase_entry_split(*given) == want


def test_online_paid_purchase_copied_down_gives_no_credit(conn):
    _pull(conn, 1, 1000, 0, 1000)
    assert _split(conn, 1) == (0, 1000)
    assert get_supplier_due(conn, "ZZ TEST AGENCY") == (0, 0)


def test_new_unpaid_purchase_owes_its_whole_amount(conn):
    _pull(conn, 1, 2311, 0, 2311)
    _pull(conn, 2, 3546.04, 0, 0)
    assert recalculate_supplier_due(conn, 1) == (3546.04, 0)


def test_real_overpayment_is_still_a_credit(conn):
    _pull(conn, 1, 1000, 0, 1050)
    assert get_supplier_due(conn, "ZZ TEST AGENCY") == (0, 50)


@pytest.mark.parametrize("cash, online", [(1000, 0), (400, 600), (500, 500)])
def test_cash_and_mixed_payments_stay(conn, cash, online):
    _pull(conn, 1, 1000, cash, online)
    db_setup._repair_online_purchases_counted_twice(conn)
    assert _split(conn, 1) == (cash, online)


def _spoil(conn):
    """The copy as an older build left it: three online bills stored twice, one new unpaid bill."""
    for pid, amt in ((1, 2520), (2, 2240), (3, 1194)):
        _pull(conn, pid, amt, 0, amt)
        conn.execute("UPDATE purchases SET cash_paid_at_entry=? WHERE id=?", (amt, pid))
    _pull(conn, 4, 2441, 0, 0)
    conn.commit()
    assert recalculate_supplier_due(conn, 1) == (0, 3513)       # the false credit


def test_opening_the_store_repairs_the_old_copy(conn):
    _spoil(conn)
    db_setup.initialise(conn)
    assert [_split(conn, i) for i in (1, 2, 3)] == [(0, 2520), (0, 2240), (0, 1194)]
    assert get_supplier_due(conn, "ZZ TEST AGENCY") == (2441, 0)
    assert conn.execute("SELECT due_amount, bill_cleared FROM purchases WHERE id=4").fetchone() == (2441, 0)
    assert db_setup._repair_online_purchases_counted_twice(conn) == 0      # nothing left


def test_repair_is_not_sent_to_the_server_as_an_edit(conn):
    from core.offline_first.schema import ensure_schema

    _spoil(conn)
    ensure_schema(conn)
    conn.execute("DELETE FROM of_dirty")
    conn.commit()
    assert db_setup._repair_online_purchases_counted_twice(conn) == 3
    assert conn.execute("SELECT COUNT(*) FROM of_dirty").fetchone()[0] == 0
    assert conn.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone()[0] == "1"


def test_the_engine_repairs_the_copy_when_it_opens_the_store(tmp_path, monkeypatch, conn):
    """The engine opens an existing store with ensure_recent_columns, never initialise()."""
    from core import desktop_api

    _spoil(conn)
    path = str(tmp_path / "zz.db")
    disk = sqlite3.connect(path)
    conn.backup(disk)
    disk.close()
    opened = desktop_api._open_conn(path)
    try:
        assert tuple(get_supplier_due(opened, "ZZ TEST AGENCY")) == (2441, 0)
        assert tuple(_split(opened, 1)) == (0, 2520)
    finally:
        opened.close()


def test_purchase_cleared_by_a_payment_stays_unpaid_at_entry_after_a_restore(conn):
    _pull(conn, 1, 1245, 0, 0)
    conn.execute("INSERT INTO supplier_payments (supplier_id, amount, payment_date) "
                 "VALUES (1, 1245, '2026-05-05')")
    conn.commit()
    assert recalculate_supplier_due(conn, 1) == (0, 0)
    db_setup.initialise(conn)                                  # what a restore runs
    assert recalculate_supplier_due(conn, 1) == (0, 0)


def test_a_file_without_the_column_still_gets_it_filled():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE purchases (id INTEGER, total_amount REAL, due REAL, amount_paid REAL)")
    c.execute("INSERT INTO purchases VALUES (1, 1000, 400, 1000)")
    db_setup._migrate_purchase_items_entry_paid(c.cursor())
    assert c.execute("SELECT amount_paid_at_entry FROM purchases").fetchone()[0] == 600
