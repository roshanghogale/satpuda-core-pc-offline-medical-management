"""Sales bills are ONE series in offline-first (owner, 18 Nov 2026).

Each device used to reserve its own block of 200 sales numbers, so a PC printed SCB4171.. while
the phone printed SCB4277.. -- two series in one book. Now a new sales bill takes the next number
after the highest bill this copy knows; purchases keep their blocks. When two devices print the
same number the server keeps the bill that reached it first and stores the other under a new
number; this PC adopts that number (and its returns follow) without sending anything again.

Everything runs on a temp store file; no server is contacted, never port 8765.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from core import db_setup
from core.fy_serial import encode_purchase_no, encode_sales_bill_no
from core.offline_first import ids, numbers, outbox, schema, worker
from core.offline_first.schema import meta_get, meta_set

FY = 2026
INSTALL = "pc-one-series"


def make_store() -> str:
    fd, path = tempfile.mkstemp(suffix=".db", prefix="of_series_")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    db_setup.initialise(conn)
    conn.commit()
    schema.ensure_schema(conn)
    base = 3 * 1_000_000_000
    meta_set(conn, "device_no", 3)
    meta_set(conn, "id_base", base)
    meta_set(conn, "id_max", base + 999_999_999)
    meta_set(conn, "install_id", INSTALL)
    conn.commit()
    conn.close()
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.path = make_store()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30, factory=ids.OfConnection)
        self.addCleanup(self._cleanup)
        # Not a LAN Main / Counter PC, whatever this machine's own lan_config.json says.
        lan_off = mock.patch("core.offline_first.numbers.in_lan_role", return_value=False)
        lan_off.start()
        self.addCleanup(lan_off.stop)

    def _cleanup(self):
        try:
            self.conn.close()
        except Exception:
            pass
        for s in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + s)
            except OSError:
                pass

    def add_sale(self, serial: int) -> int:
        cur = self.conn.execute(
            "INSERT INTO sales (bill_no, bill_date, total_amount, amount_paid, cash_paid, fy_start_year, fy_serial) "
            "VALUES (?,?,?,?,?,?,?)",
            (encode_sales_bill_no(serial, FY), f"{FY}-11-18", 100, 100, 100, FY, serial),
        )
        self.conn.commit()
        return int(cur.lastrowid)


class NewNumbers(Base):
    def test_a_sale_takes_the_next_number_after_the_highest_bill_even_with_a_sales_block(self):
        from core.billing_service import _allocate_bill_number

        self.add_sale(4170)
        numbers.add_block(self.conn, "sales", FY, 4277, 4476)   # a block the phone-era PC held
        self.conn.commit()
        with mock.patch("core.offline_first.runtime.is_active", return_value=True):
            got = _allocate_bill_number(self.conn, "SCB", bill_date=f"{FY}-11-18")
        self.assertEqual(got, encode_sales_bill_no(4171, FY))
        self.assertEqual(numbers.remaining(self.conn, "sales", FY), 200)   # the block is not used

    def test_a_purchase_still_takes_its_block(self):
        from core.purchase_service import _allocate_purchase_number

        numbers.add_block(self.conn, "purchases", FY, 51, 100)
        self.conn.commit()
        with mock.patch("core.offline_first.runtime.is_active", return_value=True):
            got = _allocate_purchase_number(self.conn, "", purchase_date=f"{FY}-11-18")
        self.assertEqual(got, encode_purchase_no(51, FY))
        self.assertEqual(numbers.remaining(self.conn, "purchases", FY), 49)

    def test_only_purchases_are_reserved(self):
        self.assertEqual(numbers.reserved_kinds(), {"purchases": numbers.BLOCK_SIZE["purchases"]})

    def test_retire_uses_up_sales_blocks_and_queues_them_once(self):
        numbers.add_block(self.conn, "sales", FY, 101, 300, 151)
        numbers.add_block(self.conn, "purchases", FY, 1, 50)
        got = numbers.retire_blocks(self.conn)
        self.assertEqual([(d["kind"], d["from_serial"], d["next_serial"]) for d in got], [("sales", 101, 151)])
        self.assertEqual(numbers.retire_blocks(self.conn), [])        # nothing left to retire
        self.assertEqual(numbers.ranges_left(self.conn, FY), {"purchases": [(1, 50)]})
        # A registration handing the block back cannot bring its numbers back either.
        numbers.add_block(self.conn, "sales", FY, 101, 300, 151)
        self.assertEqual(numbers.remaining(self.conn, "sales", FY), 0)
        given = []
        self.assertEqual(numbers.give_back_retired(self.conn, lambda *a: given.append(a)), 1)
        self.assertEqual(given, [("sales", FY, 101, 151)])
        self.assertEqual(numbers.give_back_retired(self.conn, lambda *a: given.append(a)), 0)
        self.assertEqual(len(given), 1)


class RenumberedOnTheServer(Base):
    def test_a_moved_bill_and_its_return_take_the_servers_number_without_a_new_event(self):
        self.conn.execute("ALTER TABLE sales_returns ADD COLUMN bill_no TEXT")   # where a copy has it
        sid = self.add_sale(4171)
        self.conn.execute(
            "INSERT INTO sales_returns (return_no, sale_id, return_date, refund_amount, bill_no) "
            "VALUES (?,?,?,?,?)", ("SR3-1", sid, f"{FY}-11-18", 10, encode_sales_bill_no(4171, FY)))
        self.conn.commit()
        w = worker.open_worker_connection(self.path)
        self.addCleanup(w.close)
        with worker.write_batch(w):
            outbox.build_events(w, INSTALL)
        evs = [json.loads(p) for (p,) in w.execute("SELECT payload FROM of_events ORDER BY seq")]
        sale_seq = next(int(e["seq"]) for e in evs if e["collection"] == "sales")
        results = []
        for e in evs:
            r = {"seq": e["seq"], "outcome": "applied"}
            if int(e["seq"]) == sale_seq:
                r["result"] = {"bill_no": encode_sales_bill_no(4173, FY), "display_bill_no": "SCB4173",
                               "renumbered_from": encode_sales_bill_no(4171, FY)}
            results.append(r)
        with self.assertLogs("core.offline_first.outbox", level="WARNING") as logs:
            with worker.write_batch(w):
                res = outbox.apply_push_answer(w, {"last_seq": evs[-1]["seq"], "results": results})
        self.assertIn("SCB4171 was stored on the server as SCB4173", "\n".join(logs.output))
        row = w.execute("SELECT bill_no, fy_serial, fy_start_year FROM sales WHERE id=?", (sid,)).fetchone()
        self.assertEqual(tuple(row), (encode_sales_bill_no(4173, FY), 4173, FY))
        self.assertEqual(w.execute("SELECT bill_no FROM sales_returns WHERE sale_id=?", (sid,)).fetchone()[0],
                         encode_sales_bill_no(4173, FY))
        # Nothing queued to send again: the server has it already.
        self.assertEqual(w.execute("SELECT COUNT(*) FROM of_dirty").fetchone()[0], 0)
        self.assertEqual(w.execute("SELECT COUNT(*) FROM of_events WHERE status='pending'").fetchone()[0], 0)
        self.assertEqual(w.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone()[0], "1")
        kept = json.loads(meta_get(w, outbox.RENUMBERED_KEY))
        self.assertEqual([(k["sale_id"], k["from"], k["to"]) for k in kept], [(sid, "SCB4171", "SCB4173")])
        self.assertEqual(len(res["renumbered"]), 1)
        # The next bill follows the highest number this copy knows.
        from core.fy_serial import allocate_bill_number

        self.assertEqual(allocate_bill_number(w, "SCB", bill_date=f"{FY}-11-18"), encode_sales_bill_no(4174, FY))

    def test_a_bill_kept_under_its_number_is_left_alone(self):
        sid = self.add_sale(4171)
        w = worker.open_worker_connection(self.path)
        self.addCleanup(w.close)
        with worker.write_batch(w):
            outbox.build_events(w, INSTALL)
        evs = [json.loads(p) for (p,) in w.execute("SELECT payload FROM of_events ORDER BY seq")]
        with worker.write_batch(w):
            outbox.apply_push_answer(w, {"last_seq": evs[-1]["seq"], "results": [
                {"seq": e["seq"], "outcome": "applied",
                 "result": {"bill_no": encode_sales_bill_no(4171, FY)}} for e in evs]})
        self.assertEqual(w.execute("SELECT bill_no FROM sales WHERE id=?", (sid,)).fetchone()[0],
                         encode_sales_bill_no(4171, FY))
        self.assertIsNone(meta_get(w, outbox.RENUMBERED_KEY))

    def test_the_list_keeps_the_last_fifty(self):
        w = worker.open_worker_connection(self.path)
        self.addCleanup(w.close)
        meta_set(w, outbox.RENUMBERED_KEY, json.dumps([{"sale_id": i} for i in range(50)]))
        sid = self.add_sale(10)
        with worker.write_batch(w):
            outbox.build_events(w, INSTALL)
        evs = [json.loads(p) for (p,) in w.execute("SELECT payload FROM of_events ORDER BY seq")]
        with worker.write_batch(w):
            outbox.apply_push_answer(w, {"last_seq": evs[-1]["seq"], "results": [
                {"seq": e["seq"], "outcome": "applied",
                 "result": {"bill_no": encode_sales_bill_no(11, FY), "renumbered_from": encode_sales_bill_no(10, FY)}}
                for e in evs]})
        kept = json.loads(meta_get(w, outbox.RENUMBERED_KEY))
        self.assertEqual(len(kept), 50)
        self.assertEqual(kept[-1]["sale_id"], sid)
        self.assertEqual(kept[0]["sale_id"], 1)


class LanRolesKeepSalesBlocks(unittest.TestCase):
    """A LAN Main PC and its counters bill at the same moment: they keep the sales blocks."""

    def setUp(self):
        self.path = make_store()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30, factory=ids.OfConnection)
        self.lan_dir = tempfile.mkdtemp(prefix="of_series_lan_")
        os.environ["SATPUDA_LAN_DIR"] = self.lan_dir
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        import shutil

        os.environ.pop("SATPUDA_LAN_DIR", None)
        shutil.rmtree(self.lan_dir, ignore_errors=True)
        self.conn.close()
        for s in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + s)
            except OSError:
                pass

    def _role(self, role: str) -> None:
        from core.lan import config

        config.save({"role": role})

    def test_a_counter_and_a_main_pc_print_from_their_sales_block(self):
        from core.billing_service import _allocate_bill_number

        self.conn.execute(
            "INSERT INTO sales (bill_no, bill_date, total_amount, fy_start_year, fy_serial) VALUES (?,?,?,?,?)",
            (encode_sales_bill_no(4170, FY), f"{FY}-11-18", 10, FY, 4170))
        numbers.add_block(self.conn, "sales", FY, 3001, 3200)
        self.conn.commit()
        for role, want in (("counter", 3001), ("main", 3002)):
            self._role(role)
            self.assertTrue(numbers.sales_from_blocks())
            self.assertIn("sales", numbers.reserved_kinds())
            with mock.patch("core.offline_first.runtime.is_active", return_value=True):
                got = _allocate_bill_number(self.conn, "SCB", bill_date=f"{FY}-11-18")
            self.assertEqual(got, encode_sales_bill_no(want, FY))
        self.assertEqual(numbers.retire_blocks(self.conn), [])          # the block is kept
        self.assertEqual(numbers.remaining(self.conn, "sales", FY), 198)
        self._role("off")
        self.assertFalse(numbers.sales_from_blocks())
        self.assertNotIn("sales", numbers.reserved_kinds())

    def test_a_lan_pc_tops_its_sales_block_up(self):
        from tests.fake_sync_server import FakeV2Server

        self._role("counter")
        server = FakeV2Server(numbering=True)
        cycle = worker.SyncCycle(self.path)
        self.addCleanup(cycle.close)
        with server.bind(INSTALL):
            cycle.retire_sales_blocks()
            cycle.top_up_numbers()
        self.assertEqual(sorted(b[1] for b in server.blocks), ["purchases", "sales"])
        self.assertEqual(server.released, [])


class PulledBillWithALocalNumber(Base):
    """A pulled sale whose number a different local bill (not sent yet) holds: INSERT OR REPLACE
    with the UNIQUE bill_no would have deleted the local bill. Both are kept now."""

    def test_both_bills_are_kept_and_the_local_one_moves_to_the_next_number(self):
        from core.offline_first import pull

        mid = self.conn.execute(
            "INSERT INTO medicines (name, type, stock_qty, unit, mrp, rate, batch_no) VALUES (?,?,?,?,?,?,?)",
            ("TEST MED", "Tablet", 100, "1", 10, 10, "B1")).lastrowid
        mine = self.add_sale(5)
        self.conn.execute("INSERT INTO sales_items (sale_id, medicine_id, qty, rate, amount) VALUES (?,?,?,?,?)",
                          (mine, mid, 2, 10, 20))
        self.conn.commit()
        other = 7_000_000_123                    # another device's bill
        doc = {"id": other, "bill_no": encode_sales_bill_no(5, FY), "bill_date": f"{FY}-11-18",
               "total_amount": 30, "amount_paid": 30, "cash_paid": 30, "fy_start_year": FY, "fy_serial": 99,
               "version": 1, "items": [{"medicine_id": mid, "qty": 3, "rate": 10, "amount": 30}]}
        w = worker.open_worker_connection(self.path)
        self.addCleanup(w.close)
        with self.assertLogs("core.offline_first.outbox", level="WARNING") as logs:
            with worker.write_batch(w, capture_paused=True):
                pull.apply_page(w, [{"collection": "sales", "local_id": other, "operation": "upsert",
                                     "doc": doc, "entity_version": 1}], to_revision=1)
        self.assertIn("SCB5 here was moved to SCB6", "\n".join(logs.output))
        rows = dict(w.execute("SELECT id, bill_no FROM sales").fetchall())
        self.assertEqual(rows, {mine: encode_sales_bill_no(6, FY), other: encode_sales_bill_no(5, FY)})
        self.assertEqual(w.execute("SELECT fy_serial FROM sales WHERE id=?", (mine,)).fetchone()[0], 6)
        # The pulled doc said fy_serial 99; its number says 5, and the number wins.
        self.assertEqual(w.execute("SELECT fy_serial FROM sales WHERE id=?", (other,)).fetchone()[0], 5)
        self.assertEqual(w.execute("SELECT medicine_id, qty FROM sales_items WHERE sale_id=?", (mine,)).fetchall(),
                         [(mid, 2)])
        self.assertEqual(w.execute("SELECT qty FROM sales_items WHERE sale_id=?", (other,)).fetchall(), [(3,)])
        kept = json.loads(meta_get(w, outbox.RENUMBERED_KEY))
        self.assertEqual([(k["sale_id"], k["from"], k["to"]) for k in kept], [(mine, "SCB5", "SCB6")])
        self.assertEqual(w.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone()[0], "1")
        # The local bill is still waiting to go up, and goes with its new number.
        with worker.write_batch(w):
            outbox.build_events(w, INSTALL)
        sent = [json.loads(p)["doc"] for (p,) in w.execute(
            "SELECT payload FROM of_events WHERE collection='sales' AND local_id=?", (mine,))]
        self.assertEqual([d["bill_no"] for d in sent], [encode_sales_bill_no(6, FY)])

    def test_the_same_bill_pulled_again_moves_nothing(self):
        sid = self.add_sale(7)
        self.assertIsNone(outbox.make_room_for_pulled_bill(self.conn, sid, encode_sales_bill_no(7, FY)))
        self.assertIsNone(outbox.make_room_for_pulled_bill(self.conn, sid + 1, encode_sales_bill_no(8, FY)))


if __name__ == "__main__":
    unittest.main()
