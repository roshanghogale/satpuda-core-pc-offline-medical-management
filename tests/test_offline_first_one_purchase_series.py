"""Purchases are ONE series in offline-first (owner, 19 Nov 2026), as sales bills since 18 Nov.

Each device used to reserve its own block of 50 purchase numbers, so a PC printed purchase 77
while the shop was already at 129. Now a new purchase takes the next number after the highest
purchase this copy knows (a LAN Main / Counter PC keeps its block). When two devices make the
same number the server keeps the purchase that reached it first and stores the other under a
new number; this PC adopts that number without sending anything again, and its returns follow
(they link by purchase_id). A pulled purchase on a number a different local purchase holds
moves the local one first, so INSERT OR REPLACE on the UNIQUE purchase_no never deletes it.

Everything runs on a temp store file and a fake server in memory; never port 8765.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from core import db_setup
from core.fy_serial import encode_purchase_no
from core.offline_first import ids, numbers, outbox, schema, worker
from core.offline_first.schema import meta_get, meta_set

FY = 2026
INSTALL = "pc-one-purchase-series"


def make_store() -> str:
    fd, path = tempfile.mkstemp(suffix=".db", prefix="of_pseries_")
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
    LAN = False

    def setUp(self):
        self.path = make_store()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30, factory=ids.OfConnection)
        self.addCleanup(self._cleanup)
        lan = mock.patch("core.offline_first.numbers.in_lan_role", return_value=self.LAN)
        lan.start()
        self.addCleanup(lan.stop)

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

    def add_purchase(self, serial: int, conn=None) -> int:
        conn = conn or self.conn
        cur = conn.execute(
            "INSERT INTO purchases (purchase_no, purchase_date, total_amount, final_amount, fy_start_year, fy_serial) "
            "VALUES (?,?,?,?,?,?)",
            (encode_purchase_no(serial, FY), f"{FY}-11-19", 500, 500, FY, serial),
        )
        conn.commit()
        return int(cur.lastrowid)

    def allocate(self) -> str:
        from core.purchase_service import _allocate_purchase_number

        with mock.patch("core.offline_first.runtime.is_active", return_value=True):
            return _allocate_purchase_number(self.conn, "", purchase_date=f"{FY}-11-19")

    def worker_conn(self):
        w = worker.open_worker_connection(self.path)
        self.addCleanup(w.close)
        return w

    def events(self, w) -> list[dict]:
        with worker.write_batch(w):
            outbox.build_events(w, INSTALL)
        return [json.loads(p) for (p,) in w.execute("SELECT payload FROM of_events ORDER BY seq")]


class NewNumbers(Base):
    def test_a_purchase_takes_the_next_number_after_the_highest_even_with_a_block(self):
        self.add_purchase(129)
        numbers.add_block(self.conn, "purchases", FY, 51, 100, 77)   # the block that printed 77
        self.conn.commit()
        self.assertEqual(self.allocate(), encode_purchase_no(130, FY))
        self.assertEqual(numbers.remaining(self.conn, "purchases", FY), 24)   # the block is not used

    def test_nothing_is_reserved_and_a_held_purchase_block_is_given_back_once(self):
        self.assertFalse(numbers.purchases_from_blocks())
        self.assertEqual(numbers.reserved_kinds(), {})
        numbers.add_block(self.conn, "purchases", FY, 51, 100, 77)
        got = numbers.retire_blocks(self.conn)
        self.assertEqual([(d["kind"], d["from_serial"], d["next_serial"]) for d in got], [("purchases", 51, 77)])
        self.assertEqual(numbers.retire_blocks(self.conn), [])
        numbers.add_block(self.conn, "purchases", FY, 51, 100, 77)        # registration hands it back
        self.assertEqual(numbers.remaining(self.conn, "purchases", FY), 0)
        given = []
        self.assertEqual(numbers.give_back_retired(self.conn, lambda *a: given.append(a)), 1)
        self.assertEqual(numbers.give_back_retired(self.conn, lambda *a: given.append(a)), 0)
        self.assertEqual(given, [("purchases", FY, 51, 77)])

    def test_registration_reserves_no_purchase_block(self):
        from tests.fake_sync_server import FakeV2Server

        server = FakeV2Server(numbering=True)
        cycle = worker.SyncCycle(self.path)
        self.addCleanup(cycle.close)
        with server.bind(INSTALL):
            cycle.retire_sales_blocks()
            cycle.top_up_numbers()
        self.assertEqual(server.blocks, [])


class LanRoleKeepsThePurchaseBlock(Base):
    LAN = True

    def test_a_lan_pc_numbers_from_its_purchase_block_then_falls_back(self):
        self.add_purchase(129)
        numbers.add_block(self.conn, "purchases", FY, 201, 202)
        self.conn.commit()
        self.assertTrue(numbers.purchases_from_blocks())
        self.assertIn("purchases", numbers.reserved_kinds())
        self.assertEqual(self.allocate(), encode_purchase_no(201, FY))
        self.assertEqual(self.allocate(), encode_purchase_no(202, FY))
        self.assertEqual(self.allocate(), encode_purchase_no(130, FY))   # block used up: local rule
        self.assertEqual(numbers.retire_blocks(self.conn), [])


class RenumberedOnTheServer(Base):
    def _answer(self, w, evs, result_for_purchase):
        pseq = next(int(e["seq"]) for e in evs if e["collection"] == "purchases")
        results = []
        for e in evs:
            r = {"seq": e["seq"], "outcome": "applied"}
            if int(e["seq"]) == pseq:
                r["result"] = result_for_purchase
            results.append(r)
        with worker.write_batch(w):
            return outbox.apply_push_answer(w, {"last_seq": evs[-1]["seq"], "results": results})

    def test_a_moved_purchase_and_its_return_take_the_servers_number_without_a_new_event(self):
        pid = self.add_purchase(129)
        self.conn.execute("ALTER TABLE purchase_returns ADD COLUMN purchase_no TEXT")   # where a copy has it
        self.conn.execute(
            "INSERT INTO purchase_returns (return_no, purchase_id, return_date, refund_amount, purchase_no) "
            "VALUES (?,?,?,?,?)", ("PR3-1", pid, f"{FY}-11-19", 10, encode_purchase_no(129, FY)))
        self.conn.commit()
        w = self.worker_conn()
        evs = self.events(w)
        with self.assertLogs("core.offline_first.outbox", level="WARNING") as logs:
            res = self._answer(w, evs, {
                "purchase_no": encode_purchase_no(130, FY), "display_purchase_no": "130",
                "fy_label": "FY 2026-27", "renumbered_from": encode_purchase_no(129, FY)})
        self.assertIn("purchase 129 was stored on the server as 130", "\n".join(logs.output))
        row = w.execute("SELECT purchase_no, fy_serial, fy_start_year FROM purchases WHERE id=?", (pid,)).fetchone()
        self.assertEqual(tuple(row), (encode_purchase_no(130, FY), 130, FY))
        self.assertEqual(w.execute("SELECT purchase_no FROM purchase_returns WHERE purchase_id=?", (pid,)).fetchone()[0],
                         encode_purchase_no(130, FY))
        # The return goes up with the purchase's new number (read from the purchase).
        from core.server_entity_sync import build_purchase_return_payload

        rid = w.execute("SELECT id FROM purchase_returns WHERE purchase_id=?", (pid,)).fetchone()[0]
        self.assertEqual(build_purchase_return_payload(w, rid)["purchase_no"], encode_purchase_no(130, FY))
        # Nothing queued to send again: the server has it already.
        self.assertEqual(w.execute("SELECT COUNT(*) FROM of_dirty").fetchone()[0], 0)
        self.assertEqual(w.execute("SELECT COUNT(*) FROM of_events WHERE status='pending'").fetchone()[0], 0)
        self.assertEqual(w.execute("SELECT v FROM of_flags WHERE k='capture'").fetchone()[0], "1")
        kept = json.loads(meta_get(w, outbox.RENUMBERED_KEY))
        self.assertEqual([(k["kind"], k["purchase_id"], k["from"], k["to"]) for k in kept],
                         [("purchase", pid, "129", "130")])
        self.assertEqual(len(res["renumbered"]), 1)
        from core.fy_serial import allocate_purchase_number

        self.assertEqual(allocate_purchase_number(w, f"{FY}-11-19"), encode_purchase_no(131, FY))

    def test_a_short_number_in_the_answer_keeps_the_year(self):
        pid = self.add_purchase(129)
        w = self.worker_conn()
        evs = self.events(w)
        with self.assertLogs("core.offline_first.outbox", level="WARNING"):
            self._answer(w, evs, {"purchase_no": "130", "renumbered_from": "129"})
        self.assertEqual(w.execute("SELECT purchase_no FROM purchases WHERE id=?", (pid,)).fetchone()[0],
                         encode_purchase_no(130, FY))

    def test_a_purchase_kept_under_its_number_is_left_alone(self):
        pid = self.add_purchase(129)
        w = self.worker_conn()
        evs = self.events(w)
        for answer in ({"purchase_no": encode_purchase_no(129, FY), "display_purchase_no": "129"},
                       {"purchase_no": "129"}, {"bill_no": "SCB5/FY2026-27"}, {}):
            self._answer(w, evs, answer)
        self.assertEqual(w.execute("SELECT purchase_no FROM purchases WHERE id=?", (pid,)).fetchone()[0],
                         encode_purchase_no(129, FY))
        self.assertIsNone(meta_get(w, outbox.RENUMBERED_KEY))


class PulledPurchaseWithALocalNumber(Base):
    def test_both_purchases_are_kept_and_the_local_one_moves_to_the_next_number(self):
        from core.offline_first import pull

        mine = self.add_purchase(129)
        other = 7_000_000_321                    # the phone's purchase
        doc = {"id": other, "purchase_no": encode_purchase_no(129, FY), "purchase_date": f"{FY}-11-19",
               "total_amount": 800, "final_amount": 800, "fy_start_year": FY, "fy_serial": 99,
               "version": 1, "items": []}
        w = self.worker_conn()
        with self.assertLogs("core.offline_first.outbox", level="WARNING") as logs:
            with worker.write_batch(w, capture_paused=True):
                pull.apply_page(w, [{"collection": "purchases", "local_id": other, "operation": "upsert",
                                     "doc": doc, "entity_version": 1}], to_revision=1)
        self.assertIn("purchase 129 here was moved to 130", "\n".join(logs.output))
        rows = dict(w.execute("SELECT id, purchase_no FROM purchases").fetchall())
        self.assertEqual(rows, {mine: encode_purchase_no(130, FY), other: encode_purchase_no(129, FY)})
        self.assertEqual(w.execute("SELECT fy_serial FROM purchases WHERE id=?", (mine,)).fetchone()[0], 130)
        # The pulled doc said fy_serial 99; its number says 129, and the number wins.
        self.assertEqual(w.execute("SELECT fy_serial FROM purchases WHERE id=?", (other,)).fetchone()[0], 129)
        kept = json.loads(meta_get(w, outbox.RENUMBERED_KEY))
        self.assertEqual([(k["purchase_id"], k["from"], k["to"], k["why"]) for k in kept], [(mine, "129", "130", "pulled")])
        # The local purchase is still waiting to go up, and goes with its new number.
        with worker.write_batch(w):
            outbox.build_events(w, INSTALL)
        sent = [json.loads(p)["doc"] for (p,) in w.execute(
            "SELECT payload FROM of_events WHERE collection='purchases' AND local_id=?", (mine,))]
        self.assertEqual([d["purchase_no"] for d in sent], [encode_purchase_no(130, FY)])

    def test_the_same_purchase_pulled_again_moves_nothing(self):
        pid = self.add_purchase(7)
        self.assertIsNone(outbox.make_room_for_pulled_purchase(self.conn, pid, encode_purchase_no(7, FY)))
        self.assertIsNone(outbox.make_room_for_pulled_purchase(self.conn, pid + 1, encode_purchase_no(8, FY)))


class TwoDevicesOneSeries(Base):
    def test_the_phones_purchase_129_and_this_pcs_129_end_as_129_and_130(self):
        from tests.fake_sync_server import FakeV2Server

        server = FakeV2Server(renumber=True)
        self.add_purchase(128)
        mine = self.add_purchase(129)
        # The phone made 129 first; the server has it, this PC has not pulled it yet.
        phone = {"id": 7_000_000_555, "purchase_no": encode_purchase_no(129, FY), "purchase_date": f"{FY}-11-19",
                 "total_amount": 800, "final_amount": 800, "fy_start_year": FY, "fy_serial": 129,
                 "version": 1, "items": []}
        server.docs[("purchases", phone["id"])] = dict(phone)
        server._note("purchases", phone["id"], "upsert", phone)
        cycle = worker.SyncCycle(self.path)
        self.addCleanup(cycle.close)
        with server.bind(INSTALL):
            for _ in range(3):
                cycle.run_once()
        self.assertEqual(server.quarantined, [])
        w = self.worker_conn()
        rows = dict(w.execute("SELECT id, purchase_no FROM purchases WHERE id IN (?,?)", (mine, phone["id"])).fetchall())
        self.assertEqual(rows, {mine: encode_purchase_no(130, FY), phone["id"]: encode_purchase_no(129, FY)})
        on_server = sorted(d["purchase_no"] for (c, _i), d in server.docs.items() if c == "purchases")
        self.assertEqual(on_server, sorted(encode_purchase_no(n, FY) for n in (128, 129, 130)))
        self.assertEqual(server.docs[("purchases", mine)]["purchase_no"], encode_purchase_no(130, FY))
        self.assertEqual(w.execute("SELECT COUNT(*) FROM of_events WHERE status='pending'").fetchone()[0], 0)

    def test_a_purchase_the_server_moves_on_push_is_adopted_here(self):
        from tests.fake_sync_server import FakeV2Server

        server = FakeV2Server(renumber=True)
        server.import_bills("purchases", FY, 129, 129)    # held on the server, not in the feed
        mine = self.add_purchase(129)
        cycle = worker.SyncCycle(self.path)
        self.addCleanup(cycle.close)
        with self.assertLogs("core.offline_first.outbox", level="WARNING") as logs:
            with server.bind(INSTALL):
                cycle.run_once()
        self.assertIn("purchase 129 was stored on the server as 130", "\n".join(logs.output))
        self.assertEqual(server.docs[("purchases", mine)]["purchase_no"], encode_purchase_no(130, FY))
        w = self.worker_conn()
        self.assertEqual(w.execute("SELECT purchase_no, fy_serial FROM purchases WHERE id=?", (mine,)).fetchone(),
                         (encode_purchase_no(130, FY), 130))
        self.assertEqual(w.execute("SELECT COUNT(*) FROM of_events WHERE status='pending'").fetchone()[0], 0)
        self.assertEqual(w.execute("SELECT COUNT(*) FROM of_dirty").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
