"""Drug Inspector report: the stock register of chosen medicines (owner, 20 Dec 2026).

Inventory -> Export -> Drug Inspector Report. For every medicine picked (all its batches
together, by name) and a date range it shows:

* the opening stock on the first day,
* every purchase (supplier, invoice no, batch, expiry, qty + free),
* every sale (bill no, customer, doctor, batch, qty),
* sales returns, purchase returns and write-offs,
* the closing stock on the last day, and the stock on the shelf now, batch by batch.

Quantities are shelf units (tablets for strip medicines, as the stock is kept).

Opening and closing are worked back from today's stock: closing = stock now less what came
in after the last day plus what went out after it; opening = closing less what came in during
the range plus what went out. So the closing always agrees with the shelf, and every line in
between is a real purchase, bill or return of the books.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from core.doctor_margin_report import (
    _cols,
    _fmt_date,
    _live,
    _pdf_bytes,
    _units_per_pack,
)

TITLE = "Drug Inspector Report - Medicine Stock Register"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_MEDICINES = 500

KIND_LABELS = {
    "purchase": "Purchase",
    "sale": "Sale",
    "sale_return": "Sales return",
    "purchase_return": "Purchase return",
    "writeoff": "Write-off",
}
INWARD = ("purchase", "sale_return")


class LedgerError(ValueError):
    """A filter the shop has to correct (HTTP 400)."""


def _key(name: Any) -> str:
    return " ".join(str(name or "").split()).upper()


def _bkey(batch: Any) -> str:
    """One batch number however it was typed ("cd 2602-97" == "CD2602-97")."""
    return "".join(str(batch or "").split()).upper()


def _num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _qty(v: float) -> Any:
    r = round(float(v or 0), 3)
    return int(r) if r == int(r) else r


def _day(v: Any) -> str:
    return str(v or "")[:10]


# ── Options: the medicine names to pick from ───────────────────────────────────────────────

def ledger_options(conn) -> dict[str, Any]:
    """Every medicine name once, with type, manufacturer, schedule, stock now and its batches."""
    where = " AND ".join(["TRIM(COALESCE(m.name,''))<>''"] + _live(conn, "medicines", "m"))
    groups: dict[str, dict[str, Any]] = {}
    for name, mtype, mfg, sch, stock, batch, exp in conn.execute(
        f"""SELECT m.name, COALESCE(m.type,''), COALESCE(m.manufacturer,''),
                   COALESCE(m.schedule,''), COALESCE(m.stock_qty,0),
                   COALESCE(m.batch_no,''), COALESCE(m.expiry_date,'')
            FROM medicines m WHERE {where} ORDER BY m.name, m.id"""
    ):
        k = _key(name)
        g = groups.get(k)
        if g is None:
            g = groups[k] = {"name": " ".join(str(name).split()), "type": str(mtype),
                             "manufacturer": str(mfg), "schedule": str(sch).strip(), "stock": 0.0,
                             "batches": {}}
        g["stock"] += _num(stock)
        if not g["schedule"] and str(sch).strip():
            g["schedule"] = str(sch).strip()
        bk = _bkey(batch)
        b = g["batches"].get(bk)
        if b is None:
            b = g["batches"][bk] = {"batch": str(batch).strip(), "expiry": str(exp or ""), "stock": 0.0}
        b["stock"] += _num(stock)
        if not b["expiry"] and exp:
            b["expiry"] = str(exp)
    meds = sorted(groups.values(), key=lambda g: g["name"].upper())
    for g in meds:
        g["stock"] = _qty(g["stock"])
        bl = sorted(g["batches"].values(), key=lambda b: (str(b["expiry"] or "9999"), b["batch"].upper()))
        for b in bl:
            b["stock"] = _qty(b["stock"])
        g["batches"] = bl
    return {"ok": True, "medicines": meds}


# ── Reading the books ──────────────────────────────────────────────────────────────────────

def _medicine_rows(conn, keys: set[str]) -> dict[int, dict[str, Any]]:
    """medicines.id -> its row, for every row whose name is one of keys (deleted rows too:
    old bills point at them)."""
    out: dict[int, dict[str, Any]] = {}
    have = _cols(conn, "medicines")
    deleted = "COALESCE(m.deleted,0)" if "deleted" in have else "0"
    for mid, name, mtype, unit, mfg, sch, batch, exp, stock, dele in conn.execute(
        f"""SELECT m.id, m.name, COALESCE(m.type,''), COALESCE(m.unit,'1'),
                   COALESCE(m.manufacturer,''), COALESCE(m.schedule,''), COALESCE(m.batch_no,''),
                   COALESCE(m.expiry_date,''), COALESCE(m.stock_qty,0), {deleted}
            FROM medicines m WHERE TRIM(COALESCE(m.name,''))<>''"""
    ):
        k = _key(name)
        if k in keys:
            out[int(mid)] = {"id": int(mid), "key": k, "name": " ".join(str(name).split()),
                             "type": str(mtype), "unit": str(unit or "1"), "manufacturer": str(mfg),
                             "schedule": str(sch).strip(), "batch": str(batch), "expiry": str(exp),
                             "stock": _num(stock), "deleted": bool(dele)}
    return out


def _ids_sql(ids: list[int]) -> str:
    return ",".join(str(int(i)) for i in ids) or "0"


def _movements(conn, meds: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Every stock movement of these medicine rows, any date, oldest first."""
    ids = _ids_sql(list(meds))
    moves: list[dict[str, Any]] = []

    # Sales (drafts / autosaves never touched the stock)
    s_where = " AND ".join(_live(conn, "sales", "s", autosave=True) + _live(conn, "sales_items", "si")
                           + [f"si.medicine_id IN ({ids})"])
    from core.fy_serial import display_sales_bill_no

    for mid, qty, bdate, bno, cust, phone, doctor, sid in conn.execute(
        f"""SELECT si.medicine_id, COALESCE(si.qty,0), COALESCE(s.bill_date,''), COALESCE(s.bill_no,''),
                   COALESCE(NULLIF(TRIM(COALESCE(s.customer_name,'')),''), c.name, ''),
                   COALESCE(NULLIF(TRIM(COALESCE(s.customer_phone,'')),''), c.phone, ''),
                   COALESCE(s.doctor_name,''), s.id
            FROM sales_items si JOIN sales s ON s.id = si.sale_id
            LEFT JOIN customers c ON c.id = s.customer_id
            WHERE {s_where}"""
    ):
        moves.append({"kind": "sale", "mid": int(mid), "date": _day(bdate), "qty": _num(qty),
                      "ref": display_sales_bill_no(str(bno)), "party": str(cust or "").strip() or "Walk-in",
                      "phone": str(phone or "").strip(), "doctor": str(doctor or "").strip(),
                      "order": (int(sid or 0), 0)})

    # Purchases (qty + free, in shelf units)
    if _cols(conn, "purchase_items"):
        pi_cols = _cols(conn, "purchase_items")
        logged = "pi.stock_units" if "stock_units" in pi_cols else "NULL"
        p_where = " AND ".join(_live(conn, "purchases", "p", autosave=True) + _live(conn, "purchase_items", "pi")
                               + [f"pi.medicine_id IN ({ids})"])
        strip_cache: dict[str, bool] = {}
        for mid, qty, free, pdate, inv, pno, sup, batch, exp, mtype, unit, stocked, pid in conn.execute(
            f"""SELECT pi.medicine_id, COALESCE(pi.qty,0), COALESCE(pi.free_qty,0),
                       COALESCE(p.purchase_date,''), COALESCE(p.bill_number,''), COALESCE(p.purchase_no,''),
                       COALESCE(sp.name,''), COALESCE(pi.batch_no,''), COALESCE(pi.expiry_date,''),
                       COALESCE(NULLIF(TRIM(pi.type),''), m.type, ''), COALESCE(m.unit,'1'), {logged}, p.id
                FROM purchase_items pi JOIN purchases p ON p.id = pi.purchase_id
                LEFT JOIN suppliers sp ON sp.id = p.supplier_id
                LEFT JOIN medicines m ON m.id = pi.medicine_id
                WHERE {p_where}"""
        ):
            q, f = _num(qty), _num(free)
            per = _units_per_pack(str(mtype or ""), str(unit or "1"), q, f, stocked, strip_cache)
            moves.append({"kind": "purchase", "mid": int(mid), "date": _day(pdate), "qty": per * (q + f),
                          "free": per * f, "ref": str(inv or "").strip() or str(pno or ""),
                          "party": str(sup or "").strip(), "batch": str(batch or ""),
                          "expiry": str(exp or ""), "order": (int(pid or 0), 1)})

    # Sales returns (qty is shelf units)
    if _cols(conn, "sales_returns") and _cols(conn, "sales_return_items"):
        r_where = " AND ".join(_live(conn, "sales_returns", "sr") + _live(conn, "sales_return_items", "sri")
                               + [f"sri.medicine_id IN ({ids})"])
        for mid, qty, rdate, rno, bno, cust in conn.execute(
            f"""SELECT sri.medicine_id, COALESCE(sri.qty,0), COALESCE(sr.return_date,''),
                       COALESCE(sr.return_no,''), COALESCE(s.bill_no,''),
                       COALESCE(NULLIF(TRIM(COALESCE(s.customer_name,'')),''), c.name, '')
                FROM sales_return_items sri JOIN sales_returns sr ON sr.id = sri.return_id
                LEFT JOIN sales s ON s.id = sr.sale_id
                LEFT JOIN customers c ON c.id = COALESCE(sr.customer_id, s.customer_id)
                WHERE {r_where}"""
        ):
            ref = str(rno or "")
            if bno:
                ref = f"{ref} (bill {display_sales_bill_no(str(bno))})".strip()
            moves.append({"kind": "sale_return", "mid": int(mid), "date": _day(rdate), "qty": _num(qty),
                          "ref": ref, "party": str(cust or "").strip() or "Walk-in", "order": (0, 2)})

    # Purchase returns (strips for tablets -> shelf units)
    if _cols(conn, "purchase_returns") and _cols(conn, "purchase_return_items"):
        from core.desktop_returns_service import purchase_return_stock_units

        pri_cols = _cols(conn, "purchase_return_items")
        su = "pri.stock_units" if "stock_units" in pri_cols else "NULL"
        r_where = " AND ".join(_live(conn, "purchase_returns", "pr") + _live(conn, "purchase_return_items", "pri")
                               + [f"pri.medicine_id IN ({ids})"])
        for mid, qty, stock_units, rdate, rno, sup in conn.execute(
            f"""SELECT pri.medicine_id, COALESCE(pri.qty,0), {su}, COALESCE(pr.return_date,''),
                       COALESCE(pr.return_no,''), COALESCE(sp.name,'')
                FROM purchase_return_items pri JOIN purchase_returns pr ON pr.id = pri.return_id
                LEFT JOIN suppliers sp ON sp.id = pr.supplier_id
                WHERE {r_where}"""
        ):
            m = meds.get(int(mid)) or {}
            units = purchase_return_stock_units({"qty": qty, "stock_units": stock_units},
                                                medicine={"type": m.get("type", ""), "unit": m.get("unit", "1")})
            moves.append({"kind": "purchase_return", "mid": int(mid), "date": _day(rdate), "qty": _num(units),
                          "ref": str(rno or ""), "party": str(sup or "").strip(), "order": (0, 3)})

    # Write-offs (expired / damaged). A "return" disposal that made a purchase return
    # (return_no PR<id>) is counted once, as that return.
    if _cols(conn, "stock_disposals"):
        d_where = " AND ".join(_live(conn, "stock_disposals", "d") + [f"d.medicine_id IN ({ids})"])
        pr_exists = ""
        if _cols(conn, "purchase_returns"):
            pr_exists = (" AND NOT EXISTS (SELECT 1 FROM purchase_returns pr "
                         "WHERE pr.return_no = 'PR' || d.id)")
        for mid, qty, ddate, dno, reason, batch in conn.execute(
            f"""SELECT d.medicine_id, COALESCE(d.quantity,0), COALESCE(d.disposal_date,''),
                       COALESCE(d.disposal_no,''), COALESCE(d.reason,''), COALESCE(d.batch_no,'')
                FROM stock_disposals d WHERE {d_where}{pr_exists}"""
        ):
            moves.append({"kind": "writeoff", "mid": int(mid), "date": _day(ddate), "qty": _num(qty),
                          "ref": str(dno or ""), "party": str(reason or "").strip(),
                          "batch": str(batch or ""), "order": (0, 4)})

    for mv in moves:
        m = meds.get(mv["mid"]) or {}
        mv.setdefault("batch", m.get("batch", ""))
        if not mv.get("batch"):
            mv["batch"] = m.get("batch", "")
        mv.setdefault("expiry", m.get("expiry", ""))
        if not mv.get("expiry"):
            mv["expiry"] = m.get("expiry", "")
        mv["key"] = m.get("key", "")
        mv["inward"] = mv["kind"] in INWARD
    moves.sort(key=lambda mv: (mv["date"], mv["order"][1] != 1, mv["order"][0]))
    return moves


