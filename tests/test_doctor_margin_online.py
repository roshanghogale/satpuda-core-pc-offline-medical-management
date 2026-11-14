"""Doctor reports on an Online store (owner, 4 Nov 2026): core/doctor_margin_online.py.

An Online PC's own books are empty, so the Doctor reports screen had no bills, no medicines and
no doctors. The server now hands over the period's books (GET /api/store/reports/doctor-margin/
books) and the report runs over them in a SQLite of the same shape. Here a store is built on
the PC, its books are handed over the way the server reads them, and the Online report must be
the Offline report. Every store here is built in the test; no real data.
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db_setup  # noqa: E402
from core import doctor_margin_online as dmo  # noqa: E402
from core import doctor_margin_saved as dms  # noqa: E402

FROM, TO = "2026-10-01", "2026-10-31"


def server_books(c, frm, to):
    """What the server's books() answers, read from a PC store (ids are the PC's)."""
    bills = c.execute(
        "SELECT id, bill_no, bill_date, COALESCE(customer_name,''), customer_id, doctor_name, total_amount "
        "FROM sales WHERE COALESCE(deleted,0)=0 AND COALESCE(is_autosave,0)=0 AND bill_date BETWEEN ? AND ? "
        "AND TRIM(COALESCE(doctor_name,''))<>''", (frm, to)).fetchall()
    ids = [b[0] for b in bills]
    q = ",".join("?" * len(ids)) or "NULL"
    items = c.execute(f"SELECT id, sale_id, medicine_id, qty, COALESCE(cost_price,0), rate, amount, "
                      f"COALESCE(item_discount,0) FROM sales_items WHERE sale_id IN ({q})", ids).fetchall()
    rets = c.execute(f"SELECT sr.sale_id, sri.medicine_id, sri.qty FROM sales_returns sr JOIN sales_return_items sri "
                     f"ON sri.return_id = sr.id WHERE COALESCE(sr.deleted,0)=0 AND sr.sale_id IN ({q})", ids).fetchall()
    mids = sorted({i[2] for i in items})
    mq = ",".join("?" * len(mids)) or "NULL"
    meds = c.execute(f"SELECT id, name, type, batch_no, unit, mrp, rate FROM medicines WHERE id IN ({mq})", mids).fetchall()
    pls = c.execute(f"SELECT pi.id, pi.medicine_id, pi.qty, pi.free_qty, pi.rate, COALESCE(pi.type,'') FROM purchase_items pi "
                    f"JOIN purchases p ON p.id = pi.purchase_id WHERE COALESCE(p.deleted,0)=0 AND pi.medicine_id IN ({mq})",
                    mids).fetchall()
    return {
        "sales": [dict(zip(("id", "bill_no", "bill_date", "customer_name", "customer_id", "doctor_name", "total_amount"), b))
                  for b in bills],
        "sales_items": [dict(zip(("id", "sale_id", "medicine_id", "qty", "cost_price", "rate", "amount", "item_discount"), i))
                        for i in items],
        "returns": [dict(zip(("sale_id", "medicine_id", "qty"), r)) for r in rets],
        "medicines": [dict(zip(("id", "name", "type", "batch_no", "unit", "mrp", "rate"), m)) for m in meds],
        "purchase_items": [dict(zip(("id", "medicine_id", "qty", "free_qty", "rate", "type"), p)) for p in pls],
        "customers": [],
    }


class OnlineDoctorReports(unittest.TestCase):
    def setUp(self):
        self.online = False
        p = mock.patch("core.sync_prefs.is_online_mode", lambda *a, **k: self.online)
        p.start()
        self.addCleanup(p.stop)
        dmo.forget()
        self.addCleanup(dmo.forget)
        self.conn = c = sqlite3.connect(tempfile.mktemp(suffix=".db"))
        self.addCleanup(c.close)
        db_setup.initialise(c)
        sup = c.execute("INSERT INTO suppliers (name) VALUES ('TEST SUPPLIER')").lastrowid

        def med(name, mtype, batch, unit, mrp, rate=0):
            return c.execute("INSERT INTO medicines (name, type, batch_no, unit, mrp, rate, stock_qty) "
                             "VALUES (?,?,?,?,?,?,50)", (name, mtype, batch, unit, mrp, rate)).lastrowid

        self.inj = med("INJ A", "Injection", "A1", "1", 60)
        self.tab = med("TAB T", "Tablet", "T1", "10", 100)
        self.cap = med("CAP C", "Capsule", "C1", "1", 50)
        pid = c.execute("INSERT INTO purchases (purchase_no, supplier_id, purchase_date) VALUES ('P1',?, '2026-09-01')",
                        (sup,)).lastrowid
        for mid, mtype, qty, free, rate in ((self.inj, "Injection", 10, 5, 20), (self.tab, "Tablet", 2, 0, 60),
                                            (self.cap, "Capsule", 5, 0, 30)):
            c.execute("INSERT INTO purchase_items (purchase_id, medicine_id, type, qty, free_qty, rate) VALUES (?,?,?,?,?,?)",
                      (pid, mid, mtype, qty, free, rate))
        n = 0
        for doctor, lines, date in (
            ("DR ONE", [(self.inj, 2, 120), (self.tab, 10, 100)], "2026-10-05"),
            ("DR ONE", [(self.cap, 3, 150)], "2026-10-20"),
            ("DR TWO", [(self.inj, 1, 60), (self.cap, 1, 45)], "2026-10-21"),
            ("DR TWO", [(self.inj, 4, 240)], "2026-11-02"),  # outside the period
        ):
            n += 1
            cust = c.execute("INSERT INTO customers (name) VALUES (?)", (f"PATIENT {n}",)).lastrowid
            sid = c.execute("INSERT INTO sales (bill_no, bill_date, doctor_name, customer_id, customer_name, total_amount) "
                            "VALUES (?,?,?,?,?,?)", (f"S{n}", date, doctor, cust, f"PATIENT {n}",
                                                     sum(a for _, _, a in lines))).lastrowid
            for mid, qty, amount in lines:
                c.execute("INSERT INTO sales_items (sale_id, medicine_id, qty, rate, amount) VALUES (?,?,?,?,?)",
                          (sid, mid, qty, amount / qty, amount))
            if n == 1:
                rid = c.execute("INSERT INTO sales_returns (return_no, sale_id, return_date) VALUES ('R1',?,?)",
                                (sid, "2026-10-06")).lastrowid
                c.execute("INSERT INTO sales_return_items (return_id, medicine_id, qty) VALUES (?,?,1)", (rid, self.inj))
        c.commit()
        dms.save_config(c, {"reports": [
            {"name": "Injections", "kind": "types", "types": ["Injection"], "basis": "profit_pct", "value": 50,
             "doctors": ["DR ONE", "DR TWO"]},
            {"name": "All", "kind": "all", "basis": "sale_pct", "value": 10, "doctors": ["DR ONE"]},
        ]})
        self.fetched = []

        def fake_get(path, timeout=120.0):
            self.fetched.append(path)
            if "/books?" in path:
                return server_books(self.conn, FROM, TO)
            raise AssertionError(path)

        p2 = mock.patch.object(dmo, "_get", fake_get)
        p2.start()
        self.addCleanup(p2.stop)

    def report(self, **kw):
        body = {"mode": "saved", "from": FROM, "to": TO, **kw}
        return dms.build_report(self.conn, body)

    def test_online_figures_are_the_offline_figures(self):
        offline = self.report(doctor="DR ONE", report_id=self.report()["config"]["reports"][0]["id"])
        self.assertFalse(self.fetched, "Offline reads the PC's books")
        with mock.patch.object(dms, "load_config", lambda conn: offline["config"]):
            self.online = True
            online = self.report(doctor="DR ONE", report_id=offline["config"]["reports"][0]["id"])
        self.assertTrue(self.fetched, "Online reads the server's books")
        self.assertEqual(online["doctors"], offline["doctors"])
        self.assertEqual(online["bill_doctors"], offline["bill_doctors"])
        self.assertEqual(online["detail"], offline["detail"])
        self.assertGreater(online["margin"], 0)

    def test_a_period_is_fetched_once_for_a_minute(self):
        self.online = True
        with mock.patch.object(dms, "load_config", lambda conn: dms.clean_config({})):
            self.report()
            self.report(doctor="DR TWO")
            self.report(view="bill")
        self.assertEqual(len(self.fetched), 1)

    def test_the_new_report_lists_come_from_the_server(self):
        answer = {"doctors": ["DR TWO", "DR ONE", " "], "types": ["Tablet", "Injection"],
                  "medicines": [{"name": "INJ A", "type": "Injection"}, {"name": "", "type": "X"}]}
        with mock.patch.object(dmo, "_get", lambda path, timeout=0: answer), \
                mock.patch("core.layout_config.get_med_types", lambda: ["Bolus", "Tablet"]):
            o = dmo.options()
        self.assertEqual(o["doctors"], ["DR ONE", "DR TWO"])
        self.assertEqual(o["types"], ["Bolus", "Tablet", "Injection"])
        self.assertEqual(o["medicines"], [{"name": "INJ A", "type": "Injection"}])

    def test_the_books_sqlite_is_what_the_offline_report_reads(self):
        conn = dmo.books_to_sqlite(server_books(self.conn, FROM, TO))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 3)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM sales_return_items").fetchone()[0], 1)
        self.assertEqual(dms.read_period(conn, FROM, TO), dms.read_period(self.conn, FROM, TO))


if __name__ == "__main__":
    unittest.main()
