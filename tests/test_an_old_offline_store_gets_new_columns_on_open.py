"""An Offline store made by an older build gets today's columns when the engine opens it.

15 Nov 2026: a shop running Offline on a store file from September could not save a purchase:
"Failed to save purchase: no such column: supplier_name". v1.0.6 added medicines.supplier_name
in db_setup.initialise(), but the desktop engine opens an existing store without initialise()
(core/desktop_api._open_conn runs ensure_recent_columns only), and the purchase save writes
that column. ensure_recent_columns now adds every column the tables are made with today that
the file lacks, keeping the rows as they are.
"""
import os
import sqlite3
import tempfile
import unittest

from core.db_setup import ensure_recent_columns, initialise


def _cols(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


class AnOldOfflineStoreGetsNewColumnsOnOpen(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        conn = sqlite3.connect(self.path)
        # The tables as a September store file had them: no supplier note on a medicine,
        # no at-entry payment split on a purchase.
        conn.executescript("""
            CREATE TABLE medicines (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, type TEXT,
                stock_qty INTEGER DEFAULT 0, unit TEXT, gst_percent REAL, mrp REAL, rate REAL,
                manufacturer TEXT, batch_no TEXT, expiry_date DATE, hsn_code TEXT,
                schedule TEXT, location TEXT, content_drug TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT, purchase_no TEXT, supplier_id INTEGER,
                purchase_date DATE, total_amount REAL DEFAULT 0, amount_paid REAL DEFAULT 0);
            CREATE TABLE purchase_return_items (id INTEGER PRIMARY KEY AUTOINCREMENT,
                return_id INTEGER, medicine_id INTEGER, qty REAL);
            INSERT INTO medicines (name, type, stock_qty, mrp, rate) VALUES ('TEST TAB', 'Tablet', 40, 12.5, 9.1);
            INSERT INTO purchases (purchase_no, supplier_id, total_amount, amount_paid) VALUES ('P1', 1, 500, 200);
        """)
        conn.commit()
        conn.close()

    def tearDown(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_the_missing_columns_are_added_and_the_rows_kept(self):
        conn = sqlite3.connect(self.path)
        try:
            self.assertNotIn("supplier_name", _cols(conn, "medicines"))
            ensure_recent_columns(conn)
            self.assertIn("supplier_name", _cols(conn, "medicines"))
            for col in ("cash_paid_at_entry", "online_paid_at_entry", "amount_paid_at_entry"):
                self.assertIn(col, _cols(conn, "purchases"))
            self.assertIn("stock_units", _cols(conn, "purchase_return_items"))
            self.assertEqual(
                conn.execute("SELECT name, stock_qty, mrp, rate FROM medicines").fetchone(),
                ("TEST TAB", 40, 12.5, 9.1))
            self.assertEqual(
                conn.execute("SELECT total_amount, amount_paid, cash_paid_at_entry FROM purchases").fetchone(),
                (500, 200, 0))
            # The write the purchase save makes now goes through.
            conn.execute("UPDATE medicines SET stock_qty=stock_qty+10, supplier_name=? WHERE id=1", ("SUPPLIER",))
            self.assertEqual(conn.execute("SELECT stock_qty, supplier_name FROM medicines").fetchone(), (50, "SUPPLIER"))
        finally:
            conn.close()

    def test_opening_twice_changes_nothing_more(self):
        conn = sqlite3.connect(self.path)
        try:
            ensure_recent_columns(conn)
            first = {t: _cols(conn, t) for t in ("medicines", "purchases", "purchase_return_items")}
            ensure_recent_columns(conn)
            self.assertEqual(first, {t: _cols(conn, t) for t in first})
        finally:
            conn.close()

    def test_a_store_made_today_is_left_alone(self):
        fd, fresh = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        conn = sqlite3.connect(fresh)
        try:
            initialise(conn, seed_profile=False)
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            before = {t: _cols(conn, t) for t in tables}
            ensure_recent_columns(conn)
            self.assertEqual(before, {t: _cols(conn, t) for t in tables})
        finally:
            conn.close()
            os.remove(fresh)


if __name__ == "__main__":
    unittest.main()
