"""The wholesale tax invoice on a dot matrix printer (owner, 20 Dec 2026): the same format
as the PDF invoice -- classic or memo -- printed as text, half a fan-fold sheet a page,
instead of the PDF picture.

Made-up shop, party and medicines (the wholesale tests' store); nothing prints.
"""
from __future__ import annotations

import re
import unittest
from unittest import mock

from core import wholesale_dot_matrix as wd
from core import wholesale_sale as ws
from core.dot_matrix_print import _BOLD_OFF, _BOLD_ON
from tests.test_wholesale_tax_invoice import OTHER_BUYER, _lines, _offline, _store


def _plain(text: str) -> str:
    for m in (_BOLD_ON, _BOLD_OFF, wd._WIDE_ON, wd._WIDE_OFF):
        text = text.replace(m, "")
    return text


class WholesaleOnDotMatrix(unittest.TestCase):
    def setUp(self):
        for p in _offline():
            p.start()
            self.addCleanup(p.stop)
        self.conn = _store()
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE medicines SET manufacturer='TESTCARE'")
        self.conn.commit()

    def _sale(self, **kw):
        from core.desktop_sales_service import save_sale

        res = save_sale(self.conn, {
            "invoice_mode": "wholesale", "customer_id": 1, "bill_date": "2026-12-20",
            "items": _lines(), "payment_mode": "Due", **kw})
        self.assertTrue(res.get("ok"), res)
        return res["sale_id"]

    def inv(self, **kw):
        return ws.invoice_context(self.conn, self._sale(**kw))

    def _check_size(self, pages):
        for pg in pages:
            lines = pg.split("\n")
            self.assertEqual(len(lines), wd.PAGE_LINES)
            for ln in lines:
                self.assertLessEqual(wd.printed_width(ln), wd.WIDTH, ln)

    def test_both_looks_fill_one_half_sheet_and_print_the_pdfs_figures(self):
        inv = self.inv()
        total = f"{float(inv['party_total']):.2f}"
        for style, heads, total_label in (
                ("classic", ["S.", "PRODUCT NAME", "MFG.", "PACK", "HSN", "BATCH", "EXP.",
                             "MRP", "QTY", "FREE", "RATE", "SGST%", "CGST%", "GROSS AMT."],
                 "PARTY TOTAL"),
                ("memo", ["M.R.P.", "Qty.", "Free", "Product", "Mfr", "Pack", "HSN", "Exp.",
                          "Batch", "Disc.", "RATE", "GST%", "Amount"], "Net Amt R/O")):
            pages = wd.invoice_pages(inv, style=style)
            self.assertEqual(len(pages), 1)
            self._check_size(pages)
            text = _plain(pages[0])
            head = next(ln for ln in text.split("\n") if heads[1] in ln)
            self.assertEqual([c.strip() for c in head.strip("|").split("|")], heads)
            row = next(ln for ln in text.split("\n") if total_label in ln)
            self.assertTrue(row.rstrip(" |").endswith(total), row)
            for it in inv["lines"]:
                self.assertIn(str(it["name"]).upper(), text)
                self.assertIn(f"{float(it['gross']):.2f}", text)
            self.assertIn("Rs. Four Hundred Twelve only", text)
            self.assertIn("LEDGER BAL. : ", text)
            self.assertIn("TEST WHOLESALE AGENCY", text)

    def test_the_whole_declaration_prints(self):
        inv = self.inv()
        for style in ("classic", "memo"):
            text = " ".join(_plain(wd.invoice_pages(inv, style=style)[0]).split())
            self.assertIn("jurisdiction only.", text.replace(" |", " ").replace("| ", " "))

    def test_a_long_bill_goes_on_over_pages_with_the_totals_on_the_last(self):
        inv = self.inv()
        inv["lines"] = inv["lines"] * 13                 # 26 rows: two pages
        for style, total_label in (("classic", "PARTY TOTAL"), ("memo", "Net Amt R/O")):
            pages = wd.invoice_pages(inv, style=style)
            self.assertEqual(len(pages), 2)
            self._check_size(pages)
            first, last = _plain(pages[0]), _plain(pages[1])
            self.assertIn("Continued on next page", first)
            self.assertNotIn(total_label, first)
            self.assertIn(total_label, last)
            self.assertTrue(re.search(r"1 of 2", first) and re.search(r"2 of 2", last))
            rows = sum(text.count("TESTOCIN 500") for text in (first, last))
            self.assertEqual(rows, 13)

    def test_another_state_and_a_bill_of_supply_fit_too(self):
        inv = self.inv(buyer_gstin=OTHER_BUYER)
        self.assertFalse(inv["intra_state"])
        for style in ("classic", "memo"):
            pages = wd.invoice_pages(inv, style=style)
            self._check_size(pages)
            self.assertIn("IGST", _plain(pages[0]))
        sup = dict(inv, bill_of_supply=True, intra_state=True,
                   supply_declaration="Composition taxable person, not eligible to collect tax")
        for style in ("classic", "memo"):
            pages = wd.invoice_pages(sup, style=style)
            self._check_size(pages)
            text = _plain(pages[0])
            self.assertIn("BILL OF SUPPLY", text.upper())
            self.assertNotIn("SGST%", text)

    def test_the_copy_label_prints_under_the_box(self):
        for style in ("classic", "memo"):
            pages = wd.invoice_pages(self.inv(), style=style, copy_label="DUPLICATE")
            lines = [ln for ln in _plain(pages[0]).split("\n") if ln.strip()]
            self.assertTrue(lines[-2].startswith("+"))     # the box's bottom rule ...
            self.assertTrue(lines[-1].rstrip().endswith("DUPLICATE"))  # ... then the label

    def test_the_escp_job(self):
        inv = self.inv()
        inv["lines"] = inv["lines"] * 13
        pages = wd.invoice_pages(inv)
        job = wd.render_escp(pages)
        self.assertTrue(job.startswith(b"\x1b@"))
        self.assertIn(b"\x0f", job)                         # condensed
        self.assertIn(b"\x1b0", job)                        # 1/8 inch lines
        self.assertIn(bytes([0x1B, 0x43, wd.PAGE_LINES]), job)
        self.assertEqual(job.count(b"\x0c"), len(pages))   # a form feed a page ...
        self.assertEqual(job.count(b"\r\x0c"), len(pages))  # ... never after a line feed
        self.assertNotIn(b"\x1bE", job)                     # bold is double-strike
        self.assertIn(b"\x1bG", job)
        self.assertIn(b"\x1bW\x01", job)                    # the shop's name, double width
        for mark in (b"BOLD", b"WIDE"):                    # no marks left in the bytes
            self.assertNotIn(mark, job)

    def test_gdi_text_has_no_double_width(self):
        text = wd.gdi_text(wd.invoice_pages(self.inv(), wide=False))
        self.assertNotIn("WIDE", text)
        for ln in text.split("\n"):
            self.assertLessEqual(len(_plain(ln)), wd.WIDTH)


