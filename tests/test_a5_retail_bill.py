"""The bigger retail bill (owner, 31 Oct 2026): "the retail bill print option also on A5 ...
by default A6 same as now ... A5 two bills on A4 or direct A5 bill for the store who wants
bigger bills in the standard printer only, just scale the styles and increase the medicines
numbers ... don't break the current A6 printing ... the wholesale and retail are completely
different shops so both settings should be different and changing one should not affect
other".

A Print Sales button's bill_format "a5" draws the A6 bill on a page 1/1.2 the paper and
zooms it to fill: two to an A4 sheet (or one, at the half position) or one to an A5 page,
8 medicine rows more a page. The wholesale invoice's paper is the button's own
wholesale_paper. Made-up shop and lines; nothing prints, saves or opens a browser.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

from core import bill_config as bc
from core import wholesale_sale
from core.bill_page_config import get_pdf_save_layout, pdf_paper_mm_from_settings
from bill_templates.classic import render_classic_bill_html_multi


def _ctx(n=3, no="SC1"):
    items = [bc.BillItem(name=f"MED {i + 1}", batch="B1", expiry="12/27", qty=1, rate=5, mrp=6, amount=5)
             for i in range(n)]
    return bc.BillContext(store_name="DEMO STORE", bill_no=no, items=items, sub_total=5 * n, grand_total=5 * n)


def _slot(**slot):
    base = dict(bc.DEFAULT_BILL_PRINT_SETTINGS)
    base["print_slot_1"] = slot
    return bc.get_print_slot_settings(base, 1)


def _printed(**slot):
    s = _slot(**slot)
    return bc.apply_print_bill_layout(s, print_slot_copies=int(slot.get("copies") or 1))


class TheA6BillStaysAsItWas(unittest.TestCase):
    def test_a_button_without_a_size_prints_the_a6_bill(self):
        self.assertEqual(bc.get_bill_format(_slot(paper_size="A5")), "a6")
        out = _printed(paper_size="A5", copies=2)
        self.assertEqual(out["pdf_save_layout"], "two_copies")
        self.assertEqual(pdf_paper_mm_from_settings(out), (148.0, 210.0))
        html = bc.render_bill_html(_ctx(), out)
        self.assertNotIn("zoom:", html)

    def test_a6_rows_and_copies_are_unchanged(self):
        self.assertEqual(bc.get_items_per_bill_page(_printed(paper_size="A5", copies=2)), 13)
        self.assertEqual([bc.max_bill_copies(p) for p in ("A6", "A5", "A4")], [1, 2, 4])
        self.assertEqual(bc.print_all_bills_per_page("A4"), 4)
        self.assertEqual(bc.print_all_bills_per_page("A5"), 2)


class TheA5Bill(unittest.TestCase):
    def test_two_a5_bills_on_an_a4_sheet(self):
        out = _printed(paper_size="A4", copies=2, bill_format="a5")
        self.assertEqual(out["pdf_save_layout"], "a5_bill_two")
        self.assertEqual(pdf_paper_mm_from_settings(out), (210.0, 297.0))
        html = bc.render_bill_html(_ctx(), out)
        self.assertIn("html { zoom: 1.2; }", html)
        self.assertIn("size: 210mm 297mm", html)
        self.assertEqual(html.count('class="copy-shell'), 2)

    def test_one_a5_bill_at_the_half_of_an_a4_sheet(self):
        top = _printed(paper_size="A4", copies=1, bill_format="a5", a5_single_copy_position="top")
        self.assertEqual(top["pdf_save_layout"], "a5_bill_top")
        bottom = _printed(paper_size="A4", copies=1, bill_format="a5")
        self.assertEqual(bottom["pdf_save_layout"], "a5_bill_bottom")
        self.assertEqual(bc.render_bill_html(_ctx(), bottom).count('class="copy-shell'), 1)

    def test_one_a5_bill_on_an_a5_page(self):
        for paper in ("A5", "A6"):
            out = _printed(paper_size=paper, copies=2, bill_format="a5")
            self.assertEqual(out["pdf_save_layout"], "a5_bill_one")
            self.assertEqual(out["paper_size"], "A5")
            self.assertEqual(pdf_paper_mm_from_settings(out), (210.0, 148.0))
            # Applying it again (the print path does) changes nothing.
            again = bc.apply_print_bill_layout(out, print_slot_copies=2)
            self.assertEqual(again["pdf_save_layout"], "a5_bill_one")

    def test_more_medicines_a_page(self):
        a6 = bc.get_items_per_bill_page(_printed(paper_size="A5", copies=2))
        a5 = bc.get_items_per_bill_page(_printed(paper_size="A4", copies=2, bill_format="a5"))
        self.assertEqual(a5, a6 + bc.A5_BILL_EXTRA_ROWS)
        # A dot matrix slip keeps its own count.
        self.assertEqual(bc.get_items_per_bill_page({"bill_format": "a5"}, dot_matrix=True), 10)

    def test_it_is_the_a6_bill_zoomed(self):
        a6 = get_pdf_save_layout("one_a6_landscape")
        a5 = get_pdf_save_layout("a5_bill_one")
        self.assertEqual(a5["pdf_layout"], "one_a6_landscape")
        self.assertEqual(a5["top_h"], a6["top_h"])          # same letters, same header
        self.assertGreater(float(a5["table_h"][:-2]), float(a6["table_h"][:-2]) + 15)
        self.assertAlmostEqual(float(a5["body_w"][:-2]) * a5["zoom"], 210.0, places=1)
        self.assertAlmostEqual(float(a5["body_h"][:-2]) * a5["zoom"], 148.0, places=1)

    def test_copies(self):
        self.assertEqual(bc.max_bill_copies("A4", "a5"), 2)
        self.assertEqual(bc.max_bill_copies("A5", "a5"), 1)
        self.assertEqual(_slot(paper_size="A4", copies=4, bill_format="a5")["bill_copies"], 2)
        self.assertEqual(_slot(paper_size="A5", copies=2, bill_format="a5")["bill_copies"], 1)

    def test_print_all(self):
        self.assertEqual(bc.print_all_bills_per_page("A4", "a5"), 2)
        self.assertEqual(bc.print_all_bills_per_page("A5", "a5"), 1)
        settings = dict(bc.DEFAULT_BILL_PRINT_SETTINGS, bill_format="a5", paper_size="A4")
        html = render_classic_bill_html_multi([_ctx(no="SC1"), _ctx(no="SC2")], settings)
        self.assertIn("SC1", html)
        self.assertIn("SC2", html)
        self.assertIn("size: 210mm 297mm", html)
        one = render_classic_bill_html_multi([_ctx()], dict(settings, paper_size="A5"))
        self.assertIn("size: 210mm 148mm", one)

    def test_print_all_takes_its_own_bill_size(self):
        from core import desktop_sales_service as dss
        from core import history_print

        seen = []
        with mock.patch.object(history_print, "print_bills_batch",
                               side_effect=lambda *a, **k: seen.append(k) or (1, [])), \
                mock.patch("core.bill_output._is_dot_matrix_printer_mode", return_value=False):
            for body_format, want in (("a5", "a5"), ("a6", "a6"), ("", None), ("x", None)):
                res = dss.print_all_sales(None, {"sale_ids": [1, 2], "paper": "A4",
                                                 "bill_format": body_format})
                self.assertTrue(res["ok"], res)
                self.assertEqual(seen[-1]["bill_format"], want)

    def test_print_all_bill_size_beats_the_buttons(self):
        from core import history_print

        base = dict(bc.DEFAULT_BILL_PRINT_SETTINGS)
        base["print_slot_2"] = {"paper_size": "A6"}
        used = []

        def multi(contexts, settings):
            used.append(dict(settings))
            return "<html></html>"

        with mock.patch.object(bc, "load_bill_print_settings", return_value=base), \
                mock.patch.object(history_print, "_dot_matrix_mode", return_value=False), \
                mock.patch.object(history_print, "_split_wholesale", side_effect=lambda c, ids: (ids, [])), \
                mock.patch("core.bill_output._load_sale_data", return_value=("1", _ctx(), {})), \
                mock.patch("core.bill_output._try_pdf_via_browser", return_value=True), \
                mock.patch("core.bill_output.discard_html_after_pdf"), \
                mock.patch("core.printer_manager.PrinterManager.get_printer_for_slot", return_value="P"), \
                mock.patch("core.printer_manager.PrinterManager.print_pdf_silently"), \
                mock.patch("bill_templates.classic.render_classic_bill_html_multi", side_effect=multi), \
                mock.patch.object(history_print, "_remove_later"), \
                mock.patch.object(history_print.time, "sleep"):
            pages, failures = history_print.print_bills_batch(
                None, [1, 2, 3], paper="A4", bill_format="a5")
        self.assertEqual(failures, [])
        self.assertEqual(pages, 2)                     # two A5 bills to an A4 sheet
        self.assertEqual(used[0]["bill_format"], "a5")

    def test_the_size_is_the_buttons_own(self):
        base = dict(bc.DEFAULT_BILL_PRINT_SETTINGS, bill_format="a5")
        base["print_slot_1"] = {"paper_size": "A5"}
        base["print_slot_2"] = {"paper_size": "A4", "bill_format": "a5"}
        self.assertEqual(bc.get_print_slot_settings(base, 1)["bill_format"], "a6")
        self.assertEqual(bc.get_print_slot_settings(base, 2)["bill_format"], "a5")


class WholesaleHasItsOwnPaper(unittest.TestCase):
    def test_a_button_saved_before_keeps_what_it_printed(self):
        self.assertEqual(bc.wholesale_paper({"paper_size": "A4"}), "A4")
        self.assertEqual(bc.wholesale_paper({"paper_size": "A6"}), "A5")

    def test_the_retail_paper_does_not_move_the_wholesale_invoice(self):
        slot = {"paper_size": "A4", "bill_format": "a5", "copies": 2, "wholesale_paper": "A5"}
        self.assertEqual(wholesale_sale.invoice_paper(_slot(**slot)), "A5")
        slot = {"paper_size": "A6", "wholesale_paper": "A4"}
        self.assertEqual(wholesale_sale.invoice_paper(_slot(**slot)), "A4")

    def test_loading_fixes_the_wholesale_paper_on_each_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bill_print_settings.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"print_slot_1": {"paper_size": "A4"}, "print_slot_2": {"paper_size": "A6"},
                           "recovery_wish_off_migrated": True, "a5_single_copy_slot_migrated": True}, fh)
            with mock.patch.object(bc, "SETTINGS_PATH", path), \
                    mock.patch.object(bc, "_bill_settings_path", return_value=path):
                s = bc.load_bill_print_settings()
                self.assertEqual(s["print_slot_1"]["wholesale_paper"], "A4")
                self.assertEqual(s["print_slot_2"]["wholesale_paper"], "A5")
                # The retail shop changes button 1 to one A5 bill and saves.
                s["print_slot_1"].update(paper_size="A5", bill_format="a5", copies=1)
                bc.save_bill_print_settings(s)
                again = bc.get_print_slot_settings(bc.load_bill_print_settings(), 1)
                self.assertEqual(wholesale_sale.invoice_paper(again), "A4")
                self.assertEqual(again["bill_format"], "a5")

    def test_settings_save_clamps_copies_by_bill_size(self):
        from core import desktop_settings_service as dss

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bill_print_settings.json")
            with mock.patch.object(bc, "SETTINGS_PATH", path), \
                    mock.patch.object(bc, "_bill_settings_path", return_value=path), \
                    mock.patch.object(dss, "get_pharmacy", return_value={}):
                dss.save_pharmacy(None, {"bill": {
                    "print_slot_1": {"paper_size": "A5", "copies": 2, "bill_format": "a5"},
                    "print_slot_2": {"paper_size": "A4", "copies": 4, "bill_format": "a5"},
                }})
                with open(path, encoding="utf-8") as fh:
                    saved = json.load(fh)
        self.assertEqual(saved["print_slot_1"]["copies"], 1)
        self.assertEqual(saved["print_slot_2"]["copies"], 2)


if __name__ == "__main__":
    unittest.main()