# ── The report ─────────────────────────────────────────────────────────────────────────────

def parse_filters(body: dict[str, Any]) -> dict[str, Any]:
    fd = str(body.get("from") or body.get("from_date") or "").strip()[:10]
    td = str(body.get("to") or body.get("to_date") or "").strip()[:10] or date.today().isoformat()
    if not _DATE_RE.match(fd):
        raise LedgerError("Choose the From date.")
    if not _DATE_RE.match(td):
        raise LedgerError("Choose the To date.")
    if fd > td:
        raise LedgerError("From date is after To date.")
    names = body.get("medicines") or []
    if isinstance(names, str):
        names = [names]
    keys: list[str] = []
    for n in names:
        k = _key(n)
        if k and k not in keys:
            keys.append(k)
    if not keys:
        raise LedgerError("Pick at least one medicine.")
    if len(keys) > MAX_MEDICINES:
        raise LedgerError(f"Pick at most {MAX_MEDICINES} medicines at a time.")
    # {"MEDICINE NAME": ["BATCH1", ...]}: only those batches of that medicine; a medicine left
    # out (or given no batch) means all its batches.
    raw = body.get("batches") or {}
    batches: dict[str, set[str]] = {}
    if isinstance(raw, dict):
        for n, bl in raw.items():
            k = _key(n)
            if isinstance(bl, str):
                bl = [bl]
            picked = {_bkey(b) for b in (bl or []) if isinstance(b, str)}
            if k in keys and picked:
                batches[k] = picked
    return {"from": fd, "to": td, "keys": keys, "batches": batches}


