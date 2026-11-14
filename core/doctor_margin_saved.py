"""Doctor Margin Report by SAVED REPORTS (owner, 3 Nov 2026) -- the simpler way.

A saved report is made once and then only a doctor and a period are picked:

  kind 'meds'   Selected medicines: only the medicines picked (any batch, or only some batches).
  kind 'types'  Types: every medicine of the ticked types, less the medicines left out.
  kind 'all'    All medicines (owner, 3 Nov 2026): every medicine sold on the doctor's bills, less
                the medicines left out -- the Regular % way, as one shop works it.
  basis         how the doctor's margin is worked out on each sold line (value = the % or Rs):
                  sale_pct         the line's sale value x %
                  profit_pct       (sale value - purchase rate x qty) x %
                  profit_free_pct  the same with the purchase rate free included
                  per_unit         Rs per unit sold (units as the bill counts them)
                  mrp_pct          MRP x qty x %
                  full_profit      (MRP - purchase rate) x qty, the old Excel way
  doctors       one report can be given to several doctors; each doctor's figures stay apart.

One doctor can have several reports; each is its own report (screen tab, file page). Two shop-wide
choices sit beside the reports:
  nafa     'sale' (profit = sale value - purchase, the default) | 'mrp' (MRP x qty - purchase)
  overlap  'skip' (default): a medicine in one of the doctor's Selected medicines reports is
           left out of his Types and All medicines reports, and one in his Types reports is left
           out of his All medicines reports (a note says so) | 'both': counted in each.

The figures are worked out from the bills each time (nothing is saved per bill):
  sale value = the line's amount (its own discount off) x the bill's total / its lines' total
               (the bill discount and rounding shared out), x net qty / qty sold (returns off)
  rate       = the batch's purchase lines (core/doctor_margin_rules.batch_rates: billed, or free
               included), else the medicine row's rate, else the cost the bill kept ("estimated")
  units      = sale units, the way the bill counts quantity (tablets for strip medicines)
Each line is rounded once; every total adds the lines shown.

The reports are one store setting, ``doctor_margin_reports`` (JSON), synced like the other
shop-wide settings (core/offline_first/schema.SHOP_WIDE_SETTING_NAMES, core/store_kv_carry).
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from core import doctor_margin_rules as dmr
from core import doctor_margin_rules_report as dmrr
from core import doctor_margin_store as store
from core.doctor_margin_report import ReportError

SETTING_NAME = "doctor_margin_reports"
VERSION = 1
KINDS = ("meds", "types", "all")
KIND_TEXT = {"meds": "Selected medicines", "types": "Types", "all": "All medicines"}
# A long Selected medicines list is cut short in the one-line description (the table lists them all).
SENTENCE_ITEMS = 12
BASES = ("sale_pct", "profit_pct", "profit_free_pct", "per_unit", "mrp_pct", "full_profit")
PCT_BASES = ("sale_pct", "profit_pct", "profit_free_pct", "mrp_pct")
NAFA = ("sale", "mrp")
OVERLAP = ("skip", "both")
VIEWS = ("med", "bill", "sale")
VIEW_TEXT = {"med": "By medicine", "bill": "Bills per medicine", "sale": "Sale-wise (each bill)"}
FLAG_TEXT = {"estimated": "Rate not from a purchase", "no_rate": "No purchase rate"}


def _f(v: Any, default: float = 0.0) -> float:
    return dmr._f(v, default)


def _q(v: float) -> Any:
    return int(v) if float(v) == int(v) else round(float(v), 3)


def _num_text(v: float) -> str:
    return str(_q(round(float(v), 4)))


def basis_text(basis: str, value: float) -> str:
    v = _num_text(value)
    return {
        "sale_pct": f"{v}% of sale",
        "profit_pct": f"{v}% of profit",
        "profit_free_pct": f"{v}% of profit (rate with free)",
        "per_unit": f"Rs {v} per unit",
        "mrp_pct": f"{v}% of MRP",
        "full_profit": "Full profit (MRP - rate)",
    }.get(basis, "")


def sentence(rep: dict[str, Any]) -> str:
    """What the report holds and how it pays, in one line ("ZIFI 1GM, PAN 40 (B1) -> 40% of profit")."""
    if rep["kind"] == "meds":
        what = ", ".join(it["product"] + (f" ({', '.join(it['batches'])})" if it["batches"] else "")
                         for it in rep["items"][:SENTENCE_ITEMS])
        if len(rep["items"]) > SENTENCE_ITEMS:
            what += f" and {len(rep['items']) - SENTENCE_ITEMS} more"
    else:
        what = ", ".join(rep["types"]) if rep["kind"] == "types" else "All medicines"
        if rep["exclude"]:
            what += f" (left out: {', '.join(rep['exclude'])})"
    return f"{what} -> {basis_text(rep['basis'], rep['value'])}"


# ── the saved reports (checked) ───────────────────────────────────────────────────────────

def clean_report(r: Any, *, strict: bool) -> dict[str, Any] | None:
    """One report in its one shape. strict (saving): raises ValueError with what to correct;
    otherwise (reading) a report that cannot work is dropped (None)."""
    def bad(msg: str):
        if strict:
            raise ValueError(msg)
        return None

    if not isinstance(r, dict):
        return bad("A report is not readable.")
    name = " ".join(str(r.get("name") or "").split())
    kind = str(r.get("kind") or "").strip().lower()
    if kind not in KINDS:
        return bad(f"{name or 'A report'}: pick Selected medicines, Types or All medicines.")
    items = dmr._clean_items(r.get("items")) if kind == "meds" else []
    types: list[str] = []
    if kind == "types":
        seen: set[str] = set()
        for t in r.get("types") or []:
            t = " ".join(str(t or "").split())
            if t and dmr.norm_type(t) not in seen:
                seen.add(dmr.norm_type(t))
                types.append(t)
    exclude = sorted({dmr.norm_name(x) for x in (r.get("exclude") or []) if dmr.norm_name(x)}) if kind != "meds" else []
    if kind == "meds" and not items:
        return bad(f"{name or 'The report'}: pick at least one medicine.")
    if kind == "types" and not types:
        return bad(f"{name or 'The report'}: tick at least one type.")
    basis = str(r.get("basis") or "").strip().lower()
    if basis not in BASES:
        return bad(f"{name or 'The report'}: pick how the margin is worked out.")
    value = _f(r.get("value"), -1.0)
    if basis == "full_profit":
        value = 0.0
    elif basis in PCT_BASES and not (0 < value <= 100):
        return bad(f"{name or 'The report'}: the % must be above 0 and at most 100.")
    elif basis == "per_unit" and not (value > 0):
        return bad(f"{name or 'The report'}: the rupees per unit must be above 0.")
    doctors: list[str] = []
    for d in r.get("doctors") or []:
        d = dmr.norm_name(d)
        if d and d != dmr.NO_DOCTOR.upper() and d not in doctors:
            doctors.append(d)
    if not doctors:
        return bad(f"{name or 'The report'}: tick at least one doctor.")
    rid = str(r.get("id") or "").strip()[:40] or uuid.uuid4().hex[:12]
    out = {"id": rid, "name": name, "kind": kind, "items": items, "types": types, "exclude": exclude,
           "basis": basis, "value": value, "doctors": doctors}
    if not out["name"]:
        out["name"] = auto_name(out)
    return out


def auto_name(rep: dict[str, Any]) -> str:
    if rep["kind"] == "meds":
        names = [it["product"].split(" ")[0] for it in rep["items"][:3]]
        return ", ".join(names) + (" ..." if len(rep["items"]) > 3 else "")
    what = ", ".join(rep["types"]) if rep["kind"] == "types" else "All medicines"
    return what + " " + basis_text(rep["basis"], rep["value"])


def clean_config(data: Any, *, strict: bool = False) -> dict[str, Any]:
    if isinstance(data, str):
        try:
            data = json.loads(data) if data.strip() else {}
        except ValueError:
            data = {}
    if not isinstance(data, dict):
        data = {}
    nafa = str(data.get("nafa") or "sale").strip().lower()
    overlap = str(data.get("overlap") or "skip").strip().lower()
    reports: list[dict[str, Any]] = []
    ids: set[str] = set()
    for r in data.get("reports") or []:
        rep = clean_report(r, strict=strict)
        if rep is None:
            continue
        while rep["id"] in ids:
            rep["id"] = uuid.uuid4().hex[:12]
        ids.add(rep["id"])
        reports.append(rep)
    return {"version": VERSION, "nafa": nafa if nafa in NAFA else "sale",
            "overlap": overlap if overlap in OVERLAP else "skip",
            "updated": str(data.get("updated") or ""), "reports": reports}


def _server_value() -> Any:
    from core import server_api as api
    from core.server_live import _token
    from core.store_images import _kv_rows

    res = api._request("GET", f"/api/sync/settings/kv?prefix={SETTING_NAME}", token=_token(), timeout=15)
    if not isinstance(res, dict) or not res.get("ok"):
        raise RuntimeError("Server varun doctor margin reports vachta ale nahit.")
    for row in _kv_rows(res.get("data")):
        if str(row.get("name") or "") == SETTING_NAME:
            return row.get("value")
    return ""


def load_config(conn) -> dict[str, Any]:
    if dmr._online():
        raw = _server_value()
    else:
        from core.desktop_settings_service import _setting_get

        raw = _setting_get(conn, SETTING_NAME, "")
    return clean_config(raw)


def save_config(conn, data: Any) -> dict[str, Any]:
    """Replace the saved reports (each checked first). Returns what was kept."""
    cfg = clean_config(data, strict=True)
    cfg["updated"] = datetime.now().isoformat(timespec="seconds")
    raw = json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))
    if dmr._online():
        from core.server_live import push_settings_kv

        push_settings_kv(SETTING_NAME, raw)
    else:
        from core.desktop_settings_service import _setting_set

        _setting_set(conn, SETTING_NAME, raw)
        conn.commit()
    return cfg


# ── the calculation ───────────────────────────────────────────────────────────────────────

def _holds(rep: dict[str, Any]):
    """The test whether the report takes a sold line (doctor aside). Made once per report: a
    Selected medicines report can hold every medicine of a type ("Select all")."""
    if rep["kind"] == "meds":
        idx = {it["product"]: set(it["batches"]) for it in rep["items"]}
        return lambda ln: ln["name"] in idx and (not idx[ln["name"]] or ln["batch"] in idx[ln["name"]])
    left_out = set(rep["exclude"])
    if rep["kind"] == "all":
        return lambda ln: ln["name"] not in left_out
    types = {dmr.norm_type(t) for t in rep["types"]}
    return lambda ln: ln["name"] not in left_out and dmr.norm_type(ln["type"]) in types


# overlap 'skip': which of the doctor's other reports come first (Selected medicines before Types,
# both before All medicines).
_BEFORE = {"meds": (), "types": ("meds",), "all": ("meds", "types")}


def sold_lines(sales: list[dict[str, Any]], purchases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every sold line of bills with a doctor, net of returns, with its sale value, MRP and both rates
    per unit (see the top of this file)."""
    rates = dmr.batch_rates(purchases)
    out: list[dict[str, Any]] = []
    for s in sales:
        doctor = dmr.norm_name(s.get("doctor"))
        if not doctor:
            continue
        items = s.get("items") or []
        lines = [{"medicine_id": it.get("medicine_id"), "qty_sold": max(0.0, _f(it.get("qty"))), "way": "profit",
                  "margin_unit": 0.0} for it in items]
        dmr.apply_returns(lines, s.get("returns"))
        sum_amount = sum(_f(it.get("amount")) for it in items)
        total = _f(s.get("total_amount"), -1.0)
        share = total / sum_amount if total >= 0 and sum_amount > 0 else 1.0
        for it, ln in zip(items, lines):
            sold, qty = ln["qty_sold"], ln["qty"]
            if qty <= 0 or sold <= 0:
                continue
            mid = int(_f(it.get("medicine_id")))
            flags: list[str] = []
            if mid in rates:
                rp, rf = rates[mid]["purchase"], rates[mid]["purchase_free"]
            elif _f(it.get("med_rate_unit")) > 0:
                rp = rf = _f(it.get("med_rate_unit"))
                flags.append("estimated")
            elif _f(it.get("cost_price")) > 0:
                rp = rf = _f(it.get("cost_price"))
                flags.append("estimated")
            else:
                rp = rf = 0.0
                flags.append("no_rate")
            out.append({
                "doctor": doctor, "date": str(s.get("date") or "")[:10], "bill_no": str(s.get("bill_no") or ""),
                "patient": str(s.get("patient") or ""), "medicine_id": mid,
                "name": dmr.norm_name(it.get("name")), "type": " ".join(str(it.get("type") or "").split()),
                "batch": dmr.norm_batch(it.get("batch")), "qty": qty,
                "sale": _f(it.get("amount")) * share * qty / sold,
                "mrp_unit": max(0.0, _f(it.get("mrp_unit"))), "rate_purchase": rp, "rate_free": rf, "flags": flags,
            })
    return out


