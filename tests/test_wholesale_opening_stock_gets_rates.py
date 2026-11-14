"""Opening stock in a wholesale store comes in with Rate A / B / C (owner, 14 Nov 2026).

A batch put in through Opening stock (or a phone / loader stock import) had no Rate A, so
every bill line of it asked for a typed rate. The sheet may now carry rate_a / rate_b /
rate_c; a row without Rate A gets Rate A / B / C from the store's margins over its rate, as
Purchase's "Fill Rate A/B/C from margins" does. A retail store takes no rates. In-memory
store; nothing reaches a server.
"""
from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

from core import db_setup, desktop_settings_service as settings  # noqa: E402

SHEET = (
    "name,batch,expiry,type,unit,stock,rate,rate a,rate b,gst\n"
    "TESTO TAB,B1,08/2028,Tablet,10,12,50,,,12\n"
    "TESTO SYRUP,S1,03/2028,Syrup,100ml,6,40,47,46,12\n"
)


class WholesaleOpeningStockGetsRates(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        db_setup.initialise(self.conn)
        for col in ("purchase_rate", "rate_a", "rate_b", "rate_c"):
            try:
                self.conn.execute(f"ALTER TABLE medicines ADD COLUMN {col} REAL")
            except sqlite3.OperationalError:
                pass
        p = mock.patch("core.sync_prefs.is_online_mode", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def _apply(self, wholesale: bool):
        with mock.patch("core.mobile_import_apply._pc_is_wholesale", return_value=wholesale):
            out = settings.import_action(self.conn, {"action": "opening_stock_apply", "csv": SHEET})
        self.assertTrue(out["ok"], out)
        return {r[0]: r[1:] for r in self.conn.execute(
            "SELECT name, purchase_rate, rate_a, rate_b, rate_c FROM medicines ORDER BY name")}

    def test_a_row_without_rate_a_takes_the_margins(self):
        rows = self._apply(True)
        # default margins A 8 %, B 10 %, C 12 % over the rate 50
        self.assertEqual(rows["TESTO TAB"], (50.0, 54.0, 55.0, 56.0))

    def test_rates_on_the_sheet_are_kept(self):
        rows = self._apply(True)
        self.assertEqual(rows["TESTO SYRUP"][:3], (40.0, 47.0, 46.0))

    def test_a_retail_store_takes_no_rates(self):
        rows = self._apply(False)
        self.assertEqual(rows["TESTO TAB"], (None, None, None, None))


if __name__ == "__main__":
    unittest.main()
