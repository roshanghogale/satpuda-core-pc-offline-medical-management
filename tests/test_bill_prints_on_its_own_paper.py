"""A bill PDF asks the printer for its own paper (owner, 4 Dec 2026).

"A5 ani A6 la A5 paper chya jagi A4 paper size ghet aahe": the GDI print used the printer's
default paper (A4), so an A5 page went in the middle of an A4 page and an A6 bill on A6 paper
laid across lost its left side. A5 / A6 pages now ask for A5 / A6; A4 and reports unchanged.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import pypdfium2 as pdfium

from core.printer_manager import PrinterManager as PM, pdf_page_paper

MM = 72 / 25.4


def _pdf(folder: str, name: str, w_mm: float, h_mm: float) -> str:
    doc = pdfium.PdfDocument.new()
    doc.new_page(w_mm * MM, h_mm * MM)
    path = os.path.join(folder, name)
    doc.save(path)
    doc.close()
    return path


class BillPaper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_the_page_names_its_paper(self):
        self.assertEqual(pdf_page_paper(_pdf(self.tmp, "a5.pdf", 148, 210)), "A5")
        self.assertEqual(pdf_page_paper(_pdf(self.tmp, "a6.pdf", 148, 105)), "A6")
        self.assertEqual(pdf_page_paper(_pdf(self.tmp, "a4.pdf", 210, 297)), "")
        self.assertEqual(pdf_page_paper(os.path.join(self.tmp, "missing.pdf")), "")

    def _opened(self, path, orientation=""):
        import win32con

        caps = {win32con.LOGPIXELSX: 300, win32con.LOGPIXELSY: 300,
                win32con.HORZRES: 1650, win32con.VERTRES: 2400}
        dc = mock.MagicMock()
        dc.GetDeviceCaps.side_effect = lambda k: caps[k]
        opened = []

        def open_dc(name, o="", paper=""):
            opened.append(paper)
            return dc

        with mock.patch.object(PM, "_open_printer_dc", side_effect=open_dc), \
             mock.patch("PIL.ImageWin.Dib"):
            PM.print_pdf_gdi(path, "Test Printer", orientation=orientation)
        return opened[0]

    def test_an_a5_bill_asks_for_a5_paper(self):
        self.assertEqual(self._opened(_pdf(self.tmp, "a5.pdf", 148, 210)), "A5")

    def test_an_a4_sheet_and_a_report_keep_the_printers_paper(self):
        self.assertEqual(self._opened(_pdf(self.tmp, "a4.pdf", 210, 297)), "")
        self.assertEqual(self._opened(_pdf(self.tmp, "r.pdf", 148, 210), "portrait"), "")


if __name__ == "__main__":
    unittest.main()
