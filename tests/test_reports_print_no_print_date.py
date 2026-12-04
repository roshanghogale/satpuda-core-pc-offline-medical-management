"""Printed reports carry no print date / time (owner, 15 Nov 2026).

The report's own period stays; the moment it was printed or saved is not put on the page:
the export PDFs (core/export_manager.py, core/document_output.py,
core/desktop_export_service.py), the dot matrix export, the standard schedule register, and
the Doctor Margin reports.
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "core")
FILES = (
    "export_manager.py", "document_output.py", "desktop_export_service.py", "dot_matrix_print.py",
    "schedule_report_standard.py", "doctor_margin_report.py", "doctor_margin_rules_report.py",
)


class ReportsPrintNoPrintDate(unittest.TestCase):
    def test_no_generated_or_printed_stamp(self):
        for name in FILES:
            with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn("Generated:", src, name)
            self.assertNotIn('"Generated at"', src, name)
            self.assertNotIn("Printed on :", src, name)
            self.assertNotIn('("Printed", when)', src, name)
            self.assertIsNone(re.search(r"datetime\.now\(\)\.strftime\(['\"]%d/%m/%Y %H:%M['\"]\)\}?</p>", src), name)

    def test_the_export_page_keeps_its_title_and_count(self):
        from core.export_manager import _build_html

        html = _build_html("Inventory", ["Name", "Qty"], [["A", 1], ["B", 2]])
        self.assertIn("<h2>Inventory</h2>", html)
        self.assertIn("Total Records: 2", html)
        self.assertIsNone(re.search(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}", html))


if __name__ == "__main__":
    unittest.main()
