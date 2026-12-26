"""Contacts stores customer/supplier names the way bills do, and refuses a second row.

Found while seeding a demo shop (26 Dec 2026): a supplier added from Settings -> Contacts
kept the typed case ("Om Pharma Distributors"), while Purchase save stores the party name
upper-cased ("OM PHARMA DISTRIBUTORS"). The first purchase from that supplier therefore made
a second supplier row, and the shop's due and ledger were split between the two. Sales did
the same to customers added from Contacts.

Now Contacts upper-cases on add and update (single spaces, trimmed) and an add that matches
an existing row in any case is refused with a message that points at the existing row.
Offline only; a fake store, nothing reaches a server.
"""
from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

from core import db_setup
from core import desktop_settings_service as dss
from core import purchase_service


class ContactsKeepOneRowPerPartyName(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        db_setup.initialise(self.conn, seed_profile=False)
        self._patches = [
            mock.patch("core.sync_prefs.is_online_mode", return_value=False),
            mock.patch("core.online_guard.ensure_can_mutate", return_value=None),
            mock.patch("core.sync_coordinator.after_supplier_saved", return_value=None),
            mock.patch("core.sync_coordinator.after_customer_saved", return_value=None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.conn.close()

    def _names(self, table):
        return [r[0] for r in self.conn.execute(f"SELECT name FROM {table} ORDER BY id")]

    def test_supplier_added_from_contacts_matches_the_purchase_row(self):
        dss._mutate_contact(self.conn, {"action": "add", "kind": "supplier",
                                        "name": "  Om  Pharma Distributors ", "phone": "9000000001"})
        self.assertEqual(self._names("suppliers"), ["OM PHARMA DISTRIBUTORS"])
        # the first purchase from this supplier reuses the row instead of making a second one
        sid = purchase_service.get_or_create_supplier(
            self.conn, "Om Pharma Distributors", "", "9000000001", "", "")
        self.assertEqual(self._names("suppliers"), ["OM PHARMA DISTRIBUTORS"])
        self.assertEqual(sid, self.conn.execute("SELECT id FROM suppliers").fetchone()[0])

    def test_second_supplier_with_the_same_name_in_another_case_is_refused(self):
        dss._mutate_contact(self.conn, {"action": "add", "kind": "supplier", "name": "ZZ TEST AGENCIES"})
        with self.assertRaises(ValueError) as cm:
            dss._mutate_contact(self.conn, {"action": "add", "kind": "supplier", "name": "zz test agencies"})
        self.assertIn("already exists", str(cm.exception))
        self.assertEqual(self._names("suppliers"), ["ZZ TEST AGENCIES"])

    def test_supplier_update_is_stored_upper_cased(self):
        dss._mutate_contact(self.conn, {"action": "add", "kind": "supplier", "name": "ZZ TEST AGENCIES"})
        sid = self.conn.execute("SELECT id FROM suppliers").fetchone()[0]
        dss._mutate_contact(self.conn, {"action": "update", "kind": "supplier", "id": sid,
                                        "name": "zz test agencies pvt", "phone": "", "gstin": "", "address": ""})
        self.assertEqual(self._names("suppliers"), ["ZZ TEST AGENCIES PVT"])

    def test_customer_added_from_contacts_is_upper_cased_and_not_doubled(self):
        dss._mutate_contact(self.conn, {"action": "add", "kind": "customer",
                                        "name": "Zz Test Customer", "phone": "", "address": "ZZ VILLAGE"})
        self.assertEqual(self._names("customers")[-1], "ZZ TEST CUSTOMER")
        with self.assertRaises(ValueError):
            dss._mutate_contact(self.conn, {"action": "add", "kind": "customer",
                                            "name": "ZZ TEST CUSTOMER", "phone": "", "address": ""})
        self.assertEqual(self._names("customers").count("ZZ TEST CUSTOMER"), 1)


if __name__ == "__main__":
    unittest.main()
