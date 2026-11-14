"""Editing an old bill lists every batch in stock (owner, 14 Nov 2026).

A shop entered old purchase bills late (dated 6 Nov, typed in on 13 Nov) and wanted their
medicines on a sale bill of 5 Nov while editing it. The bill-date check hid every batch a
purchase brought in after the bill's date. An old bill being EDITED now lists every batch in
stock and may take any of them; a NEW back-dated bill keeps the check. Offline and Online.
"""
from __future__ import annotations

import sqlite3
import unittest
from contextlib import ExitStack
from unittest import mock

from core import db_setup, desktop_sales_service as dss, sale_availability  # noqa: E402

OLD_BILL = "2026-11-05"


def _shop() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    db_setup.initialise(conn)
    conn.execute("INSERT INTO suppliers (id, name) VALUES (1, 'AGENCY')")
    conn.execute(
        "INSERT INTO medicines (id, name, type, unit, gst_percent, mrp, rate, stock_qty, batch_no, "
        "expiry_date, created_at) VALUES (1, 'LATER TAB', 'TAB', '10', 12, 100, 60, 100, 'L1', "
        "'2029-09-01', '2026-11-13 14:53:04')")
    conn.execute("INSERT INTO purchases (id, purchase_no, supplier_id, purchase_date) "
                 "VALUES (1, '323/FY2026-27', 1, '2026-11-06')")
    conn.execute("INSERT INTO purchase_items (purchase_id, medicine_id, qty, rate) VALUES (1, 1, 10, 60)")
    conn.commit()
    return conn


class OfflineEditingAnOldBill(unittest.TestCase):
    def setUp(self):
        self.conn = _shop()
        self.addCleanup(self.conn.close)
        p = mock.patch("core.sync_prefs.is_online_mode", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def test_the_lists_have_it_while_editing_and_not_for_a_new_old_bill(self):
        new = dss.list_medicine_names(self.conn, "LATER", bill_date=OLD_BILL)
        self.assertEqual(new["names"], [])
        self.assertEqual(dss.list_batches_for_name(self.conn, "LATER TAB", bill_date=OLD_BILL)["batches"], [])
        edit = dss.list_medicine_names(self.conn, "LATER", bill_date=OLD_BILL, editing=True)
        self.assertEqual([n["name"] for n in edit["names"]], ["LATER TAB"])
        got = dss.list_batches_for_name(self.conn, "LATER TAB", bill_date=OLD_BILL, editing=True)
        self.assertEqual([b["id"] for b in got["batches"]], [1])

    def test_the_line_is_added_while_editing(self):
        body = {"medicine_id": 1, "qty": 1, "bill_date": OLD_BILL}
        self.assertEqual(dss.build_line(self.conn, body).get("code"), "not_available_yet")
        self.assertTrue(dss.build_line(self.conn, {**body, "editing_sale_id": 99}).get("ok"))


class OnlineEditingAnOldBill(unittest.TestCase):
    def setUp(self):
        sale_availability.invalidate()
        self.addCleanup(sale_availability.invalidate)

        def pull(token, collection, *, since=None, after_id=None, include_deleted=True,
                 limit=5000, timeout=120.0):
            if collection == "medicines":
                return [{"id": 31, "name": "LATER TAB", "created_at": "2026-11-13T14:53:04.000Z"}], {}
            return [{"id": 5, "purchase_date": "2026-11-06", "items": [{"medicine_id": 31}]}], {}

        stack = ExitStack()
        self.addCleanup(stack.close)
        for patch in (
            mock.patch("core.sync_prefs.is_online_mode", return_value=True),
            mock.patch("core.server_api.pull_collection", side_effect=pull),
            mock.patch("core.online_catalog._token", return_value="t"),
        ):
            stack.enter_context(patch)

    def test_the_batch_list_has_it_while_editing(self):
        from core import online_catalog

        row = {"id": 31, "local_id": 31, "name": "LATER TAB", "batch_no": "L1",
               "expiry_date": "2029-09-01", "stock_qty": 100, "mrp": 100, "rate": 60,
               "unit": "10", "type": "TAB", "is_hidden": 0, "gst_percent": 12}
        with mock.patch.object(online_catalog, "medicines_for_name", return_value=[row]):
            self.assertEqual(online_catalog.batches_for_name("LATER TAB", as_of=OLD_BILL), [])
            got = online_catalog.batches_for_name("LATER TAB", as_of=OLD_BILL, arrival_check=False)
        self.assertEqual([b["id"] for b in got], [31])


if __name__ == "__main__":
    unittest.main()
