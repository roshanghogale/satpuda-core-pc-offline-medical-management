"""Pack size columns (owner, 4 Nov 2026): the Sales medicine search list, the bill's
Selected Medicines and the Purchase items show the pack size, and each can be ticked off
in Settings -> Layout & Lists -> Column Visibility."""
import unittest
from unittest import mock

from core import column_config as cc


class PackSizeColumns(unittest.TestCase):
    def _vis(self, saved, page):
        with mock.patch.object(cc, "load_layout", return_value={"column_visibility": saved}):
            return cc.get_column_visibility(page)

    def test_every_list_offers_a_pack_tick(self):
        offered = cc.desktop_table_columns()
        for page in ("billing", "billing_search", "purchase"):
            with self.subTest(page=page):
                self.assertIn("Pack", {n for n, _ in offered[page]})
        self.assertIn("billing_search", cc.PAGE_LABELS)

    def test_pack_shows_until_the_shop_unticks_it(self):
        for page in ("billing", "billing_search", "purchase"):
            with self.subTest(page=page):
                self.assertTrue(self._vis({}, page)["Pack"])
                self.assertFalse(self._vis({page: {"Pack": False}}, page)["Pack"])

    def test_the_search_ticks_reach_the_sales_screen(self):
        from core import desktop_sales_service as sales

        saved = {"billing_search": {"Pack": False, "Stock": True}}
        with mock.patch.object(cc, "load_layout", return_value={"column_visibility": saved}):
            prefs = sales.sales_runtime_prefs()
        self.assertEqual(prefs["search_column_visibility"]["Pack"], False)
        self.assertEqual(prefs["search_column_visibility"]["MRP"], True)
        self.assertIn("Pack", prefs["column_visibility"])


if __name__ == "__main__":
    unittest.main()
