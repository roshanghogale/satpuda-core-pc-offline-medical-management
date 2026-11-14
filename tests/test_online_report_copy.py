"""Reports and exports on an Online PC (owner, 4 Nov 2026): core/online_report_copy.py.

An Online PC has no store database, so the reports worked out from the books (Doctor Margin,
Accounts, wholesale, payments, exports) had nothing to read. A read-only copy of the books is
made once and pulled up to date before each report; the report then runs as Offline on it, in
its own request's thread only. No server is contacted here: the server's answers are stand-ins.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from core import db_setup
from core import online_report_copy as orc
from core.offline_first import schema
from core.offline_first.schema import meta_get, meta_set


def make_copy(path: str, cursor: int = 10) -> None:
    conn = sqlite3.connect(path)
    db_setup.initialise(conn)
    conn.commit()
    schema.ensure_schema(conn)
    meta_set(conn, "pull_cursor", cursor)
    meta_set(conn, "wipe_generation", 0)
    meta_set(conn, orc.READY_KEY, "2026-11-04T10:00:00")
    conn.execute("INSERT INTO medicines (id, name, type, stock_qty, unit, mrp, rate, batch_no) "
                 "VALUES (7, 'TEST TAB', 'Tablet', 50, '10', 30, 20, 'B1')")
    conn.commit()
    conn.close()


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="orc_test_")
        self.path = os.path.join(d, "copy.db")
        self.mode = "online"
        # The suite forces Offline (tests/__init__.py); here the PC is Online, read the way
        # core.sync_prefs reads it -- the report copy's override first.
        def get_mode():
            return orc.mode_override() or self.mode

        for p in (mock.patch.object(orc, "copy_path", lambda store_key=None: self.path),
                  mock.patch.object(orc, "_store_key", lambda: "teststore"),
                  mock.patch("core.sync_prefs.get_sync_mode", get_mode),
                  mock.patch("core.sync_prefs.is_online_mode", lambda: get_mode() == "online")):
            p.start()
            self.addCleanup(p.stop)
        orc._state["last_pull"].clear()
        orc._state.update(building=None, progress="", error="")


class WhichRequests(Base):
    def test_reports_and_exports_yes_saving_no(self):
        for m, p in (("POST", "/api/reports/doctor-margin"), ("POST", "/api/reports/doctor-margin/export"),
                     ("GET", "/api/accounts/trial-balance"), ("POST", "/api/accounts/export"),
                     ("POST", "/api/export/run"), ("POST", "/api/settings/payments/report"),
                     ("GET", "/api/reports/wholesale"), ("GET", "/api/reports/doctor-margin/saved"),
                     # Cash & Expenses: its writes go to the server at once (cash_register.online_write)
                     ("GET", "/api/cash/day"), ("POST", "/api/cash/expense"), ("POST", "/api/cash/close")):
            self.assertTrue(orc.wanted(m, p), (m, p))
        for m, p in (("POST", "/api/reports/doctor-margin/saved"), ("POST", "/api/reports/doctor-margin/rules"),
                     ("POST", "/api/sales/save"), ("GET", "/api/sales/history"), ("PUT", "/api/accounts/x")):
            self.assertFalse(orc.wanted(m, p), (m, p))

    def test_offline_pc_is_untouched(self):
        self.mode = "offline_first"
        with orc.for_request("POST", "/api/accounts/export") as conn:
            self.assertIsNone(conn)
        self.assertFalse(os.path.exists(self.path))

    def test_no_copy_yet_it_is_started_and_the_report_waits(self):
        started = []
        with mock.patch.object(orc, "start", lambda store_key=None: started.append(1) or False):
            with self.assertRaises(orc.NotReady):
                with orc.for_request("POST", "/api/accounts/export"):
                    pass
            # Doctor reports / rules and the page exports have a server way meanwhile.
            with orc.for_request("POST", "/api/reports/doctor-margin") as conn:
                self.assertIsNone(conn)
        self.assertEqual(len(started), 2)
        self.assertIn("being made now", orc.preparing_answer()["error"])


class OnTheCopy(Base):
    def setUp(self):
        super().setUp()
        make_copy(self.path)
        self.pages = []

        def changes(after, limit=200):
            self.pages.append(after)
            if after >= 11:
                return {"changes": [], "to_revision": after, "wipe_generation": 0}
            return {"changes": [{"collection": "customers", "local_id": 41, "operation": "upsert",
                                 "doc": {"id": 41, "name": "NEW CUSTOMER", "version": 2}},
                                # a sale elsewhere moved this medicine: its figure comes from the server
                                {"collection": "stock_operations", "local_id": 5, "operation": "upsert",
                                 "doc": {"medicine_id": 7}}],
                    "to_revision": 11, "has_more": False, "wipe_generation": 0}

        for p in (mock.patch("core.offline_first.client.changes", changes),
                  mock.patch("core.offline_first.client.stock", lambda ids=None, **k: {"stock": [[7, 44, 0]]})):
            p.start()
            self.addCleanup(p.stop)

    def test_the_report_reads_the_copy_as_offline_with_the_latest_changes(self):
        from core import desktop_api
        from core.sync_prefs import get_sync_mode, is_online_mode

        seen = {}
        other = {}

        def elsewhere():
            other["mode"] = get_sync_mode()
            other["conn"] = desktop_api._db.get("conn")

        with orc.for_request("POST", "/api/reports/doctor-margin") as conn:
            self.assertIsNotNone(conn)
            seen["mode"] = get_sync_mode()
            seen["online"] = is_online_mode()
            seen["db"] = desktop_api._db.get("conn") is conn
            seen["customer"] = conn.execute("SELECT name FROM customers WHERE id=41").fetchone()[0]
            seen["really"] = orc.really_online()
            t = threading.Thread(target=elsewhere)
            t.start()
            t.join()
        self.assertEqual(seen, {"mode": "offline", "online": False, "db": True, "customer": "NEW CUSTOMER",
                                "really": True})
        self.assertEqual(other["mode"], "online", "another request's thread is not affected")
        self.assertEqual(get_sync_mode(), "online", "after the request the PC is Online again")
        c = sqlite3.connect(self.path)
        self.assertEqual(int(meta_get(c, "pull_cursor")), 11)
        self.assertEqual(c.execute("SELECT stock_qty FROM medicines WHERE id=7").fetchone()[0], 44)
        c.close()

    def test_back_to_back_reports_pull_once(self):
        for _ in range(3):
            with orc.for_request("POST", "/api/export/run"):
                pass
        self.assertEqual(len(self.pages), 1, "one pull for the three reports")

    def test_a_wiped_store_drops_the_copy(self):
        with mock.patch("core.offline_first.client.changes",
                        lambda after, limit=200: {"changes": [], "wipe_generation": 3}), \
                mock.patch.object(orc, "start", lambda store_key=None: False):
            with self.assertRaises(orc.NotReady):
                with orc.for_request("POST", "/api/accounts/export"):
                    pass
        self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main()
