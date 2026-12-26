"""Opening stock can go on an old bill (owner, 14 Nov 2026).

A shop added a batch through Import > Opening stock today; it showed in Inventory and on a
new bill, but not when an old bill was edited (or a back-dated one made): the bill-date
check took the day the row was TYPED IN as the day the batch came in. A batch no purchase
ever brought in -- opening stock, a stock import, a medicine added in Inventory -- was on the
shelf before that, so it now passes on every date. A batch a purchase brought in after the
bill date is still left out, Offline and Online.
"""
from __future__ import annotations

import sqlite3
import unittest
from contextlib import ExitStack
from unittest import mock

from core import db_setup, desktop_sales_service, sale_availability  # noqa: E402

OLD_BILL = "2026-11-10"


def _shop() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    db_setup.initialise(conn)
    conn.execute("INSERT INTO suppliers (id, name) VALUES (1, 'AGENCY')")
    for mid, name, created in ((1, "OPENING TAB", "2026-11-13 14:53:04"),
                               (2, "BOUGHT LATER TAB", "2026-11-13 10:00:00")):
        conn.execute(
            "INSERT INTO medicines (id, name, type, unit, gst_percent, mrp, rate, stock_qty, "
            "batch_no, expiry_date, created_at) VALUES (?, ?, 'TAB', '10', 12, 100, 60, 120, "
            "'B1', '2029-09-01', ?)", (mid, name, created))
    conn.execute("INSERT INTO purchases (id, purchase_no, supplier_id, purchase_date) "
                 "VALUES (1, '1/FY2026-27', 1, '2026-11-13')")
    conn.execute("INSERT INTO purchase_items (purchase_id, medicine_id, qty, rate) VALUES (1, 2, 10, 60)")
    conn.commit()
    return conn


class OfflineOpeningStockGoesOnAnOldBill(unittest.TestCase):
    def setUp(self):
        self.conn = _shop()
        self.addCleanup(self.conn.close)

    def test_the_batch_list_of_an_old_bill_has_it(self):
        got = desktop_sales_service.list_batches_for_name(self.conn, "OPENING TAB", bill_date=OLD_BILL)
        self.assertEqual([b["id"] for b in got["batches"]], [1])
        later = desktop_sales_service.list_batches_for_name(
            self.conn, "BOUGHT LATER TAB", bill_date=OLD_BILL)
        self.assertEqual(later["batches"], [])

    def test_the_line_is_added_and_the_save_check_passes(self):
        res = desktop_sales_service.build_line(
            self.conn, {"medicine_id": 1, "qty": 1, "bill_date": OLD_BILL})
        self.assertTrue(res.get("ok"), res)
        line = {"id": 1, "name": "OPENING TAB", "batch": "B1", "expiry": "2029-09-01", "qty": 1}
        self.assertEqual(sale_availability.lines_unavailable_on(self.conn, [line], OLD_BILL), [])


class OnlineOpeningStockGoesOnAnOldBill(unittest.TestCase):
    MEDICINES = [
        {"id": 21, "name": "OPENING TAB", "created_at": "2026-11-13T14:53:04.000Z"},
        {"id": 22, "name": "BOUGHT LATER TAB", "created_at": "2026-11-13T10:00:00.000Z"},
    ]
    PURCHASES = [{"id": 5, "purchase_date": "2026-11-13", "items": [{"medicine_id": 22}]}]

    def setUp(self):
        sale_availability.invalidate()
        self.addCleanup(sale_availability.invalidate)

        def pull(token, collection, *, since=None, after_id=None, include_deleted=True,
                 limit=5000, timeout=120.0):
            docs = self.MEDICINES if collection == "medicines" else self.PURCHASES
            return [dict(d) for d in docs], {}

        stack = ExitStack()
        self.addCleanup(stack.close)
        for patch in (
            mock.patch("core.sync_prefs.is_online_mode", return_value=True),
            mock.patch("core.server_api.pull_collection", side_effect=pull),
            mock.patch("core.online_catalog._token", return_value="t"),
        ):
            stack.enter_context(patch)

    def test_only_the_batch_bought_later_is_missing(self):
        self.assertEqual(sale_availability.batches_missing_on_online(OLD_BILL), frozenset({22}))


if __name__ == "__main__":
    unittest.main()
