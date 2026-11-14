"""Doctor bill-wise profit (owner, 30 Oct 2026): Sales History -> Export -> Doctor Margin Report
-> Bill-wise profit, like the other software's "Selected doctors: bill-wise profit report".

One row per bill of the doctors picked: date, bill no, customer, short address, sale less
returns, cost, profit, profit %; totals; one doctor, several, or all; any period. The books
are test_doctor_margin_report's small store (made-up names only).

Cost is the sale bill's own margin cost (1 Nov 2026: a shop found the bill's Total Margin and
this report's profit did not match): the purchase rate the line recorded, else the inventory
rate, plus GST only when Settings > Margin cost says "including GST".
"""
import base64
import csv
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import doctor_bill_profit as dbp  # noqa: E402
from core import doctor_margin_report as rep  # noqa: E402
from core import margin_utils  # noqa: E402
from tests.test_doctor_margin_report import FROM, TO, Books  # noqa: E402


class BillWise(Books):
    def setUp(self):
        super().setUp()
        c = self.conn
        c.execute("UPDATE customers SET address='DEMO LANE, DEMO TOWN' WHERE id=?", (self.cust2,))
        # Inventory purchase rates (a strip's rate for tablets) and GST; the purchase lines'
        # scheme cost (Rs 5 a gel, Rs 3 a tablet...) is no longer used here.
        for mid, rate, gst in ((self.g1, 8, 12), (self.g2, 10, 12), (self.t1, 30, 5), (self.t2, 50, 5),
                               (self.inj, 100, 12)):
            c.execute("UPDATE medicines SET rate=?, gst_percent=? WHERE id=?", (rate, gst, mid))
        # SB1 was sold when GEL X G1 cost Rs 6: the bill keeps that rate.
        c.execute("UPDATE sales_items SET cost_price=6 WHERE sale_id=(SELECT id FROM sales WHERE bill_no='SB1/FY2026-27')")
        c.commit()
        self.with_gst = False
        p = mock.patch("core.margin_utils.margin_cost_with_gst", lambda *a, **k: self.with_gst)
        p.start()
        self.addCleanup(p.stop)

    def bills(self, **kw):
        body = {"from": FROM, "to": TO, "mode": "bills"}
        body.update(kw)
        return rep.build_report(self.conn, body)

    def by_no(self, r):
        return {x["bill_no"]: x for x in r["rows"]}