def build_report(conn, body: dict[str, Any]) -> dict[str, Any]:
    f = parse_filters(body)
    fd, td = f["from"], f["to"]
    meds = _medicine_rows(conn, set(f["keys"]))
    # Batch picked: keep only that batch's rows (a row is one batch; bills, purchases and
    # returns point at the row, so its movements come with it).
    for mid in [mid for mid, m in meds.items()
                if m["key"] in f["batches"] and _bkey(m["batch"]) not in f["batches"][m["key"]]]:
        del meds[mid]
    moves = _movements(conn, meds) if meds else []

    by_key: dict[str, list[dict[str, Any]]] = {}
    for mv in moves:
        by_key.setdefault(mv["key"], []).append(mv)

    out: list[dict[str, Any]] = []
    for k in f["keys"]:
        rows = [m for m in meds.values() if m["key"] == k]
        if not rows:
            continue
        live = [m for m in rows if not m["deleted"]] or rows
        first = live[0]
        batch_filter: list[str] = []
        if k in f["batches"]:
            for m in sorted(live, key=lambda m: str(m["expiry"] or "9999")):
                if m["batch"].strip() and m["batch"].strip() not in batch_filter:
                    batch_filter.append(m["batch"].strip())
        stock_now = sum(m["stock"] for m in rows if not m["deleted"])
        mv_all = by_key.get(k, [])
        signed = lambda mv: mv["qty"] if mv["inward"] else -mv["qty"]  # noqa: E731
        after = sum(signed(mv) for mv in mv_all if mv["date"] > td)
        closing = stock_now - after
        period = [mv for mv in mv_all if fd <= mv["date"] <= td]
        opening = closing - sum(signed(mv) for mv in period)

        lines: list[dict[str, Any]] = []
        bal = opening
        totals = {k2: 0.0 for k2 in KIND_LABELS}
        free_in = 0.0
        for mv in period:
            bal += signed(mv)
            totals[mv["kind"]] += mv["qty"]
            free_in += mv.get("free", 0.0) if mv["kind"] == "purchase" else 0.0
            lines.append({
                "date": mv["date"], "kind": mv["kind"], "label": KIND_LABELS[mv["kind"]],
                "party": mv.get("party", ""), "phone": mv.get("phone", ""), "doctor": mv.get("doctor", ""),
                "ref": mv.get("ref", ""), "batch": mv.get("batch", ""), "expiry": mv.get("expiry", ""),
                "in": _qty(mv["qty"]) if mv["inward"] else "", "out": "" if mv["inward"] else _qty(mv["qty"]),
                "free": _qty(mv.get("free", 0)) if mv.get("free") else "",
                "balance": _qty(bal),
            })
        batches = [{"batch": m["batch"], "expiry": m["expiry"], "stock": _qty(m["stock"])}
                   for m in live if abs(m["stock"]) > 1e-9]
        out.append({
            "name": first["name"], "type": first["type"], "unit": first["unit"],
            "manufacturer": next((m["manufacturer"] for m in live if m["manufacturer"]), ""),
            "schedule": next((m["schedule"] for m in live if m["schedule"]), ""),
            "opening": _qty(opening), "closing": _qty(closing), "stock_now": _qty(stock_now),
            "purchased": _qty(totals["purchase"]), "free": _qty(free_in),
            "sold": _qty(totals["sale"]), "sale_returns": _qty(totals["sale_return"]),
            "purchase_returns": _qty(totals["purchase_return"]), "writeoffs": _qty(totals["writeoff"]),
            "customers": len({ln["party"].upper() for ln in lines if ln["kind"] == "sale"}),
            "lines": lines, "batches": batches, "batch_filter": batch_filter,
            "check": abs((opening + sum(signed(mv) for mv in period)) - closing) < 1e-6,
        })
    return {"ok": True, "filters": {"from": fd, "to": td}, "medicines": out,
            "shop": _shop(conn), "missing": [k for k in f["keys"] if not any(m["key"] == k for m in meds.values())]}


