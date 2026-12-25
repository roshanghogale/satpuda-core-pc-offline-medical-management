"""Drug Inspector report (core/medicine_stock_ledger.py): opening + in - out = closing = shelf.

A made-up store: a strip tablet in two batches, purchases with free qty, sales to two customers,
a sales return, a purchase return, a write-off, a deleted bill and a draft bill, and movements
after the range that must not change the closing of the range.
"""
from __future__ import annotations

import base64
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db_setup  # noqa: E402
from core import medicine_stock_ledger as led  # noqa: E402

FROM, TO = "2026-11-01", "2026-11-30"


class Ledger(unittest.TestCase):
    def setUp(self):
        p = mock.patch("core.sync_prefs.is_online_mode", lambda *a, **k: False)
        p.start()
        self.addCleanup(p.stop)
        # The shop heading comes from this store's own profile row, not a profile file.
        q = mock.patch("core.pharmacy_profile_io.load_pharmacy_profile", side_effect=RuntimeError("no file"))
        q.start()
        self.addCleanup(q.stop)
        self.conn = c = sqlite3.connect(tempfile.mktemp(suffix=".db"))
        self.addCleanup(c.close)
        db_setup.initialise(c)
        c.execute("INSERT INTO pharmacy_profile (name, address, dl_number) VALUES "
                  "('ZZ TEST MEDICAL', 'TEST ROAD', 'DL-TEST-1')")
        sup = c.execute("INSERT INTO suppliers (name) VALUES ('ZZ TEST DISTRIBUTOR')").lastrowid
        cust_a = c.execute("INSERT INTO customers (name, phone) VALUES ('ZZ PATIENT A', '9000000001')").lastrowid

        def med(batch, stock):
            return c.execute(
                "INSERT INTO medicines (name, type, unit, batch_no, expiry_date, stock_qty, schedule, manufacturer) "
                "VALUES ('ZZ TAB TEST 500', 'Tablet', '10', ?, '2028-06-30', ?, 'H', 'ZZ PHARMA')",
                (batch, stock)).lastrowid

        # Shelf now: B1 30 tablets, B2 95 tablets
        self.b1 = med("B1", 30)
        self.b2 = med("B2", 95)
        other = c.execute("INSERT INTO medicines (name, type, stock_qty) VALUES ('ZZ SYRUP OTHER', 'Syrup', 7)").lastrowid

        def purchase(no, day, mid, strips, free, stocked):
            pid = c.execute("INSERT INTO purchases (purchase_no, bill_number, supplier_id, purchase_date) "
                            "VALUES (?,?,?,?)", (no, f"INV-{no}", sup, day)).lastrowid
            c.execute("INSERT INTO purchase_items (purchase_id, medicine_id, type, qty, free_qty, batch_no, "
                      "expiry_date, stock_units) VALUES (?,?,?,?,?,?,?,?)",
                      (pid, mid, "Tablet", strips, free, "B1" if mid == self.b1 else "B2", "2028-06-30", stocked))

        def sale(no, day, mid, qty, cust=None, name="", doctor="", deleted=0, autosave=0):
            sid = c.execute("INSERT INTO sales (bill_no, bill_date, customer_id, customer_name, doctor_name, "
                            "deleted, is_autosave) VALUES (?,?,?,?,?,?,?)",
                            (no, day, cust, name, doctor, deleted, autosave)).lastrowid
            c.execute("INSERT INTO sales_items (sale_id, medicine_id, qty) VALUES (?,?,?)", (sid, mid, qty))
            return sid

        # Before the range (part of the opening)
        purchase("P1", "2026-10-10", self.b1, 10, 0, None)          # 100 tablets
        sale("S1", "2026-10-20", self.b1, 20, name="ZZ OLD PATIENT")  # -20
        # In the range
        purchase("P2", "2026-11-05", self.b2, 10, 2, 120)           # +120 (20 free)
        s2 = sale("S2", "2026-11-06", self.b1, 30, cust=cust_a, doctor="DR ZZ")   # -30
        sale("S3", "2026-11-07", self.b2, 15, name="ZZ PATIENT B")   # -15
        sale("S4", "2026-11-08", self.b2, 99, name="DELETED", deleted=1)    # ignored
        sale("S5", "2026-11-09", self.b2, 99, name="DRAFT", autosave=1)      # ignored
        rid = c.execute("INSERT INTO sales_returns (return_no, sale_id, customer_id, return_date) "
                        "VALUES ('SR1', ?, ?, '2026-11-10')", (s2, cust_a)).lastrowid
        c.execute("INSERT INTO sales_return_items (return_id, medicine_id, qty) VALUES (?,?,5)", (rid, self.b1))  # +5
        prid = c.execute("INSERT INTO purchase_returns (return_no, supplier_id, return_date) "
                         "VALUES ('PRX1', ?, '2026-11-12')", (sup,)).lastrowid
        c.execute("INSERT INTO purchase_return_items (return_id, medicine_id, qty, stock_units) "
                  "VALUES (?,?,1,10)", (prid, self.b2))                # -10 (1 strip)
        c.execute("INSERT INTO stock_disposals (disposal_no, medicine_id, quantity, disposal_type, reason, "
                  "disposal_date) VALUES ('WO1', ?, 5, 'writeoff', 'Damaged', '2026-11-15')", (self.b1,))  # -5
        # After the range
        sale("S6", "2026-12-02", self.b1, 20, name="ZZ LATER")        # -20
        sale("S7", "2026-12-03", other, 1, name="ZZ OTHER")
        c.commit()
        # Shelf check: B1 100-20-30+5-5-20 = 30, B2 120-15-10 = 95 (as set above)

    def test_opening_moves_closing(self):
        rep = led.build_report(self.conn, {"from": FROM, "to": TO, "medicines": ["zz tab test 500"]})
        self.assertEqual(len(rep["medicines"]), 1)
        m = rep["medicines"][0]
        self.assertEqual(m["stock_now"], 125)
        self.assertEqual(m["opening"], 80)     # 100 bought - 20 sold before 1 Nov
        self.assertEqual(m["purchased"], 120)
        self.assertEqual(m["free"], 20)
        self.assertEqual(m["sold"], 45)
        self.assertEqual(m["sale_returns"], 5)
        self.assertEqual(m["purchase_returns"], 10)
        self.assertEqual(m["writeoffs"], 5)
        self.assertEqual(m["closing"], 145)    # 125 now + 20 sold in December
        self.assertEqual(m["opening"] + 120 + 5 - 45 - 10 - 5, m["closing"])
        self.assertEqual(m["lines"][-1]["balance"], m["closing"])
        self.assertEqual(m["customers"], 2)
        self.assertEqual(m["schedule"], "H")

    def test_lines_name_the_parties(self):
        m = led.build_report(self.conn, {"from": FROM, "to": TO, "medicines": ["ZZ TAB TEST 500"]})["medicines"][0]
        kinds = [ln["kind"] for ln in m["lines"]]
        self.assertEqual(kinds, ["purchase", "sale", "sale", "sale_return", "purchase_return", "writeoff"])
        p, s2 = m["lines"][0], m["lines"][1]
        self.assertEqual(p["party"], "ZZ TEST DISTRIBUTOR")
        self.assertEqual(p["ref"], "INV-P2")
        self.assertEqual(p["batch"], "B2")
        self.assertEqual(s2["party"], "ZZ PATIENT A")
        self.assertEqual(s2["phone"], "9000000001")
        self.assertEqual(s2["doctor"], "DR ZZ")
        self.assertNotIn("DELETED", [ln["party"] for ln in m["lines"]])
        self.assertNotIn("DRAFT", [ln["party"] for ln in m["lines"]])

    def test_options_and_errors(self):
        names = [m["name"] for m in led.ledger_options(self.conn)["medicines"]]
        self.assertIn("ZZ TAB TEST 500", names)
        self.assertEqual(names.count("ZZ TAB TEST 500"), 1)
        with self.assertRaises(led.LedgerError):
            led.build_report(self.conn, {"from": FROM, "to": TO, "medicines": []})
        with self.assertRaises(led.LedgerError):
            led.build_report(self.conn, {"from": TO, "to": FROM, "medicines": ["ZZ TAB TEST 500"]})

    def test_batch_pick(self):
        opts = {m["name"]: m for m in led.ledger_options(self.conn)["medicines"]}
        self.assertEqual([(b["batch"], b["stock"]) for b in opts["ZZ TAB TEST 500"]["batches"]],
                         [("B1", 30), ("B2", 95)])
        rep = led.build_report(self.conn, {"from": FROM, "to": TO, "medicines": ["ZZ TAB TEST 500"],
                                           "batches": {"zz tab test 500": [" b1 "]}})
        m = rep["medicines"][0]
        self.assertEqual(m["batch_filter"], ["B1"])
        self.assertEqual((m["opening"], m["purchased"], m["sold"], m["sale_returns"], m["writeoffs"]),
                         (80, 0, 30, 5, 5))
        self.assertEqual((m["closing"], m["stock_now"]), (50, 30))   # 30 now + 20 sold in December
        self.assertEqual({ln["batch"] for ln in m["lines"]}, {"B1"})
        self.assertEqual([b["batch"] for b in m["batches"]], ["B1"])
        b2 = led.build_report(self.conn, {"from": FROM, "to": TO, "medicines": ["ZZ TAB TEST 500"],
                                          "batches": {"ZZ TAB TEST 500": ["B2"]}})["medicines"][0]
        self.assertEqual((b2["opening"], b2["purchased"], b2["sold"], b2["purchase_returns"], b2["closing"]),
                         (0, 120, 15, 10, 95))
        self.assertIn("ZZ TAB TEST 500 (Batch B2)", led.report_html(
            led.build_report(self.conn, {"from": FROM, "to": TO, "medicines": ["ZZ TAB TEST 500"],
                                         "batches": {"ZZ TAB TEST 500": ["B2"]}})))
        # No batch given = every batch, as before
        all_b = led.build_report(self.conn, {"from": FROM, "to": TO, "medicines": ["ZZ TAB TEST 500"],
                                             "batches": {"ZZ TAB TEST 500": []}})["medicines"][0]
        self.assertEqual((all_b["closing"], all_b["batch_filter"]), (145, []))

    def test_files(self):
        body = {"from": FROM, "to": TO, "medicines": ["ZZ TAB TEST 500", "ZZ SYRUP OTHER"]}
        for fmt in ("xlsx", "csv"):
            out = led.export_report(self.conn, dict(body, format=fmt))
            self.assertTrue(out["ok"], out)
            self.assertTrue(base64.b64decode(out["content_base64"]))
        html = led.report_html(led.build_report(self.conn, body))
        for word in ("ZZ TEST MEDICAL", "DL-TEST-1", "Opening stock", "Closing stock", "ZZ PATIENT A",
                     "ZZ TEST DISTRIBUTOR", "ZZ SYRUP OTHER"):
            self.assertIn(word, html)


if __name__ == "__main__":
    unittest.main()
