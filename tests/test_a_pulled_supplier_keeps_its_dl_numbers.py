"""A supplier pulled from the store keeps its DL numbers (Nov 2026).

The pull wrote the supplier with INSERT OR REPLACE and no dl_numbers, so the row lost the
DL numbers (and its other columns); the next push of that supplier then cleared them on the
server for every device. A document with DL numbers sets them; one without keeps the PC's.
"""
from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

from core import db_setup, server_entity_sync  # noqa: E402


class APulledSupplierKeepsItsDlNumbers(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        db_setup.initialise(self.conn)
        self.conn.execute(
            "INSERT INTO suppliers (id, name, phone, dl_numbers, created_at) "
            "VALUES (4, 'AGENCY', '1', '20B-1, 21B-1', '2026-01-01 00:00:00')")
        self.conn.commit()

    def pull(self, data):
        doc = {"id": 4, "name": "AGENCY", "phone": "2", "version": 9,
               "updated_at": "2026-11-13T06:00:00.000Z", **data}
        with mock.patch("core.sync_prefs.is_online_mode", return_value=True):
            server_entity_sync.sync_down_doc(self.conn, "suppliers", "4", doc)
        return self.conn.execute(
            "SELECT phone, dl_numbers, created_at FROM suppliers WHERE id=4").fetchone()

    def test_a_document_without_dl_keeps_the_pcs(self):
        phone, dl, created = self.pull({})
        self.assertEqual(phone, "2")
        self.assertEqual(dl, "20B-1, 21B-1")
        self.assertEqual(created, "2026-01-01 00:00:00")

    def test_a_document_with_dl_sets_them(self):
        _, dl, _ = self.pull({"dl_numbers": "20B-9"})
        self.assertEqual(dl, "20B-9")


if __name__ == "__main__":
    unittest.main()