def _shop(conn) -> dict[str, str]:
    prof: dict[str, Any] = {}
    try:
        from core.pharmacy_profile_io import load_pharmacy_profile

        prof = dict(load_pharmacy_profile(conn) or {})
    except Exception:
        try:
            cur = conn.execute("SELECT * FROM pharmacy_profile ORDER BY id LIMIT 1")
            row = cur.fetchone()
            if row:
                prof = {d[0]: row[i] for i, d in enumerate(cur.description)}
        except Exception:
            prof = {}
    return {k: str(prof.get(k) or "").strip() for k in ("name", "address", "phone", "gstin", "dl_number")}


# ── Files ──────────────────────────────────────────────────────────────────────────────────

SUMMARY_COLS = ["Medicine", "Type", "Schedule", "Opening", "Purchased", "Sales return",
                "Sold", "Purchase return", "Write-off", "Closing", "Stock now"]
LINE_COLS = ["Date", "Particulars", "Party (supplier / customer)", "Doctor", "Bill / Invoice No",
             "Batch", "Expiry", "In", "Out", "Balance"]


def _title(m: dict[str, Any]) -> str:
    """The medicine's name, plus the batches when only some were picked."""
    bf = m.get("batch_filter") or []
    return f"{m['name']} (Batch {', '.join(bf)})" if bf else m["name"]


