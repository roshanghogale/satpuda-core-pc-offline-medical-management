"""Daily best-selling products & supplier analysis (owner, 30 Dec 2026).

What sold most, how much and for how much, and where each of those products was bought:
the supplier of its purchases, supplier-wise quantity and purchase rate when one product
came from more than one supplier. Read straight from the books the shop already keeps --
sales / sales_items, sales_returns, purchases / purchase_items, medicines -- nothing is
written and no second copy of a figure is made.

Three readers:
  * best_selling()   -- the report (Settings -> Alert & Monitoring -> Top Selling): any day,
                        week, month or date range, ranked by quantity or by sales value, every
                        product with its supplier-wise purchases and the day-wise totals;
  * popup_tab()      -- the "Top Selling" list of the alerts window (startup / Home -> Alerts):
                        the latest day with sales, today included, up to a week back;
  * home_ranking()   -- the ranking on the Home dashboard: today's top five (the latest day
                        with sales when today has none yet).

Quantities are the units the bill counts (tablets for strip-counted medicines, as Inventory
shows stock); a strip-counted product also carries the strips in `qty_text`. Sales returns
of the period come off the quantity and the amount. Purchase quantity and rate are per pack,
as on the purchase bill.
"""
from __future__ import annotations

import contextlib

import re
import sqlite3
from datetime import date, timedelta
from typing import Any

TITLE = "Top Selling"
# The popup looks this many days back for the latest day with sales.
POPUP_LOOKBACK_DAYS = 7
POPUP_ROWS = 20
HOME_ROWS = 5
# The popup list's columns. The window's "already shown today" key and the exports read
# them by name; the Supplier column lets the window group by supplier.
POPUP_COLUMNS = ["Rank", "Medicine", "Pack", "Sold Qty", "Bills", "Total Sales", "Supplier", "Date"]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_FY_RE = re.compile(r"^(\d{4})(?:-\d{2})?$")


class ReportError(ValueError):
    """A filter the shop has to correct (said as it is, HTTP 400)."""


# ── small helpers ───────────────────────────────────────────────────────────────────────────

def _cols(conn, table: str) -> set[str]:
    try:
        return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}
    except Exception:
        return set()


def _live(conn, table: str, alias: str, *, autosave: bool = False) -> list[str]:
    """Rows that count: not deleted, not an autosave draft (where the store keeps such columns)."""
    have = _cols(conn, table)
    out = []
    if "deleted" in have:
        out.append(f"COALESCE({alias}.deleted,0)=0")
    if autosave and "is_autosave" in have:
        out.append(f"COALESCE({alias}.is_autosave,0)=0")
    return out


def _iso(raw: Any) -> str:
    text = str(raw or "").strip()[:10]
    return text if _DATE_RE.match(text) else ""


def _next_day(iso: str) -> str:
    return (date.fromisoformat(iso) + timedelta(days=1)).isoformat()


def _num(q: Any) -> Any:
    try:
        f = float(q or 0)
    except (TypeError, ValueError):
        return 0
    return int(f) if f == int(f) else round(f, 2)