class TheRows(BillWise):
    def test_one_row_per_bill_of_the_doctor(self):
        r = self.bills(doctors=["dr a"])
        rows = self.by_no(r)
        # SB6 deleted, SB7 a draft, SB8 before the period
        self.assertEqual(list(rows), ["SB1", "SB2", "SB5"])
        # the rate recorded on the bill (6), not today's inventory rate (8)
        self.assertEqual((rows["SB1"]["sale"], rows["SB1"]["cost"], rows["SB1"]["profit"], rows["SB1"]["pct"]),
                         (40.0, 12.0, 28.0, 70.0))
        # 2 batches on one bill: one row; no rate on the bill lines -> the inventory rate
        self.assertEqual((rows["SB2"]["sale"], rows["SB2"]["cost"]), (100.0, 42.0))
        # 4 of the 10 tablets came back: the sale less the return; Rs 50 a strip of 10
        self.assertEqual((rows["SB5"]["sale"], rows["SB5"]["cost"], rows["SB5"]["profit"]), (48.0, 30.0, 18.0))
        self.assertEqual(r["totals"], {"bills": 3, "sale": 188.0, "cost": 84.0, "profit": 104.0, "pct": 55.32})
        self.assertIn("without GST", r["method"])

    def test_injections_count_too(self):
        row = self.by_no(self.bills(doctors=["DR B"]))["SB3"]
        self.assertEqual((row["sale"], row["cost"], row["profit"], row["pct"]), (240.0, 146.0, 94.0, 39.17))

    def test_margin_cost_including_gst_adds_the_gst(self):
        self.with_gst = True
        r = self.bills(doctors=["DR A"])
        rows = self.by_no(r)
        self.assertEqual((rows["SB1"]["cost"], rows["SB1"]["profit"]), (13.44, 26.56))     # 2 x 6 x 1.12
        self.assertEqual(rows["SB5"]["cost"], 31.5)                                         # 6 x 5 x 1.05
        self.assertIn("with GST", r["method"])
        # the GST the bill line carries wins over the medicine's
        self.conn.execute("UPDATE sales_items SET gst_percent=5 WHERE sale_id="
                          "(SELECT id FROM sales WHERE bill_no='SB1/FY2026-27')")
        self.assertEqual(self.by_no(self.bills(doctors=["DR A"]))["SB1"]["cost"], 12.6)

    def test_the_box_on_the_report_picks_with_or_without_gst(self):
        # the setting says without; the box says with -- and the other way round
        r = self.bills(doctors=["DR A"], cost_gst="with")
        self.assertEqual((self.by_no(r)["SB1"]["cost"], r["with_gst"]), (13.44, True))
        self.assertIn("as picked on the report", r["method_note"])
        self.with_gst = True
        r = self.bills(doctors=["DR A"], cost_gst="without")
        self.assertEqual((self.by_no(r)["SB1"]["cost"], r["with_gst"]), (12.0, False))
        r = self.bills(doctors=["DR A"], cost_gst="odd")  # anything else: the setting
        self.assertEqual((self.by_no(r)["SB1"]["cost"], r["with_gst"]), (13.44, True))
        self.assertIn("Settings", r["method_note"])

    def test_the_profit_is_the_bills_total_margin(self):
        """SB2 sold at MRP Rs 20: the sale screen's Total Margin is the report's profit."""
        cart = [{"qty": 4, "list_mrp": 20, "purchase_rate": 8, "gst_percent": 12, "type": "Gel", "unit": "1"},
                {"qty": 1, "list_mrp": 20, "purchase_rate": 10, "gst_percent": 12, "type": "Gel", "unit": "1"}]
        for with_gst in (False, True):
            self.with_gst = with_gst
            row = self.by_no(self.bills(doctors=["DR A"]))["SB2"]
            self.assertEqual(row["profit"], margin_utils.total_net_margin(cart), with_gst)

    def test_a_line_without_any_cost_is_flagged(self):
        r = self.bills(doctors=["(No doctor)"])
        row = self.by_no(r)["SB4"]
        self.assertEqual(row["cost"], 30.0)                  # the syrup's Rs 30; the cream has none
        self.assertEqual(row["flags"], ["unavailable"])
        self.assertEqual(r["flag_counts"]["estimated"], 0)

    def test_several_doctors_and_all(self):
        both = self.bills(doctors=["DR A", "dr b"])
        self.assertEqual([x["bill_no"] for x in both["rows"]], ["SB1", "SB2", "SB3", "SB5"])
        self.assertEqual([d["doctor"] for d in both["doctors"]], ["DR A", "DR B"])
        everyone = self.bills()
        self.assertEqual(len(everyone["rows"]), 7)             # SB1-5, SB9, SB10
        self.assertIn("(No doctor)", [d["doctor"] for d in everyone["doctors"]])

    def test_the_customer_and_short_address(self):
        rows = self.by_no(self.bills(doctors=["DR A"]))
        self.assertEqual((rows["SB2"]["patient"], rows["SB2"]["address"]), ("PATIENT TWO", "DEMO LANE, DEMO TOWN"))
        self.assertEqual(rows["SB1"]["address"], "")

    def test_a_period(self):
        r = self.bills(doctors=["DR A"], **{"from": "2026-10-05", "to": "2026-10-05"})
        self.assertEqual([x["bill_no"] for x in r["rows"]], ["SB5"])
        with self.assertRaises(rep.ReportError):
            self.bills(**{"from": "2026-10-06", "to": "2026-10-01"})


class TheFiles(BillWise):
    def test_csv_like_the_other_software(self):
        out = rep.export_report(self.conn, {"from": FROM, "to": TO, "mode": "bills", "doctors": ["DR A"], "format": "csv"})
        self.assertTrue(out["ok"], out)
        text = base64.b64decode(out["content_base64"]).decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], [dbp.TITLE])
        self.assertIn(dbp.COLUMNS, rows)
        self.assertIn(["02/10/2026", "SB2", "PATIENT TWO", "DEMO LANE, DEMO TOWN", "100.0", "42.0", "58.0", "58.0"], rows)
        self.assertIn(["Totals", "", "", "", "188.0", "84.0", "104.0", "55.32"], rows)
        self.assertIn(["Doctors", "DR A"], rows)

    def test_excel_and_nothing_found(self):
        out = rep.export_report(self.conn, {"from": FROM, "to": TO, "mode": "bills", "format": "xlsx"})
        self.assertTrue(out["ok"])
        self.assertTrue(out["filename"].endswith(".xlsx"))
        none = rep.export_report(self.conn, {"from": FROM, "to": TO, "mode": "bills", "doctors": ["DR NOBODY"],
                                             "format": "csv"})
        self.assertFalse(none["ok"])


if __name__ == "__main__":
    unittest.main()
