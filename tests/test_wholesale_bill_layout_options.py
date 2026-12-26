"""The wholesale bill's layout options (owner, 25 Dec 2026, with a photo of the shop's GST
invoice): a DISC% column on the lines, the discount's percent beside its amount in the
totals, and no "Sign of Customer". Each is a tick in Settings > Bill Text Lines on a
wholesale store, saved in the store's settings (core/wholesale_sale.WHOLESALE_PRINT_OPTIONS);
off, the bill prints exactly as before.

Made-up shop and party (the wholesale tests' store); nothing prints.
"""
from __future__ import annotations

import re
import unittest
from unittest import mock

from bill_templates import wholesale_invoice as wi
from core import desktop_settings_service as dss
from core import wholesale_dot_matrix as wd
from core import wholesale_sale as ws
from tests.test_wholesale_tax_invoice import _lines, _offline, _store

CLASSIC_HEADS = ["S.", "PRODUCT NAME", "MFG.", "PACK", "HSN", "BATCH", "EXP.", "MRP", "QTY",
                 "FREE", "RATE", "SGST%", "CGST%", "GROSS AMT."]


def _plain(text: str) -> str:
    for m in (wd._BOLD_ON, wd._BOLD_OFF, wd._UL_ON, wd._UL_OFF, wd._SMALL,
              wd._WIDE_ON, wd._WIDE_OFF):
        text = text.replace(m, "")
    return text


