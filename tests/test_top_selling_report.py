"""Daily best-selling products & supplier analysis (owner, 30 Dec 2026).

core/top_selling_report.py reads the books the shop already keeps -- sales, sales returns,
purchases, medicines -- and ranks what sold in a day, week, month or range, with the
supplier each product was bought from and, product by product, every supplier's quantity
and purchase rate. The same reader feeds the "Top Selling" list of the alerts window and
the ranking on Home. Nothing is written, nothing is counted twice:

  * a draft (autosave) bill and a deleted bill are not sales;
  * the period's sales returns come off the quantity and the amount;
  * one product bought from two suppliers lists both, newest purchase first, and names the
    last one bought from on the ranking row;
  * a product never on a purchase bill falls back to the supplier on its opening stock;
  * strip-counted medicines read in tablets with the strips beside them;
  * day / week / month bounds are the calendar's; a range wants both dates;
  * the popup list is the latest day with sales (today included) and never comes back on
    the while-running re-check; turning its category off drops it;
  * the Home ranking says "Today" / "Yesterday" / the day.
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db_setup  # noqa: E402
from core import startup_alerts_data as sad  # noqa: E402
from core import startup_alerts_prefs as prefs  # noqa: E402
from core import top_selling_report as tsr  # noqa: E402

TODAY = date.today()


def _d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


def _ins(conn, table, **vals):
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    vals = {k: v for k, v in vals.items() if k in cols}
    conn.execute(
        f"INSERT INTO {table} ({','.join(vals)}) VALUES ({','.join('?' * len(vals))})",
        tuple(vals.values()),
    )


def _shop() -> sqlite3.Connection:
    """A small shop: a tablet bought from two suppliers, a syrup on opening stock, bills over
    three days, a draft, a deleted bill and one return."""
    conn = sqlite3.connect(":memory:")
    db_setup.initialise(conn)
    _ins(conn, "suppliers", id=1, name="ZZ ALPHA DISTRIBUTORS")
    _ins(conn, "suppliers", id=2, name="ZZ BETA PHARMA")
    # two batches of one tablet (15 per strip), one from each supplier
    _ins(conn, "medicines", id=1, name="ZZ DOLO 650", type="Tablet", unit="15", batch_no="B1",
         stock_qty=100, mrp=30, rate=20)
    _ins(conn, "medicines", id=2, name="ZZ DOLO 650", type="Tablet", unit="15", batch_no="B2",
         stock_qty=100, mrp=30, rate=22)
    # a syrup that was never on a purchase bill: supplier written on the opening stock
    _ins(conn, "medicines", id=3, name="ZZ COUGH SYRUP", type="Syrup", unit="100ML", batch_no="S1",
         stock_qty=10, mrp=90, rate=70, supplier_name="ZZ OPENING SUP")
    _ins(conn, "medicines", id=4, name="ZZ VITAMIN", type="Capsule", unit="10", batch_no="V1",
         stock_qty=50, mrp=50, rate=40)
    _ins(conn, "purchases", id=1, purchase_no="P1", supplier_id=1, purchase_date=_d(-30), bill_number="A-1")
    _ins(conn, "purchases", id=2, purchase_no="P2", supplier_id=2, purchase_date=_d(-10), bill_number="B-7")
    _ins(conn, "purchases", id=3, purchase_no="P3", supplier_id=1, purchase_date=_d(-5), bill_number="A-9")
    _ins(conn, "purchase_items", purchase_id=1, medicine_id=1, qty=10, free_qty=1, rate=20)
    _ins(conn, "purchase_items", purchase_id=2, medicine_id=2, qty=5, free_qty=0, rate=22)
    _ins(conn, "purchase_items", purchase_id=3, medicine_id=1, qty=4, free_qty=0, rate=19.5)
    _ins(conn, "purchase_items", purchase_id=3, medicine_id=4, qty=3, free_qty=0, rate=40)
    # today: two bills; yesterday: one; 9 days ago: one (outside the popup's week)
    _ins(conn, "sales", id=1, bill_no="S1", bill_date=_d(0), total_amount=150)
    _ins(conn, "sales", id=2, bill_no="S2", bill_date=_d(0), total_amount=30)
    _ins(conn, "sales", id=3, bill_no="S3", bill_date=_d(-1), total_amount=450)
    _ins(conn, "sales", id=4, bill_no="S4", bill_date=_d(-9), total_amount=100)
    # an unsaved draft and (where the store has the column) a deleted bill: not sales
    _ins(conn, "sales", id=5, bill_no="S5", bill_date=_d(0), total_amount=9999, is_autosave=1)
    _ins(conn, "sales", id=6, bill_no="S6", bill_date=_d(0), total_amount=8888, deleted=1)
    _ins(conn, "sales_items", sale_id=1, medicine_id=1, qty=30, rate=2, amount=60)
    _ins(conn, "sales_items", sale_id=1, medicine_id=3, qty=1, rate=90, amount=90)
    _ins(conn, "sales_items", sale_id=2, medicine_id=2, qty=15, rate=2, amount=30)
    _ins(conn, "sales_items", sale_id=3, medicine_id=3, qty=5, rate=90, amount=450)
    _ins(conn, "sales_items", sale_id=4, medicine_id=4, qty=2, rate=50, amount=100)
    _ins(conn, "sales_items", sale_id=5, medicine_id=3, qty=99, rate=90, amount=9999)
    _ins(conn, "sales_items", sale_id=6, medicine_id=4, qty=99, rate=50, amount=8888)
    # 5 tablets of today's DOLO came back today
    _ins(conn, "sales_returns", id=1, return_no="R1", sale_id=1, return_date=_d(0), refund_amount=10)
    _ins(conn, "sales_return_items", return_id=1, medicine_id=1, qty=5, rate=2, amount=10)
    conn.commit()
    return conn


def _by_name(rep, name):
    for p in rep["products"]:
        if p["name"] == name:
            return p
    return None


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.conn = _shop()

    def tearDown(self):
        self.conn.close()

    def test_today_ranked_by_quantity_net_of_returns(self):
        rep = tsr.best_selling(self.conn, _d(0), _d(0))
        self.assertTrue(rep["ok"])
        names = [p["name"] for p in rep["products"]]
        self.assertEqual(names, ["ZZ DOLO 650", "ZZ COUGH SYRUP"])
        dolo = rep["products"][0]
        # 30 + 15 sold, 5 returned; both batches are one product (same name and pack)
        self.assertEqual(dolo["qty"], 40)
        self.assertEqual(dolo["returned_qty"], 5)
        self.assertEqual(dolo["bills"], 2)
        self.assertEqual(dolo["sales"], 80.0)        # 60 + 30 - 10
        self.assertEqual(dolo["qty_text"], "40 tab = 2.67 strips")
        self.assertEqual(dolo["rank"], 1)
        # the draft (99 syrups) and the deleted bill never counted
        self.assertEqual(rep["totals"]["bills"], 2)
        self.assertEqual(rep["totals"]["sales"], 170.0)
        self.assertEqual(rep["totals"]["products"], 2)
        syrup = rep["products"][1]
        self.assertEqual(syrup["qty"], 1)
        self.assertEqual(syrup["qty_text"], "1")
        self.assertAlmostEqual(dolo["share_pct"] + syrup["share_pct"], 100.0, places=0)

    def test_ranked_by_sales_value(self):
        rep = tsr.best_selling(self.conn, _d(0), _d(0), order="sales")
        self.assertEqual([p["name"] for p in rep["products"]], ["ZZ COUGH SYRUP", "ZZ DOLO 650"])

    def test_suppliers_of_a_product_bought_from_two(self):
        rep = tsr.best_selling(self.conn, _d(0), _d(0))
        dolo = _by_name(rep, "ZZ DOLO 650")
        self.assertEqual(dolo["suppliers_n"], 2)
        # newest purchase first: ALPHA bought again 5 days ago
        self.assertEqual(dolo["supplier"], "ZZ ALPHA DISTRIBUTORS")
        by = {s["supplier"]: s for s in dolo["suppliers"]}
        alpha, beta = by["ZZ ALPHA DISTRIBUTORS"], by["ZZ BETA PHARMA"]
        self.assertEqual((alpha["purchases"], alpha["qty"], alpha["free_qty"]), (2, 14, 1))
        self.assertEqual((alpha["last_rate"], alpha["min_rate"], alpha["max_rate"]), (19.5, 19.5, 20.0))
        self.assertEqual((alpha["last_date"], alpha["last_bill"]), (_d(-5), "A-9"))
        self.assertEqual((beta["purchases"], beta["qty"], beta["last_rate"]), (1, 5, 22.0))
        self.assertEqual((dolo["rate_low"], dolo["rate_high"]), (19.5, 22.0))

    def test_opening_stock_supplier_when_never_purchased(self):
        rep = tsr.best_selling(self.conn, _d(0), _d(0))
        syrup = _by_name(rep, "ZZ COUGH SYRUP")
        self.assertEqual(syrup["supplier"], "ZZ OPENING SUP")
        self.assertEqual(len(syrup["suppliers"]), 1)
        self.assertTrue(syrup["suppliers"][0]["opening_stock"])
        self.assertEqual(syrup["suppliers"][0]["purchases"], 0)

    def test_week_month_and_range_windows(self):
        # the last 2 days: the tablet still leads by units (40 vs 6), the syrup by rupees (540 vs 80)
        rep = tsr.best_selling(self.conn, _d(-1), _d(0))
        self.assertEqual(rep["products"][0]["name"], "ZZ DOLO 650")
        syrup = _by_name(rep, "ZZ COUGH SYRUP")
        self.assertEqual((syrup["qty"], syrup["bills"], syrup["sales"]), (6, 2, 540.0))
        self.assertEqual(len(rep["by_day"]), 2)
        self.assertEqual(rep["by_day"][-1]["date"], _d(0))
        self.assertEqual(rep["by_day"][-1]["top_name"], "ZZ DOLO 650")   # today's top by units
        self.assertEqual(rep["by_day"][0]["sales"], 450.0)
        rep = tsr.best_selling(self.conn, _d(-1), _d(0), order="sales")
        self.assertEqual(rep["products"][0]["name"], "ZZ COUGH SYRUP")
        self.assertEqual(rep["by_day"][-1]["top_name"], "ZZ COUGH SYRUP")  # today's top by rupees
        # ten days back brings the vitamin in
        rep = tsr.best_selling(self.conn, _d(-10), _d(0))
        self.assertIsNotNone(_by_name(rep, "ZZ VITAMIN"))
        self.assertEqual(_by_name(rep, "ZZ VITAMIN")["supplier"], "ZZ ALPHA DISTRIBUTORS")
        # the top N cuts the list, not the totals
        rep = tsr.best_selling(self.conn, _d(-10), _d(0), limit=1)
        self.assertEqual(len(rep["products"]), 1)
        self.assertEqual(rep["totals"]["products"], 3)

    def test_period_bounds(self):
        self.assertEqual(tsr.period_bounds("day", "2026-12-30")[:2], ("2026-12-30", "2026-12-30"))
        self.assertEqual(tsr.period_bounds("week", "2026-12-30")[:2], ("2026-12-28", "2027-01-03"))
        self.assertEqual(tsr.period_bounds("week", "2026-W01")[:2], ("2025-12-29", "2026-01-04"))
        self.assertEqual(tsr.period_bounds("month", "2026-02")[:2], ("2026-02-01", "2026-02-28"))
        self.assertEqual(tsr.period_bounds("month", "2026-12")[:2], ("2026-12-01", "2026-12-31"))
        self.assertEqual(tsr.period_bounds("range", "2026-11-01..2026-11-15")[:2], ("2026-11-01", "2026-11-15"))
        # the financial year, April to March, as the dashboard counts it
        self.assertEqual(tsr.period_bounds("year", "2026"), ("2026-04-01", "2027-03-31", "FY 2026-27"))
        self.assertEqual(tsr.period_bounds("year", "2025-26")[:2], ("2025-04-01", "2026-03-31"))
        self.assertEqual(tsr.period_bounds("year", "2026-02-10")[:2], ("2025-04-01", "2026-03-31"))
        self.assertEqual(tsr.period_bounds("year", "2026-04-01")[:2], ("2026-04-01", "2027-03-31"))
        self.assertEqual(tsr.period_bounds("year", "", today=date(2026, 12, 30))[2], "FY 2026-27")
        self.assertEqual(tsr.period_bounds("year", "", today=date(2026, 3, 31))[2], "FY 2025-26")
        with self.assertRaises(tsr.ReportError):
            tsr.period_bounds("range", "2026-11-01")
        with self.assertRaises(tsr.ReportError):
            tsr.best_selling(self.conn, "2026-12-30", "2026-12-01")
        with self.assertRaises(tsr.ReportError):
            tsr.best_selling(self.conn, "", "")

    def test_empty_period_is_a_clean_answer(self):
        rep = tsr.best_selling(self.conn, _d(-200), _d(-190))
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["products"], [])
        self.assertEqual(rep["totals"]["sales"], 0.0)

    def test_nothing_is_written(self):
        before = self.conn.execute("SELECT total_changes()").fetchone()[0]
        tsr.best_selling(self.conn, _d(-10), _d(0))
        tsr.popup_rows(self.conn)
        tsr.home_ranking(self.conn)
        self.assertEqual(self.conn.execute("SELECT total_changes()").fetchone()[0], before)


class PopupAndHomeTests(unittest.TestCase):
    def setUp(self):
        self.conn = _shop()
        self._dir = tempfile.mkdtemp()
        self._cfg = mock.patch.object(prefs, "_config_dir", lambda: self._dir)
        self._cfg.start()

    def tearDown(self):
        self._cfg.stop()
        shutil.rmtree(self._dir, ignore_errors=True)
        self.conn.close()

    def test_popup_rows_are_the_latest_day(self):
        rows = tsr.popup_rows(self.conn)
        self.assertEqual(len(tsr.POPUP_COLUMNS), len(rows[0]))
        self.assertEqual(rows[0][1], "ZZ DOLO 650")
        self.assertEqual(rows[0][tsr.POPUP_COLUMNS.index("Supplier")], "ZZ ALPHA DISTRIBUTORS")
        self.assertEqual(rows[0][tsr.POPUP_COLUMNS.index("Total Sales")], 80.0)
        self.assertEqual(rows[0][tsp_idx("Date")], tsr._show_day(_d(0)))
        # with today's bills gone, yesterday's list
        self.conn.execute("DELETE FROM sales_items WHERE sale_id IN (1,2)")
        self.conn.execute("DELETE FROM sales WHERE id IN (1,2)")
        rows = tsr.popup_rows(self.conn)
        self.assertEqual(rows[0][1], "ZZ COUGH SYRUP")
        self.assertEqual(rows[0][tsp_idx("Date")], tsr._show_day(_d(-1)))
        # nothing in the last week: no list
        self.conn.execute("DELETE FROM sales WHERE id = 3")
        self.assertEqual(tsr.popup_rows(self.conn), [])

    def test_popup_tab_in_the_alerts_and_its_category(self):
        tabs = sad.collect_startup_alerts(self.conn)
        top = [t for t in tabs if t["title"] == tsr.TITLE]
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]["columns"], tsr.POPUP_COLUMNS)
        self.assertEqual(top[0]["group_by"], "Supplier")
        self.assertIsNone(top[0]["action_kind"])
        self.assertEqual(top[0]["rows"][0][1], "ZZ DOLO 650")
        # the category switch
        cats = {k: True for k in prefs.CATEGORY_KEYS}
        cats["top_selling"] = False
        tabs = sad.collect_startup_alerts(self.conn, categories=cats)
        self.assertEqual([t for t in tabs if t["title"] == tsr.TITLE], [])
        self.assertIn("top_selling", prefs.load_alert_popup_prefs()["categories"])

    def test_recheck_never_repeats_the_list(self):
        tabs = sad.collect_startup_alerts(self.conn)
        prefs.mark_alerts_seen(tabs)
        self.assertEqual([t["title"] for t in prefs.unseen_alerts(tabs)], [])
        # even unseen, an informational list stays out of the re-check
        prefs._write_json(prefs._seen_path(), {})
        self.assertNotIn(tsr.TITLE, [t["title"] for t in prefs.unseen_alerts(tabs)])

    def test_home_ranking_labels_the_day(self):
        home = tsr.home_ranking(self.conn)
        self.assertEqual(home["label"], "Today")
        self.assertTrue(home["today"])
        self.assertEqual([r["name"] for r in home["rows"]], ["ZZ DOLO 650", "ZZ COUGH SYRUP"])
        self.assertEqual(home["rows"][0]["suppliers_n"], 2)
        self.assertEqual(home["bills"], 2)
        self.conn.execute("DELETE FROM sales WHERE id IN (1,2)")
        home = tsr.home_ranking(self.conn)
        self.assertEqual(home["label"], "Yesterday")
        self.assertFalse(home["today"])
        self.conn.execute("DELETE FROM sales WHERE id = 3")
        home = tsr.home_ranking(self.conn)
        self.assertEqual(home["rows"], [])


class OnlinePcTests(unittest.TestCase):
    """An Online PC keeps an empty throwaway database. With the report copy (core/
    online_report_copy.py) the lists come from the copy; a build without it says so instead
    of ranking an empty database as "no sales"."""

    def setUp(self):
        self.conn = _shop()

    def tearDown(self):
        self.conn.close()

    def test_without_the_copy_the_lists_say_unavailable(self):
        with mock.patch.object(tsr, "_online", return_value=True), \
                mock.patch.object(tsr, "_has_copy", return_value=False):
            self.assertEqual(tsr.popup_rows_any_mode(self.conn), [])
            home = tsr.home_ranking_any_mode(self.conn)
            self.assertEqual(home["unavailable"], "online")
            self.assertEqual(home["rows"], [])
            self.assertTrue(tsr.unavailable_reason())
            self.assertEqual([t for t in sad.collect_startup_alerts(self.conn) if t["title"] == tsr.TITLE], [])

    def test_route_connection_online_waits_for_the_copy_then_reads_it(self):
        """With the report copy module: not ready -> CopyNotReady (409 body) and the build is
        started; ready -> the copy's connection; a request already on the copy -> that one."""
        import types
        orc = types.SimpleNamespace(
            current_conn=lambda: None, is_ready=lambda: False, start=mock.Mock(return_value=True),
            refresh=mock.Mock(return_value=0), open_copy=lambda: _shop(),
            preparing_answer=lambda: {"ok": False, "error": "being made"},
        )
        with mock.patch.object(tsr, "_online", return_value=True), \
                mock.patch.object(tsr, "_has_copy", return_value=True), \
                mock.patch.dict(sys.modules, {"core.online_report_copy": orc}):
            with self.assertRaises(tsr.CopyNotReady) as cm:
                with tsr.report_conn(self.conn):
                    pass
            self.assertEqual(cm.exception.answer["error"], "being made")
            orc.start.assert_called_once()
            orc.is_ready = lambda: True
            with tsr.report_conn(self.conn) as books:
                self.assertIsNot(books, self.conn)
                self.assertEqual(tsr.best_selling(books, _d(0), _d(0))["totals"]["bills"], 2)
            orc.refresh.assert_called_once()
            orc.current_conn = lambda: self.conn
            with tsr.report_conn(self.conn) as books:
                self.assertIs(books, self.conn)

    def test_offline_pc_never_sees_the_message(self):
        with mock.patch.object(tsr, "_online", return_value=False):
            self.assertIsNone(tsr.unavailable_reason())
            with tsr.report_conn(self.conn) as books:
                self.assertIs(books, self.conn)
            self.assertNotIn("unavailable", tsr.home_ranking_any_mode(self.conn))
            self.assertTrue(tsr.popup_rows_any_mode(self.conn))


def tsp_idx(col: str) -> int:
    return tsr.POPUP_COLUMNS.index(col)


if __name__ == "__main__":
    unittest.main()
