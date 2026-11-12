"""A purchase shows again only the row it stocked; other hidden batches of the name stay hidden.

Owner, Nov 2026: a shop's stock "jumped" on every purchase bill. The bill itself was right (10 +
2 free strips = 120 tablets on its batch), but saving it showed again EVERY hidden row of the same
medicine name, and a hidden row keeps its old figure (one batch had 122 tablets left over from a
row the bills never took stock from). The same happened on "order received" (every hidden row of
the name with stock) and on a phone stock import (every hidden row with stock in the store).

Now only the row the purchase stocked is shown again. Made-up medicine; nothing reaches a server.
"""
from __future__ import annotations

import os
import unittest

from core import purchase_service, reorder_service
from tests import test_a_loose_purchase_line_stocks_its_own_pack as loose

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class APurchaseOfOneBatch(loose.OfflineALooseLine):
    def setUp(self):
        super().setUp()
        self.conn.execute("UPDATE medicines SET is_hidden=1 WHERE id=20")
        self.conn.execute(
            "INSERT INTO medicines (id, name, type, unit, stock_qty, batch_no, expiry_date, "
            "is_hidden, created_at) VALUES (21, 'MOLICOLD TAB', 'Tablet', '10', 122, 'OLD1', "
            "'2027-06-30', 1, '2026-01-01 09:00:00')")
        self.conn.commit()

    def shown(self, mid):
        return self.conn.execute(
            "SELECT stock_qty, COALESCE(is_hidden, 0) FROM medicines WHERE id=?", (mid,)).fetchone()

    def test_shows_its_own_row_and_leaves_the_other_batch_hidden(self):
        purchase_service.save_purchase(self.conn, 1, "2026-11-10", "INV-U", self.calc(),
                                       [dict(self.line(10, 10), free_qty=2)])
        self.assertEqual(self.shown(20), (121, 0))
        self.assertEqual(self.shown(21), (122, 1))

    def test_order_received_leaves_hidden_rows_hidden(self):
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(pending_orders)")}
        fields = {"id": 1, "medicine_name": "MOLICOLD TAB", "status": "pending"}
        if "pack_size" in cols:
            fields["pack_size"] = "10"
        self.conn.execute(
            f"INSERT INTO pending_orders ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
            tuple(fields.values()))
        self.conn.commit()
        reorder_service.mark_order_received(self.conn, 1)
        self.assertEqual(self.shown(21), (122, 1))


class NoWholeNameOrWholeStoreUnhide(unittest.TestCase):
    def read(self, *parts):
        return open(os.path.join(ROOT, *parts), encoding="utf-8").read()

    def test_the_purchase_save_has_no_same_name_unhide(self):
        src = self.read("core", "purchase_service.py")
        self.assertNotIn("WHERE UPPER(TRIM(name))=UPPER(TRIM(?)) AND COALESCE(is_hidden, 0)=1", src)

    def test_the_phone_import_has_no_store_wide_unhide(self):
        src = self.read("core", "mobile_import_apply.py")
        self.assertNotIn("WHERE COALESCE(stock_qty,0)>0 AND COALESCE(is_hidden,0)=1", src)


if __name__ == "__main__":
    unittest.main()
