"""The page picked for a printed report is the page that prints (owner, 16 Nov 2026).

"A4 landscape choose kel tri vertical print aali ... portrait mdhe pn te print center la yete,
top la jaga sodun dete":

* Schedule Report, Standard / Laser: the Page layout picked in the dialog was never passed to
  the A4 template, which chose the page itself -- Portrait and Landscape printed the same.
  Now the picked page is kept; only the font gets smaller until the table fits on it, and
  the one-line columns (Date, Bill No, Batch ...) are never squeezed into each other.
* Printing a report through Windows GDI used the printer's own default page. A printer left on
  Landscape printed an A4 vertical report small, in the middle of the sheet. The job's page is
  now set to the report's page, and a page that still lies across the paper is turned to fill it.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

from core import desktop_export_service as svc
from core import schedule_report_standard as std

COLS = ["Date", "Bill No", "Customer", "Doctor", "Medicine", "Batch", "Content/Drug",
        "Schedule", "Expiry", "Qty", "Rate", "Amount"]
ROW = ["2026-09-28", "SCB2961", "TEST CUSTOMER ONE", "DR TEST DOCTOR", "TEST 200 PLUS TABLET",
       "NN2601021", "Ofloxacin (200mg) + Cefixime (200mg)", "H1", "01/12/27", 4, "13.78", "55.12"]


def build(rows, cols=COLS, orientation=""):
    return std.build_html(headers=cols, rows=rows, title="H1 Schedule Report", schedule_label="H1",
                          date_range="x", store={"name": "TEST MEDICAL"}, orientation=orientation)


class TheChosenPageIsKept(unittest.TestCase):
    def test_layout_names(self):
        self.assertEqual(std.page_orientation("landscape"), "landscape")
        self.assertEqual(std.page_orientation("portrait"), "portrait")
        self.assertEqual(std.page_orientation("styled"), "portrait")
        self.assertEqual(std.page_orientation(""), "")

    def test_landscape_stays_landscape_and_portrait_stays_portrait(self):
        few = ([["SCB1", "RAM", "DOLO 650", 2]], ["Bill No", "Customer", "Medicine", "Qty"])
        many = ([ROW] * 30, COLS)
        for rows, cols in (few, many):
            html, orient = build(rows, cols, "landscape")
            self.assertEqual(orient, "landscape")
            self.assertIn("size: A4 landscape", html)
            html, orient = build(rows, cols, "portrait")
            self.assertEqual(orient, "portrait")
            self.assertIn("size: A4 portrait", html)

    def test_no_choice_still_picks_a_page(self):
        _, few = build([["SCB1", "RAM", "DOLO 650", 2]], ["Bill No", "Customer", "Medicine", "Qty"])
        self.assertEqual(few, "portrait")

    def test_a_crowded_portrait_page_keeps_one_line_columns_whole(self):
        rows = [[str(v) for v in ROW[:10]] + [""]] * 20
        heads = COLS[:10] + [std.SIGN_HEADER]
        cols = std.plan_columns(heads, rows)
        orient, pt, mm = std.fit(cols, rows, "portrait")
        self.assertEqual(orient, "portrait")
        self.assertAlmostEqual(sum(mm), std.PORTRAIT_WIDTH_MM, delta=0.5)
        self.assertGreaterEqual(pt, 7.5)
        for c, w in zip(cols, mm):
            if c.kind in ("short", "num"):
                self.assertGreaterEqual(w, std._mm(c.need, pt) - 0.01, c.name)
            elif c.kind == "sign":
                self.assertGreaterEqual(w, 20.0)

    def test_the_dialog_choice_reaches_the_pdf_and_the_printer(self):
        for layout, want in (("landscape", "landscape"), ("portrait", "portrait")):
            data = {"columns": COLS, "rows": [ROW] * 3, "filename": "schedule_report_H1",
                    "title": "H1", "meta": {"schedule_label": "H1", "date_range": "x",
                                            "page_layout": layout}}
            with mock.patch.object(std, "save_pdf", return_value=(__file__, "")) as save, \
                 mock.patch("core.desktop_export_service.print_pdf_on_printer",
                            return_value="") as laser, \
                 mock.patch("os.name", "nt"):
                out = svc._schedule_standard_pdf_bytes(data, do_print=True)
            self.assertEqual(out["orientation"], want)
            self.assertEqual(save.call_args.args[2], want)
            self.assertEqual(laser.call_args.kwargs["landscape"], want == "landscape")


@unittest.skipUnless(sys.platform == "win32", "Windows GDI printing")
class GdiPrintFillsTheSheet(unittest.TestCase):
    """print_pdf_gdi with a stand-in printer DC: what is drawn, at what size and place."""

    def setUp(self):
        import pypdfium2 as pdfium

        self.tmp = tempfile.mkdtemp()
        self.pdfs = {}
        for name, (w, h) in (("portrait", (595, 842)), ("landscape", (842, 595))):
            doc = pdfium.PdfDocument.new()
            doc.new_page(w, h)
            path = os.path.join(self.tmp, name + ".pdf")
            doc.save(path)
            doc.close()
            self.pdfs[name] = path

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def draw(self, page, settings, sheet):
        """sheet: the printable area (w, h) the printer DC reports, in dots at 300 dpi."""
        import win32con

        from core.printer_manager import PrinterManager as PM, page_orientation_setting

        caps = {win32con.LOGPIXELSX: 300, win32con.LOGPIXELSY: 300,
                win32con.HORZRES: sheet[0], win32con.VERTRES: sheet[1]}
        dc = mock.MagicMock()
        dc.GetDeviceCaps.side_effect = lambda k: caps[k]
        drawn = []

        class Dib:
            def __init__(self, img):
                self.img = img

            def draw(self, _h, rect):
                drawn.append((self.img.size, rect))

        opened = []
        with mock.patch.object(PM, "_open_printer_dc",
                               side_effect=lambda n, o="": opened.append(o) or dc), \
             mock.patch("PIL.ImageWin.Dib", Dib):
            PM.print_pdf_gdi(self.pdfs[page], "Test Printer",
                             landscape="landscape" in settings,
                             orientation=page_orientation_setting(settings))
        return opened[0], drawn[0]

    def test_the_job_asks_for_the_reports_page(self):
        self.assertEqual(self.draw("portrait", "portrait", (2400, 3400))[0], "portrait")
        self.assertEqual(self.draw("landscape", "landscape", (3400, 2400))[0], "landscape")
        self.assertEqual(self.draw("portrait", "monochrome", (2400, 3400))[0], "")   # bills

    def test_portrait_on_a_printer_stuck_on_landscape_fills_the_sheet(self):
        _, ((iw, ih), rect) = self.draw("portrait", "portrait", (3400, 2400))
        self.assertGreater(iw, ih)                         # turned to lie along the sheet
        width = rect[2] - rect[0]
        self.assertGreater(width, 3400 * 0.95)             # not a small page in the middle
        self.assertEqual(rect[1], 0)

    def test_landscape_on_a_printer_stuck_on_portrait_fills_the_sheet(self):
        _, ((iw, ih), rect) = self.draw("landscape", "landscape", (2400, 3400))
        self.assertGreater(ih, iw)
        self.assertGreater(rect[3] - rect[1], 3400 * 0.95)

    def test_portrait_on_portrait_prints_from_the_top(self):
        _, ((iw, ih), rect) = self.draw("portrait", "portrait", (2400, 3400))
        self.assertGreater(ih, iw)
        self.assertEqual(rect[1], 0)
        self.assertGreater(rect[3], 3300)


if __name__ == "__main__":
    unittest.main()
