"""The shop writes its own declaration for the wholesale bill (owner, 20 Dec 2026: "bill text
lines madhe declaration field add kr ... all wholesale bill styles"). Settings > Bill Text
Lines saves it in the store's settings (invoice_declaration); every wholesale look prints it
-- the classic and memo PDF, and the classic, memo and distributor dot matrix bills. Empty
goes back to the default text.

Made-up shop and party (the wholesale tests' store); nothing prints.
"""
from __future__ import annotations

import unittest
from unittest import mock

from bill_templates import wholesale_invoice as wi
from core import desktop_settings_service as dss
from core import wholesale_dot_matrix as wd
from core import wholesale_sale as ws
from tests.test_wholesale_tax_invoice import _lines, _offline, _store

MINE = "Goods once sold are not taken back. Cheque bounce charges Rs 500. Subject to {city} courts."


class CustomDeclaration(unittest.TestCase):
    def setUp(self):
        for p in _offline() + [mock.patch("core.settings_mirror.remember")]:
            p.start()
            self.addCleanup(p.stop)
        self.conn = _store()
        self.addCleanup(self.conn.close)

    def inv(self):
        from core.desktop_sales_service import save_sale

        sid = save_sale(self.conn, {"invoice_mode": "wholesale", "customer_id": 1,
                                    "bill_date": "2026-12-20", "items": _lines(),
                                    "payment_mode": "Due"})["sale_id"]
        return ws.invoice_context(self.conn, sid)

    def _save(self, text):
        with mock.patch("core.bill_config.save_bill_print_settings") as saved, \
                mock.patch("core.bill_config.load_bill_print_settings", return_value={}):
            dss.save_pharmacy(self.conn, {"bill": {"invoice_declaration": text,
                                                   "invoice_declaration_default": "x"}})
        written = saved.call_args.args[0]
        self.assertNotIn("invoice_declaration", written)        # never the PC's file
        self.assertNotIn("invoice_declaration_default", written)

    def _flat(self, text):
        for m in (wd._BOLD_ON, wd._BOLD_OFF, wd._UL_ON, wd._UL_OFF, wd._SMALL,
                  wd._WIDE_ON, wd._WIDE_OFF):
            text = text.replace(m, "")
        return " ".join(text.replace("|", " ").split())

    def test_the_settings_screen_reads_and_writes_it(self):
        with mock.patch("core.bill_config.load_bill_print_settings", return_value={}):
            bill = dss.get_pharmacy(self.conn)["bill"]
        self.assertEqual(bill["invoice_declaration"], "")
        self.assertEqual(bill["invoice_declaration_default"], ws.DEFAULT_DECLARATION)
        self._save("  line one\nline   two  ")
        with mock.patch("core.bill_config.load_bill_print_settings", return_value={}):
            self.assertEqual(dss.get_pharmacy(self.conn)["bill"]["invoice_declaration"],
                             "line one line two")
        self._save("x" * 900)
        self.assertEqual(len(ws._setting_text(self.conn, "invoice_declaration")),
                         dss.DECLARATION_MAX)

    def test_every_wholesale_style_prints_the_shops_own_words(self):
        self._save(MINE)
        inv = self.inv()
        want = MINE.replace("{city}", "TESTNAGAR")
        self.assertEqual(inv["declaration"], want)
        for style in ("classic", "memo", "distributor"):
            html = wi.render_wholesale_invoice_html(inv, paper="A5", style=style)
            self.assertIn("Cheque bounce charges Rs 500", html, style)
            self.assertNotIn("actual price of the goods", html, style)
            # (a bill's text has other columns beside the declaration: check its words)
            text = self._flat("\n".join(wd.invoice_pages(inv, style=style)))
            for words in ("Goods once sold are not taken back.", "Cheque bounce",
                          "TESTNAGAR courts."):
                self.assertIn(words, text, style)
            self.assertNotIn("I/We declare", text, style)

    def test_empty_goes_back_to_the_default(self):
        self._save(MINE)
        self._save("   ")
        self.assertIsNone(self.conn.execute(
            "SELECT value FROM settings WHERE name='invoice_declaration'").fetchone())
        inv = self.inv()
        self.assertIn("actual price of the goods", inv["declaration"])
        for style in ("classic", "memo", "distributor"):
            self.assertIn("I/We declare that this invoice shows",
                          self._flat("\n".join(wd.invoice_pages(inv, style=style))), style)

    def test_a_save_without_the_box_leaves_it(self):
        self._save(MINE)
        with mock.patch("core.bill_config.save_bill_print_settings"), \
                mock.patch("core.bill_config.load_bill_print_settings", return_value={}):
            dss.save_pharmacy(self.conn, {"bill": {"gst_day_line": "THANK YOU"}})
        self.assertEqual(ws._setting_text(self.conn, "invoice_declaration"), MINE)


if __name__ == "__main__":
    unittest.main()