class TheDistributorBill(unittest.TestCase):
    """The third look, "distributor" (owner's sample bill, 20 Dec 2026): dot matrix only,
    15 cpi on 25 cm fan-fold, HSN first, dotted lines, Total B/f / C/f between pages."""

    def setUp(self):
        for p in _offline():
            p.start()
            self.addCleanup(p.stop)
        self.conn = _store()
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE medicines SET manufacturer='TESTCARE'")
        self.conn.commit()
        from core.desktop_sales_service import save_sale

        self.inv = lambda **kw: ws.invoice_context(self.conn, save_sale(self.conn, {
            "invoice_mode": "wholesale", "customer_id": 1, "bill_date": "2026-12-20",
            "items": _lines(), "payment_mode": "Due", **kw})["sale_id"])

    def _check(self, pages):
        for pg in pages:
            lines = pg.split("\n")
            self.assertEqual(len(lines), wd.D_PAGE_LINES)
            for ln in lines:
                limit = wd.D_SMALL_WIDTH if ln.startswith(wd._SMALL) else wd.D_WIDTH
                self.assertLessEqual(wd.printed_width(ln), limit, ln)

    def _plain(self, page):
        return wd.gdi_text([page]).replace(_BOLD_ON, "").replace(_BOLD_OFF, "")

    def test_it_is_a_style_and_its_pdf_is_the_memo(self):
        from bill_templates import wholesale_invoice as wi
        from core.desktop_settings_service import get_options

        self.assertEqual(wi.invoice_style("distributor"), "distributor")
        inv = self.inv()
        self.assertEqual(wi.render_wholesale_invoice_html(inv, paper="A5", style="distributor"),
                         wi.render_wholesale_invoice_html(inv, paper="A5", style="memo"))
        values = [o["value"] for o in get_options()["wholesale_invoice_styles"]]
        self.assertEqual(values, ["classic", "memo", "distributor"])

    def test_the_sample_layout(self):
        inv = self.inv()
        pages = wd.invoice_pages(inv, style="distributor", copy_label="CUST.COPY")
        self.assertEqual(len(pages), 1)
        self._check(pages)
        text = self._plain(pages[0])
        lines = text.split("\n")
        head = next(ln for ln in lines if ln.startswith("HSN CODE"))
        self.assertEqual(head.split(), ["HSN", "CODE", "GST", "%", "M.R.P.", "NAME", "OF",
                                        "PRODUCT", "PACK", "MFG", "BATCH", "NO", "EXP.DT",
                                        "QTY", "FREE", "RATE", "AMOUNT"])
        row = next(ln for ln in lines if "TESTOCIN 500" in ln)
        self.assertEqual(row.split(), ["30049099", "12.00", "120.00", "TESTOCIN", "500",
                                       "1x10", "TEST", "TB01", "04/28", "3", "1", "85.00",
                                       "255.00"])
        for want in ("TAX INVOICE", "CREDIT MEMO", "Details of Receiver (Billed to)",
                     "To, TEST MEDICAL ONE", "INV.NO.: SCB1", "INV.DT.: 20/12/2026",
                     "D.L.NO. 20B-111", "GSTIN : 27AAAPS1111A1ZJ", "MAHARASHTRA (27)",
                     "CUST.COPY", "No of Items 2/ 7", "Signature", "CGST Amount",
                     "Reverse Charges : 0.00", "R/o. -0.18",
                     "Invoice Amount In Words :  Four Hundred Twelve Only",
                     "jurisdiction only."):
            self.assertIn(want, text)
        net = next(ln for ln in lines if "Net Amount :" in ln)
        self.assertTrue(net.rstrip().endswith("412.00"))
        gross = next(ln for ln in lines if "Gross Amt." in ln)
        self.assertTrue(gross.rstrip().endswith("415.00"))
        self.assertIn(".........", text)
        self.assertNotIn("|", text)                         # no ruled box
        sign = next(ln for ln in lines if "Signature" in ln)
        self.assertTrue(sign.rstrip().endswith("For TEST WHOLESALE AGENCY"))   # long: in full
        short = dict(inv, shop=dict(inv["shop"], name="ZZ AGENCY"))
        text = self._plain(wd.invoice_pages(short, style="distributor")[0])
        self.assertIn("For ZZ AGENCY", next(ln for ln in text.split("\n") if "No of Items" in ln))

    def test_brought_and_carried_forward(self):
        inv = self.inv()
        inv["lines"] = inv["lines"] * 13                    # 26 rows: two pages
        pages = wd.invoice_pages(inv, style="distributor")
        self.assertEqual(len(pages), 2)
        self._check(pages)
        first, last = self._plain(pages[0]), self._plain(pages[1])
        per_page = wd.D_ROWS_PER_PAGE - 1
        carried = sum(float(it["gross"]) for it in inv["lines"][:per_page])
        self.assertIn(f"Total C/f..", first)
        self.assertRegex(first, rf"Total C/f\.\.\s+{carried:.2f}")
        self.assertRegex(last, rf"Total B/f\.\.\s+{carried:.2f}")
        self.assertNotIn("Net Amount", first)
        self.assertIn("Net Amount", last)
        rows = first.count("TESTOCIN") + first.count("TESTO SYRUP") \
            + last.count("TESTOCIN") + last.count("TESTO SYRUP")
        self.assertEqual(rows, 26)

    def test_another_state_and_a_bill_of_supply(self):
        inv = self.inv(buyer_gstin=OTHER_BUYER)
        pages = wd.invoice_pages(inv, style="distributor")
        self._check(pages)
        text = self._plain(pages[0])
        self.assertIn("IGST Amount", text)
        self.assertNotIn("CGST Amount", text)
        sup = dict(self.inv(), bill_of_supply=True,
                   supply_declaration="Composition taxable person, not eligible to collect tax")
        text = self._plain(wd.invoice_pages(sup, style="distributor")[0])
        self.assertIn("BILL OF SUPPLY", text.upper())
        self.assertNotIn("CGST Amount", text)

    def test_its_escp_job(self):
        pages = wd.invoice_pages(self.inv(), style="distributor")
        job = wd.render_escp(pages, "distributor")
        self.assertIn(b"\x1bg", job)                       # 15 cpi
        self.assertIn(bytes([0x1B, 0x33, wd.D_SPACING_216]), job)
        self.assertIn(b"\x1bC\x00\x06", job)               # a 6 inch page
        self.assertIn(b"\x1b-\x01", job)                   # underlined headings
        self.assertIn(b"\x1bP\x0f", job)                   # the small lines ...
        self.assertIn(b"\x12\x1bg", job)                   # ... and back to 15 cpi
        self.assertEqual(job.count(b"\r\x0c"), len(pages))
        for mark in (b"BOLD", b"WIDE", b"---UL", b"SMALL"):
            self.assertNotIn(mark, job)