def _summary_rows(rep: dict[str, Any]) -> list[list[Any]]:
    return [[_title(m), m["type"], m["schedule"], m["opening"], m["purchased"], m["sale_returns"],
             m["sold"], m["purchase_returns"], m["writeoffs"], m["closing"], m["stock_now"]]
            for m in rep["medicines"]]


def _line_row(ln: dict[str, Any]) -> list[Any]:
    party = ln["party"]
    if ln.get("phone"):
        party = f"{party} ({ln['phone']})"
    label = ln["label"] + (f" (free {ln['free']})" if ln.get("free") else "")
    return [_fmt_date(ln["date"]), label, party, ln.get("doctor", ""), ln["ref"], ln["batch"],
            _exp(ln["expiry"]), ln["in"], ln["out"], ln["balance"]]


def _exp(v: Any) -> str:
    s = str(v or "")
    if len(s) >= 7 and s[4] == "-":
        return f"{s[5:7]}/{s[2:4]}"
    return s


def _period(rep: dict[str, Any]) -> str:
    f = rep["filters"]
    return f"{_fmt_date(f['from'])} to {_fmt_date(f['to'])}"


def _file_base(rep: dict[str, Any]) -> str:
    f = rep["filters"]
    one = rep["medicines"][0]["name"] if len(rep["medicines"]) == 1 else f"{len(rep['medicines'])}_medicines"
    safe = re.sub(r"[^A-Za-z0-9]+", "_", one).strip("_")[:40] or "medicines"
    return f"drug_inspector_{safe}_{f['from']}_{f['to']}"