def _money(v: Any) -> float:
    try:
        return round(float(v or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _key(name: Any, pack: Any) -> tuple[str, str]:
    return (" ".join(str(name or "").split()).upper(), " ".join(str(pack or "").split()).upper())


def _show_day(iso: str) -> str:
    if not iso:
        return ""
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    return d.strftime("%d %b %Y")


def _strip_info(med_type: str, unit: str, cache: dict) -> int:
    """Tablets per strip for a strip-counted medicine, else 0."""
    k = (med_type, unit)
    if k not in cache:
        tps = 0
        try:
            from core.layout_config import is_strip_count_type, parse_tablets_per_stripe

            if is_strip_count_type(med_type or "", unit):
                tps = max(1, int(parse_tablets_per_stripe(unit) or 1))
        except Exception:
            tps = 0
        cache[k] = tps
    return cache[k]


def qty_text(qty: float, med_type: str, unit: str, cache: dict | None = None) -> str:
    """'120 tab = 12 strips' for a strip-counted medicine, '5' for anything else."""
    tps = _strip_info(med_type or "", unit or "", cache if cache is not None else {})
    n = _num(qty)
    if tps > 1:
        return f"{n} tab = {_num(qty / tps)} strips"
    if tps == 1:
        return f"{n} tab"
    return str(n)


# ── periods ─────────────────────────────────────────────────────────────────────────────────

def period_bounds(kind: str, value: str = "", today: date | None = None) -> tuple[str, str, str]:
    """(from, to, label) of a day / week / month / year / range.

    day:   an ISO date (today when blank)
    week:  'YYYY-Www' or any ISO date of the week; Monday to Sunday
    month: 'YYYY-MM' (this month when blank)
    year:  the financial year: '2026', '2026-27' or any ISO day of it (the running one when blank)
    range: 'from..to' (both ISO)
    """
    today = today or date.today()
    kind = (kind or "day").strip().lower()
    value = (value or "").strip()
    if kind == "day":
        d = date.fromisoformat(value) if value else today
        return d.isoformat(), d.isoformat(), _show_day(d.isoformat())
    if kind == "week":
        m = _WEEK_RE.match(value)
        if m:
            d = date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
        else:
            d = date.fromisoformat(value) if value else today
        start = d - timedelta(days=d.weekday())
        end = start + timedelta(days=6)
        return start.isoformat(), end.isoformat(), f"{_show_day(start.isoformat())} - {_show_day(end.isoformat())}"
    if kind == "month":
        m = _MONTH_RE.match(value)
        y, mo = (int(m.group(1)), int(m.group(2))) if m else (today.year, today.month)
        start = date(y, mo, 1)
        end = (date(y + 1, 1, 1) if mo == 12 else date(y, mo + 1, 1)) - timedelta(days=1)
        return start.isoformat(), end.isoformat(), start.strftime("%b %Y")
    if kind == "year":
        # the financial year (April to March), as the Home dashboard counts it: '2026',
        # '2026-27' or any ISO day in it; blank = the running one
        m = _FY_RE.match(value)
        if m:
            y = int(m.group(1))
        elif value:
            d = date.fromisoformat(value)
            y = d.year if d.month >= 4 else d.year - 1
        else:
            y = today.year if today.month >= 4 else today.year - 1
        return f"{y}-04-01", f"{y + 1}-03-31", f"FY {y}-{str(y + 1)[2:]}"
    if kind == "range":
        a, _, b = value.partition("..")
        a, b = _iso(a), _iso(b)
        if not a or not b:
            raise ReportError("Give both dates of the range (YYYY-MM-DD..YYYY-MM-DD).")
        return a, b, f"{_show_day(a)} - {_show_day(b)}"
    raise ReportError(f"Unknown period: {kind}")


def _check_range(from_date: Any, to_date: Any) -> tuple[str, str]:
    a, b = _iso(from_date), _iso(to_date)
    if not a or not b:
        raise ReportError("Pick the dates (YYYY-MM-DD).")
    if b < a:
        raise ReportError("The 'to' date is before the 'from' date.")
    return a, b


# ── reading the books ───────────────────────────────────────────────────────────────────────

def _sale_lines(conn, from_date: str, to_date: str) -> list[tuple]:
    """(name, pack, type, medicine id, qty, amount, sale id, bill day) of every live bill line."""
    where = " AND ".join(_live(conn, "sales", "s", autosave=True) + ["s.bill_date >= ?", "s.bill_date < ?"])
    cur = conn.execute(
        f"""
        SELECT COALESCE(m.name,''), COALESCE(m.unit,''), COALESCE(m.type,''), si.medicine_id,
               COALESCE(si.qty,0), COALESCE(si.amount,0), s.id, COALESCE(s.bill_date,'')
        FROM sales_items si
        JOIN sales s ON s.id = si.sale_id
        LEFT JOIN medicines m ON m.id = si.medicine_id
        WHERE {where}
        """,
        (from_date, _next_day(to_date)),
    )
    return [tuple(r) for r in cur.fetchall()]


def _returned(conn, from_date: str, to_date: str) -> dict[int, tuple[float, float]]:
    """medicine id -> (qty, amount) of the period's sales returns (bill units)."""
    if "sales_return_items" not in _tables(conn):
        return {}
    where = " AND ".join(_live(conn, "sales_returns", "sr") + ["sr.return_date >= ?", "sr.return_date < ?"])
    out: dict[int, tuple[float, float]] = {}
    try:
        cur = conn.execute(
            f"""
            SELECT sri.medicine_id, COALESCE(SUM(sri.qty),0), COALESCE(SUM(sri.amount),0)
            FROM sales_return_items sri
            JOIN sales_returns sr ON sr.id = sri.return_id
            WHERE {where}
            GROUP BY sri.medicine_id
            """,
            (from_date, _next_day(to_date)),
        )
        for mid, q, amt in cur.fetchall():
            if mid is not None:
                out[int(mid)] = (float(q or 0), float(amt or 0))
    except sqlite3.Error:
        return {}
    return out


def _tables(conn) -> set[str]:
    try:
        return {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except Exception:
        return set()


def _medicine_keys(conn, ids: set[int]) -> dict[int, tuple[str, str]]:
    out: dict[int, tuple[str, str]] = {}
    ids = {int(i) for i in ids if i is not None}
    if not ids:
        return out
    lst = sorted(ids)
    for i in range(0, len(lst), 500):
        chunk = lst[i:i + 500]
        q = ",".join("?" * len(chunk))
        for mid, name, unit in conn.execute(
                f"SELECT id, COALESCE(name,''), COALESCE(unit,'') FROM medicines WHERE id IN ({q})", chunk):
            out[int(mid)] = _key(name, unit)
    return out


def _real_purchases(conn) -> str:
    have = _cols(conn, "purchases")
    where = ["pi.medicine_id IS NOT NULL"]
    if "is_autosave" in have:
        where.append("COALESCE(p.is_autosave,0)=0")
    if "deleted" in have:
        where.append("COALESCE(p.deleted,0)=0")
    return " AND ".join(where)


def _supplier_trail(conn, keys: set[tuple[str, str]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Product -> its suppliers, newest purchase first: name, purchases, qty, free, last / lowest /
    highest rate per pack, last purchase date and bill. A product never on a purchase bill falls
    back to the supplier written on its stock rows (opening stock / import)."""
    out: dict[tuple[str, str], dict[str, dict[str, Any]]] = {k: {} for k in keys}
    if not keys:
        return {}
    cur = conn.execute(
        f"""
        SELECT COALESCE(m.name,''), COALESCE(m.unit,''), COALESCE(sup.name,''), p.id,
               COALESCE(p.bill_number,''), COALESCE(p.purchase_date,''),
               COALESCE(pi.qty,0), COALESCE(pi.free_qty,0), COALESCE(pi.rate,0)
        FROM purchase_items pi
        JOIN purchases p ON p.id = pi.purchase_id
        JOIN medicines m ON m.id = pi.medicine_id
        LEFT JOIN suppliers sup ON sup.id = p.supplier_id
        WHERE {_real_purchases(conn)}
        ORDER BY p.purchase_date DESC, p.id DESC
        """
    )
    for name, unit, supplier, pid, bill, pdate, qty, free, rate in cur.fetchall():
        k = _key(name, unit)
        if k not in out:
            continue
        sup = " ".join(str(supplier or "").split()) or "Unknown supplier"
        row = out[k].get(sup.upper())
        rate = float(rate or 0)
        if row is None:
            row = {
                "supplier": sup, "purchases": set(), "qty": 0.0, "free_qty": 0.0,
                "last_rate": rate, "min_rate": rate if rate > 0 else 0.0, "max_rate": rate,
                "last_date": _iso(pdate), "last_bill": str(bill or ""),
            }
            out[k][sup.upper()] = row
        row["purchases"].add(int(pid))
        row["qty"] += float(qty or 0)
        row["free_qty"] += float(free or 0)
        if rate > 0:
            row["min_rate"] = rate if not row["min_rate"] else min(row["min_rate"], rate)
            row["max_rate"] = max(row["max_rate"], rate)
    # opening stock / import: the supplier written on the shelf row
    try:
        for name, unit, sup in conn.execute(
                "SELECT COALESCE(name,''), COALESCE(unit,''), COALESCE(supplier_name,'') FROM medicines "
                "WHERE COALESCE(TRIM(supplier_name),'') <> ''"):
            k = _key(name, unit)
            if k in out and not out[k]:
                s = " ".join(str(sup).split())
                out[k][s.upper()] = {
                    "supplier": s, "purchases": set(), "qty": 0.0, "free_qty": 0.0,
                    "last_rate": 0.0, "min_rate": 0.0, "max_rate": 0.0, "last_date": "", "last_bill": "",
                    "opening_stock": True,
                }
    except sqlite3.Error:
        pass
    final: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for k, sups in out.items():
        rows = []
        for r in sups.values():
            rows.append({
                "supplier": r["supplier"],
                "purchases": len(r["purchases"]),
                "qty": _num(r["qty"]),
                "free_qty": _num(r["free_qty"]),
                "last_rate": _money(r["last_rate"]),
                "min_rate": _money(r["min_rate"]),
                "max_rate": _money(r["max_rate"]),
                "last_date": r["last_date"],
                "last_bill": r["last_bill"],
                "opening_stock": bool(r.get("opening_stock")),
            })
        rows.sort(key=lambda r: (r["last_date"], r["purchases"]), reverse=True)
        final[k] = rows
    return final


# ── the report ──────────────────────────────────────────────────────────────────────────────

def best_selling(conn, from_date: Any, to_date: Any, *, limit: int = 0, order: str = "qty",
                 suppliers: bool = True, days: bool = True) -> dict[str, Any]:
    """Products ranked by what sold from `from_date` to `to_date` (bill dates, both included).

    order: 'qty' (units sold, the default) or 'sales' (rupees).
    limit: the top N (0 = every product). Totals always count every product.
    """
    a, b = _check_range(from_date, to_date)
    order = "sales" if str(order or "").lower() == "sales" else "qty"
    try:
        limit = max(0, int(limit or 0))
    except (TypeError, ValueError):
        limit = 0

    lines = _sale_lines(conn, a, b)
    returned = _returned(conn, a, b)
    strip_cache: dict = {}

    prod: dict[tuple[str, str], dict[str, Any]] = {}
    by_day: dict[str, dict[str, Any]] = {}
    for name, unit, mtype, mid, qty, amount, sale_id, bill_day in lines:
        k = _key(name, unit)
        p = prod.get(k)
        if p is None:
            p = {
                "name": " ".join(str(name or "").split()) or "(deleted medicine)",
                "pack": " ".join(str(unit or "").split()),
                "type": str(mtype or ""),
                "qty": 0.0, "sales": 0.0, "returned_qty": 0.0, "returned_amount": 0.0,
                "bills": set(), "ids": set(),
            }
            prod[k] = p
        p["qty"] += float(qty or 0)
        p["sales"] += float(amount or 0)
        p["bills"].add(int(sale_id))
        if mid is not None:
            p["ids"].add(int(mid))
        if days:
            day = _iso(bill_day)
            d = by_day.get(day)
            if d is None:
                d = {"date": day, "bills": set(), "qty": 0.0, "sales": 0.0, "top": {}}
                by_day[day] = d
            d["bills"].add(int(sale_id))
            d["qty"] += float(qty or 0)
            d["sales"] += float(amount or 0)
            t = d["top"].setdefault(k, [0.0, 0.0])
            t[0] += float(qty or 0)
            t[1] += float(amount or 0)

    # returns of the period come off the product they belong to (their medicine row's name / pack)
    if returned:
        keys_of = _medicine_keys(conn, set(returned))
        for mid, (rq, ramt) in returned.items():
            k = keys_of.get(mid)
            if k is None:
                continue
            p = prod.get(k)
            if p is None:
                # returned in this period, sold in an earlier one: shown as a negative line
                row = conn.execute(
                    "SELECT COALESCE(name,''), COALESCE(unit,''), COALESCE(type,'') FROM medicines WHERE id=?",
                    (mid,)).fetchone()
                p = {
                    "name": " ".join(str(row[0] if row else "").split()) or "(deleted medicine)",
                    "pack": " ".join(str(row[1] if row else "").split()),
                    "type": str(row[2] if row else ""),
                    "qty": 0.0, "sales": 0.0, "returned_qty": 0.0, "returned_amount": 0.0,
                    "bills": set(), "ids": {mid},
                }
                prod[k] = p
            p["returned_qty"] += rq
            p["returned_amount"] += ramt
            p["qty"] -= rq
            p["sales"] -= ramt

    total_sales = sum(p["sales"] for p in prod.values())
    total_qty = sum(p["qty"] for p in prod.values())
    all_bills: set[int] = set()
    for p in prod.values():
        all_bills |= p["bills"]

    def _sort_key(item):
        k, p = item
        return (-(p["sales"] if order == "sales" else p["qty"]),
                -(p["qty"] if order == "sales" else p["sales"]), p["name"], p["pack"])

    ranked = sorted(prod.items(), key=_sort_key)
    shown = ranked[:limit] if limit else ranked
    trail = _supplier_trail(conn, {k for k, _ in shown}) if suppliers else {}

    products = []
    for i, (k, p) in enumerate(shown, start=1):
        sups = trail.get(k, []) if suppliers else []
        rates = [s["last_rate"] for s in sups if s["last_rate"] > 0]
        products.append({
            "rank": i,
            "name": p["name"],
            "pack": p["pack"],
            "type": p["type"],
            "qty": _num(p["qty"]),
            "qty_text": qty_text(p["qty"], p["type"], p["pack"], strip_cache),
            "returned_qty": _num(p["returned_qty"]),
            "bills": len(p["bills"]),
            "sales": _money(p["sales"]),
            "share_pct": round(100.0 * p["sales"] / total_sales, 1) if total_sales > 0 else 0.0,
            "supplier": sups[0]["supplier"] if sups else "",
            "suppliers_n": len(sups),
            "suppliers": sups,
            # the spread of the last rates paid, when more than one supplier
            "rate_low": min(rates) if rates else 0.0,
            "rate_high": max(rates) if rates else 0.0,
        })

    day_rows = []
    if days:
        for day in sorted(by_day):
            d = by_day[day]
            top = sorted(d["top"].items(), key=lambda kv: (-(kv[1][1] if order == "sales" else kv[1][0]), kv[0]))
            tk, tv = top[0] if top else ((("", "")), [0.0, 0.0])
            tp = prod.get(tk) or {}
            day_rows.append({
                "date": day,
                "day": _show_day(day),
                "bills": len(d["bills"]),
                "qty": _num(d["qty"]),
                "sales": _money(d["sales"]),
                "top_name": tp.get("name", ""),
                "top_pack": tp.get("pack", ""),
                "top_qty": _num(tv[0]),
                "top_qty_text": qty_text(tv[0], tp.get("type", ""), tp.get("pack", ""), strip_cache) if tp else "",
                "top_sales": _money(tv[1]),
            })

    return {
        "ok": True,
        "from": a,
        "to": b,
        "label": _show_day(a) if a == b else f"{_show_day(a)} - {_show_day(b)}",
        "order": order,
        "limit": limit,
        "totals": {
            "products": len(prod),
            "bills": len(all_bills),
            "qty": _num(total_qty),
            "sales": _money(total_sales),
            "days_with_sales": len(by_day) if days else None,
        },
        "products": products,
        "by_day": day_rows,
    }


def latest_sale_day(conn, today: date | None = None, lookback: int = POPUP_LOOKBACK_DAYS) -> str:
    """The newest bill day from `lookback` days ago to today ('' when none)."""
    today = today or date.today()
    start = (today - timedelta(days=lookback)).isoformat()
    where = " AND ".join(_live(conn, "sales", "s", autosave=True) + ["s.bill_date >= ?", "s.bill_date < ?"])
    try:
        row = conn.execute(
            f"SELECT MAX(substr(s.bill_date,1,10)) FROM sales s WHERE {where}",
            (start, _next_day(today.isoformat())),
        ).fetchone()
    except sqlite3.Error:
        return ""
    return _iso(row[0] if row else "")


# ── the alerts window ───────────────────────────────────────────────────────────────────────

def popup_rows(conn, today: date | None = None, limit: int = POPUP_ROWS) -> list[list[Any]]:
    """Rows of the "Top Selling" list (POPUP_COLUMNS) for the latest day with sales."""
    day = latest_sale_day(conn, today)
    if not day:
        return []
    rep = best_selling(conn, day, day, limit=limit, order="qty", days=False)
    shown = _show_day(day)
    return [
        [p["rank"], p["name"], p["pack"], p["qty_text"], p["bills"], p["sales"], p["supplier"], shown]
        for p in rep["products"]
        if float(p["qty"] or 0) > 0
    ]


def _copy_conn():
    """An Online PC's read-only copy of the books (core/online_report_copy.py), or None while
    it is still being made -- the popup must never wait for it."""
    try:
        from core import online_report_copy as orc

        if not orc.is_ready():
            orc.start()
            return None
        try:
            orc.refresh()
        except Exception as exc:          # the server out of reach: the copy as it is
            print(f"[top-selling] report copy refresh: {exc}", flush=True)
        if not orc.is_ready():
            return None
        return orc.open_copy()
    except Exception as exc:
        print(f"[top-selling] report copy: {exc}", flush=True)
        return None


def _has_copy() -> bool:
    """Whether this build keeps an Online report copy at all. A build without it answers from
    the books it has, like the rest of its dashboard."""
    try:
        import importlib.util

        return importlib.util.find_spec("core.online_report_copy") is not None
    except Exception:
        return False


ONLINE_UNAVAILABLE = (
    "This PC works Online: the shop's books are on the server, and this build cannot read "
    "them for the best-selling report yet. An Offline-first PC of the shop shows it."
)


def unavailable_reason() -> str | None:
    """Why this PC cannot answer the report at all, or None. An Online PC keeps a throwaway
    empty database; without a report copy of the server's books there is nothing to rank."""
    if _online() and not _has_copy():
        return ONLINE_UNAVAILABLE
    return None


class CopyNotReady(Exception):
    """An Online PC's copy of the books is still being made; `answer` is the 409 body."""

    def __init__(self, answer: dict[str, Any]):
        super().__init__(str(answer.get("error") or "preparing"))
        self.answer = answer


@contextlib.contextmanager
def report_conn(conn):
    """The connection the report route reads from: this PC's books Offline; on an Online PC
    the read-only copy of the shop's books (core/online_report_copy.py), or the copy the
    request already runs on. Raises CopyNotReady while the copy is being made."""
    if not _online() or not _has_copy():
        yield conn
        return
    from core import online_report_copy as orc

    cur = orc.current_conn()
    if cur is not None:                  # the request is already answered from the copy
        yield cur
        return
    if not orc.is_ready():
        orc.start()
        raise CopyNotReady(orc.preparing_answer())
    try:
        orc.refresh()
    except Exception as exc:             # the server out of reach: the copy as it is
        print(f"[top-selling] report copy refresh: {exc}", flush=True)
    if not orc.is_ready():               # wiped meanwhile: being made again
        raise CopyNotReady(orc.preparing_answer())
    c = orc.open_copy()
    try:
        yield c
    finally:
        try:
            c.close()
        except Exception:
            pass


def _online() -> bool:
    try:
        from core import sync_prefs

        return bool(sync_prefs.is_online_mode())
    except Exception:
        return False


def popup_rows_any_mode(conn, today: date | None = None) -> list[list[Any]]:
    """popup_rows on this PC's books, or on the Online copy of the store's books."""
    if not _online():
        return popup_rows(conn, today)
    if not _has_copy():
        return []
    copy = _copy_conn()
    if copy is None:
        return []
    try:
        return popup_rows(copy, today)
    finally:
        try:
            copy.close()
        except Exception:
            pass


# ── the Home dashboard ──────────────────────────────────────────────────────────────────────

def home_ranking(conn, today: date | None = None, limit: int = HOME_ROWS) -> dict[str, Any]:
    """Today's top products for Home; the latest day with sales when today has none yet."""
    today = today or date.today()
    empty = {"date": "", "label": "", "today": True, "rows": []}
    day = latest_sale_day(conn, today)
    if not day:
        return empty
    rep = best_selling(conn, day, day, limit=limit, order="qty", days=False)
    rows = [
        {
            "rank": p["rank"], "name": p["name"], "pack": p["pack"], "qty": p["qty"],
            "qty_text": p["qty_text"], "bills": p["bills"], "sales": p["sales"],
            "supplier": p["supplier"], "suppliers_n": p["suppliers_n"],
        }
        for p in rep["products"] if float(p["qty"] or 0) > 0
    ]
    is_today = day == today.isoformat()
    yesterday = day == (today - timedelta(days=1)).isoformat()
    return {
        "date": day,
        "label": "Today" if is_today else ("Yesterday" if yesterday else _show_day(day)),
        "today": is_today,
        "rows": rows,
        "bills": rep["totals"]["bills"],
        "sales": rep["totals"]["sales"],
    }


def home_ranking_any_mode(conn, today: date | None = None) -> dict[str, Any] | None:
    """home_ranking in either mode; None when an Online PC's copy is not there yet."""
    try:
        if not _online():
            return home_ranking(conn, today)
        if not _has_copy():
            return {"date": "", "label": "", "today": False, "rows": [], "unavailable": "online"}
        copy = _copy_conn()
        if copy is None:
            return None
        try:
            return home_ranking(copy, today)
        finally:
            try:
                copy.close()
            except Exception:
                pass
    except Exception as exc:
        print(f"[top-selling] home ranking: {exc}", flush=True)
        return None
