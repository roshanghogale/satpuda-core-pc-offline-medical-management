"""Settings > Sales & Billing > Batch Picker > "Hide medicines in their expiry month" (owner, 23 Dec 2026).

Off (default): 12/2026 is sold to 31 Dec. On: Sales leaves it out from 1 Dec, in both pickers,
when a line is added and when a new bill is saved, Offline and Online. An old bill being edited
keeps what it was sold, and stock lists (Expired, alerts) keep the month end.
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date
from unittest import mock

from core import db_setup, desktop_sales_service as dss, sale_availability, sales_medicine_prefs
from core.batch_visibility import is_expired_as_of

NOV, DEC, JAN = "2026-11-30", "2026-12-23", "2027-01-01"
ROWS = [(1, "ZZ DEC FIRST", "2026-12-01"), (2, "ZZ DEC LAST", "2026-12-31"),
        (3, "ZZ DEC TEXT", "12/26"), (4, "ZZ JAN", "2027-01-01")]
LINES = [{"id": i, "name": n, "expiry": e} for i, n, e in ROWS]


def switch(on):
    return mock.patch("core.sales_medicine_prefs.load_hide_expiry_month_in_sales", return_value=on)


class Offline(unittest.TestCase):
    online = False

    def setUp(self):
        self.conn = c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        db_setup.initialise(c)
        for i, n, e in ROWS:
            c.execute("INSERT INTO medicines (id,name,type,unit,mrp,rate,stock_qty,batch_no,expiry_date,"
                      "created_at) VALUES (?,?,'Tablet','10',100,60,50,'B',?,'2026-01-01')", (i, n, e))
        c.commit()
        for p in (mock.patch("core.sync_prefs.is_online_mode", return_value=self.online),
                  mock.patch.object(sale_availability, "batch_existed_on", return_value=True),
                  mock.patch.object(sale_availability, "batches_missing_on_online", return_value=frozenset())):
            p.start()
            self.addCleanup(p.stop)

    def names(self, day, **kw):
        return {n["name"] for n in dss.list_medicine_names(self.conn, "ZZ", bill_date=day, **kw)["names"]}

    def test_off_sells_to_the_month_end(self):
        with switch(False):
            self.assertEqual(len(self.names(DEC)), 4)
            self.assertEqual(self.names(JAN), {"ZZ JAN"})
            self.assertEqual(sale_availability.lines_unavailable_on(self.conn, LINES, DEC), [])

    def test_on_hides_the_whole_expiry_month(self):
        with switch(True):
            self.assertEqual(len(self.names(NOV)), 4)
            self.assertEqual(self.names(DEC), {"ZZ JAN"})
            self.assertEqual(self.names(JAN), set())
            for _, n, _e in ROWS[:3]:
                self.assertEqual(dss.list_batches_for_name(self.conn, n, bill_date=DEC)["batches"], [])
            self.assertEqual(len(dss.list_batches_for_name(self.conn, "ZZ JAN", bill_date=DEC)["batches"]), 1)
            problems = sale_availability.lines_unavailable_on(self.conn, LINES, DEC)
            self.assertEqual(len(problems), 3)
            self.assertIn("expiry month", problems[0])

    def test_an_old_bill_being_edited_keeps_its_medicine(self):
        with switch(True):
            self.assertEqual(len(self.names(DEC, editing=True)), 4)
            self.assertEqual(len(dss.list_batches_for_name(
                self.conn, "ZZ DEC FIRST", bill_date=DEC, editing=True)["batches"]), 1)


class Online(Offline):
    online = True

    def setUp(self):
        super().setUp()
        from core import online_catalog as oc

        by_name = {n.lower(): [{"id": i, "name": n, "expiry_date": e, "stock_qty": 50, "batch_no": "B"}]
                   for i, n, e in ROWS}
        for p in (mock.patch.object(oc, "_medicine_by_name", by_name),
                  mock.patch.object(oc, "medicines_for_name", lambda n: by_name.get(n.lower(), []))):
            p.start()
            self.addCleanup(p.stop)
        for name in ("ensure_warm", "ensure_loaded", "warm", "ensure_catalog"):
            if hasattr(oc, name):
                p = mock.patch.object(oc, name, lambda *a, **k: True)
                p.start()
                self.addCleanup(p.stop)


class AddingALine(Offline):
    def test_build_line(self):
        body = {"medicine_id": 1, "qty": 1, "bill_date": DEC}
        with switch(False):
            self.assertTrue(dss.build_line(self.conn, body).get("ok"))
        with switch(True):
            got = dss.build_line(self.conn, body)
            self.assertEqual(got.get("code"), "expired")
            self.assertIn("expiry month", got["error"])
            self.assertTrue(dss.build_line(self.conn, {**body, "editing_sale_id": 9}).get("ok"))


class TheSetting(unittest.TestCase):
    def test_default_off_and_kept_through_the_settings_page(self):
        from core import desktop_settings_service as st

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sales_medicine_prefs, "_config_dir", return_value=d), \
                mock.patch.object(sales_medicine_prefs, "_store_file", lambda n: f"{d}/{n}"):
            self.assertIs(sales_medicine_prefs.load_hide_expiry_month_in_sales(), False)
            for on in (True, False):
                st.save_sales_billing({"hide_expiry_month": on})
                self.assertIs(sales_medicine_prefs.load_hide_expiry_month_in_sales(), on)

    def test_stock_lists_keep_the_month_end(self):
        with switch(True):
            self.assertFalse(is_expired_as_of("2026-12-01", date(2026, 12, 23)))


if __name__ == "__main__":
    unittest.main()