class ThePrintGoesAsText(unittest.TestCase):
    """A dot matrix PC prints a wholesale bill as this text, not the PDF."""

    def setUp(self):
        for p in _offline():
            p.start()
            self.addCleanup(p.stop)
        self.conn = _store()
        self.addCleanup(self.conn.close)

    def test_wholesale_bill_on_dot_matrix(self):
        from core import bill_output
        from core.desktop_sales_service import save_sale
        from core.printer_manager import PrinterManager

        sid = save_sale(self.conn, {
            "invoice_mode": "wholesale", "customer_id": 1, "bill_date": "2026-12-20",
            "items": _lines(), "payment_mode": "Due"})["sale_id"]
        with mock.patch.object(PrinterManager, "get_printer_for_slot", return_value="ZZ DM"), \
                mock.patch.object(PrinterManager, "resolve_dot_matrix_printer", side_effect=lambda p: p), \
                mock.patch.object(PrinterManager, "should_use_dot_matrix_gdi", return_value=False), \
                mock.patch.object(PrinterManager, "print_raw_escp") as raw, \
                mock.patch.object(PrinterManager, "print_pdf_silently") as pdf, \
                mock.patch.object(bill_output, "get_print_slot_page_copies", return_value=2), \
                mock.patch.object(bill_output, "wholesale_invoice_files") as files:
            out = bill_output._print_bill_dot_matrix_with_slot(self.conn, sid, 1)
        self.assertEqual(out, ("", None))
        pdf.assert_not_called()
        files.assert_not_called()                           # no PDF made at all
        raw.assert_called_once()
        payload, printer = raw.call_args.args[:2]
        self.assertEqual(printer, "ZZ DM")
        self.assertEqual(raw.call_args.kwargs.get("copies"), 2)
        self.assertIn(b"\x0f", payload)
        self.assertIn(b"GST INVOICE", payload)


if __name__ == "__main__":
    unittest.main()
