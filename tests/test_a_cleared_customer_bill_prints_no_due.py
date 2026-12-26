"""A bill whose customer owes nothing now prints no due lines (owner, 16 Nov 2026).

"jr nil asl tr nil chapa nka pre due dakhvu jr asla tr dakhva": a bill keeps the Prev Due
it was made with. A shop cleared a patient's bills a week later, and every reprint still
said "Prev Due 2257 / Total Due 2257" -- paper a customer can hold up as a claim. Now the
Prev Due / Bill Due / Total Due lines print only while the customer still owes something.
"""
from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

from core import bill_output, db_setup
from core.bill_render_utils import bill_due_display, total_due_display
from core.dot_matrix_print import format_bill_text
from core.micropro_bill import totals
from tests._bill_fixtures import PROFILE, isolated_bill_settings

SETTINGS = {"show_customer_due": True, "dot_matrix_due_lines": True}


def due_labels(ctx) -> set[str]:
    rows = {label for label, *_ in totals(ctx, dict(SETTINGS), dues=True)}
    text = format_bill_text(ctx, dict(SETTINGS))
    for label in ("Prev Due", "Bill Due", "Total Due"):
        if label in text:
            rows.add(label)
    return rows & {"Prev Due", "Bill Due", "Total Due"}


class OnThisPc(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        db_setup.initialise(self.conn)
        c = self.conn
        c.executemany("INSERT INTO customers (id, name) VALUES (?, ?)",
                      [(1, "PAID UP"), (2, "STILL OWES")])
        c.execute("INSERT INTO medicines (id, name, mrp) VALUES (1, 'TEST INJ', 100)")
        # (id, customer, total, paid, previous_due recorded on the day)
        bills = [
            (1, 1, 1574.0, 0.0, 0.0),        # credit bill, cleared later
            (2, 1, 683.0, 0.0, 1574.0),      # credit bill, cleared later
            (3, 1, 2083.6, 2083.6, 2257.0),  # paid; the day's Prev Due 2257
            (4, 2, 500.0, 0.0, 0.0),         # still unpaid
            (5, 2, 300.0, 300.0, 500.0),     # paid; customer still owes the 500
        ]
        c.executemany(
            "INSERT INTO sales (id, bill_no, customer_id, bill_date, total_amount, discount, "
            "amount_paid, cash_paid, previous_due) VALUES (?, 'SCB'||?, ?, '2026-11-03', ?, 0, ?, ?, ?)",
            [(i, i, cu, t, p, p, pd) for i, cu, t, p, pd in bills],
        )
        c.executemany(
            "INSERT INTO sales_items (sale_id, medicine_id, qty, rate, amount) VALUES (?, 1, 1, ?, ?)",
            [(i, t, t) for i, _cu, t, _p, _pd in bills],
        )
        # The shop clears customer 1's two credit bills with a payment a week later.
        c.execute("INSERT INTO customer_payments (customer_id, amount, payment_date) "
                  "VALUES (1, 2257, '2026-11-10')")

    def tearDown(self):
        self.conn.close()

    def reprint(self, sale_id: int):
        with isolated_bill_settings(), \
                mock.patch("core.sync_prefs.is_online_mode", return_value=False), \
                mock.patch("core.pharmacy_profile_io.fetch_pharmacy_profile_row",
                           return_value=PROFILE):
            _, ctx, _ = bill_output._load_sale_data(self.conn, sale_id)
        return ctx

    def test_a_cleared_customer_gets_no_due_lines(self):
        for sale_id in (2, 3):
            ctx = self.reprint(sale_id)
            self.assertTrue(ctx.due_cleared_now)
            self.assertEqual((ctx.previous_due, bill_due_display(ctx), total_due_display(ctx)),
                             (0.0, 0.0, 0.0))
            self.assertEqual(due_labels(ctx), set())

    def test_a_customer_who_still_owes_keeps_the_bills_lines(self):
        ctx = self.reprint(5)
        self.assertFalse(ctx.due_cleared_now)
        self.assertEqual(ctx.previous_due, 500.0)
        self.assertEqual(total_due_display(ctx), 500.0)
        self.assertEqual(due_labels(ctx), {"Prev Due", "Total Due"})
        ctx = self.reprint(4)
        self.assertEqual(bill_due_display(ctx), 500.0)
        self.assertIn("Bill Due", due_labels(ctx))

    def test_a_new_credit_bill_right_after_a_cleared_one_shows_its_due(self):
        self.assertTrue(self.reprint(3).due_cleared_now)
        self.conn.execute(
            "INSERT INTO sales (id, bill_no, customer_id, bill_date, total_amount, discount, "
            "amount_paid, cash_paid, previous_due) VALUES (6, 'SCB6', 1, '2026-11-16', 400, 0, 0, 0, 0)")
        self.conn.execute(
            "INSERT INTO sales_items (sale_id, medicine_id, qty, rate, amount) VALUES (6, 1, 1, 400, 400)")
        ctx = self.reprint(6)
        self.assertFalse(ctx.due_cleared_now)
        self.assertEqual(bill_due_display(ctx), 400.0)
        self.assertIn("Bill Due", due_labels(ctx))


class Online(unittest.TestCase):
    """Online the bill comes from the server and so does the customer's due today."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        db_setup.initialise(self.conn)

    def tearDown(self):
        self.conn.close()

    def reprint(self, due_now):
        doc = {
            "bill_no": "SCB5109", "bill_date": "2026-11-03", "customer_id": 139,
            "customer_name": "TEST PATIENT", "total_amount": 2083.6, "discount": 0,
            "amount_paid": 2083.6, "cash_paid": 2083.6, "previous_due": 2257.0,
            "items": [{"medicine_id": 7, "medicine_name": "TEST INJ", "qty": 1,
                       "rate": 2083.6, "amount": 2083.6}],
        }
        asked = []
        with isolated_bill_settings(), \
                mock.patch("core.sync_prefs.is_online_mode", return_value=True), \
                mock.patch("core.server_crud.get_doc", return_value=doc), \
                mock.patch("core.online_catalog.medicine_by_id", return_value={}), \
                mock.patch("core.online_catalog.find_customer_by_id",
                           return_value={"id": 139, "name": "TEST PATIENT"}), \
                mock.patch("core.desktop_settings_service.online_customer_remaining_due",
                           side_effect=lambda cid, name="": asked.append(cid) or due_now), \
                mock.patch("core.pharmacy_profile_io.fetch_pharmacy_profile_row",
                           return_value=PROFILE):
            _, ctx, _ = bill_output._load_sale_data(self.conn, 58356)
        return ctx, asked

    def test_cleared_on_the_server_prints_no_due(self):
        ctx, asked = self.reprint(0.0)
        self.assertEqual(asked, [139])
        self.assertEqual(due_labels(ctx), set())

    def test_still_owing_keeps_the_lines(self):
        ctx, _ = self.reprint(120.0)
        self.assertEqual(ctx.previous_due, 2257.0)
        self.assertEqual(due_labels(ctx), {"Prev Due", "Total Due"})

    def test_server_not_reachable_prints_as_before(self):
        ctx, _ = self.reprint(None)
        self.assertFalse(ctx.due_cleared_now)
        self.assertEqual(due_labels(ctx), {"Prev Due", "Total Due"})


class ABillWithNoDueAsksNothing(unittest.TestCase):
    def test_no_lookup_when_nothing_would_print(self):
        from core.bill_config import BillContext

        ctx = BillContext(grand_total=100.0, amount_paid=100.0)
        with mock.patch.object(bill_output, "_customer_due_now") as look:
            bill_output.hide_dues_when_customer_cleared(None, ctx, 5, "X")
        look.assert_not_called()


if __name__ == "__main__":
    unittest.main()