def _esc(v: Any) -> str:
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def report_html(rep: dict[str, Any]) -> str:
    shop = rep.get("shop") or {}
    meta = [x for x in (
        shop.get("address"),
        f"Phone: {shop['phone']}" if shop.get("phone") else "",
        f"D.L. No: {shop['dl_number']}" if shop.get("dl_number") else "",
        f"GSTIN: {shop['gstin']}" if shop.get("gstin") else "",
    ) if x]

    def cells(r: list[Any], num_from: int) -> str:
        return "".join(f"<td class=num>{_esc(v)}</td>" if i >= num_from else f"<td>{_esc(v)}</td>"
                       for i, v in enumerate(r))

    parts = [
        f"<header><h1>{_esc(shop.get('name') or 'Medical Store')}</h1>"
        f"<div class=meta>{' &nbsp;|&nbsp; '.join(_esc(x) for x in meta)}</div>"
        f"<h2>{_esc(TITLE)}</h2><div class=period>Period: <b>{_esc(_period(rep))}</b> &nbsp;|&nbsp; "
        f"Quantities in shelf units (tablets for strip medicines)</div></header>",
        "<h3>Summary</h3><table><thead><tr>"
        + "".join(f"<th>{_esc(c)}</th>" for c in SUMMARY_COLS) + "</tr></thead><tbody>"
        + "".join(f"<tr>{cells(r, 3)}</tr>" for r in _summary_rows(rep)) + "</tbody></table>",
    ]
    for m in rep["medicines"]:
        info = " | ".join(x for x in (
            m["type"], f"Pack: {m['unit']}" if m["unit"] not in ("", "1") else "",
            m["manufacturer"], f"Schedule {m['schedule']}" if m["schedule"] else "") if x)
        rows = [["", "Opening stock", "", "", "", "", "", "", "", m["opening"]]]
        rows += [_line_row(ln) for ln in m["lines"]]
        body = "".join(f"<tr>{cells(r, 7)}</tr>" for r in rows)
        body += (f"<tr class=total><td></td><td>Closing stock</td><td colspan=5>"
                 f"Purchased {m['purchased']} (free {m['free']}) | Sold {m['sold']} to {m['customers']} "
                 f"customer(s) | Sales return {m['sale_returns']} | Purchase return {m['purchase_returns']}"
                 f" | Write-off {m['writeoffs']}</td><td class=num>"
                 f"{_qty(_num(m['purchased']) + _num(m['sale_returns']))}</td><td class=num>"
                 f"{_qty(_num(m['sold']) + _num(m['purchase_returns']) + _num(m['writeoffs']))}</td>"
                 f"<td class=num>{m['closing']}</td></tr>")
        batches = ", ".join(f"{b['batch'] or '-'} (exp {_exp(b['expiry']) or '-'}): {b['stock']}"
                            for b in m["batches"]) or "none"
        parts.append(
            f"<section><h3>{_esc(_title(m))}</h3><div class=info>{_esc(info)}</div>"
            f"<table><thead><tr>{''.join(f'<th>{_esc(c)}</th>' for c in LINE_COLS)}</tr></thead>"
            f"<tbody>{body}</tbody></table>"
            f"<div class=now>Stock on the shelf now: <b>{_esc(m['stock_now'])}</b> &nbsp; Batch-wise: "
            f"{_esc(batches)}</div></section>"
        )
    parts.append("<footer><div>Prepared from the shop's purchase, sale and return records.</div>"
                 "<div class=sign>Signature of Registered Pharmacist / Proprietor</div></footer>")
    css = (
        "@page{size:A4 landscape;margin:9mm}body{font-family:Segoe UI,Arial;font-size:8.5pt;color:#000}"
        "header{text-align:center;border-bottom:2px solid #000;padding-bottom:5px;margin-bottom:6px}"
        "h1{margin:0;font-size:15pt}h2{margin:5px 0 2px;font-size:11.5pt}.meta,.period{font-size:8.5pt}"
        "h3{margin:10px 0 2px;font-size:10.5pt}.info{color:#333;margin-bottom:3px}"
        "table{width:100%;border-collapse:collapse}th{background:#e8e8e8;border:1px solid #777;padding:3px;"
        "text-align:left}td{border:1px solid #aaa;padding:2px 4px}td.num{text-align:right;"
        "font-variant-numeric:tabular-nums}tr.total td{font-weight:700;border-top:2px solid #000}"
        "thead{display:table-header-group}section{break-inside:avoid;margin-bottom:8px}"
        "h3,.info{break-after:avoid}tr{break-inside:avoid}"
        ".now{margin-top:3px}footer{margin-top:28px;display:flex;justify-content:space-between;"
        "align-items:flex-end}.sign{border-top:1px solid #000;padding-top:3px;min-width:240px;text-align:center}"
    )
    return (f"<!DOCTYPE html><html><head><meta charset=UTF-8><title>{_esc(TITLE)}</title>"
            f"<style>{css}</style></head><body>{''.join(parts)}</body></html>")


