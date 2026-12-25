"""Delete on one row of Alert & Monitoring > Expired (owner, 15 Dec 2026).

One batch goes: its stock becomes 0 with a write-off record, and nothing else moves.
"""
import os
import sqlite3
import sys
import unittest
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db_setup  # noqa: E402
from core import desktop_alert_service as das  # noqa: E402


def d(n):
    x = date.today() + timedelta(days=n)
    if x.day == 1:
        x -= timedelta(days=1)
    return x.isoformat()


OLD, GOOD = d(-60), d(400)
SHELF = [
    (1, "ZZ TESTMED", "X1", OLD, 50), (2, "ZZ TESTMED", "X2", OLD, 20),
    (3, "ZZ TESTMED", "G1", GOOD, 90), (4, "ZZ TESTMED", "X1", GOOD, 50),
    (5, "ZZ TWIN", "T1", OLD, 7), (6, "ZZ TWIN", "T1", OLD, 7),
    (7, "ZZ OTHER", "X1", OLD, 50),
]


class Offline(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        db_setup.initialise(self.conn)
        self.conn.executemany(
            "INSERT INTO medicines (id,name,type,batch_no,expiry_date,stock_qty,unit,mrp,rate) "
            "VALUES (?,?,'Tablet',?,?,?,'10',10,8)", SHELF)
        self.conn.execute("INSERT INTO sales_items (sale_id,medicine_id,qty) VALUES (1,1,5)")
        self.conn.commit()
        for p in (mock.patch("core.sync_prefs.is_online_mode", return_value=False),
                  mock.patch("core.online_guard.ensure_can_mutate")):
            p.start()
            self.addCleanup(p.stop)

    def rows(self):
        return das.get_alerts(self.conn)["expired"]

    def row(self, name, batch):
        return next(r for r in self.rows() if (r[0], r[1]) == (name, batch))

    def stock(self):
        return {i: (q, h) for i, q, h in self.conn.execute(
            "SELECT id, stock_qty, COALESCE(is_hidden,0) FROM medicines")}

    def delete(self, row, section="expired"):
        return das.alert_action(self.conn, {
            "action": "delete_expired_row", "section": section, "values": row})

    def test_only_that_batch_goes(self):
        before = self.stock()
        res = self.delete(self.row("ZZ TESTMED", "X1"))
        self.assertTrue(res["ok"], res)
        after = self.stock()
        self.assertEqual(after.pop(1), (0, 1))
        before.pop(1)
        self.assertEqual(after, before)  # incl. the good batch with the same number
        self.assertNotIn(("ZZ TESTMED", "X1"), [(r[0], r[1]) for r in res["alerts"]["expired"]])

    def test_it_leaves_one_write_off_and_the_old_bill_line(self):
        self.delete(self.row("ZZ TESTMED", "X1"))
        self.assertEqual(
            [tuple(r) for r in self.conn.execute(
                "SELECT medicine_id, batch_no, quantity, reason, disposal_type FROM stock_disposals")],
            [(1, "X1", 50, "Expired", "writeoff")])
        self.assertEqual(self.conn.execute("SELECT medicine_id, qty FROM sales_items").fetchall(), [(1, 5)])

    def test_the_same_row_twice_deletes_once(self):
        row = self.row("ZZ TESTMED", "X1")
        self.assertTrue(self.delete(row)["ok"])
        self.assertFalse(self.delete(row)["ok"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM stock_disposals").fetchone()[0], 1)

    def test_a_row_sold_from_since_is_refused(self):
        row = self.row("ZZ TESTMED", "X1")
        self.conn.execute("UPDATE medicines SET stock_qty=40 WHERE id=1")
        self.conn.commit()
        res = self.delete(row)
        self.assertFalse(res["ok"])
        self.assertIn("Refresh", res["error"])
        self.assertEqual(self.stock()[1], (40, 0))

    def test_a_good_batch_or_another_list_is_refused(self):
        before = self.stock()
        good = ["ZZ TESTMED", "G1", GOOD[5:7] + "/" + GOOD[2:4], 90]
        self.assertFalse(self.delete(good)["ok"])
        self.assertFalse(self.delete(self.row("ZZ TESTMED", "X1"), "near_expiry")["ok"])
        self.assertFalse(self.delete([])["ok"])
        self.assertEqual(self.stock(), before)

    def test_twin_rows_go_one_at_a_time(self):
        self.assertTrue(self.delete(self.row("ZZ TWIN", "T1"))["ok"])
        self.assertEqual([self.stock()[i] for i in (5, 6)], [(0, 1), (7, 0)])
        self.assertTrue(self.delete(self.row("ZZ TWIN", "T1"))["ok"])
        self.assertEqual([self.stock()[i] for i in (5, 6)], [(0, 1), (0, 1)])


class OfflineFirst(Offline):
    """The same, with the offline-first triggers on: the stock move reaches the journal."""

    def setUp(self):
        super().setUp()
        from core.offline_first import schema

        schema.ensure_schema(self.conn)
        self.conn.commit()

    def test_the_other_devices_are_told(self):
        self.delete(self.row("ZZ TESTMED", "X1"))
        self.assertEqual([tuple(r) for r in self.conn.execute(
            "SELECT medicine_id, delta FROM of_stock_journal")], [(1, -50)])
        self.assertIn("stock_disposals", [r[0] for r in self.conn.execute(
            "SELECT DISTINCT collection FROM of_dirty")])


class Online(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.server = {i: dict(id=i, name=n, type="Tablet", batch_no=b, expiry_date=e, stock_qty=q,
                               unit="10", mrp=10, rate=8, is_hidden=0, version=1)
                       for i, n, b, e, q in SHELF}
        self.queued = []

        def put(doc):
            self.server[int(doc["id"])] = dict(doc)

        for p in (
            mock.patch("core.sync_prefs.is_online_mode", return_value=True),
            mock.patch("core.online_guard.ensure_can_mutate"),
            mock.patch("core.online_catalog.medicines",
                       side_effect=lambda **k: [dict(m) for m in self.server.values()]),
            mock.patch("core.online_catalog.invalidate"),
            mock.patch("core.server_crud.get_doc",
                       side_effect=lambda c, i: dict(self.server.get(int(i)) or {})),
            mock.patch("core.server_crud.upsert_medicine_online", side_effect=put),
            mock.patch("core.server_crud.allocate_id", return_value=900),
            mock.patch("core.online_mutation_queue.enqueue",
                       side_effect=lambda **k: self.queued.append(k)),
            mock.patch.object(das, "get_alerts", return_value={}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def delete(self, qty=50):
        from core.alert_monitoring_service import _fmt_expiry_display

        return das.alert_action(self.conn, {
            "action": "delete_expired_row", "section": "expired",
            "values": ["ZZ TESTMED", "X1", _fmt_expiry_display(OLD), qty]})

    def test_only_that_batch_goes_on_the_server(self):
        res = self.delete()
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.server[1]["stock_qty"], bool(self.server[1]["is_hidden"])), (0, True))
        self.assertEqual([self.server[i]["stock_qty"] for i in range(2, 8)], [20, 90, 50, 7, 7, 50])
        self.assertEqual([(q["collection"], q["payload"]["quantity"], q["payload"]["disposal_type"])
                          for q in self.queued], [("stock_disposals", 50, "writeoff")])

    def test_a_stale_quantity_is_refused(self):
        self.assertFalse(self.delete(qty=45)["ok"])
        self.assertEqual(self.server[1]["stock_qty"], 50)
        self.assertEqual(self.queued, [])


if __name__ == "__main__":
    unittest.main()
