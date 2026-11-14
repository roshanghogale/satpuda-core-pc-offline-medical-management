"""Doctor margin by saved reports (owner, 3 Nov 2026): core/doctor_margin_saved.py.

Selected medicines / Types reports, one or several per doctor, the six ways of working the margin
out, the overlap choice, returns and the bill discount, the screen's tables and the files.
Every store here is built in the test; no real data.
"""
import base64
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db_setup  # noqa: E402
from core import doctor_margin_saved as dms  # noqa: E402

FROM, TO = "2026-10-01", "2026-10-31"


def _store():
    conn = sqlite3.connect(tempfile.mktemp(suffix=".db"))
    db_setup.initialise(conn)
    return conn


class SavedReports(unittest.TestCase):
    def setUp(self):
        p = mock.patch("core.sync_prefs.is_online_mode", lambda *a, **k: False)
        p.start()
        self.addCleanup(p.stop)
        self.conn = c = _store()
        self.addCleanup(c.close)
        sup = c.execute("INSERT INTO suppliers (name) VALUES ('TEST SUPPLIER')").lastrowid

        def med(name, mtype, batch, unit, mrp, rate=0):
            return c.execute("INSERT INTO medicines (name, type, batch_no, unit, mrp, rate, stock_qty) "
                             "VALUES (?,?,?,?,?,?,50)", (name, mtype, batch, unit, mrp, rate)).lastrowid

        self.inj_a1 = med("INJ A", "Injection", "A1", "1", 60)
        self.inj_a2 = med("INJ A", "Injection", "A2", "1", 60)
        self.inj_b = med("INJ B", "Injection", "B1", "1", 30)
        self.tab = med("TAB T", "Tablet", "T1", "10", 100)   # Rs 10 a tablet
        self.cap = med("CAP C", "Capsule", "C1", "1", 50)
        self.old = med("OPENING INJ", "Injection", "O1", "1", 40, rate=15)  # no purchase bill
        pid = c.execute("INSERT INTO purchases (purchase_no, supplier_id, purchase_date) VALUES ('P1',?, '2026-09-01')",
                        (sup,)).lastrowid
        for mid, mtype, qty, free, rate, stocked in (
            (self.inj_a1, "Injection", 10, 5, 20, 15),  # Rs 20 billed, 13.3333 with free
            (self.inj_a2, "Injection", 10, 0, 20, 10),
            (self.inj_b, "Injection", 10, 0, 10, 10),
            (self.tab, "Tablet", 2, 0, 60, 20),         # Rs 6 a tablet
            (self.cap, "Capsule", 5, 0, 30, 5),
        ):
            c.execute("INSERT INTO purchase_items (purchase_id, medicine_id, type, qty, free_qty, rate, stock_units) "
                      "VALUES (?,?,?,?,?,?,?)", (pid, mid, mtype, qty, free, rate, stocked))
        c.commit()

    def bill(self, doctor, lines, date="2026-10-12", bill="S1", total=None):
        """lines: (medicine id, qty, amount). total: the bill's total (default: the lines' sum)."""
        c = self.conn
        cust = c.execute("INSERT INTO customers (name) VALUES (?)", (f"PATIENT {bill}",)).lastrowid
        tot = sum(a for _, _, a in lines) if total is None else total
        sid = c.execute("INSERT INTO sales (bill_no, bill_date, doctor_name, customer_id, customer_name, total_amount) "
                        "VALUES (?,?,?,?,?,?)", (bill, date, doctor, cust, f"PATIENT {bill}", tot)).lastrowid
        for mid, qty, amount in lines:
            c.execute("INSERT INTO sales_items (sale_id, medicine_id, qty, rate, amount) VALUES (?,?,?,?,?)",
                      (sid, mid, qty, amount / qty, amount))
        c.commit()
        return sid

    def ret(self, sid, mid, qty):
        c = self.conn
        rid = c.execute("INSERT INTO sales_returns (return_no, sale_id, return_date) VALUES (?,?,?)",
                        (f"R{sid}-{mid}", sid, "2026-10-15")).lastrowid
        c.execute("INSERT INTO sales_return_items (return_id, medicine_id, qty) VALUES (?,?,?)", (rid, mid, qty))
        c.commit()

    def save(self, reports, **kw):
        return dms.save_config(self.conn, {"reports": reports, **kw})

    def margin(self, rid, doctor, body=None):
        rep = dms.build_report(self.conn, {"from": FROM, "to": TO, **(body or {})})
        d = next(x for x in rep["doctors"] if x["doctor"] == doctor)
        return next(r for r in d["reports"] if r["id"] == rid)["totals"]["margin"]

    # ── the reports ────────────────────────────────────────────────────────────────────────

    def test_checking_and_auto_names(self):
        with self.assertRaises(ValueError):
            dms.save_config(self.conn, {"reports": [{"kind": "meds", "items": [], "basis": "sale_pct", "value": 10,
                                                     "doctors": ["Dr A"]}]})
        with self.assertRaises(ValueError):  # no doctor
            dms.save_config(self.conn, {"reports": [{"kind": "types", "types": ["Tablet"], "basis": "sale_pct",
                                                     "value": 10, "doctors": []}]})
        with self.assertRaises(ValueError):  # a % above 100
            dms.save_config(self.conn, {"reports": [{"kind": "types", "types": ["Tablet"], "basis": "profit_pct",
                                                     "value": 140, "doctors": ["Dr A"]}]})
        cfg = self.save([{"kind": "types", "types": ["Tablet", "tablet", "Capsule"], "basis": "sale_pct", "value": 10,
                          "doctors": ["dr a", "Dr A", "(No doctor)"], "exclude": ["cap c"]},
                         {"kind": "meds", "items": [{"product": "inj a", "batches": ["a1"]}], "basis": "full_profit",
                          "value": 55, "doctors": ["Dr A"]}])
        t, m = cfg["reports"]
        self.assertEqual((t["types"], t["doctors"], t["exclude"]), (["Tablet", "Capsule"], ["DR A"], ["CAP C"]))
        self.assertEqual(t["name"], "Tablet, Capsule 10% of sale")
        self.assertEqual((m["items"], m["value"], m["name"]), ([{"product": "INJ A", "batches": ["A1"]}], 0.0, "INJ"))
        self.assertEqual(dms.load_config(self.conn)["reports"][0]["id"], t["id"])
        self.assertEqual((cfg["nafa"], cfg["overlap"]), ("sale", "skip"))

    def test_the_six_ways(self):
        self.bill("Dr A", [(self.cap, 2, 90.0)])  # MRP 50 x 2 = 100, sold for 90, bought at 30
        ways = {
            "sale_pct": 9.0, "mrp_pct": 10.0, "per_unit": 10.0,
            "profit_pct": 9.0,          # (90 - 60) x 30%
            "profit_free_pct": 9.0,     # no free on this purchase: the same rate
            "full_profit": 40.0,        # (100 - 60)
        }
        vals = {"sale_pct": 10, "mrp_pct": 10, "per_unit": 5, "profit_pct": 30, "profit_free_pct": 30, "full_profit": 0}
        self.save([{"id": k, "kind": "types", "types": ["Capsule"], "basis": k, "value": vals[k], "doctors": ["Dr A"]}
                   for k in ways])
        for k, want in ways.items():
            self.assertEqual(self.margin(k, "DR A"), want, k)
        # nafa 'mrp': the profit is MRP value - purchase
        self.save([{"id": "p", "kind": "types", "types": ["Capsule"], "basis": "profit_pct", "value": 30,
                    "doctors": ["Dr A"]}], nafa="mrp")
        self.assertEqual(self.margin("p", "DR A"), 12.0)  # (100 - 60) x 30%

    def test_free_included_rate_and_strip_units(self):
        self.bill("Dr A", [(self.inj_a1, 3, 180.0), (self.tab, 10, 100.0)])
        self.save([{"id": "f", "kind": "meds", "items": [{"product": "INJ A"}], "basis": "profit_free_pct",
                    "value": 100, "doctors": ["Dr A"]},
                   {"id": "t", "kind": "types", "types": ["Tablet"], "basis": "profit_pct", "value": 100,
                    "doctors": ["Dr A"]}])
        self.assertEqual(self.margin("f", "DR A"), round(180 - 3 * 20 * 10 / 15, 2))  # rate with free 13.3333
        self.assertEqual(self.margin("t", "DR A"), 40.0)  # 10 tablets: 100 - 10 x Rs 6

    def test_selected_batches_types_exclude_and_doctors_apart(self):
        self.bill("Dr A", [(self.inj_a1, 1, 60.0), (self.inj_a2, 1, 60.0), (self.inj_b, 2, 60.0)])
        self.bill("Dr B", [(self.inj_a1, 2, 120.0), (self.cap, 1, 50.0)], bill="S2")
        self.save([
            {"id": "a1", "kind": "meds", "items": [{"product": "INJ A", "batches": ["A1"]}], "basis": "per_unit",
             "value": 10, "doctors": ["Dr A", "Dr B"]},
            {"id": "inj", "kind": "types", "types": ["Injection"], "exclude": ["INJ B"], "basis": "sale_pct",
             "value": 10, "doctors": ["Dr B"]},
        ])
        self.assertEqual(self.margin("a1", "DR A"), 10.0)   # only batch A1, Dr A's own bill
        self.assertEqual(self.margin("a1", "DR B"), 20.0)
        # Dr B's Injection report: INJ A A1 is in his Selected medicines report -> left out (skip)
        self.assertEqual(self.margin("inj", "DR B"), 0.0)
        self.save(dms.load_config(self.conn)["reports"], overlap="both")
        self.assertEqual(self.margin("inj", "DR B"), 12.0)  # counted in both now

    def test_overlap_note_and_left_out_count(self):
        self.bill("Dr A", [(self.inj_a1, 1, 60.0), (self.inj_b, 1, 30.0)])
        self.save([{"id": "m", "kind": "meds", "items": [{"product": "INJ A"}], "basis": "per_unit", "value": 5,
                    "doctors": ["Dr A"]},
                   {"id": "t", "kind": "types", "types": ["Injection"], "basis": "sale_pct", "value": 10,
                    "doctors": ["Dr A"]}])
        rep = dms.build_report(self.conn, {"from": FROM, "to": TO, "doctor": "Dr A", "report_id": "t"})
        t = next(r for r in rep["doctors"][0]["reports"] if r["id"] == "t")
        self.assertEqual((t["totals"]["margin"], t["left_out"]), (3.0, 1))
        self.assertTrue(any("INJ A" in n and "left out" in n for n in rep["detail"]["notes"]))

    def test_all_medicines_report_and_overlap_order(self):
        self.bill("Dr A", [(self.inj_a1, 1, 60.0), (self.inj_b, 1, 30.0), (self.tab, 10, 100.0), (self.cap, 1, 50.0)])
        cfg = self.save([{"id": "all", "kind": "all", "types": ["Tablet"], "exclude": ["cap c"], "basis": "sale_pct",
                          "value": 10, "doctors": ["Dr A"]}])
        a = cfg["reports"][0]
        self.assertEqual((a["types"], a["exclude"], a["name"]), ([], ["CAP C"], "All medicines 10% of sale"))
        self.assertIn("All medicines (left out: CAP C)", dms.sentence(a))
        self.assertEqual(self.margin("all", "DR A"), 19.0)  # 60 + 30 + 100, CAP C left out
        # A Selected medicines and a Types report of the same doctor come first (overlap 'skip').
        self.save([a, {"id": "m", "kind": "meds", "items": [{"product": "INJ A"}], "basis": "per_unit", "value": 5,
                       "doctors": ["Dr A"]},
                   {"id": "t", "kind": "types", "types": ["Tablet"], "basis": "sale_pct", "value": 20,
                    "doctors": ["Dr A"]}])
        self.assertEqual((self.margin("all", "DR A"), self.margin("t", "DR A")), (3.0, 20.0))  # only INJ B left
        det = dms.build_report(self.conn, {"from": FROM, "to": TO, "doctor": "Dr A", "report_id": "all"})["detail"]
        self.assertEqual([c[0] for k, c in det["rows"] if k == "head"], ["Injection"])
        self.assertTrue(any("another report" in n for n in det["notes"]))
        self.save(dms.load_config(self.conn)["reports"], overlap="both")
        self.assertEqual(self.margin("all", "DR A"), 19.0)

    def test_long_selected_list_is_cut_in_the_sentence(self):
        rep = {"kind": "meds", "items": [{"product": f"MED {i}", "batches": []} for i in range(20)],
               "basis": "sale_pct", "value": 10}
        self.assertTrue(dms.sentence(rep).startswith("MED 0, MED 1"))
        self.assertIn("MED 11 and 8 more", dms.sentence(rep))

    def test_returns_bill_discount_and_estimated_rate(self):
        sid = self.bill("Dr A", [(self.cap, 4, 200.0), (self.old, 1, 40.0)], total=216.0)  # 10% off the bill
        self.ret(sid, self.cap, 1)
        self.save([{"id": "s", "kind": "types", "types": ["Capsule"], "basis": "sale_pct", "value": 100,
                    "doctors": ["Dr A"]},
                   {"id": "o", "kind": "types", "types": ["Injection"], "basis": "profit_pct", "value": 100,
                    "doctors": ["Dr A"]}])
        self.assertEqual(self.margin("s", "DR A"), 135.0)  # 200 x 0.9 x 3/4
        self.assertEqual(self.margin("o", "DR A"), 21.0)   # 40 x 0.9 - 15 (the medicine row's rate)
        rep = dms.build_report(self.conn, {"from": FROM, "to": TO, "doctor": "Dr A", "report_id": "o"})
        self.assertTrue(any("Rate not from a purchase" in n for n in rep["detail"]["notes"]))

    def test_tables_add_up_in_both_views(self):
        self.bill("Dr A", [(self.inj_a1, 1, 60.0), (self.inj_a2, 2, 120.0)])
        self.bill("Dr A", [(self.inj_a1, 1, 55.0), (self.tab, 20, 190.0)], bill="S2", date="2026-10-14")
        self.save([{"id": "m", "kind": "meds", "items": [{"product": "INJ A"}], "basis": "profit_pct", "value": 50,
                    "doctors": ["Dr A"]},
                   {"id": "t", "kind": "types", "types": ["Injection", "Tablet"], "basis": "sale_pct", "value": 10,
                    "doctors": ["Dr A"]}], overlap="both")
        for rid in ("m", "t"):
            for view in ("med", "bill", "sale"):
                det = dms.build_report(self.conn, {"from": FROM, "to": TO, "doctor": "Dr A", "report_id": rid,
                                                   "view": view})["detail"]
                last = len(det["columns"]) - 1
                lines = sum(c[last] for k, c in det["rows"] if k == "line")
                total = next(c[last] for k, c in det["rows"] if k == "total")
                self.assertAlmostEqual(lines, total, places=2)
                self.assertEqual(total, det["totals"]["margin"])
        med = dms.build_report(self.conn, {"from": FROM, "to": TO, "doctor": "Dr A", "report_id": "m"})["detail"]
        self.assertEqual([c[:3] for k, c in med["rows"] if k == "line"], [["INJ A", "A1", 2], ["INJ A", "A2", 1]])
        # Sale-wise: one row per bill, in date order, with its lines of this report added up.
        sale = dms.build_report(self.conn, {"from": FROM, "to": TO, "doctor": "Dr A", "report_id": "t",
                                            "view": "sale"})["detail"]
        self.assertEqual(sale["columns"][:4], ["Date", "Bill no", "Customer", "Items"])
        self.assertEqual([c[:4] for k, c in sale["rows"] if k == "line"],
                         [["12/10/2026", "S1", "PATIENT S1", 2], ["14/10/2026", "S2", "PATIENT S2", 2]])
        self.assertEqual([c[-1] for k, c in sale["rows"] if k == "line"], [18.0, 24.5])

    def test_draft_totals_for_the_new_report_box(self):
        self.bill("Dr A", [(self.cap, 2, 100.0)])
        self.bill("Dr B", [(self.cap, 1, 50.0)], bill="S2")
        rep = dms.build_report(self.conn, {"from": FROM, "to": TO, "draft": {
            "kind": "types", "types": ["Capsule"], "basis": "sale_pct", "value": 10, "doctors": []}})
        self.assertEqual({d: t["margin"] for d, t in rep["draft"].items()}, {"DR A": 10.0, "DR B": 5.0})

    def test_files(self):
        self.bill("Dr A", [(self.inj_a1, 1, 60.0), (self.cap, 1, 50.0)])
        self.bill("Dr B", [(self.cap, 2, 100.0)], bill="S2")
        self.save([{"id": "m", "kind": "meds", "items": [{"product": "INJ A"}], "basis": "per_unit", "value": 5,
                    "doctors": ["Dr A"]},
                   {"id": "t", "kind": "types", "types": ["Capsule"], "basis": "sale_pct", "value": 10,
                    "doctors": ["Dr A", "Dr B"]}])
        import openpyxl

        one = dms.export_report(self.conn, {"from": FROM, "to": TO, "scope": "one", "doctor": "Dr A",
                                            "report_id": "t", "format": "xlsx"})
        self.assertTrue(one["ok"], one)
        cells = [c for row in openpyxl.load_workbook(io.BytesIO(base64.b64decode(one["content_base64"]))).active
                 .iter_rows(values_only=True) for c in row if c is not None]
        self.assertIn("DR A - Capsule 10% of sale", cells)
        self.assertNotIn("DR B - Capsule 10% of sale", cells)
        allf = dms.export_report(self.conn, {"from": FROM, "to": TO, "scope": "all", "format": "html"})
        page = base64.b64decode(allf["content_base64"]).decode("utf-8")
        self.assertIn("ALL DOCTORS", page)
        self.assertEqual(page.count("break-before:page"), 2)  # 3 reports, each on its own page
        doc = dms.export_report(self.conn, {"from": FROM, "to": TO, "scope": "doctor", "doctor": "Dr A",
                                            "format": "csv", "view": "bill"})
        text = base64.b64decode(doc["content_base64"]).decode("utf-8-sig")
        self.assertIn("all 2 reports", text)
        self.assertIn("PATIENT S1", text)
        self.assertFalse(dms.export_report(self.conn, {"from": FROM, "to": TO, "scope": "one", "doctor": "Dr B",
                                                       "report_id": "m", "format": "csv"})["ok"])

    def test_the_reports_travel_with_the_shop_settings(self):
        from core import store_kv_carry, store_wipe
        from core.offline_first import schema

        self.assertIn(dms.SETTING_NAME, schema.SHOP_WIDE_SETTING_NAMES)
        self.assertTrue(store_kv_carry._carried(dms.SETTING_NAME))
        self.assertIn(dms.SETTING_NAME, store_wipe.SHOP_DATA_SETTING_NAMES)
        schema.ensure_schema(self.conn)
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        self.assertIn("of_insert_settings_v12", names)
        self.assertNotIn("of_insert_settings_v11", names)

    def test_old_route_and_online_books(self):
        from core import doctor_margin_online as dmo
        from core import doctor_margin_report as old

        self.bill("Dr A", [(self.cap, 1, 50.0)])
        self.save([{"id": "t", "kind": "types", "types": ["Capsule"], "basis": "sale_pct", "value": 10,
                    "doctors": ["Dr A"]}])
        self.assertEqual(old.build_report(self.conn, {"from": FROM, "to": TO, "mode": "saved"})["margin"], 5.0)
        # Online: no refusal any more -- the server's books are read (4 Nov 2026); none here.
        asked = []
        cfg = dms.load_config(self.conn)
        dmo.forget()
        self.addCleanup(dmo.forget)
        with mock.patch("core.sync_prefs.is_online_mode", lambda *a, **k: True), \
                mock.patch.object(dms, "load_config", lambda conn: cfg), \
                mock.patch.object(dmo, "_get", lambda path, timeout=0: asked.append(path) or {}):
            rep = dms.build_report(self.conn, {"from": FROM, "to": TO})
        self.assertEqual(rep["margin"], 0)
        self.assertEqual(len(asked), 1)
        self.assertIn("/api/store/reports/doctor-margin/books?from=2026-10-01&to=2026-10-31", asked[0])


if __name__ == "__main__":
    unittest.main()
