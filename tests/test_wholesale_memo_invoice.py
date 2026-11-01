"""The wholesale invoice's second look, "Tax invoice (memo)" (owner, 31 Oct 2026: a
distributor's invoice sent as "how the bill should be"): M.R.P., Qty., Free first, then
Product, Mfr, Pack, HSN, Exp., Batch, Disc., RATE, GST%, Amount; a GST table, No of items,
Gross, the discounts, Add GST Amount and Net Amt R/O below; LEDGER BAL. under the box.
A wholesale-only setting (wholesale_invoice_style); the classic invoice stays the default
and prints exactly as before. MRP, Mfr and Pack are the medicine's own from inventory.

Made-up shop, party and medicines (the wholesale tests' store); nothing prints or opens
a browser.
"""
from __future__ import annotations

import re
import unittest
from unittest import mock

from core import wholesale_sale as ws
from bill_templates import wholesale_invoice as wi
from bill_templates import wholesale_memo as wm
from tests.test_wholesale_tax_invoice import OTHER_BUYER, _lines, _offline, _store


class MemoStyle(unittest.TestCase):
    def setUp(self):
        for p in _offline():
            p.start()
            self.addCleanup(p.stop)
        self.conn = _store()
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE medicines SET manufacturer='TESTCARE'")
        self.conn.commit()
        from core.desktop_sales_service import save_sale

        self.save = lambda **kw: save_sale(self.conn, {
            "invoice_mode": "wholesale", "customer_id": 1, "bill_date": "2026-10-18",
            "items": _lines(), "payment_mode": "Due", **kw})["sale_id"]

    def inv(self, **kw):
        return ws.invoice_context(self.conn, self.save(**kw))

    def test_the_classic_invoice_is_the_default_and_unchanged(self):
        inv = self.inv()
        with mock.patch("core.bill_config.load_bill_print_settings", return_value={}):
            self.assertEqual(wi.invoice_style(), "classic")
            plain = wi.render_wholesale_invoice_html(inv, paper="A5")
        self.assertEqual(plain, wi.render_wholesale_invoice_html(inv, paper="A5", style="classic"))
        self.assertNotIn("m-items", plain)
        with mock.patch("core.bill_config.load_bill_print_settings",
                        return_value={"wholesale_invoice_style": "memo"}):
            self.assertEqual(wi.invoice_style(), "memo")
            self.assertIn("m-items", wi.render_wholesale_invoice_html(inv, paper="A5"))
        self.assertEqual(wi.invoice_style("nonsense"), "classic")

    def test_the_columns_in_the_distributors_order(self):
        html = wi.render_wholesale_invoice_html(self.inv(), paper="A5", style="memo")
        heads = re.findall(r"<th class='[a-z]+'>([^<]+)</th>", html.split("<table class='m-items'>")[1])[:13]
        self.assertEqual(heads, ["M.R.P.", "Qty.", "Free", "Product", "Mfr", "Pack", "HSN",
                                 "Exp.", "Batch", "Disc.", "RATE", "GST%", "Amount"])
        for text in ("TAX INVOICE", "CREDIT MEMO", "Details Of Receiver (Billed To)",
                     "Net Amt R/O", "Authorised signatory", "LEDGER BAL.", "TESTCARE"[:4]):
            self.assertIn(text, html)

    def test_the_same_money_as_the_classic(self):
        inv = self.inv()
        html = wi.render_wholesale_invoice_html(inv, paper="A5", style="memo")
        rows = dict(re.findall(r"<tr><td>([^<]+)</td><td class='n'>(-?[\d.]+)</td></tr>", html))
        net = float(re.search(r"Net Amt R/O</span><b>([\d.]+)</b>", html).group(1))
        self.assertEqual(net, inv["party_total"])
        total = (float(rows["Gross :"]) - float(rows.get("Less Discount", 0))
                 + float(rows["Add GST Amount"]) + float(rows.get("Round Off", 0)))
        self.assertAlmostEqual(total, net, places=2)
        # A line's Disc. is its discount and scheme, in percent of its gross.
        self.assertIn(">14.5<", html)

    def test_a_bill_of_supply_states_no_tax(self):
        inv = self.inv()
        inv["bill_of_supply"] = True
        html = wi.render_wholesale_invoice_html(inv, paper="A5", style="memo")
        self.assertNotIn("GST%", html)
        self.assertNotIn("Add GST Amount", html)
        self.assertIn("BILL OF SUPPLY", html)

    def test_another_state_shows_igst(self):
        self.conn.execute("UPDATE settings SET value=? WHERE name='customer_gst:1'",
                          (f'{{"gstin": "{OTHER_BUYER}", "since": "2026-01-01"}}',))
        self.conn.commit()
        html = wi.render_wholesale_invoice_html(self.inv(), paper="A5", style="memo")
        self.assertIn(">IGST<", html)
        self.assertIn("Place of Supply", html)

    def test_a_long_bill_goes_on_over_boxes(self):
        inv = self.inv()
        inv["lines"] = [dict(inv["lines"][0]) for _ in range(wm.ROWS_PER_PAGE + 3)]
        boxes = wm.invoice_boxes(inv)
        self.assertEqual(len(boxes), 2)
        self.assertIn("Continued on next page", boxes[0])
        self.assertIn("Net Amt R/O", boxes[1])
        a4 = wi.render_wholesale_invoice_html(inv, paper="A4", style="memo")
        self.assertEqual(a4.count("class='sheet'"), 1)
        self.assertEqual(a4.count("class='cut'"), 1)

    def test_the_shops_fssai_and_the_declaration_once(self):
        self.conn.execute("UPDATE pharmacy_profile SET fssai_number='11111111111111'")
        self.conn.commit()
        inv = self.inv()
        self.assertEqual(inv["shop"]["fssai"], "11111111111111")
        html = wi.render_wholesale_invoice_html(inv, paper="A5", style="memo")
        self.assertIn("FSSAI : 11111111111111", html)
        decl = html.split("m-decl")[-1]
        self.assertEqual(decl.lower().count("declaration"), 1)


if __name__ == "__main__":
    unittest.main()
