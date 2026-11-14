"""Leaving offline-first waits for the store that is not open (Nov 2026).

Only the open store's worker sends. Bills made in the wholesale store stay in its file after
the switch back to retail, and leaving offline-first then only checked the open file: the
wholesale bills never reached the server. The settings save now refuses while another store's
file still has work to send.
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock


def _file(path, dirty):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE of_dirty (id INTEGER PRIMARY KEY)")
    c.execute("CREATE TABLE of_events (id INTEGER PRIMARY KEY, status TEXT)")
    c.execute("CREATE TABLE of_stock_journal (id INTEGER PRIMARY KEY, event_seq INTEGER)")
    for _ in range(dirty):
        c.execute("INSERT INTO of_dirty DEFAULT VALUES")
    c.commit()
    c.close()


class LeavingOfflineFirstWaitsForTheOtherStore(unittest.TestCase):
    def test_the_other_stores_unsent_work_is_found(self):
        from core.offline_first.schema import unsent_work_in_other_stores

        with tempfile.TemporaryDirectory() as d:
            paths = {k: os.path.join(d, f"{k}.db") for k in ("R", "W", "X")}
            _file(paths["R"], 5)       # the open store: checked by the existing rule
            _file(paths["W"], 3)
            _file(paths["X"], 0)
            stores = [{"store_key": "R", "display_name": "SHOP"},
                      {"store_key": "W", "display_name": "SHOP Wholesale"},
                      {"store_key": "X", "display_name": "OTHER"},
                      {"store_key": "Y", "display_name": "NO FILE"}]
            with mock.patch("core.store_manager.list_stores", return_value=stores), \
                    mock.patch("core.store_manager.get_store_db_path",
                               side_effect=lambda k: paths.get(k, os.path.join(d, "none.db"))):
                self.assertEqual(unsent_work_in_other_stores("R"), [("SHOP Wholesale", 3)])
                self.assertEqual(unsent_work_in_other_stores("W"), [("SHOP", 5)])

    def test_the_settings_save_refuses(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "core", "desktop_api.py"),
                   encoding="utf-8").read()
        self.assertIn('"code": "offline_first_unsent_other_store"', src)
        self.assertIn("unsent_work_in_other_stores(get_active_store_key()", src)


if __name__ == "__main__":
    unittest.main()
