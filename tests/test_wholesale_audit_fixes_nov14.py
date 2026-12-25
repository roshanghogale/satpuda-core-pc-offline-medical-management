"""Wholesale fixes from the 14 Nov 2026 review.

* A GSTIN typed on the bill is checked (a picked party's box never was).
* A reprint keeps the CGST+SGST / IGST split the bill was saved with, whatever the shop's
  GSTIN says today.
* An unchanged bill opened and saved again keeps its amounts (rate and disc % worked back
  from paise amounts drifted).
* A Rate B / C cleared on a purchase line is cleared on its batch too.
* A dot-matrix PC prints the slot's page copies of a wholesale invoice.
Everything runs on in-memory stores; no server is touched.
"""
from __future__ import annotations

import os
import random
import unittest

from core import wholesale_sale as ws
from tests.test_wholesale_tax_invoice import OTHER_BUYER, _lines, _offline, _store


class TheWholesaleFixes(unittest.TestCase):
    def setUp(self):
        for p in _offline():
            p.start()
            self.addCleanup(p.stop)
        self.conn = _store()
        self.addCleanup(self.conn.close)

    def _save(self, **over):
        from core.desktop_sales_service import save_sale

        body = {"invoice_mode": "wholesale", "customer_id": 1, "bill_date": "2026-10-18",
                "items": _lines(), "payment_mode": "Due"}
        body.update(over)
        return save_sale(self.conn, body)

    def test_a_wrong_gstin_typed_on_the_bill_is_refused(self):
        res = self._save(buyer_gstin="27ABCDE1234F1Z")       # 14 characters
        self.assertFalse(res.get("ok"), res)
        self.assertEqual(res.get("code"), "bad_gstin")
        bad_check = OTHER_BUYER[:-1] + ("A" if OTHER_BUYER[-1] != "A" else "B")
        self.assertEqual(self._save(buyer_gstin=bad_check).get("code"), "bad_gstin")
        self.assertTrue(self._save(buyer_gstin=OTHER_BUYER).get("ok"))
        self.assertTrue(self._save(buyer_gstin="").get("ok"))

    def test_a_reprint_keeps_the_split_it_was_saved_with(self):
        res = self._save()
        self.assertTrue(res["ok"], res)
        sid = res["sale_id"]
        before = ws.invoice_context(self.conn, sid)
        self.assertTrue(before["intra_state"])
        # the shop's GSTIN changes to another state afterwards
        self.conn.execute("UPDATE pharmacy_profile SET gstin=?", (OTHER_BUYER,))
        self.conn.commit()
        after = ws.invoice_context(self.conn, sid)
        self.assertTrue(after["intra_state"])
        self.assertEqual([round(it["igst"], 2) for it in after["lines"]], [0.0, 0.0])

    def test_an_unchanged_bill_saved_again_keeps_its_amounts(self):
        rnd = random.Random(7)
        for _ in range(3000):
            raw = {"qty": rnd.randint(1, 50), "free": rnd.choice([0, 1, 2]),
                   "rate": round(rnd.uniform(1, 900), rnd.choice([2, 4])),
                   "disc_pct": rnd.choice([0, 2.5, 5, 12.34, 33.33]),
                   "scheme_pct": rnd.choice([0, 2.5, 5, 10]), "gst_percent": 12}
            ups = rnd.choice([1, 10, 15])
            a = ws.calc_line(raw)
            row = {"qty": (raw["qty"] + raw["free"]) * ups, "free_qty": raw["free"],
                   "taxable": a["taxable"], "item_discount": round(a["disc_amt"] + a["scheme_amt"], 2),
                   "scheme_pct": raw["scheme_pct"]}
            back = ws.line_from_row(row, ups)
            b = ws.calc_line({**back, "gst_percent": 12})
            self.assertAlmostEqual(a["amount"], b["amount"], places=2, msg=(raw, back))

    def test_a_cleared_rate_b_is_cleared_on_the_batch(self):
        from core.wholesale_rates import apply_purchase_rates

        c = self.conn
        c.execute("INSERT INTO suppliers (id, name) VALUES (1, 'AGENCY')")
        c.execute("INSERT INTO purchases (id, purchase_no, supplier_id, purchase_date) "
                  "VALUES (1, '1/FY2026-27', 1, '2026-10-01')")
        c.execute("INSERT INTO purchase_items (purchase_id, medicine_id, qty, rate, batch_no) "
                  "VALUES (1, 1, 10, 70, 'TB01')")
        c.commit()
        apply_purchase_rates(c, 1, [{"medicine_id": 1, "rate": 70, "rate_a": 91}])
        self.assertEqual(c.execute("SELECT rate_a, rate_b, rate_c FROM medicines WHERE id=1").fetchone(),
                         (91.0, None, None))
        self.assertEqual(c.execute("SELECT rate_a, rate_b, rate_c FROM purchase_items").fetchone(),
                         (91.0, None, None))

    def test_dot_matrix_prints_the_slots_page_copies(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "core", "bill_output.py"),
                   encoding="utf-8").read()
        self.assertNotIn("PrinterManager.get_printer_for_slot(slot), copies=1,", src)
        self.assertIn("ws_copies = get_print_slot_page_copies(base_settings, slot)", src)


if __name__ == "__main__":
    unittest.main()
