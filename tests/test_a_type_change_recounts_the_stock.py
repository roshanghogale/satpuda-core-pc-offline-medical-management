"""Changing a medicine's Type or Tablets/Strip recounts its stock (owner, 15 Nov 2026).

A shop changed a capsule's type from Others to Capsule in Inventory > Edit. The Stock box,
which had shown 366 single capsules as "Stock Qty", became "Strips" with the same 366 in it,
and the save made it 366 strips = 3660 capsules. Changing Tablets/Strip of a strip type
(15 -> 10) likewise re-read the strips and loose tablets with the new pack and lost stock.

The Edit Medicine dialog (desktop/src/pages/MedicineEditDialog.tsx) now works a Type or unit
change out from the stock it opened with: still a strip type -> the same tablets split again;
strip <-> not strip -> it asks whether the number counted single pieces or strips (prices
follow the choice) and Save waits for the answer. A stock the shop typed is left alone.
"""
import os
import re
import unittest

SRC = os.path.join(os.path.dirname(__file__), "..", "desktop", "src", "pages", "MedicineEditDialog.tsx")


class ATypeChangeRecountsTheStock(unittest.TestCase):
    def setUp(self):
        with open(SRC, encoding="utf-8") as fh:
            self.src = fh.read()

    def test_type_and_unit_changes_go_through_recount(self):
        self.assertEqual(len(re.findall(r"syncTabFromStrip\(\s*recount\(\{", self.src)), 2)

    def test_a_strip_type_keeps_its_tablets(self):
        self.assertIn("const total = b.strips * b.tps + b.extra", self.src)
        self.assertIn("stock_strips: String(Math.floor(total / tps))", self.src)
        self.assertIn("extra_tablets: String(total % tps)", self.src)

    def test_a_change_of_counting_asks_and_save_waits(self):
        self.assertIn("setStockAsk({", self.src)
        self.assertIn("if (stockAsk) {", self.src)
        self.assertIn("mrp: fmtPrice(mrp * tps)", self.src)
        self.assertIn("onClick={() => chooseStock(stockAsk.singles)}", self.src)

    def test_the_base_is_what_the_dialog_opened_with_and_typed_stock_is_kept(self):
        self.assertIn("baseStock.current = {", self.src)
        self.assertIn("if (!b || stockTyped.current) {", self.src)
        self.assertEqual(self.src.count("stockTyped.current = true"), 2)


if __name__ == "__main__":
    unittest.main()
