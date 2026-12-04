"""Number blocks overtaken on the server (live store 154, Oct 2026): a data import made
SCB1..SCB4607 and purchases 1..1176 while the PC held blocks 1-200 / 1-50, so its next bill took
a number already in use and the server quarantined it.

While online the worker asks the server (GET /api/sync/v2/number-head) whether the numbers left
in its blocks are still free, drops a block that is not, and reserves a fresh one after every
number issued: the next bill is 501, nothing is quarantined. Offline the blocks are used as they
are. Since 18 Nov 2026 sales bills and since 19 Nov 2026 purchases hold no block (one series)
except on a LAN Main / Counter PC; a block a PC still holds is given back once, so these checks
are about a LAN PC's purchase block. A fake server in memory (tests/fake_sync_server.py, numbering=True); no socket, never 8765.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

from core import db_setup
from core.fy_serial import encode_purchase_no, encode_sales_bill_no
from core.offline_first import ids, numbers, schema, worker
from core.offline_first.runtime import current_fy
from core.offline_first.schema import meta_set
from tests.fake_sync_server import FakeV2Server

FY = current_fy()
INSTALL = "pc-number-head"


def make_store(device: int = 3) -> str:
    fd, path = tempfile.mkstemp(suffix=".db", prefix="of_numhead_")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    db_setup.initialise(conn)
    conn.commit()
    schema.ensure_schema(conn)
    base = device * 1_000_000_000
    meta_set(conn, "device_no", device)
    meta_set(conn, "id_base", base)
    meta_set(conn, "id_max", base + 999_999_999)
    meta_set(conn, "install_id", INSTALL)
    conn.commit()
    conn.close()
    return path


class NumberHead(unittest.TestCase):
    """A LAN Main / Counter PC: it keeps its sales and purchase blocks."""

    LAN = True

    def setUp(self):
        self.server = FakeV2Server(numbering=True)
        self.path = make_store()
        self.till = sqlite3.connect(self.path, check_same_thread=False, timeout=30, factory=ids.OfConnection)
        self.cycle = worker.SyncCycle(self.path)
        self.addCleanup(self._cleanup)
        from unittest import mock

        lan = mock.patch("core.offline_first.numbers.in_lan_role", return_value=self.LAN)
        lan.start()
        self.addCleanup(lan.stop)
        # Registration: the PC reserves its blocks, sales 1-200 and purchases 1-50.
        with self.server.bind(INSTALL):
            for kind, size in numbers.BLOCK_SIZE.items():
                blk = self.server.number_block(INSTALL, kind, FY, size)
                numbers.add_block(self.till, kind, FY, blk["from_serial"], blk["to_serial"])
        self.till.commit()

    def _cleanup(self):
        self.cycle.close()
        self.till.close()
        for s in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + s)
            except OSError:
                pass

    def sync(self):
        with self.server.bind(INSTALL):
            return self.cycle.run_once()

    def sell(self) -> str:
        """Sales bills are one series (18 Nov 2026): the next number after the highest bill here."""
        from core.fy_serial import allocate_bill_number, fy_start_year_in_code

        bill_no = allocate_bill_number(self.till, "SCB", bill_date=f"{FY}-10-07")
        serial = int(bill_no.split("/FY")[0][3:])
        assert fy_start_year_in_code(bill_no) == FY
        self.till.execute(
            "INSERT INTO sales (bill_no, bill_date, total_amount, amount_paid, cash_paid, fy_start_year, fy_serial) "
            "VALUES (?,?,?,?,?,?,?)", (bill_no, f"{FY}-10-07", 100, 100, 100, FY, serial))
        self.till.commit()
        return bill_no

    def buy(self) -> str:
        serial = numbers.take_serial(self.till, "purchases", FY)
        no = encode_purchase_no(serial, FY)
        self.till.execute(
            "INSERT INTO purchases (purchase_no, purchase_date, total_amount, fy_start_year, fy_serial) "
            "VALUES (?,?,?,?,?)", (no, f"{FY}-10-07", 500, FY, serial))
        self.till.commit()
        return no

    def server_numbers(self, kind: str) -> list[str]:
        col = "bill_no" if kind == "sales" else "purchase_no"
        return [d[col] for (c, i), d in self.server.docs.items() if c == kind and not 8_000_000 <= i < 9_000_000]

    def test_purchases_imported_into_the_block_move_the_next_purchase_past_them(self):
        self.assertEqual(self.buy(), encode_purchase_no(1, FY))
        self.sync()
        # The import: purchases 2..1176 now exist on the server.
        self.server.import_bills("purchases", FY, 2, 1176)
        self.cycle.last_number_check = 0.0       # the next check is due
        self.sync()
        self.assertEqual(self.buy(), encode_purchase_no(1177, FY))
        self.sync()
        self.assertEqual(self.server.quarantined, [])
        self.assertIn(encode_purchase_no(1177, FY), self.server_numbers("purchases"))
        # The overtaken block is used up for good: registration cannot hand it back.
        numbers.add_block(self.till, "purchases", FY, 1, 50, 2)
        self.assertEqual(numbers.ranges_left(self.till, FY)["purchases"][0][0], 1178)

    def test_a_dropped_block_is_given_back_to_the_server(self):
        """Its unprinted numbers go back (POST /number-block/release), so the server's next block
        does not start after them and leave a gap in the book (stores 145/149/151/154, Oct 2026)."""
        self.buy()                               # 1 printed here
        self.sync()
        self.server.import_bills("purchases", FY, 2, 500)
        self.cycle.last_number_check = 0.0
        self.sync()
        self.assertIn(("purchases", FY, 1, 2), self.server.released)
        self.assertEqual(self.buy(), encode_purchase_no(501, FY))

    def test_giving_back_never_stops_the_check(self):
        from core.offline_first import client

        real = client.release_block

        def offline(*_a):
            raise OSError("no internet")

        client.release_block = offline
        try:
            client.give_back(FY, [{"kind": "purchases", "from_serial": 1, "next_serial": 5}])
        finally:
            client.release_block = real

    def test_without_the_check_the_same_purchase_is_quarantined(self):
        """What happened on live: the PC keeps its block and prints a number the import holds."""
        self.server.import_bills("purchases", FY, 1, 500)
        self.cycle.last_number_check = 10 ** 12  # no check this time
        self.sync()
        self.assertEqual(self.buy(), encode_purchase_no(1, FY))
        self.sync()
        self.assertEqual(len(self.server.quarantined), 1)

    def test_a_block_whose_numbers_are_free_is_kept(self):
        # Purchases elsewhere in the year do not cost this block anything.
        self.server.import_bills("purchases", FY, 251, 260)
        self.sync()
        self.assertEqual(self.buy(), encode_purchase_no(1, FY))
        self.sync()
        self.assertEqual(self.server.quarantined, [])
        self.assertEqual(numbers.remaining(self.till, "purchases", FY), 49)

    def test_only_a_number_at_or_after_the_next_one_drops_the_block(self):
        for _ in range(3):
            self.buy()                           # 1, 2, 3 printed here
        dropped = numbers.drop_taken(self.till, FY, {"purchases": {"ranges": [{"from": 1, "to": 50, "taken": 3}]}})
        self.assertEqual(dropped, [])            # 3 is this PC's own; 4..50 are free
        dropped = numbers.drop_taken(self.till, FY, {"purchases": {"ranges": [{"from": 4, "to": 50, "taken": 40}]}})
        self.assertEqual([(d["kind"], d["next_serial"], d["taken"]) for d in dropped], [("purchases", 4, 40)])
        self.assertEqual(numbers.remaining(self.till, "purchases", FY), 0)

    def test_offline_the_blocks_are_used_as_they_are(self):
        self.server.import_bills("purchases", FY, 1, 500)

        def offline(*_a, **_k):
            raise ConnectionError("no internet")

        with self.server.bind(INSTALL):
            from core.offline_first import client

            client.number_head = offline
            with self.assertRaises(ConnectionError):
                self.cycle.check_numbers()
        self.assertEqual(numbers.remaining(self.till, "purchases", FY), 50)
        self.assertEqual(self.buy(), encode_purchase_no(1, FY))   # the server will quarantine it
        # Asked again a minute later, not at once and not five minutes later.
        import time

        self.assertAlmostEqual(self.cycle.last_number_check + worker.NUMBER_CHECK_EVERY - time.time(), 60, delta=5)

    def test_the_question_sends_only_the_numbers_left(self):
        for _ in range(10):
            self.buy()
        asked = []
        with self.server.bind(INSTALL):
            from core.offline_first import client

            real = client.number_head
            client.number_head = lambda fy, ranges: (asked.append((fy, ranges)), real(fy, ranges))[1]
            self.cycle.retire_sales_blocks()     # what run_once does first
            self.cycle.check_numbers(force=True)
        self.assertEqual(asked, [(FY, {"purchases": [(11, 50)], "sales": [(1, 200)]})])

    def test_top_up_reserves_what_runs_low(self):
        with self.server.bind(INSTALL):
            self.cycle.retire_sales_blocks()     # keeps both on a LAN PC
            for _ in range(30):
                self.buy()                       # 20 left: under half
            self.cycle.top_up_numbers()
        kinds = [b[1] for b in self.server.blocks]
        self.assertEqual(kinds, ["sales", "purchases", "purchases"])   # setUp's two + one purchases
        self.assertEqual(self.server.released, [])
        self.assertEqual(numbers.remaining(self.till, "sales", FY), 200)
        self.assertEqual(numbers.remaining(self.till, "purchases", FY), 70)


class HeldBlocksGivenBack(NumberHead):
    """Not a LAN PC: sales bills and purchases are one series, so the blocks it still holds
    are used up and given back once, and none is reserved again."""

    LAN = False

    def buy(self) -> str:
        """Purchases are one series (19 Nov 2026): the next number after the highest one here."""
        from core.fy_serial import allocate_purchase_number

        no = allocate_purchase_number(self.till, f"{FY}-10-07")
        serial = int(no.split("/FY")[0])
        self.till.execute(
            "INSERT INTO purchases (purchase_no, purchase_date, total_amount, fy_start_year, fy_serial) "
            "VALUES (?,?,?,?,?)", (no, f"{FY}-10-07", 500, FY, serial))
        self.till.commit()
        return no

    def test_held_blocks_are_used_up_and_given_back_once(self):
        self.assertEqual(self.sell(), encode_sales_bill_no(1, FY))
        self.assertEqual(self.buy(), encode_purchase_no(1, FY))
        self.sync()
        self.assertEqual(self.server.released, [("purchases", FY, 1, 1), ("sales", FY, 1, 1)])
        self.assertEqual(numbers.ranges_left(self.till, FY), {})
        self.sync()
        self.assertEqual(self.server.released, [("purchases", FY, 1, 1), ("sales", FY, 1, 1)])   # once
        self.assertEqual(len(self.server.blocks), 2)          # setUp's two, none reserved again
        self.assertEqual(self.sell(), encode_sales_bill_no(2, FY))
        self.assertEqual(self.buy(), encode_purchase_no(2, FY))

    def test_a_failed_give_back_is_tried_again_next_cycle(self):
        from core.offline_first import client

        def offline(*_a):
            raise OSError("no internet")

        with self.server.bind(INSTALL):
            client.release_block = offline
            self.cycle.retire_sales_blocks()
        self.assertEqual(numbers.remaining(self.till, "sales", FY), 0)  # used up at once
        self.assertEqual(numbers.remaining(self.till, "purchases", FY), 0)
        self.assertEqual(self.server.released, [])
        self.sync()
        self.assertEqual(self.server.released, [("purchases", FY, 1, 1), ("sales", FY, 1, 1)])
        self.sync()
        self.assertEqual(self.server.released, [("purchases", FY, 1, 1), ("sales", FY, 1, 1)])


for _name in [n for n in dir(NumberHead) if n.startswith("test_")]:
    setattr(HeldBlocksGivenBack, _name, None)    # the block checks are for a LAN PC only


class TheRequest(unittest.TestCase):
    def test_number_head_builds_the_read_only_get(self):
        from core.offline_first import client

        seen = {}
        real = client._call
        client._call = lambda method, path, body=None, timeout=60.0: seen.update(m=method, p=path) or {}
        try:
            client.number_head(2026, {"sales": [(51, 200), (401, 600)], "purchases": [(11, 50)]})
            client.number_head(2026, {"sales": [], "purchases": [(1, 50)]})
        finally:
            client._call = real
        self.assertEqual(seen["m"], "GET")
        self.assertEqual(seen["p"], "/api/sync/v2/number-head?fy=2026&purchases=1-50")


if __name__ == "__main__":
    unittest.main()