def line_figures(rep: dict[str, Any], ln: dict[str, Any], nafa: str) -> dict[str, Any]:
    """One line's figures under a report: qty, sale, mrp value, purchase, profit, margin (each rounded)."""
    v = float(rep["value"])
    qty = ln["qty"]
    mrpv = ln["mrp_unit"] * qty
    rate = ln["rate_free"] if rep["basis"] == "profit_free_pct" else ln["rate_purchase"]
    cost = rate * qty
    base = mrpv if rep["basis"] == "full_profit" or nafa == "mrp" else ln["sale"]
    profit = base - cost
    margin = {
        "sale_pct": ln["sale"] * v / 100.0,
        "profit_pct": profit * v / 100.0,
        "profit_free_pct": profit * v / 100.0,
        "per_unit": qty * v,
        "mrp_pct": mrpv * v / 100.0,
        "full_profit": profit,
    }[rep["basis"]]
    return {**ln, "sale": dmr.r2(ln["sale"]), "mrpv": dmr.r2(mrpv), "rate": round(rate, 4), "cost": dmr.r2(cost),
            "profit": dmr.r2(profit), "margin": dmr.r2(margin)}


def report_lines(rep: dict[str, Any], doctor: str, lines: list[dict[str, Any]], cfg: dict[str, Any],
                 ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(rows, left_out): the doctor's lines this report holds, and the lines a Types / All medicines
    report left out because another of his reports comes first and has them (overlap 'skip')."""
    rows: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    others = [o for o in cfg["reports"]
              if o["id"] != rep["id"] and o["kind"] in _BEFORE[rep["kind"]] and doctor in o["doctors"]]
    mine, before = _holds(rep), [(o, _holds(o)) for o in others]
    for ln in lines:
        if ln["doctor"] != doctor or not mine(ln):
            continue
        other = next((o for o, holds in before if holds(ln)), None)
        if other is not None and cfg["overlap"] == "skip":
            left.append({**ln, "in_report": other["name"]})
            continue
        rows.append(line_figures(rep, ln, cfg["nafa"]))
    return rows, left


def totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    t = {"bills": len({r["bill_no"] + "|" + r["date"] for r in rows}), "lines": len(rows),
         "qty": round(sum(r["qty"] for r in rows), 3)}
    for k in ("sale", "mrpv", "cost", "profit", "margin"):
        t[k] = dmr.r2(sum(r[k] for r in rows))
    return t


# ── reading the books ─────────────────────────────────────────────────────────────────────

def _bill_totals(conn, sale_ids: list[int]) -> dict[int, float]:
    out: dict[int, float] = {}
    for part in store._chunks(sale_ids):
        q = ",".join("?" * len(part))
        for sid, total in conn.execute(f"SELECT id, COALESCE(total_amount,0) FROM sales WHERE id IN ({q})", part):
            out[int(sid)] = float(total or 0)
    return out


def read_period(conn, from_date: str, to_date: str) -> list[dict[str, Any]]:
    if dmrr._is_online():
        # An Online store's bills are on the server: its books, in a SQLite of the same shape
        # (core/doctor_margin_online.py, owner 4 Nov 2026).
        from core import doctor_margin_online

        conn = doctor_margin_online.books_conn(from_date, to_date)
    ids = store._bills_in_period(conn, from_date, to_date)
    sales, purchases = store.read_bills(conn, ids)
    tot = _bill_totals(conn, ids)
    for s in sales:
        s["total_amount"] = tot.get(int(s["id"]), -1.0)
    return sold_lines(sales, purchases)


def parse_filters(body: dict[str, Any]) -> dict[str, Any]:
    f = dmrr.parse_filters(body)
    view = str(body.get("view") or "med").strip().lower()
    scope = str(body.get("scope") or "one").strip().lower()
    return {"from": f["from"], "to": f["to"], "view": view if view in VIEWS else "med",
            "scope": scope if scope in ("one", "doctor", "all") else "one",
            "doctor": dmr.norm_name(body.get("doctor")), "report_id": str(body.get("report_id") or "")}


def build_report(conn, body: dict[str, Any]) -> dict[str, Any]:
    """The screen: per doctor his reports with their totals, the chosen report's table, and a
    draft report's totals for every doctor (the New report box's side panel)."""
    f = parse_filters(body)
    cfg = load_config(conn)
    lines = read_period(conn, f["from"], f["to"])
    doctors: list[dict[str, Any]] = []
    for d in sorted({dd for r in cfg["reports"] for dd in r["doctors"]}):
        reps = []
        for r in cfg["reports"]:
            if d not in r["doctors"]:
                continue
            rows, left = report_lines(r, d, lines, cfg)
            reps.append({"id": r["id"], "name": r["name"], "kind": r["kind"], "sentence": sentence(r),
                         "totals": totals(rows), "left_out": len(left)})
        doctors.append({"doctor": d, "reports": reps, "margin": dmr.r2(sum(x["totals"]["margin"] for x in reps))})
    out: dict[str, Any] = {
        "ok": True, "mode": "saved", "filters": f, "config": cfg, "doctors": doctors,
        "margin": dmr.r2(sum(d["margin"] for d in doctors)),
        "bill_doctors": sorted({ln["doctor"] for ln in lines}),
    }
    rep = next((r for r in cfg["reports"] if r["id"] == f["report_id"]), None)
    if rep is not None and f["doctor"] in rep["doctors"]:
        out["detail"] = detail(rep, f["doctor"], lines, cfg, f["view"])
    draft = body.get("draft")
    if isinstance(draft, dict):
        try:
            d = clean_report({**draft, "doctors": draft.get("doctors") or ["X"]}, strict=True)
        except ValueError:
            d = None
        if d is not None:
            # What the draft would give each doctor (one with bills in the period, or ticked).
            out["draft"] = {}
            for doc in sorted({ln["doctor"] for ln in lines} | {dmr.norm_name(x) for x in draft.get("doctors") or []}):
                if not doc:
                    continue
                mine = {**d, "doctors": [doc]}
                trial = {**cfg, "reports": [r for r in cfg["reports"] if r["id"] != d["id"]] + [mine]}
                out["draft"][doc] = totals(report_lines(mine, doc, lines, trial)[0])
    return out


# ── laying a report out (screen and files share it) ───────────────────────────────────────

def columns(rep: dict[str, Any], nafa: str) -> list[tuple[str, str]]:
    """(key, heading) of the figure columns the report's way needs."""
    base = ("mrpv", "MRP value") if nafa == "mrp" else ("sale", "Sale")
    rate = "Purchase (free incl.)" if rep["basis"] == "profit_free_pct" else "Purchase"
    return {
        "sale_pct": [("qty", "Qty"), ("sale", "Sale"), ("margin", "Margin")],
        "mrp_pct": [("qty", "Qty"), ("mrpv", "MRP value"), ("margin", "Margin")],
        "per_unit": [("qty", "Qty"), ("margin", "Margin")],
        "profit_pct": [("qty", "Qty"), base, ("cost", rate), ("profit", "Profit"), ("margin", "Margin")],
        "profit_free_pct": [("qty", "Qty"), base, ("cost", rate), ("profit", "Profit"), ("margin", "Margin")],
        "full_profit": [("qty", "Qty"), ("mrpv", "MRP value"), ("cost", "Purchase"), ("margin", "Margin")],
    }[rep["basis"]]


