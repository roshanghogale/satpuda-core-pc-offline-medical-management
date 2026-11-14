"""Cash & Expenses on an Online PC (owner, 4 Nov 2026): core/cash_register.online_write.

An Online PC answers the register from its copy of the books (core/online_report_copy.py). A
line typed there is made on the copy and sent to the server at once: a new line takes the
server's id, a changed one goes up with its new version, a removed one is deleted there. If the
server does not take it, the copy is put back. No server here: its answers are stand-ins.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from core import cash_register as cr
from core import db_setup
from core.offline_first.worker import HoldConnection

DAY = "2026-11-04"


class OnlineCash(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="cash_online_")
        path = os.path.join(d, "copy.db")
        c = sqlite3.connect(path)
        db_setup.initialise(c)
        cr.ensure_tables(c)
        c.execute("INSERT INTO cash_days (id, day, opening_cash, created_at, updated_at, version, deleted) "
                  "VALUES (5, ?, 1000, 'x', 'x', 3, 0)", (DAY,))
        c.execute("INSERT INTO cash_expenses (id, day, at, kind, category, description, amount, created_at, "
                  "updated_at, version, deleted) VALUES (3000000007, ?, '10:00', 'out', 'Tea & snacks', 'Tea', 40, "
                  "'x', 'x', 1, 0)", (DAY,))
        c.commit()
        c.close()
        self.conn = sqlite3.connect(path, check_same_thread=False, factory=HoldConnection)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.pushed, self.deleted, self.next_id = [], [], [9001]

        def allocate(collection):
            self.next_id[0] += 1
            return self.next_id[0]

        for p in (mock.patch("core.server_crud.allocate_id", allocate),
                  mock.patch("core.server_crud.upsert_docs", lambda c, docs: self.pushed.append((c, docs)) or {}),
                  mock.patch("core.server_crud.delete_entity", lambda c, i: self.deleted.append((c, i)) or {}),
                  mock.patch.object(cr, "_on_report_copy", lambda: True)):
            p.start()
            self.addCleanup(p.stop)

    def post(self, path, body):
        return cr.handle_post(path, body, self.conn)

    def test_a_new_expense_takes_the_servers_id_and_goes_up(self):
        code, out = self.post("/api/cash/expense", {"date": DAY, "kind": "out", "description": "Auto", "amount": 60})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["saved_id"], 9002)
        self.assertEqual([(c, [d["id"] for d in docs]) for c, docs in self.pushed], [("cash_expenses", [9002])])
        doc = self.pushed[0][1][0]
        self.assertEqual((doc["description"], doc["amount"], doc["day"], doc["version"]), ("Auto", 60.0, DAY, 1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM cash_expenses WHERE id=9002").fetchone()[0], 1)

    def test_an_edit_goes_up_with_its_new_version_and_a_delete_is_deleted_there(self):
        code, _ = self.post("/api/cash/expense", {"date": DAY, "id": 3000000007, "description": "Tea x2", "amount": 80})
        self.assertEqual(code, 200)
        self.assertEqual(self.pushed[0][1][0]["id"], 3000000007)
        self.assertEqual(self.pushed[0][1][0]["version"], 2)
        code, _ = self.post("/api/cash/expense/delete", {"id": 3000000007})
        self.assertEqual(code, 200)
        self.assertEqual(self.deleted, [("cash_expenses", 3000000007)])

    def test_opening_and_close_change_the_days_row(self):
        self.assertEqual(self.post("/api/cash/opening", {"date": DAY, "opening_cash": 1500})[0], 200)
        self.assertEqual(self.pushed[-1][0], "cash_days")
        self.assertEqual(self.pushed[-1][1][0]["opening_cash"], 1500.0)
        code, out = self.post("/api/cash/close", {"date": DAY, "counted_cash": 1400})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.pushed[-1][1][0]["counted_cash"], 1400.0)
        self.assertFalse(out.get("online_mode"))

    def test_when_the_server_refuses_nothing_is_kept(self):
        def refuse(c, docs):
            raise RuntimeError("Server rejected cash_expenses")

        with mock.patch("core.server_crud.upsert_docs", refuse):
            code, out = self.post("/api/cash/expense", {"date": DAY, "description": "Auto", "amount": 60})
        self.assertEqual(code, 400)
        self.assertIn("rejected", out["error"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM cash_expenses").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