def _xlsx_bytes(rep: dict[str, Any]) -> bytes:
    import io

    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    shop = rep.get("shop") or {}
    bold = Font(bold=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([shop.get("name") or "Medical Store"])
    ws.cell(row=1, column=1).font = Font(bold=True, size=13)
    for lbl, key in (("Address", "address"), ("D.L. No", "dl_number"), ("GSTIN", "gstin")):
        if shop.get(key):
            ws.append([lbl, shop[key]])
    ws.append([TITLE])
    ws.cell(row=ws.max_row, column=1).font = bold
    ws.append(["Period", _period(rep)])
    ws.append([])
    ws.append(SUMMARY_COLS)
    for c in ws[ws.max_row]:
        c.font = bold
    for r in _summary_rows(rep):
        ws.append(r)
    for i in range(1, len(SUMMARY_COLS) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 30 if i == 1 else 13

    used: set[str] = set()
    for m in rep["medicines"]:
        title = re.sub(r"[\[\]:*?/\\]", " ", m["name"])[:28].strip() or "Medicine"
        base, n = title, 2
        while title.upper() in used:
            title = f"{base[:25]} {n}"
            n += 1
        used.add(title.upper())
        s = wb.create_sheet(title)
        s.append([_title(m)])
        s.cell(row=1, column=1).font = Font(bold=True, size=12)
        s.append(["Type", m["type"], "Pack", m["unit"], "Manufacturer", m["manufacturer"],
                  "Schedule", m["schedule"]])
        s.append(["Period", _period(rep)])
        s.append([])
        s.append(LINE_COLS)
        for c in s[s.max_row]:
            c.font = bold
        s.append(["", "Opening stock", "", "", "", "", "", "", "", m["opening"]])
        for ln in m["lines"]:
            s.append(_line_row(ln))
        s.append(["", "Closing stock", "", "", "", "", "",
                  _qty(_num(m["purchased"]) + _num(m["sale_returns"])),
                  _qty(_num(m["sold"]) + _num(m["purchase_returns"]) + _num(m["writeoffs"])), m["closing"]])
        for c in s[s.max_row]:
            c.font = bold
        s.append([])
        s.append(["Stock on the shelf now", m["stock_now"]])
        for b in m["batches"]:
            s.append(["", f"Batch {b['batch'] or '-'}", f"Exp {_exp(b['expiry']) or '-'}", b["stock"]])
        for i, w in enumerate((11, 22, 34, 18, 18, 14, 8, 9, 9, 10), 1):
            s.column_dimensions[get_column_letter(i)].width = w
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _csv_bytes(rep: dict[str, Any]) -> bytes:
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf)
    shop = rep.get("shop") or {}
    w.writerow([shop.get("name") or "Medical Store"])
    w.writerow([TITLE])
    w.writerow(["Period", _period(rep)])
    w.writerow([])
    w.writerow(SUMMARY_COLS)
    w.writerows(_summary_rows(rep))
    for m in rep["medicines"]:
        w.writerow([])
        w.writerow([_title(m), m["type"], m["manufacturer"], m["schedule"]])
        w.writerow(LINE_COLS)
        w.writerow(["", "Opening stock", "", "", "", "", "", "", "", m["opening"]])
        for ln in m["lines"]:
            w.writerow(_line_row(ln))
        w.writerow(["", "Closing stock", "", "", "", "", "", "", "", m["closing"]])
        w.writerow(["Stock on the shelf now", m["stock_now"]])
    return buf.getvalue().encode("utf-8-sig")


def export_report(conn, body: dict[str, Any]) -> dict[str, Any]:
    """format xlsx | csv | pdf (base64 for the File saved box) or print (PDF copy kept)."""
    import base64

    rep = build_report(conn, body)
    if not rep["medicines"]:
        return {"ok": False, "error": "None of these medicines were found."}
    fmt = str(body.get("format") or "pdf").strip().lower()
    if fmt == "excel":
        fmt = "xlsx"
    base = _file_base(rep)
    if fmt == "print":
        from core import saved_files
        from core.desktop_export_service import print_pdf_on_printer

        payload, ext = _pdf_bytes(report_html(rep))
        if ext != "pdf":
            return {"ok": False, "printed": False, "error": "PDF could not be made for printing. Install Edge or Chrome."}
        path = saved_files.save_bytes(f"{base}.pdf", payload)
        problem = print_pdf_on_printer(path, landscape=True)
        if problem:
            return {"ok": False, "printed": False, "print_error": problem, "error": problem, "path": path}
        return {"ok": True, "printed": True, "path": path, "message": "Sent to the printer (A4 horizontal)."}
    if fmt == "pdf":
        payload, fmt = _pdf_bytes(report_html(rep))
        mime = "application/pdf" if fmt == "pdf" else "text/html"
    elif fmt == "xlsx":
        try:
            payload = _xlsx_bytes(rep)
        except ImportError:
            return {"ok": False, "error": "openpyxl not installed for Excel export."}
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "csv":
        payload, mime = _csv_bytes(rep), "text/csv;charset=utf-8"
    else:
        return {"ok": False, "error": f"Unknown export format: {fmt}"}
    return {"ok": True, "filename": f"{base}.{fmt}", "mime": mime, "format": fmt,
            "content_base64": base64.b64encode(payload).decode("ascii")}
