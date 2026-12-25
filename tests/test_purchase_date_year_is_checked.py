"""A Purchase Date with a mistyped year is stopped before the purchase is numbered.

Pallavi (Nov 2026) typed 2025 and 2028 into the date box; the purchases were numbered in
those years' series, moved to this year's end when the date was corrected, and left a gap
of 33 purchase numbers.
"""
import sqlite3
import unittest
from datetime import date, timedelta

from core.desktop_purchase_service import _purchase_date_refusal
from core.fy_serial import fy_start_year_for_date


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE purchases (id INTEGER PRIMARY KEY, purchase_date TEXT)")
    return conn


def _other_fy_day() -> str:
    fy = fy_start_year_for_date(date.today())
    return f"{fy - 1}-11-13"


class APurchaseDate(unittest.TestCase):
    def ask(self, raw, **body):
        from core.desktop_purchase_service import _parse_date

        body = {"purchase_date": raw, **body}
        return _purchase_date_refusal(self.conn, body, _parse_date(raw))

    def setUp(self):
        self.conn = _conn()

    def test_today_and_this_year_pass(self):
        self.assertIsNone(self.ask(date.today().isoformat()))

    def test_a_date_after_today_is_refused(self):
        later = (date.today() + timedelta(days=1)).isoformat()
        self.assertEqual(self.ask(later)["code"], "date_future")
        self.assertEqual(self.ask(f"{date.today().year + 2}-11-18")["code"], "date_future")

    def test_text_that_is_no_date_is_refused_not_saved_as_today(self):
        self.assertEqual(self.ask("2026-13-45")["code"], "date_invalid")

    def test_another_years_date_is_asked_and_passes_once_confirmed(self):
        res = self.ask(_other_fy_day())
        self.assertTrue(res["need_confirm"])
        self.assertEqual(res["code"], "date_other_fy")
        self.assertIsNone(self.ask(_other_fy_day(), confirm_other_fy=True))

    def test_an_old_years_purchase_edited_in_its_own_year_is_not_asked(self):
        self.conn.execute("INSERT INTO purchases (id, purchase_date) VALUES (7, ?)", (_other_fy_day(),))
        self.assertIsNone(self.ask(_other_fy_day(), editing_purchase_id=7))

    def test_an_edit_that_moves_the_date_to_another_year_is_asked(self):
        self.conn.execute(
            "INSERT INTO purchases (id, purchase_date) VALUES (8, ?)", (date.today().isoformat(),)
        )
        self.assertEqual(self.ask(_other_fy_day(), editing_purchase_id=8)["code"], "date_other_fy")


if __name__ == "__main__":
    unittest.main()