def _cells(cols: list[tuple[str, str]], src: dict[str, Any]) -> list[Any]:
    return [_q(src["qty"]) if k == "qty" else float(src[k]) for k, _ in cols]


def detail(rep: dict[str, Any], doctor: str, lines: list[dict[str, Any]], cfg: dict[str, Any],
           view: str) -> dict[str, Any]:
    """{columns, rows: [(kind, cells)], totals, notes}. kind: head | line | sub | total.
    view 'med': per medicine (Selected medicines: one row per medicine + batch; Types: per type,
    one row per medicine); view 'bill': per medicine + batch (Types: per type) its bill lines;
    view 'sale' (owner, 3 Nov 2026: a store shares the profit sale by sale): one row per bill, in
    date order, the bill's lines in this report added up."""
    rows, left = report_lines(rep, doctor, lines, cfg)
    grouped = rep["kind"] != "meds"  # Types / All medicines: grouped by type
    cols = columns(rep, cfg["nafa"])
    t = totals(rows)
    out: list[tuple[str, list[Any]]] = []
    if view == "sale":
        lead = ["Date", "Bill no", "Customer", "Items"]
        bills: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for r in sorted(rows, key=lambda r: (r["date"], r["bill_no"])):
            bills.setdefault((r["date"], r["bill_no"], r["patient"]), []).append(r)
        for (d, no, who), mine in bills.items():
            out.append(("line", [dmrr._dmy(d, "/"), no, who, len(mine)] + _cells(cols, totals(mine))))
    elif view == "bill":
        lead = ["Customer", "Bill no", "Date"] + (["Medicine", "Batch"] if grouped else [])
        key = (lambda r: r["type"]) if grouped else (lambda r: f"{r['name']} - {r['batch']}" if r["batch"] else r["name"])
        groups: dict[str, list[dict[str, Any]]] = {}
        for r in sorted(rows, key=lambda r: (key(r), r["date"], r["bill_no"])):
            groups.setdefault(key(r), []).append(r)
        for g, mine in groups.items():
            out.append(("head", [g] + [""] * (len(lead) + len(cols) - 1)))
            for r in mine:
                extra = [r["name"], r["batch"]] if grouped else []
                out.append(("line", [r["patient"], r["bill_no"], dmrr._dmy(r["date"], "/")] + extra + _cells(cols, r)))
            out.append(("sub", ["Sub total"] + [""] * (len(lead) - 1) + _cells(cols, totals(mine))))
    else:
        lead = ["Medicine", "Batch", "Bills"] if rep["kind"] == "meds" else ["Medicine", "Bills"]
        groups2: dict[str, dict[tuple, list[dict[str, Any]]]] = {}
        for r in sorted(rows, key=lambda r: (r["type"], r["name"], r["batch"])):
            g = r["type"] if grouped else ""
            k = (r["name"], r["batch"]) if rep["kind"] == "meds" else (r["name"],)
            groups2.setdefault(g, {}).setdefault(k, []).append(r)
        for g, meds in groups2.items():
            if grouped:
                out.append(("head", [g] + [""] * (len(lead) + len(cols) - 1)))
            mine_all: list[dict[str, Any]] = []
            for k, mine in meds.items():
                mine_all += mine
                tt = totals(mine)
                out.append(("line", list(k) + [tt["bills"]] + _cells(cols, tt)))
            if grouped:
                out.append(("sub", [f"{g} total"] + [""] * (len(lead) - 1) + _cells(cols, totals(mine_all))))
    out.append(("total", ["TOTAL"] + [""] * (len(lead) - 1) + _cells(cols, t)))
    notes: list[str] = []
    if left:
        names = sorted({f"{r['name']} (in {r['in_report']})" for r in left})
        notes.append(f"{len(left)} line(s) left out, already in another report of this doctor: "
                     + ", ".join(names) + ".")
    if rep["kind"] != "meds" and rep["exclude"]:
        notes.append("Left out of this report: " + ", ".join(rep["exclude"]) + ".")
    flags = {f: sum(1 for r in rows if f in r["flags"]) for f in FLAG_TEXT}
    for f, n in flags.items():
        if n:
            notes.append(f"{n} line(s): {FLAG_TEXT[f]}.")
    losses = sum(1 for r in rows if r["margin"] < 0)
    if losses:
        notes.append(f"{losses} line(s) sold below the purchase rate (margin below 0).")
    if not rows:
        out = []
    return {"columns": lead + [h for _, h in cols], "rows": out, "totals": t, "notes": notes,
            "report": {"id": rep["id"], "name": rep["name"], "kind": rep["kind"], "sentence": sentence(rep)}}


