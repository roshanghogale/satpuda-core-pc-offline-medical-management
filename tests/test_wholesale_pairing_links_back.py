"""The pairing answer keeps a wholesale store's link back to its retail store in ``license``
(server routes/auth.js /auth/pair). Read from ``store`` alone, a PC switched to wholesale could
not switch back (sync lab, 19 Nov 2026)."""
import unittest

from core import license_manager as lm


PAIR_ANSWER = {
    "token": "t",
    "store": {"store_id": "w1", "store_key": "Store_W", "store_name": "Shop Wholesale",
              "app_mode": "online", "android_key": "SC-W", "store_kind": "wholesale"},
    "license": {"store_kind": "wholesale", "wholesale_enabled": True,
                "retail_store": {"store_id": "r1", "store_key": "Store_R", "store_name": "Shop",
                                 "android_key": "SC-R"}},
}


class ThePairingAnswerLinksBack(unittest.TestCase):
    def test_a_wholesale_store_knows_its_retail_store(self):
        info = lm.wholesale_info_from_license(PAIR_ANSWER)
        self.assertEqual(info["store_kind"], "wholesale")
        self.assertTrue(info["enabled"])
        self.assertEqual(info["retail_store"]["store_key"], "Store_R")

    def test_a_retail_pairing_answer_offers_its_companion(self):
        answer = {"store": {"store_kind": "retail"},
                  "license": {"store_kind": "retail", "wholesale_enabled": True,
                              "wholesale_store": {"store_id": "w1", "store_key": "Store_W",
                                                  "store_name": "Shop Wholesale", "android_key": "SC-W"}}}
        info = lm.wholesale_info_from_license(answer)
        self.assertEqual(info["wholesale_store"]["store_key"], "Store_W")
        self.assertTrue(lm.speaks_about_wholesale({"license": {"store_kind": "retail"}}))

    def test_a_top_level_field_still_wins(self):
        self.assertEqual(lm._lic_field({"store_kind": "retail", "license": {"store_kind": "wholesale"}},
                                       "store_kind"), "retail")


if __name__ == "__main__":
    unittest.main()