class LayoutOptions(unittest.TestCase):
    def setUp(self):
        for p in _offline() + [mock.patch("core.settings_mirror.remember")]:
            p.start()
            self.addCleanup(p.stop)
        self.conn = _store()
        self.addCleanup(self.conn.close)

    def inv(self, **flags):
        from core.desktop_sales_service import save_sale

        sid = save_sale(self.conn, {"invoice_mode": "wholesale", "customer_id": 1,
                                    "bill_date": "2026-12-25", "items": _lines(),
                                    "payment_mode": "Due"})["sale_id"]
        inv = ws.invoice_context(self.conn, sid)
        inv.update(flags)
        return inv

    def _save(self, **ticks):
        with mock.patch("core.bill_config.save_bill_print_settings") as saved, \
                mock.patch("core.bill_config.load_bill_print_settings", return_value={}):
            dss.save_pharmacy(self.conn, {"bill": dict(ticks)})
        written = saved.call_args.args[0]
        for name in ws.WHOLESALE_PRINT_OPTIONS:
            self.assertNotIn(name, written)                     # never the PC's file

    def _bill(self):
        with mock.patch("core.bill_config.load_bill_print_settings", return_value={}):
            return dss.get_pharmacy(self.conn)["bill"]

    # ── the settings ──────────────────────────────────────────────────────────

    def test_the_defaults_keep_the_bill_as_it_was(self):
        inv = self.inv()
        self.assertEqual((inv["disc_column"], inv["disc_percent"], inv["customer_sign"]),
                         (False, False, True))
        bill = self._bill()
        self.assertEqual((bill["wholesale_disc_column"], bill["wholesale_disc_percent"],
                          bill["wholesale_customer_sign"]), (False, False, True))
        html = wi.render_wholesale_invoice_html(inv, paper="A5")
        self.assertIn("".join(f"<th>{h}</th>" for h in CLASSIC_HEADS), html)
        self.assertIn("<tr><td>Discount</td><td class='n'>36.98</td></tr>", html)
        self.assertIn("Sign of Customer", html)

    def test_the_settings_screen_reads_and_writes_the_ticks(self):
        self._save(wholesale_disc_column=True, wholesale_disc_percent=True,
                   wholesale_customer_sign=False)
        bill = self._bill()
        self.assertEqual((bill["wholesale_disc_column"], bill["wholesale_disc_percent"],
                          bill["wholesale_customer_sign"]), (True, True, False))
        self.assertEqual(ws._setting_text(self.conn, "wholesale_customer_sign"), "0")
        inv = self.inv()
        self.assertEqual((inv["disc_column"], inv["disc_percent"], inv["customer_sign"]),
                         (True, True, False))
        # back again, and a save that leaves them out changes nothing
        self._save(wholesale_customer_sign=True)
        self._save(gst_day_line="HAVE A NICE DAY")
        self.assertTrue(self._bill()["wholesale_customer_sign"])
        self.assertTrue(self._bill()["wholesale_disc_column"])

    # ── the classic GST invoice (the owner's photo) ───────────────────────────

    def test_the_disc_column_comes_after_rate(self):
        inv = self.inv(disc_column=True)
        html = wi.render_wholesale_invoice_html(inv, paper="A5")
        heads = CLASSIC_HEADS[:11] + ["DISC%"] + CLASSIC_HEADS[11:]
        self.assertIn("".join(f"<th>{h}</th>" for h in heads), html)
        # 10% discount + 5% scheme on the first line = 14.50% of its gross; none on the second
        self.assertIn("<td class='n'>85.00</td><td class='n'>14.50</td><td class='n'>6.00</td>",
                      html)
        self.assertIn("<td class='n'>40.00</td><td class='n'>0.00</td><td class='n'>2.50</td>",
                      html)
        # the dot matrix text has the same column, and every line still fits the paper
        pages = wd.invoice_pages(inv, style="classic")
        text = _plain(pages[0])
        head = next(ln for ln in text.split("\n") if "PRODUCT NAME" in ln)
        self.assertEqual([c.strip() for c in head.strip("|").split("|")], heads)
        for ln in pages[0].split("\n"):
            self.assertLessEqual(wd.printed_width(ln), wd.WIDTH, ln)
        row = next(ln for ln in text.split("\n") if "TESTOCIN" in ln)
        self.assertIn("| 14.50|", row)

    def test_the_percent_beside_the_discount(self):
        inv = self.inv(disc_percent=True)
        html = wi.render_wholesale_invoice_html(inv, paper="A5")
        # 36.98 of the 415.00 SUB TOTAL
        self.assertIn("<tr><td>Discount (8.91%)</td><td class='n'>36.98</td></tr>", html)
        self.assertIn("<tr><td>Bill Disc</td><td class='n'></td></tr>", html)  # none: no %
        inv["bill_discount"] = 37.80        # 10% of what is left after the line discounts
        html = wi.render_wholesale_invoice_html(inv, paper="A5")
        self.assertIn("<tr><td>Bill Disc (10.00%)</td><td class='n'>37.80</td></tr>", html)
        text = _plain("\n".join(wd.invoice_pages(inv, style="classic")))
        self.assertIn("Discount (8.91%)", text)
        self.assertIn("Bill Disc (10.00%)", text)
        # a bill with no discount at all keeps the bare label
        inv["lines"] = [dict(ln, line_discount=0.0, taxable=ln["gross"]) for ln in inv["lines"]]
        inv["line_discount"] = 0.0
        inv["bill_discount"] = 0.0
        html = wi.render_wholesale_invoice_html(inv, paper="A5")
        self.assertIn("<tr><td>Discount</td><td class='n'></td></tr>", html)

    def test_no_sign_of_customer(self):
        inv = self.inv(customer_sign=False)
        html = wi.render_wholesale_invoice_html(inv, paper="A5")
        self.assertNotIn("Sign of Customer", html)
        self.assertIn("For TEST WHOLESALE AGENCY", html)       # the shop still signs
        self.assertIn("<div class=\"sign-cust\"></div>", html)  # the slot keeps the layout
        text = _plain("\n".join(wd.invoice_pages(inv, style="classic")))
        self.assertNotIn("Sign of Customer", text)
        self.assertIn("For TEST WHOLESALE AGENCY", text)
        pages = wd.invoice_pages(inv, style="classic")
        self.assertEqual(len(pages[0].split("\n")), wd.PAGE_LINES)

    # ── the other looks ───────────────────────────────────────────────────────

    def test_the_memo_and_distributor_show_the_percent_too(self):
        inv = self.inv(disc_percent=True, disc_column=True, customer_sign=False)
        memo = wi.render_wholesale_invoice_html(inv, paper="A5", style="memo")
        self.assertIn("<tr><td>Less Discount (8.91%)</td><td class='n'>36.98</td></tr>", memo)
        self.assertIn(">14.5<", memo)                            # its own Disc. column stays
        self.assertEqual(memo.count("Disc."), 1)                 # and is not doubled
        text = _plain("\n".join(wd.invoice_pages(inv, style="memo")))
        self.assertIn("Less Discount (8.91%)", text)
        dist = _plain("\n".join(wd.invoice_pages(inv, style="distributor")))
        line = next(ln for ln in dist.split("\n") if "Disc 8.91%" in ln)
        self.assertTrue(line.rstrip().endswith("36.98"), line)
        self.assertLessEqual(len(line), wd.D_WIDTH)
        self.assertNotIn("Less Disc.", dist)
        # off, the distributor's own words
        plain = _plain("\n".join(wd.invoice_pages(self.inv(), style="distributor")))
        self.assertIn("Less Disc.", plain)

    def test_a_bill_of_supply_keeps_the_tax_inside_the_percent(self):
        inv = self.inv(disc_percent=True, disc_column=True, bill_of_supply=True)
        html = wi.render_wholesale_invoice_html(inv, paper="A5")
        sub, disc = wi._sub_and_discount(inv)
        pct = disc / sub * 100
        m = re.search(r"<tr><td>Discount \(([\d.]+)%\)</td><td class='n'>([\d.]+)</td></tr>",
                      html)
        self.assertIsNotNone(m, html[-3000:])
        self.assertAlmostEqual(float(m.group(1)), pct, places=2)
        self.assertEqual(float(m.group(2)), round(disc, 2))
        self.assertIn("<th>DISC%</th>", html)
        self.assertNotIn("SGST%", html)


if __name__ == "__main__":
    unittest.main()