# ── files ─────────────────────────────────────────────────────────────────────────────────

def export_report(conn, body: dict[str, Any]) -> dict[str, Any]:
    """scope 'one' (the report on screen), 'doctor' (every report of the doctor) or 'all' (every
    doctor, every report, a summary first); each report starts its own page on paper / PDF."""
    f = parse_filters(body)
    cfg = load_config(conn)
    lines = read_period(conn, f["from"], f["to"])
    period = f"From {dmrr._dmy(f['from'], '/')} To {dmrr._dmy(f['to'], '/')}"
    pairs: list[tuple[str, dict[str, Any]]] = []
    if f["scope"] == "all":
        for d in sorted({dd for r in cfg["reports"] for dd in r["doctors"]}):
            pairs += [(d, r) for r in cfg["reports"] if d in r["doctors"]]
    elif f["scope"] == "doctor":
        pairs = [(f["doctor"], r) for r in cfg["reports"] if f["doctor"] in r["doctors"]]
    else:
        rep = next((r for r in cfg["reports"] if r["id"] == f["report_id"]), None)
        if rep is not None and f["doctor"] in rep["doctors"]:
            pairs = [(f["doctor"], rep)]
    if not pairs:
        return {"ok": False, "error": "Pick a doctor and one of his reports first."}
    bl: list[tuple] = []
    summary: list[tuple[str, list[Any]]] = []
    per_doctor: dict[str, float] = {}
    for d, rep in pairs:
        det = detail(rep, d, lines, cfg, f["view"])
        margin = det["totals"]["margin"]
        summary.append(("line", [d, rep["name"], KIND_TEXT[rep["kind"]], margin]))
        per_doctor[d] = dmr.r2(per_doctor.get(d, 0.0) + margin)
        bl.append(("doctor", f"{d} - {rep['name']}"))
        blank = [""] * (len(det["columns"]) - 1)
        rows = list(det["rows"]) or [("head", ["No sale in this period."] + blank)]
        rows += [("head", [n] + blank) for n in det["notes"]]
        bl.append(("table", f"{KIND_TEXT[rep['kind']]}: {det['report']['sentence']}", det["columns"], rows))
        bl.append(("margin", f"{d} - {rep['name']} - doctor's margin", margin))
    if f["scope"] == "doctor" and len(pairs) > 1:
        bl.append(("margin", f"{f['doctor']} - all {len(pairs)} reports", per_doctor[f["doctor"]]))
    if f["scope"] == "all":
        rows = []
        for d in per_doctor:
            rows += [r for r in summary if r[1][0] == d]
            rows.append(("sub", [f"{d} total", "", "", per_doctor[d]]))
        rows.append(("total", ["ALL DOCTORS", "", "", dmr.r2(sum(per_doctor.values()))]))
        bl = [("table", "All doctors", ["Doctor", "Report", "Kind", "Margin"], rows)] + bl
    heads = [
        ("Period", f"{dmrr._dmy(f['from'])} to {dmrr._dmy(f['to'])}"),
        ("Doctor", "All doctors" if f["scope"] == "all" else f["doctor"]),
        ("Shown", VIEW_TEXT[f["view"]]),
        ("Profit", "Sale - purchase" if cfg["nafa"] == "sale" else "MRP value - purchase"),
        ("Generated at", datetime.now().strftime("%d/%m/%Y %H:%M")),
    ]
    who = "all" if f["scope"] == "all" else "_".join(f["doctor"].replace(".", "").split())[:30]
    base = f"doctor_margin_{who}_{f['from']}_{f['to']}"
    return dmrr.deliver_blocks(conn, body, "Doctor Margin Report", period, heads, bl, base,
                               page_per_doctor=True)
