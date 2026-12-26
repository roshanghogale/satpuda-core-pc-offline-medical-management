"""One "Dot matrix slip style" for every slip (owner, 4 Dec 2026: "the old, new and this new
style separate, not in the Micropro, Dot matrix A6 or GST slip options ... select it
anywhere and it changes the option everywhere").

Bill Template is the normal printer's bill only (GST Invoice / Tax Invoice); the dot matrix
slip -- New, Old, Micropro, A6 or GST -- is dot_matrix_style. A settings file from before
keeps its slip. Made-up settings only; nothing prints.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

from core import bill_config as bc
from core import bill_heading
from core import micropro_bill as mp


class TheChoices(unittest.TestCase):
    def test_bill_template_is_the_normal_printer_only(self):
        self.assertEqual(list(bc.BILL_TEMPLATE_CHOICES), ["classic", "legacy"])
        self.assertEqual(list(bc.DOT_MATRIX_STYLES),
                         ["compact", "classic", "bill_of_supply", "dot_matrix_a6", "dot_matrix_gst"])

    def test_the_settings_screen_gets_both_lists(self):
        from core.desktop_settings_service import get_options

        opts = get_options()
        self.assertEqual([o["value"] for o in opts["templates"]], ["classic", "legacy"])
        self.assertEqual(len(opts["dot_matrix_styles"]), 5)


class TheStyleDecides(unittest.TestCase):
    def test_each_slip_from_the_style(self):
        self.assertTrue(mp.is_a6_style({"template": "classic", "dot_matrix_style": "dot_matrix_a6"}))
        self.assertTrue(mp.is_gst_style({"template": "legacy", "dot_matrix_style": "dot_matrix_gst"}))
        self.assertTrue(mp.is_micropro({"template": "classic", "dot_matrix_style": "bill_of_supply"}))
        for style in ("compact", "classic"):
            self.assertFalse(mp.is_micropro({"template": "classic", "dot_matrix_style": style}))

    def test_the_micropro_slip_is_a_bill_of_supply(self):
        s = {"template": "classic", "dot_matrix_style": "bill_of_supply"}
        self.assertTrue(bill_heading.is_bill_of_supply(None, s))
        self.assertFalse(bill_heading.is_bill_of_supply(None, {"dot_matrix_style": "classic"}))


class AnOldFile(unittest.TestCase):
    def _load(self, stored):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bill_print_settings.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(stored, fh)
            with mock.patch.object(bc, "_bill_settings_path", return_value=path):
                loaded = bc.load_bill_print_settings()
                bc.save_bill_print_settings(dict(loaded, template="dot_matrix_gst"))
                with open(path, encoding="utf-8") as fh:
                    saved = json.load(fh)
            return loaded, saved

    def test_a_slip_template_becomes_the_style(self):
        for slip in ("bill_of_supply", "dot_matrix_a6", "dot_matrix_gst"):
            loaded, _ = self._load({"template": slip, "dot_matrix_style": "compact"})
            self.assertEqual(loaded["template"], "classic")
            self.assertEqual(loaded["dot_matrix_style"], slip)

    def test_new_and_old_stay(self):
        for template in ("classic", "legacy"):
            for style in ("compact", "classic"):
                loaded, _ = self._load({"template": template, "dot_matrix_style": style})
                self.assertEqual((loaded["template"], loaded["dot_matrix_style"]), (template, style))

    def test_saving_a_slip_template_saves_the_style(self):
        _, saved = self._load({"template": "classic", "dot_matrix_style": "classic"})
        self.assertEqual((saved["template"], saved["dot_matrix_style"]), ("classic", "dot_matrix_gst"))


if __name__ == "__main__":
    unittest.main()
