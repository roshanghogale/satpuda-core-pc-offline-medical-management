"""A store made while another is open starts with no pharmacy profile row (Nov 2026).

The Retail | Wholesale switch (and Settings > Stores > New) makes the new store's file while
the other store is still open. Its set-up seeded the profile from "the" profile -- the open
store's -- so the wholesale store got the retail name, address and DL numbers, and an Online
PC then sent them to the server as the wholesale store's own.
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock


class ANewStoreTakesNoProfileFromTheOpenStore(unittest.TestCase):
    def test_the_new_file_has_the_table_and_no_row(self):
        from core import pharmacy_profile_io as ppi
        from core import store_manager

        open_store = {"name": "RETAIL SHOP", "address": "MAIN ROAD", "phone": "1",
                      "gstin": "", "dl_number": "DL-1"}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "new", "store.db")
            with mock.patch.object(ppi, "load_pharmacy_profile", return_value=dict(open_store)), \
                    mock.patch.object(ppi, "_fallback_store_name", return_value="RETAIL SHOP"):
                store_manager._init_empty_db(path)
            conn = sqlite3.connect(path)
            try:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(pharmacy_profile)")}
                rows = conn.execute("SELECT name FROM pharmacy_profile").fetchall()
            finally:
                conn.close()
        self.assertIn("bank_name", cols)
        self.assertEqual(rows, [])

    def test_the_open_store_is_still_seeded(self):
        from core import pharmacy_profile_io as ppi
        from core.db_setup import initialise

        conn = sqlite3.connect(":memory:")
        try:
            with mock.patch.object(ppi, "load_pharmacy_profile",
                                   return_value={"name": "OPEN SHOP", "address": "X"}):
                initialise(conn)
            rows = conn.execute("SELECT name FROM pharmacy_profile").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("OPEN SHOP",)])


if __name__ == "__main__":
    unittest.main()
