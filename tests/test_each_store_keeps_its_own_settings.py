"""Each store on a PC keeps its own shop settings (owner, 14 Nov 2026).

Retail and its wholesale store are two stores on one PC. Bill print, printers, UPI, the page
layout, the sales form and the other shop settings were files of the PC, so a change made in
one store showed in the other. Each store now reads and writes its own copy, which starts as
the PC's file from before this build (core/store_prefs.py).
"""
import json
import os
import tempfile
import unittest
from unittest import mock


class EachStoreKeepsItsOwnSettings(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.key = "Store_Retail"
        p = mock.patch("core.store_manager.get_active_store_key", side_effect=lambda: self.key)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def _in(self, module, attr="_config_dir"):
        p = mock.patch.object(module, attr, lambda: self.dir)
        p.start()
        self.addCleanup(p.stop)

    def test_the_first_read_starts_from_the_pc_file_then_each_store_writes_its_own(self):
        from core import upi_prefs

        self._in(upi_prefs)
        with open(os.path.join(self.dir, "upi_id.txt"), "w", encoding="utf-8") as f:
            f.write("shop@bank")
        self.assertEqual(upi_prefs.load_upi_id(), "shop@bank")      # retail: the PC's file
        self.key = "Store_Retail_Wholesale"
        self.assertEqual(upi_prefs.load_upi_id(), "shop@bank")      # wholesale starts the same
        upi_prefs.save_upi_id("wholesale@bank")
        self.assertEqual(upi_prefs.load_upi_id(), "wholesale@bank")
        self.key = "Store_Retail"
        self.assertEqual(upi_prefs.load_upi_id(), "shop@bank")      # retail is not touched
        with open(os.path.join(self.dir, "upi_id.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "shop@bank")                 # nor the PC's file

    def test_bill_print_settings(self):
        from core import bill_config as bc

        self._in(bc, "_pc_settings_dir")
        bc.save_bill_print_settings({**bc.load_bill_print_settings(), "template": "classic"})
        self.key = "Store_Retail_Wholesale"
        s = bc.load_bill_print_settings()
        s["template"] = "modern"
        bc.save_bill_print_settings(s)
        self.assertEqual(bc.load_bill_print_settings()["template"], "modern")
        self.key = "Store_Retail"
        self.assertEqual(bc.load_bill_print_settings()["template"], "classic")

    def test_page_layout_and_printers_and_the_sales_form(self):
        from core import layout_config as lc
        from core import printer_manager as pm
        from core import sales_form_prefs as sf

        self._in(lc, "_get_config_dir")
        self._in(sf)
        with open(os.path.join(self.dir, "layout_config.txt"), "w", encoding="utf-8") as f:
            json.dump({"billing_rows": 8}, f)
        self.assertEqual(os.path.dirname(lc._get_config_path()),
                         os.path.join(self.dir, "store_prefs", "Store_Retail"))
        self.key = "Store_Retail_Wholesale"
        with open(lc._get_config_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["billing_rows"], 8)
        sf.save_payment_mode_position("last")
        self.key = "Store_Retail"
        self.assertNotEqual(sf.load_payment_mode_position(), "last")
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": self.dir}), \
                mock.patch.object(pm.sys, "frozen", True, create=True):
            self.assertEqual(pm._config_path(),
                             os.path.join(self.dir, "VeterinaryApp", "store_prefs", "Store_Retail",
                                          "printer_settings.json"))

    def test_no_store_open_uses_the_pc_file(self):
        from core.store_prefs import store_file

        self.key = ""
        self.assertEqual(store_file(self.dir, "upi_id.txt"), os.path.join(self.dir, "upi_id.txt"))


if __name__ == "__main__":
    unittest.main()
