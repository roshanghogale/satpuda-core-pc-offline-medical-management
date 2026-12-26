"""The wholesale sale: a B2B tax invoice to another medical shop (owner, 18 Oct 2026).

Only a wholesale store (core/wholesale_schema.get_business_mode: the open store's kind) makes these; a
retail bill is saved, stored and printed exactly as before. See
D:\\projects\\WHOLESALE_DESIGN.md.

A line is sold in whole packs at a rate that EXCLUDES GST, with GST added on top:

    gross   = packs x rate
    disc    = gross x disc% / 100
    scheme  = (gross - disc) x scheme% / 100
    taxable = gross - disc - scheme
    GST     = taxable x GST% / 100          (CGST = half rounded up, SGST the rest
    amount  = taxable + GST                  when the buyer is in the shop's state, else IGST)

all in Decimal, half-up to the paisa. The bill's grand total is the lines' amounts rounded
to the rupee; the difference is the round off.

How a line is stored, so stock, returns and every retail report stay right:

    sales_items.qty            units leaving stock = (packs + free packs) x units per pack,
                               the same units a retail line uses (tablets of a strip type)
    sales_items.rate           what one of those units cost the buyer, GST included
                               (amount / qty) -- what retail reports and returns read
    sales_items.amount         taxable + GST
    sales_items.item_discount  disc + scheme in rupees
    sales_items.free_qty       free PACKS
    sales_items.scheme_pct, taxable, gst_amt, rate_tier, batch_no, expiry_date, hsn_code

The pack rate and disc % printed on the invoice are worked back from these
(``line_from_row``). The sale row carries invoice_mode='wholesale' and the invoice header
(buyer GSTIN / DL, place of supply, tax totals, due date, transport / LR / e-way bill no).
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Optional

from core.wholesale_schema import RATE_TIERS, WHOLESALE, get_business_mode

log = logging.getLogger(__name__)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")

SALE_FIELDS = (
    "invoice_mode", "buyer_gstin", "buyer_dl", "place_of_supply", "taxable_total",
    "cgst_total", "sgst_total", "igst_total", "due_date", "transport", "lr_no", "eway_bill_no",
)
LINE_FIELDS = (
    "rate_tier", "free_qty", "scheme_pct", "taxable", "gst_amt", "batch_no", "expiry_date",
    "hsn_code",
)


# ── numbers ───────────────────────────────────────────────────────────────────

def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or v == "":
            return default
        x = float(str(v).replace(",", "").strip()) if isinstance(v, str) else float(v)
        return x if x == x else default
    except (TypeError, ValueError):
        return default


def _d(v: Any, places: int = 2) -> Decimal:
    q = Decimal(1).scaleb(-places)
    return Decimal(repr(round(_f(v), places))).quantize(q, rounding=ROUND_HALF_UP)


def _paise(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def _money(v: Decimal) -> float:
    return float(_paise(v))


def _int(v: Any) -> int:
    try:
        return int(round(_f(v)))
    except (TypeError, ValueError, OverflowError):
        return 0


def split_half(tax: Decimal) -> tuple[Decimal, Decimal]:
    """(CGST, SGST): half rounded up, and the rest (core/bill_gst.split_tax)."""
    from core.bill_gst import split_tax

    return split_tax(_paise(tax))


# ── GST state ─────────────────────────────────────────────────────────────────

def state_from_gstin(gstin: Any) -> str:
    from core.customer_gst import state_of

    return state_of(gstin)


def state_name(code: Any) -> str:
    from core.customer_gst import STATES

    return STATES.get(str(code or "").strip().zfill(2) if str(code or "").strip() else "", "")


def clean_state(code: Any) -> str:
    s = "".join(ch for ch in str(code or "") if ch.isdigit())[:2]
    if len(s) == 1:
        s = "0" + s
    return s if state_name(s) else ""


def place_of_supply(buyer_gstin: Any, buyer_state: Any, shop_state: Any) -> str:
    """Buyer GSTIN's state first, else the party's state code, else the shop's state."""
    return state_from_gstin(buyer_gstin) or clean_state(buyer_state) or clean_state(shop_state)


def is_intra_state(pos: str, shop_state: str) -> bool:
    """Same state as the shop (or the shop's state unknown) -> CGST + SGST, else IGST."""
    return not shop_state or not pos or pos == shop_state


# ── the sum ───────────────────────────────────────────────────────────────────

def calc_line(raw: dict, *, intra: bool = True) -> dict[str, Any]:
    """One invoice line's figures. ``raw``: qty (packs), free, rate (per pack, GST excluded),
    disc_pct, scheme_pct, gst_percent."""
    packs = Decimal(max(0, _int(raw.get("qty"))))
    rate = _d(raw.get("rate"), 4)
    disc_pct = _d(raw.get("disc_pct"), 2)
    scheme_pct = _d(raw.get("scheme_pct"), 2)
    gst_pct = _d(raw.get("gst_percent"), 2)
    gross = _paise(packs * rate)
    disc = _paise(gross * disc_pct / HUNDRED)
    scheme = _paise((gross - disc) * scheme_pct / HUNDRED)
    taxable = gross - disc - scheme
    gst = _paise(taxable * gst_pct / HUNDRED)
    if intra:
        cgst, sgst = split_half(gst)
        igst = ZERO
    else:
        cgst = sgst = ZERO
        igst = gst
    return {
        "qty": int(packs),
        "free": max(0, _int(raw.get("free", raw.get("free_qty")))),
        "rate": float(rate),
        "disc_pct": float(disc_pct),
        "scheme_pct": float(scheme_pct),
        "gst_percent": float(gst_pct),
        "gross": float(gross),
        "disc_amt": float(disc),
        "scheme_amt": float(scheme),
        "taxable": float(taxable),
        "gst_amt": float(gst),
        "cgst": float(cgst),
        "sgst": float(sgst),
        "igst": float(igst),
        "amount": float(taxable + gst),
    }


def calc_invoice(lines: Iterable[dict], *, shop_state: str = "", pos: str = "") -> dict[str, Any]:
    """Every line, the HSN-wise tax summary and the totals of one invoice."""
    shop_state = clean_state(shop_state)
    pos = clean_state(pos) or shop_state
    intra = is_intra_state(pos, shop_state)
    out_lines = []
    hsn: dict[tuple[str, float], dict[str, Decimal]] = {}
    tot = {k: ZERO for k in ("gross", "disc", "taxable", "cgst", "sgst", "igst", "amount")}
    for raw in lines:
        line = dict(raw)
        line.update(calc_line(raw, intra=intra))
        out_lines.append(line)
        tot["gross"] += _d(line["gross"])
        tot["disc"] += _d(line["disc_amt"]) + _d(line["scheme_amt"])
        tot["taxable"] += _d(line["taxable"])
        tot["cgst"] += _d(line["cgst"])
        tot["sgst"] += _d(line["sgst"])
        tot["igst"] += _d(line["igst"])
        tot["amount"] += _d(line["amount"])
        key = (str(line.get("hsn_code") or "").strip(), float(line["gst_percent"]))
        h = hsn.setdefault(key, {"taxable": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO})
        h["taxable"] += _d(line["taxable"])
        h["cgst"] += _d(line["cgst"])
        h["sgst"] += _d(line["sgst"])
        h["igst"] += _d(line["igst"])
    pre_round = tot["taxable"] + tot["cgst"] + tot["sgst"] + tot["igst"]
    grand = pre_round.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    round_off = grand - pre_round
    summary = []
    for (code, pct), h in sorted(hsn.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        summary.append({
            "hsn_code": code,
            "gst_percent": pct,
            "taxable": float(h["taxable"]),
            "cgst_rate": pct / 2 if intra else 0.0,
            "cgst": float(h["cgst"]),
            "sgst_rate": pct / 2 if intra else 0.0,
            "sgst": float(h["sgst"]),
            "igst_rate": 0.0 if intra else pct,
            "igst": float(h["igst"]),
            "tax": float(h["cgst"] + h["sgst"] + h["igst"]),
        })
    return {
        "lines": out_lines,
        "hsn_summary": summary,
        "intra_state": intra,
        "shop_state": shop_state,
        "place_of_supply": pos,
        "place_of_supply_name": state_name(pos),
        "gross_total": float(tot["gross"]),
        "discount_total": float(tot["disc"]),
        "taxable_total": float(tot["taxable"]),
        "cgst_total": float(tot["cgst"]),
        "sgst_total": float(tot["sgst"]),
        "igst_total": float(tot["igst"]),
        "gst_total": float(tot["cgst"] + tot["sgst"] + tot["igst"]),
        "pre_round_total": float(pre_round),
        "round_off": float(round_off),
        "grand_total": float(grand),
        "amount_in_words": amount_in_words(float(grand)),
    }


_ONES = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
         "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen",
         "Eighteen", "Nineteen")
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")


def _two(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")).strip()


def _three(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(_ONES[n // 100] + " Hundred")
        n %= 100
    if n:
        parts.append(_two(n))
    return " ".join(parts)


def _indian_words(n: int) -> str:
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    if crore:
        parts.append(_indian_words(crore) + " Crore")
    if lakh:
        parts.append(_two(lakh) + " Lakh")
    if thousand:
        parts.append(_two(thousand) + " Thousand")
    if n:
        parts.append(_three(n))
    return " ".join(parts)


def amount_in_words(amount: Any) -> str:
    """'Rupees One Thousand Two Hundred Five and Fifty Paise Only' (Indian numbering)."""
    value = _d(abs(_f(amount)))
    rupees = int(value)
    paise = int((value - rupees) * 100)
    text = "Rupees " + _indian_words(rupees)
    if paise:
        text += " and " + _two(paise) + " Paise"
    return ("Minus " if _f(amount) < 0 else "") + text + " Only"


# ── the store ─────────────────────────────────────────────────────────────────

def _cols(conn, table: str) -> set[str]:
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def _row_dict(cur, row) -> dict[str, Any]:
    return {d[0]: row[i] for i, d in enumerate(cur.description)} if row else {}


# ── Online: the store is on the server ────────────────────────────────────────
# An Online PC runs the engine on an empty :memory: shell (core/desktop_api.py), so every
# read below goes to the server the way retail's does: one document by id through
# core/server_crud.get_doc (the sync pull, which carries the wholesale fields --
# medicines.rate_a/b/c, the party fields, the invoice header and line fields -- from the
# server's extra_fields), lists through core/online_catalog.

_ONLINE_SALE_TTL = 5.0
_online_sales: dict[int, tuple[float, dict]] = {}


def _server_doc(collection: str, local_id: Any) -> dict[str, Any]:
    try:
        lid = int(local_id or 0)
    except (TypeError, ValueError):
        return {}
    if lid <= 0:
        return {}
    try:
        from core.server_crud import get_doc

        doc = get_doc(collection, lid)
    except Exception as exc:
        log.warning("wholesale: %s/%s not read from the server: %s", collection, lid, exc)
        return {}
    return dict(doc) if isinstance(doc, dict) else {}


def _online_sale_doc(sale_id: Any, *, fresh: bool = False) -> dict[str, Any]:
    """The server's copy of a sale, kept a few seconds: one print asks "is it wholesale?",
    loads it and reads its extras, and that is one fetch, not three."""
    import time

    sid = _int(sale_id)
    if sid <= 0:
        return {}
    now = time.time()
    hit = _online_sales.get(sid)
    if not fresh and hit and now - hit[0] < _ONLINE_SALE_TTL:
        return hit[1]
    doc = _server_doc("sales", sid)
    if doc:
        _online_sales[sid] = (now, doc)
    else:
        _online_sales.pop(sid, None)
    return doc


def forget_online_sale(sale_id: Any = None) -> None:
    """Drop the kept copy of a sale (None: every kept sale and party)."""
    if sale_id is None:
        _online_sales.clear()
        _online_parties_seen.clear()
    else:
        _online_sales.pop(_int(sale_id), None)


def _doc_items(doc: dict) -> list[dict]:
    return [it for it in (doc or {}).get("items") or [] if isinstance(it, dict)]


_ONLINE_PARTY_TTL = 20.0
_online_parties_seen: dict[int, tuple[float, dict]] = {}


def _online_customer(cid: int, *, cached: bool = False) -> dict[str, Any]:
    """The customer document (with its party fields), else the catalog's row of it.
    ``cached``: the copy read in the last few seconds will do (the live totals, worked out
    on every change of the bill, would otherwise ask the server each time)."""
    import time

    now = time.time()
    hit = _online_parties_seen.get(int(cid))
    if cached and hit and now - hit[0] < _ONLINE_PARTY_TTL:
        return dict(hit[1])
    doc = _server_doc("customers", cid)
    if doc:
        _online_parties_seen[int(cid)] = (now, doc)
        return dict(doc)
    try:
        from core.online_catalog import find_customer_by_id

        return dict(find_customer_by_id(cid) or {})
    except Exception:
        return {}


def _online_medicine(mid: int, *, catalog_first: bool = False) -> dict[str, Any]:
    """A batch: the server's document (its stock now and its Rate A / B / C), else the
    catalog's row. ``catalog_first`` for what only needs its name / type / unit."""
    def _catalog() -> dict[str, Any]:
        try:
            from core.online_catalog import medicine_by_id

            return dict(medicine_by_id(mid) or {})
        except Exception:
            return {}

    if catalog_first:
        return _catalog() or _server_doc("medicines", mid)
    return _server_doc("medicines", mid) or _catalog()


def shop_profile(conn) -> dict[str, Any]:
    """The pharmacy profile as a dict, with its GST state and any bank details it has."""
    if _online():
        # The server's profile, with its bank details (core/pharmacy_profile_io), as the
        # retail bill reads it Online.
        try:
            from core.pharmacy_profile_io import load_pharmacy_profile

            prof = dict(load_pharmacy_profile(conn) or {})
        except Exception:
            prof = {}
    else:
        try:
            cur = conn.execute("SELECT * FROM pharmacy_profile ORDER BY id LIMIT 1")
            prof = _row_dict(cur, cur.fetchone())
        except Exception:
            prof = {}
    gstin = str(prof.get("gstin") or "").strip().upper()
    bank = []
    for label, keys in (
        ("Bank", ("bank_name",)),
        ("A/c No", ("bank_account_no", "bank_account", "account_no")),
        ("IFSC", ("bank_ifsc", "ifsc_code", "ifsc")),
        ("Branch", ("bank_branch", "branch")),
    ):
        for k in keys:
            v = str(prof.get(k) or "").strip()
            if v:
                bank.append((label, v))
                break
    if not bank:
        # The profile's own bank details kept as the store's settings rows (they sync
        # shop-wide; the server's profile has no bank columns) -- core.pharmacy_profile_io.
        try:
            from core.pharmacy_profile_io import BANK_KV

            labels = {"bank_name": "Bank", "bank_account_no": "A/c No",
                      "bank_ifsc": "IFSC", "bank_branch": "Branch"}
            for key, name in BANK_KV.items():
                row = conn.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
                v = str(row[0] if row and row[0] is not None else "").strip()
                if v:
                    bank.append((labels[key], v))
        except Exception:
            pass
    if not bank:
        # A free-text setting a shop can fill without a profile column (one line per row).
        try:
            row = conn.execute(
                "SELECT value FROM settings WHERE name='invoice_bank_details'"
            ).fetchone()
            text = str(row[0] if row else "").strip()
        except Exception:
            text = ""
        for line in text.splitlines():
            if line.strip():
                k, _, v = line.partition(":")
                bank.append((k.strip(), v.strip()) if v else ("", line.strip()))
    try:
        # "Show on bill" beside Bank details in the Pharmacy Profile window.
        from core.bill_config import load_bill_print_settings

        if not load_bill_print_settings().get("show_store_bank", True):
            bank = []
    except Exception:
        pass
    return {
        "name": str(prof.get("name") or ""),
        "address": str(prof.get("address") or ""),
        "phone": str(prof.get("phone") or ""),
        "email": str(prof.get("email") or ""),
        "gstin": gstin,
        "dl_numbers": str(prof.get("dl_number") or ""),
        # Printed by the "Tax invoice (memo)" style (bill_templates/wholesale_memo.py).
        "fssai": str(prof.get("fssai_number") or ""),
        "state": state_from_gstin(gstin),
        "state_name": state_name(state_from_gstin(gstin)),
        "bank": bank,
    }


def party(conn, customer_id: Any, *, cached: bool = False) -> Optional[dict[str, Any]]:
    """The buyer as the wholesale screen and invoice show it, or None. ``cached`` (Online
    only): a copy of the party read a few seconds ago will do."""
    try:
        cid = int(customer_id or 0)
    except (TypeError, ValueError):
        return None
    if cid <= 0:
        return None
    if _online():
        c = _online_customer(cid, cached=cached)
    else:
        cur = conn.execute("SELECT * FROM customers WHERE id=?", (cid,))
        c = _row_dict(cur, cur.fetchone())
    if not c or int(c.get("deleted") or 0):
        return None
    gst = {}
    try:
        from core.customer_gst import get_customer_gst

        gst = get_customer_gst(conn, cid) or {}
    except Exception:
        gst = {}
    gstin = str(gst.get("gstin") or "")
    state = state_from_gstin(gstin) or clean_state(c.get("state_code"))
    tier = str(c.get("rate_tier") or "").strip().upper()
    return {
        "id": cid,
        "name": str(c.get("name") or ""),
        "phone": str(c.get("phone") or ""),
        "address": str(c.get("address") or ""),
        "party_type": str(c.get("party_type") or "retail"),
        "gstin": gstin,
        "legal_name": str(gst.get("legal_name") or ""),
        "dl_numbers": str(c.get("dl_numbers") or ""),
        "state_code": state,
        "state_name": state_name(state),
        "rate_tier": tier if tier in RATE_TIERS else "A",
        "credit_limit": round(_f(c.get("credit_limit")), 2),
        "credit_days": max(0, _int(c.get("credit_days"))),
        "total_due": round(_f(c.get("total_due")), 2),
        "total_credit": round(_f(c.get("total_credit")), 2),
    }


def list_parties(conn, q: str = "", limit: int = 50) -> list[dict[str, Any]]:
    """Customers for the wholesale party box: medicals first, then the rest by name."""
    from core.customer_service import COUNTER_SALE

    if _online():
        return _online_parties(q, limit)
    cols = _cols(conn, "customers")
    where = ["UPPER(COALESCE(name,'')) <> ?"]
    params: list[Any] = [COUNTER_SALE]
    if "deleted" in cols:
        where.append("COALESCE(deleted,0)=0")
    q = (q or "").strip()
    if q:
        where.append("(name LIKE ? OR COALESCE(phone,'') LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    order = "name"
    if "party_type" in cols:
        order = "CASE WHEN LOWER(COALESCE(party_type,''))='medical' THEN 0 ELSE 1 END, name"
    params.append(max(1, min(int(limit or 50), 200)))
    ptype = "COALESCE(party_type,'')" if "party_type" in cols else "''"
    rows = conn.execute(
        f"SELECT id, name, COALESCE(phone,''), {ptype} "
        f"FROM customers WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?",
        params,
    ).fetchall()
    return [{"id": int(r[0]), "name": str(r[1] or ""), "phone": str(r[2] or ""),
             "party_type": str(r[3] or "") or "retail"} for r in rows]


def _online_parties(q: str = "", limit: int = 50) -> list[dict[str, Any]]:
    """list_parties on an Online PC: the store's customers as the server lists them
    (core/online_catalog, the list retail's customer box uses), same filter and order."""
    from core.customer_service import COUNTER_SALE
    from core.online_catalog import customers

    want = (q or "").strip().lower()
    out: list[dict[str, Any]] = []
    for c in customers() or []:
        if not isinstance(c, dict) or c.get("deleted"):
            continue
        name = str(c.get("name") or "")
        if name.upper() == COUNTER_SALE:
            continue
        phone = str(c.get("phone") or "")
        if want and want not in name.lower() and want not in phone.lower():
            continue
        try:
            cid = int(c.get("id") or c.get("local_id") or 0)
        except (TypeError, ValueError):
            continue
        if cid <= 0:
            continue
        out.append({"id": cid, "name": name, "phone": phone,
                    "party_type": str(c.get("party_type") or "") or "retail"})
    out.sort(key=lambda r: (0 if r["party_type"].lower() == "medical" else 1, r["name"]))
    return out[:max(1, min(int(limit or 50), 200))]


def units_per_pack(med_type: Any, unit: Any) -> int:
    """How many stock units one pack is: tablets per strip for a strip type, else 1 --
    the same rule a retail line uses to sell loose (desktop_sales_service.build_line)."""
    try:
        from core.layout_config import is_strip_count_type, parse_tablets_per_stripe

        if is_strip_count_type(str(med_type or "")):
            return max(1, int(parse_tablets_per_stripe(unit or "1")))
    except Exception:
        pass
    return 1


def tier_rate(med: dict, tier: str, conn=None) -> tuple[float, str]:
    """(rate per strip / pack, the tier it came from): the party's own tier rate, else Rate A,
    else 0 -- no price is made up (owner, 18 Oct 2026: at least Rate A is required; the
    medicine's stored rate is the PURCHASE rate per strip and selling at it gave stock away
    at cost)."""
    t = str(tier or "A").strip().upper()
    if t not in RATE_TIERS:
        t = "A"
    r = _f(med.get(f"rate_{t.lower()}"))
    if r > 0:
        return round(r, 4), t
    a = _f(med.get("rate_a"))
    if a > 0:
        return round(a, 4), "A"
    return 0.0, ""


def medicine(conn, medicine_id: Any) -> Optional[dict[str, Any]]:
    try:
        mid = int(medicine_id or 0)
    except (TypeError, ValueError):
        return None
    if mid <= 0:
        return None
    if _online():
        m = _online_medicine(mid)
        if m:
            m["id"] = int(m.get("id") or m.get("local_id") or mid)
    else:
        cur = conn.execute("SELECT * FROM medicines WHERE id=?", (mid,))
        m = _row_dict(cur, cur.fetchone())
    if not m:
        return None
    ups = units_per_pack(m.get("type"), m.get("unit"))
    m["units_per_pack"] = ups
    m["stock_packs"] = round(_f(m.get("stock_qty")) / ups, 2)
    return m


def build_line(conn, body: dict) -> dict[str, Any]:
    """A new invoice line for a picked batch: the party's tier rate, HSN, GST %, stock."""
    m = medicine(conn, body.get("medicine_id"))
    if not m:
        return {"ok": False, "error": "Medicine not found."}
    rate, used = tier_rate(m, str(body.get("rate_tier") or "A"), conn)
    line = {
        "id": int(m["id"]),
        "name": str(m.get("name") or ""),
        "batch": str(m.get("batch_no") or ""),
        "expiry": str(m.get("expiry_date") or ""),
        "hsn_code": str(m.get("hsn_code") or ""),
        "type": str(m.get("type") or ""),
        "unit": str(m.get("unit") or "1"),
        "units_per_pack": int(m["units_per_pack"]),
        "stock_packs": m["stock_packs"],
        "qty": max(1, _int(body.get("qty") or 1)),
        "free": max(0, _int(body.get("free"))),
        "rate": rate,
        "rate_tier": used,
        "tier_rates": {t: round(_f(m.get(f"rate_{t.lower()}")), 4) for t in RATE_TIERS},
        "base_rate": round(_f(m.get("rate")), 4),
        "disc_pct": round(_f(body.get("disc_pct")), 2),
        "scheme_pct": round(_f(body.get("scheme_pct")), 2),
        "gst_percent": round(_f(m.get("gst_percent")), 2),
        "mrp": round(_f(m.get("mrp")), 2),
    }
    want = str(body.get("rate_tier") or "A").strip().upper()
    if rate <= 0:
        line["warning"] = (f"{line['name']}: no Rate A for this batch. Rate A is required -- set it "
                           "in Purchase (Rate A / B / C) or type the rate here.")
        line["rate_missing"] = True
    elif used and used != want:
        line["warning"] = f"{line['name']}: no Rate {want} for this batch -- Rate {used} used."
    return {"ok": True, "line": line}


def due_date_for(bill_date: Any, credit_days: Any) -> str:
    from core.desktop_sales_service import _parse_bill_date

    d = _parse_bill_date(bill_date)
    return (d + timedelta(days=max(0, _int(credit_days)))).isoformat()


def credit_warning(p: Optional[dict], bill_total: float, paid_now: float = 0.0,
                   *, this_bill_due: float = 0.0) -> str:
    """A warning (never a refusal) when the party's due plus this bill passes its limit."""
    if not p:
        return ""
    limit = _f(p.get("credit_limit"))
    if limit <= 0:
        return ""
    due = max(0.0, _f(p.get("total_due")) - _f(this_bill_due))
    after = round(due + max(0.0, _f(bill_total) - _f(paid_now)), 2)
    if after <= limit + 0.005:
        return ""
    return (f"Credit limit crossed: {p.get('name') or 'party'} owes Rs {due:.2f}; with this "
            f"bill Rs {after:.2f}, limit Rs {limit:.2f}.")


def _invoice_for_body(conn, body: dict, p: dict) -> dict[str, Any]:
    shop = shop_profile(conn)
    buyer_gstin = str(body.get("buyer_gstin") or p.get("gstin") or "").strip().upper()
    pos = place_of_supply(buyer_gstin, p.get("state_code"), shop["state"])
    lines = [it for it in (body.get("items") or []) if isinstance(it, dict)]
    inv = calc_invoice(lines, shop_state=shop["state"], pos=pos)
    inv["shop"] = shop
    inv["buyer_gstin"] = buyer_gstin
    return inv


def returns_used_in_calc(grand: float, paid: float, body: dict) -> float:
    """The Return total of the live totals, as retail's calc_sale works it out
    (core/desktop_sales_service.py): a saved bill opened for edit sends what its returns
    settled (``returns_settled``); a new bill the open credit of the ticked returns
    (``returns_total``), which settles no more than the payment leaves unpaid."""
    settled = _f(body.get("returns_settled"))
    if settled > 0:
        return round(min(settled, max(0.0, _f(grand))), 2)
    ticked = _f(body.get("returns_total"))
    if ticked > 0:
        return round(min(ticked, max(0.0, round(_f(grand) - _f(paid), 2))), 2)
    return 0.0


def calc_sale(conn, body: dict) -> dict[str, Any]:
    """The live totals of the wholesale screen, with the place of supply and credit check."""
    p = party(conn, body.get("customer_id"), cached=True) or {
        "state_code": "", "gstin": "", "credit_limit": 0, "total_due": 0, "credit_days": 0,
    }
    inv = _invoice_for_body(conn, body, p)
    paid = 0.0
    if str(body.get("payment_mode") or "Due").strip().lower() != "due":
        paid = _f(body.get("cash_paid")) + _f(body.get("online_paid"))
    this_due = 0.0
    sid = _int(body.get("editing_sale_id"))
    if sid > 0 and _online():
        this_due = _f(_online_sale_doc(sid).get("due_amount"))
    elif sid > 0:
        row = conn.execute("SELECT COALESCE(due_amount,0) FROM sales WHERE id=?", (sid,)).fetchone()
        this_due = _f(row[0]) if row else 0.0
    used = returns_used_in_calc(inv["grand_total"], paid, body)
    inv["returns_total"] = used
    inv["net_total"] = round(inv["grand_total"] - used, 2)
    warn = credit_warning(p if p.get("id") else None, inv["grand_total"], paid + used,
                          this_bill_due=this_due)
    inv["due_date"] = due_date_for(body.get("bill_date"), p.get("credit_days"))
    inv["warnings"] = [warn] if warn else []
    inv["ok"] = True
    return inv


def write_sale_header(cur, sale_id: int, header: dict) -> None:
    """The tax-invoice columns of a sale (billing_service calls this inside its save)."""
    vals = [header.get(k) for k in SALE_FIELDS]
    cur.execute(
        f"UPDATE sales SET {', '.join(f'{k}=?' for k in SALE_FIELDS)} WHERE id=?",
        (*vals, int(sale_id)),
    )


def write_line_fields(cur, line_row_id: int, fields: dict) -> None:
    vals = [fields.get(k) for k in LINE_FIELDS]
    cur.execute(
        f"UPDATE sales_items SET {', '.join(f'{k}=?' for k in LINE_FIELDS)} WHERE id=?",
        (*vals, int(line_row_id)),
    )


# ── sync: the server keeps documents as JSON, so the fields ride along ───────────

def line_select_sql(conn, alias: str = "si") -> str:
    """', si.rate_tier AS ws_rate_tier, ...' for a sales_items SELECT, or '' on a store
    that has not got the columns yet."""
    have = _cols(conn, "sales_items")
    if not set(LINE_FIELDS) <= have:
        return ""
    return "".join(f", {alias}.{k} AS ws_{k}" for k in LINE_FIELDS)


_TEXT_SALE = {"invoice_mode", "buyer_gstin", "buyer_dl", "place_of_supply", "due_date",
              "transport", "lr_no", "eway_bill_no"}
_TEXT_LINE = {"rate_tier", "batch_no", "expiry_date", "hsn_code"}


def _sync_value(key: str, value: Any, text_keys: set[str]) -> Any:
    # Every key is sent, never None: the push drops None keys, and the server keeps a key
    # that is not sent -- a cleared LR no. would come back. "" / 0 clear it instead.
    if value is None:
        return "" if key in text_keys else 0
    return value


def line_sync_fields(row: dict) -> dict[str, Any]:
    """A wholesale line's own fields for its sync document, by their column names (the
    server keeps them on the line); {} for a retail line (it has no taxable value), whose
    document stays exactly as it was. Read from a SELECT with ``line_select_sql``."""
    if row.get("ws_taxable") is None:
        return {}
    return {k: _sync_value(k, row.get(f"ws_{k}"), _TEXT_LINE) for k in LINE_FIELDS}


def sale_sync_fields(sale: dict) -> dict[str, Any]:
    """A wholesale sale's invoice header as top-level keys of its sync document; {} for
    any other sale."""
    if str(sale.get("invoice_mode") or "").lower() != WHOLESALE:
        return {}
    return {k: _sync_value(k, sale.get(k), _TEXT_SALE) for k in SALE_FIELDS}


def _blank_none(v: Any) -> Any:
    return None if v == "" else v


def apply_synced_sale(cur, sale_id: int, data: dict) -> None:
    """A pulled sale: put back its invoice header (INSERT OR REPLACE just blanked it)."""
    if str((data or {}).get("invoice_mode") or "").lower() != WHOLESALE:
        return
    write_sale_header(cur, int(sale_id), {k: _blank_none(data.get(k)) for k in SALE_FIELDS})


def apply_synced_line(cur, line_row_id: int, item: dict) -> None:
    """A pulled line: its wholesale fields, when the server sent them (taxable marks one)."""
    if not isinstance(item, dict) or item.get("taxable") in (None, ""):
        return
    write_line_fields(cur, int(line_row_id), {k: _blank_none(item.get(k)) for k in LINE_FIELDS})


def online_sale_fields(header: Optional[dict]) -> dict[str, Any]:
    """The invoice header as top-level keys of an Online sale document (the server keeps
    them in extra_fields), exactly as the offline-first push sends them; {} for retail."""
    return sale_sync_fields(header) if isinstance(header, dict) else {}


def online_line_fields(med: dict) -> dict[str, Any]:
    """A wholesale line's own fields (the ``wholesale`` dict save_sale puts on each line) for
    its item of an Online sale document; {} for a retail line."""
    w = med.get("wholesale") if isinstance(med, dict) else None
    if not isinstance(w, dict):
        return {}
    return {k: _sync_value(k, w.get(k), _TEXT_LINE) for k in LINE_FIELDS}


def is_wholesale_sale(conn, sale_id: Any) -> bool:
    try:
        row = conn.execute("SELECT invoice_mode FROM sales WHERE id=?", (int(sale_id),)).fetchone()
    except Exception:
        return False
    return bool(row) and str(row[0] or "").strip().lower() == WHOLESALE


def is_wholesale_bill(conn, sale_id: Any) -> bool:
    """is_wholesale_sale for printing, the preview and the PDF: Online (the store on the
    server) a wholesale store's bill is asked of the server; a retail store never asks."""
    if not _online():
        return is_wholesale_sale(conn, sale_id)
    if get_business_mode(conn) != WHOLESALE:
        return False
    doc = _online_sale_doc(sale_id)
    return bool(doc) and str(doc.get("invoice_mode") or "").strip().lower() == WHOLESALE


def _online() -> bool:
    try:
        from core.sync_prefs import is_online_mode

        return bool(is_online_mode())
    except Exception:
        return False


def remember_contact(conn, p: dict, body: dict) -> bool:
    """The phone / address typed on the bill go onto the party, as on the retail bill
    (core/customer_service.get_or_create_customer): an empty box never wipes one."""
    phone = str(body.get("customer_phone") or "").strip()
    address = str(body.get("customer_address") or "").strip()
    phone = phone if phone != str(p.get("phone") or "").strip() else ""
    address = address if address != str(p.get("address") or "").strip() else ""
    if not (phone or address):
        return False
    if _online():
        # As retail's get_or_create_customer does Online: the party document on the server.
        # No balance keys: upsert_contact_online keeps the server's due / credit (this bill
        # has just moved them) and its party fields, and takes its version.
        from core.customer_service import _remember_customer_village
        from core.online_catalog import patch_customer_cache
        from core.server_crud import upsert_contact_online

        cid = int(p["id"])
        doc = {"id": cid, "local_id": cid, "name": str(p.get("name") or ""),
               "phone": phone or str(p.get("phone") or ""),
               "address": address or str(p.get("address") or "")}
        upsert_contact_online("customers", doc)
        patch_customer_cache(doc)
        try:
            _remember_customer_village(conn, doc["address"])
        except Exception:
            pass
        return True
    from core.customer_service import _update_customer_contact

    _update_customer_contact(conn, int(p["id"]), phone, address)
    return True


def plan_sale_returns(conn, customer_id: int, wanted: Any) -> tuple[list, Optional[dict]]:
    """The returns ticked on the screen (``apply_returns``: return ids), checked against the
    party's open return credit the way retail's save does: (plan, None), or ([], the refusal)
    when one has no credit left any more."""
    from core.return_credit import plan_returns

    try:
        return plan_returns(conn, "customer", int(customer_id), wanted), None
    except ValueError as exc:
        return [], {"ok": False, "error": str(exc), "code": "returns_changed"}


def returns_in_packs(conn, rows: list[dict]) -> list[dict]:
    """Returns (core/return_credit: open_returns / returns_in_bill) with their medicines
    counted the way the wholesale bill counts them: ``qty`` in packs (strips), ``units`` the
    stock units the return holds (tablets of a strip type), ``units_per_pack``, and ``rate``
    (when there) per pack. Amounts are unchanged."""
    ids = sorted({int(r["return_id"]) for r in rows or [] if r.get("return_id")})
    if not ids:
        return list(rows or [])
    packs: dict[int, list[int]] = {}
    for rid, mtype, unit in conn.execute(
            "SELECT ri.return_id, COALESCE(m.type,''), COALESCE(m.unit,'1') "
            "FROM sales_return_items ri LEFT JOIN medicines m ON m.id = ri.medicine_id "
            f"WHERE ri.return_id IN ({','.join('?' * len(ids))}) ORDER BY ri.return_id, ri.id",
            ids).fetchall():
        packs.setdefault(int(rid), []).append(units_per_pack(mtype, unit))
    out = []
    for r in rows:
        ups_list = packs.get(int(r.get("return_id") or 0), [])
        items = []
        for i, it in enumerate(r.get("items") or []):
            ups = ups_list[i] if i < len(ups_list) else 1
            units = _f(it.get("qty"))
            q = round(units / ups, 2)
            item = {**it, "qty": int(q) if q == int(q) else q, "units": it.get("qty"),
                    "units_per_pack": ups}
            if "rate" in it:
                item["rate"] = round(_f(it.get("rate")) * ups, 2)
            items.append(item)
        out.append({**r, "items": items})
    return out


def returns_in_sale(conn, sale_id: int) -> list[dict]:
    """The returns settled in this bill (core/return_credit.returns_in_bill), qty in packs
    (``returns_in_packs``), for the screen's and the invoice's Return rows."""
    try:
        from core.return_credit import returns_in_bill

        return returns_in_packs(conn, returns_in_bill(conn, "customer", int(sale_id)))
    except Exception as exc:  # the bill still opens without them
        log.warning("wholesale sale %s: returns not read: %s", sale_id, exc)
        return []


def open_returns_for_party(conn, customer_id: Any) -> dict[str, Any]:
    """The party's returns whose credit is not used yet (core/return_credit), qty in packs,
    for the wholesale screen's popup."""
    from core.return_credit import open_returns_for_party as _open

    res = _open(conn, "customer", party_id=_int(customer_id))
    res["returns"] = returns_in_packs(conn, res.get("returns") or [])
    return res


def party_by_name(conn, name: Any) -> Optional[dict[str, Any]]:
    """The party already saved under this name (any case), or None."""
    want = " ".join(str(name or "").split()).upper()
    if not want:
        return None
    if _online():
        # The server's answer to the name (retail's customer lookup), not a stale list.
        from core.online_catalog import find_customer_by_name

        try:
            found = find_customer_by_name(want, force=True) or {}
        except Exception:
            found = {}
        if str(found.get("name") or "").strip().upper() != want:
            return None
        return party(conn, found.get("id"))
    alive = " AND COALESCE(deleted,0)=0" if "deleted" in _cols(conn, "customers") else ""
    row = conn.execute(
        f"SELECT id FROM customers WHERE UPPER(TRIM(COALESCE(name,'')))=?{alive} "
        "ORDER BY id LIMIT 1", (want,)).fetchone()
    return party(conn, row[0]) if row else None


def party_for_typed_name(conn, body: dict) -> tuple[Optional[dict[str, Any]], Optional[dict]]:
    """The party of a bill whose Party box was typed, not picked (owner, 20 Oct 2026: "the
    party can be created same as the retail saves the customer").

    (party, None) when the name is a party already saved -- never a second one of the same
    name; (draft, None) for a new name: the party the bill's own boxes describe (phone,
    address, GSTIN, DL numbers; a medical at Rate A, no credit terms, the state from the GSTIN
    or none -- the bill then falls back to the shop's state; the phone app and the web make
    the same party from the same boxes), marked ``_new`` and written by ``create_party``
    only once the bill is good to save; (None, refusal) when there is no name or the GSTIN is wrong."""
    from core.customer_service import is_counter_sale_name
    from core.wholesale_party import clean_party

    name = " ".join(str(body.get("customer_name") or "").split()).upper()
    if not name:
        return None, {"ok": False, "code": "party_required", "error": "Type the party name."}
    if is_counter_sale_name(name):
        return None, {"ok": False, "code": "party_required",
                      "error": "A wholesale bill needs a party: type the party's name."}
    found = party_by_name(conn, name)
    if found:
        return found, None
    try:
        fields = clean_party({
            "gstin": body.get("buyer_gstin") or "",
            "dl_numbers": body.get("buyer_dl") or "",
            "party_type": "medical",
            "rate_tier": "A",
            "credit_limit": 0,
            "credit_days": 0,
        })
    except ValueError as exc:
        return None, {"ok": False, "code": "bad_party", "error": str(exc)}
    state = str(fields.get("state_code") or "")
    return {
        "id": 0,
        "name": name,
        "phone": str(body.get("customer_phone") or "").strip(),
        "address": str(body.get("customer_address") or "").strip(),
        "party_type": "medical",
        "gstin": str(fields.get("gstin") or ""),
        "legal_name": "",
        "dl_numbers": str(fields.get("dl_numbers") or ""),
        "state_code": state,
        "state_name": state_name(state),
        "rate_tier": "A",
        "credit_limit": 0.0,
        "credit_days": 0,
        "total_due": 0.0,
        "total_credit": 0.0,
        "_new": fields,
    }, None


def create_party(conn, draft: dict[str, Any], since: Any = "") -> dict[str, Any]:
    """Write a drafted party (``party_for_typed_name``) the way Settings -> Contacts adds a
    customer offline (core/desktop_settings_service._mutate_contact): the row and its party
    fields, the GSTIN where the PC keeps it (core/customer_gst ``customer_gst:<id>``, no legal
    name, in force from ``since`` -- the bill's date, so that bill is already B2B), then the
    sync stamp; and read it back as ``party`` shows it."""
    from core import customer_gst
    from core.customer_service import _remember_customer_village
    from core.online_guard import ensure_can_mutate
    from core.wholesale_party import save_party_local

    ensure_can_mutate()
    fields = dict(draft.get("_new") or {})
    gstin = str(fields.pop("gstin", "") or "")
    if _online():
        return _create_party_online(conn, draft, fields, gstin, since)
    cur = conn.execute(
        "INSERT INTO customers (name, phone, address) VALUES (?, ?, ?)",
        (draft["name"], draft.get("phone") or "", draft.get("address") or ""))
    cid = int(cur.lastrowid)
    save_party_local(conn, cid, fields)
    conn.commit()
    if gstin:
        customer_gst.save_customer_gst(conn, cid, gstin, "", since=str(since or "")[:10])
    try:
        from core.sync_coordinator import after_customer_saved

        after_customer_saved(conn, cid)
    except Exception as exc:  # the row is saved; the next sync carries it
        log.warning("wholesale party %s: sync stamp failed: %s", cid, exc)
    try:
        _remember_customer_village(conn, draft.get("address") or "")
    except Exception:
        pass
    made = party(conn, cid)
    if not made:
        raise RuntimeError("the new party was not found after saving")
    return made


def _create_party_online(conn, draft: dict[str, Any], fields: dict[str, Any], gstin: str,
                         since: Any) -> dict[str, Any]:
    """create_party on an Online PC, the way Settings -> Contacts adds a customer Online
    (core/desktop_settings_service): a customer document with its party fields, the GSTIN in
    the server's ``customer_gst:<id>`` row, and the catalog told."""
    from core import customer_gst
    from core.customer_service import _remember_customer_village
    from core.online_catalog import patch_customer_cache
    from core.server_crud import allocate_id, upsert_contact_online
    from core.wholesale_party import doc_party

    cid = int(allocate_id("customers"))
    doc = {
        "id": cid,
        "local_id": cid,
        "name": draft["name"],
        "phone": draft.get("phone") or "",
        "address": draft.get("address") or "",
        "total_due": 0,
        "total_credit": 0,
        **doc_party(fields),
    }
    upsert_contact_online("customers", doc)
    patch_customer_cache(doc)
    if gstin:
        customer_gst.save_customer_gst(conn, cid, gstin, "", since=str(since or "")[:10])
    try:
        _remember_customer_village(conn, draft.get("address") or "")
    except Exception:
        pass
    made = party(conn, cid)
    if not made:
        raise RuntimeError("the new party was not found after saving")
    return made


def save_sale(conn, body: dict) -> dict[str, Any]:
    """Save (or, with editing_sale_id, re-save) a wholesale tax invoice."""
    from core import desktop_sales_service as dss
    from core.billing_service import save_new_bill, update_existing_bill
    from core.customer_service import COUNTER_SALE

    # Online (owner, 14 Nov 2026) the store is on the server: the bill is written there the
    # way retail's is (billing_service Online branch -> server_crud), with the invoice header
    # and line fields riding along in the sale document.
    on_server = _online()
    if get_business_mode(conn) != WHOLESALE:
        return {"ok": False, "code": "not_wholesale",
                "error": "This store is not in wholesale mode."}
    if not dss._has_pharmacy_profile(conn):
        return {"ok": False, "code": "profile_required",
                "error": "Please set up pharmacy profile in Settings first."}
    p = party(conn, body.get("customer_id"))
    if not p:
        # Not picked from the list: the name typed in the Party box, as retail takes a new
        # customer -- the party saved before, or a new one made with the bill.
        p, why = party_for_typed_name(conn, body)
        if why:
            return why
    if p["name"].strip().upper() == COUNTER_SALE:
        return {"ok": False, "code": "party_required",
                "error": "Pick the party (a customer) for a wholesale bill."}
    # The GSTIN typed on the bill prints as "Party GSTIN" and decides the place of supply
    # and the GSTR-1 section, so a wrong one is refused here, as for a new party
    # (core/wholesale_party.clean_party) -- a picked party's box was never checked (Nov 2026).
    typed_gstin = str(body.get("buyer_gstin") or "").strip()
    if typed_gstin:
        from core.customer_gst import gstin_problem

        why = gstin_problem(typed_gstin)
        if why:
            return {"ok": False, "code": "bad_gstin", "error": f"Party GSTIN: {why}"}

    bill_date = dss._parse_bill_date(body.get("bill_date"))
    editing_id = _int(body.get("editing_sale_id"))
    edit_doc: Optional[dict] = None
    if editing_id > 0 and on_server:
        edit_doc = _online_sale_doc(editing_id, fresh=True)
        if not edit_doc or edit_doc.get("deleted"):
            return {"ok": False, "code": "not_found", "error": "Bill not found."}
        if str(edit_doc.get("invoice_mode") or "").lower() != WHOLESALE:
            return {"ok": False, "code": "retail_bill",
                    "error": "This is a retail bill: edit it in retail mode."}
    elif editing_id > 0:
        row = conn.execute(
            "SELECT invoice_mode, COALESCE(due_amount,0) FROM sales WHERE id=? "
            "AND COALESCE(deleted,0)=0", (editing_id,)).fetchone()
        if not row:
            return {"ok": False, "code": "not_found", "error": "Bill not found."}
        if str(row[0] or "").lower() != WHOLESALE:
            return {"ok": False, "code": "retail_bill",
                    "error": "This is a retail bill: edit it in retail mode."}

    # The lines, checked, with what each medicine is.
    lines: list[dict] = []
    for it in body.get("items") or []:
        if not isinstance(it, dict):
            continue
        m = medicine(conn, it.get("id") or it.get("medicine_id"))
        if not m:
            return {"ok": False, "code": "no_medicine",
                    "error": f"Medicine {it.get('name') or it.get('id')} not found."}
        if _int(it.get("qty")) <= 0:
            return {"ok": False, "code": "bad_qty",
                    "error": f"{m['name']}: quantity must be at least one pack."}
        if _f(it.get("rate")) <= 0:
            return {"ok": False, "code": "bad_rate", "error": f"{m['name']}: no rate. Rate A is required -- type the rate."}
        line = dict(it)
        line["id"] = int(m["id"])
        line["hsn_code"] = str(it.get("hsn_code") or m.get("hsn_code") or "")
        if it.get("gst_percent") in (None, ""):
            line["gst_percent"] = _f(m.get("gst_percent"))
        line["_med"] = m
        lines.append(line)
    if not lines:
        return {"ok": False, "code": "no_medicines", "error": "Please add medicines to the bill."}

    inv = _invoice_for_body(conn, {**body, "items": lines}, p)

    # Stock, in units: (packs + free) x units per pack, against what is there plus what
    # this bill already holds when it is an edit.
    need: dict[int, int] = {}
    for line in inv["lines"]:
        ups = int(line["_med"]["units_per_pack"])
        need[line["id"]] = need.get(line["id"], 0) + (line["qty"] + line["free"]) * ups
    held: dict[int, float] = {}
    if edit_doc is not None:
        for it in _doc_items(edit_doc):
            mid = _int(it.get("medicine_id") or it.get("id"))
            if mid > 0:
                held[mid] = held.get(mid, 0.0) + _f(it.get("qty"))
    elif editing_id > 0:
        for mid, q in conn.execute(
                "SELECT medicine_id, COALESCE(qty,0) FROM sales_items WHERE sale_id=?",
                (editing_id,)).fetchall():
            held[int(mid)] = held.get(int(mid), 0.0) + _f(q)
    for line in inv["lines"]:
        m = line["_med"]
        mid = line["id"]
        have = _f(m.get("stock_qty")) + held.get(mid, 0.0)
        if need.get(mid, 0) > have + 1e-6:
            ups = int(m["units_per_pack"])
            return {"ok": False, "code": "insufficient_stock",
                    "error": f"{m['name']} ({m.get('batch_no') or ''}): only "
                             f"{have / ups:g} pack(s) in stock."}

    medicines = []
    for line in inv["lines"]:
        m = line["_med"]
        ups = int(m["units_per_pack"])
        units = (line["qty"] + line["free"]) * ups
        amount = line["amount"]
        medicines.append({
            "id": line["id"],
            "name": str(m.get("name") or ""),
            "batch": str(m.get("batch_no") or ""),
            "expiry": str(m.get("expiry_date") or ""),
            "qty": units,
            "rate": round(amount / units, 4) if units else 0.0,
            "amount": amount,
            "original_amount": line["gross"],
            "medicine_discount": round(line["disc_amt"] + line["scheme_amt"], 2),
            "schedule": str(m.get("schedule") or ""),
            "type": str(m.get("type") or ""),
            "display_type": str(m.get("type") or "N/A"),
            "gst_percent": line["gst_percent"],
            "location": "",
            "unit": str(m.get("unit") or "1"),
            "quick_add": False,
            "mrp": _f(m.get("mrp")),
            "wholesale": {
                "rate_tier": str(line.get("rate_tier") or "").strip().upper()[:1] or None,
                "free_qty": line["free"],
                "scheme_pct": line["scheme_pct"],
                "taxable": line["taxable"],
                "gst_amt": line["gst_amt"],
                "batch_no": str(m.get("batch_no") or ""),
                "expiry_date": str(m.get("expiry_date") or ""),
                "hsn_code": line["hsn_code"],
            },
        })

    if editing_id <= 0:
        from core.sale_availability import lines_unavailable_on

        problems = lines_unavailable_on(conn, medicines, bill_date)
        if problems:
            return {"ok": False, "code": "not_available_on_date", "error": " ".join(problems),
                    "messages": problems}
    else:
        from core.desktop_returns_service import edit_below_returned_error

        why = edit_below_returned_error(conn, "sale", editing_id, medicines, id_key="id")
        if why:
            return {"ok": False, "error": why, "code": "below_returned"}

    grand = inv["grand_total"]
    mode = str(body.get("payment_mode") or "Due").strip().lower()
    is_due = mode == "due"
    cash = 0.0 if is_due else round(_f(body.get("cash_paid")), 2)
    online = 0.0 if is_due else round(_f(body.get("online_paid")), 2)
    paid_in_full = False
    if not is_due and cash + online <= 0:
        if body.get("pay_full"):
            cash = grand
            paid_in_full = True
        else:
            return {"ok": False, "code": "payment_required",
                    "error": "Cash or Online amount must be greater than zero (or choose Due)."}

    header = {
        "invoice_mode": WHOLESALE,
        "buyer_gstin": inv["buyer_gstin"] or None,
        "buyer_dl": str(body.get("buyer_dl") or p.get("dl_numbers") or "").strip() or None,
        "place_of_supply": inv["place_of_supply"] or None,
        "taxable_total": inv["taxable_total"],
        "cgst_total": inv["cgst_total"],
        "sgst_total": inv["sgst_total"],
        "igst_total": inv["igst_total"],
        "due_date": due_date_for(bill_date, p.get("credit_days")),
        "transport": str(body.get("transport") or "").strip() or None,
        "lr_no": str(body.get("lr_no") or "").strip() or None,
        "eway_bill_no": str(body.get("eway_bill_no") or "").strip() or None,
    }
    this_due = 0.0
    if edit_doc is not None:
        this_due = _f(edit_doc.get("due_amount"))
    elif editing_id > 0:
        r = conn.execute("SELECT COALESCE(due_amount,0) FROM sales WHERE id=?",
                         (editing_id,)).fetchone()
        this_due = _f(r[0]) if r else 0.0
    if p.get("_new") is not None:
        # Everything on the bill checked out: only now is the new party written, so a bill
        # refused above leaves no stray customer behind.
        try:
            p = create_party(conn, p, since=bill_date)
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return {"ok": False, "code": "party_not_saved",
                    "error": f"The party {p['name']} could not be saved: {exc}"}
    returns_plan: list = []
    returns_done: dict = {"list": [], "total": 0.0}
    try:
        with dss._SALE_WRITE_LOCK:
            if editing_id <= 0 and body.get("apply_returns") and not on_server:
                # The party's returns ticked on the screen (a new bill only), as retail:
                # checked before the bill exists, settled after (core/return_credit.py).
                # Online, as retail's, there is no return popup (open returns answer
                # supported=False) and nothing is settled here.
                returns_plan, why = plan_sale_returns(conn, p["id"], body.get("apply_returns"))
                if why:
                    return why
                if returns_plan and paid_in_full:
                    from core.return_credit import plan_total

                    cash = round(max(0.0, cash - plan_total(returns_plan)), 2)
            if editing_id > 0 and edit_doc is not None:
                # Online: retail's Online edit (queued, applied by
                # billing_service.update_existing_bill_online_now). The party's own phone
                # goes with it -- the edit writes the phone it is given onto the party.
                update_existing_bill(
                    conn, editing_id, medicines,
                    discount_pct=0, rounding=inv["round_off"], cash_paid=cash,
                    online_paid=online, customer_name=p["name"],
                    customer_phone=str(p.get("phone") or ""),
                    doctor_name="", previous_due=p["total_due"], discount_rs=None,
                    bill_date=bill_date, existing_doc=edit_doc, wholesale=header,
                )
                sale_id = editing_id
                from core.fy_serial import display_sales_bill_no

                bill_no = (display_sales_bill_no(str(edit_doc.get("bill_no")))
                           if str(edit_doc.get("bill_no") or "").strip() else str(sale_id))
                try:
                    # Printed next, from the server's copy: let the queued edit land first
                    # (as autosave's final save does).
                    from core.online_mutation_queue import flush_now

                    flush_now(wait_sec=10.0)
                except Exception as exc:
                    log.warning("wholesale sale %s: edit flush: %s", sale_id, exc)
            elif editing_id > 0:
                update_existing_bill(
                    conn, editing_id, medicines,
                    discount_pct=0, rounding=inv["round_off"], cash_paid=cash,
                    online_paid=online, customer_name=p["name"], customer_phone="",
                    doctor_name="", previous_due=p["total_due"], discount_rs=None,
                    bill_date=bill_date, wholesale=header,
                )
                sale_id = editing_id
                row = conn.execute("SELECT bill_no FROM sales WHERE id=?", (sale_id,)).fetchone()
                from core.fy_serial import display_sales_bill_no

                bill_no = display_sales_bill_no(row[0]) if row else str(sale_id)
            else:
                bill_no, sale_id = save_new_bill(
                    conn=conn, customer_id=p["id"], medicines=medicines, discount_pct=0,
                    discount_rs=None, rounding=inv["round_off"], cash_paid=cash,
                    online_paid=online, doctor_name="", doctor_phone="",
                    previous_due=p["total_due"], bill_date=bill_date, wholesale=header,
                    # Online: written to the server now, for a real number to print
                    # (retail's sync=True); it falls back to the queue by itself.
                    **({"sync": True} if on_server else {}),
                )
                if returns_plan and int(sale_id or 0) > 0:
                    # The ticked returns pay what the payment did not: Return rows on the bill.
                    from core.return_credit import settle_sale

                    returns_done = settle_sale(conn, p["id"], returns_plan, int(sale_id))
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"ok": False, "error": f"Failed to save sale: {exc}"}

    if on_server:
        forget_online_sale(sale_id)  # the print that follows reads the bill as saved
        _online_parties_seen.pop(_int(p.get("id")), None)  # and the party's new due
    try:
        remember_contact(conn, p, body)
    except Exception as exc:  # the bill is saved; a contact that did not stick is not fatal
        log.warning("wholesale sale %s: party contact not updated: %s", sale_id, exc)
    # The credit check counts what the ticked returns paid, as the screen's does.
    warn = credit_warning(p, grand, cash + online + returns_done["total"], this_bill_due=this_due)
    warnings = [warn] if warn else []
    after = party(conn, p["id"]) or p
    return {
        "ok": True,
        "bill_no": bill_no,
        "sale_id": int(sale_id),
        "customer_id": p["id"],
        "merged_counter": False,
        "customer_due": after.get("total_due", 0.0),
        "customer_credit": after.get("total_credit", 0.0),
        "next_bill_hint": dss._next_hint(conn),
        "pdf_path": None,
        "pdf_dir": "",
        "invoice_mode": WHOLESALE,
        "grand_total": grand,
        "due_date": header["due_date"],
        "warnings": warnings,
        # the returns settled in this bill: [{return_id, return_no, amount}], their sum, and
        # grand total less that (core/return_credit.settle_sale)
        "returns_used": returns_done["list"],
        "returns_total": returns_done["total"],
        "net_total": round(grand - returns_done["total"], 2),
    }


# ── reading a saved invoice back ──────────────────────────────────────────────

def line_from_row(r: dict, ups: int) -> dict[str, Any]:
    """A stored line back in invoice terms: packs, free, pack rate, disc %."""
    ups = max(1, int(ups or 1))
    units = _f(r.get("qty"))
    free = _f(r.get("free_qty"))
    packs = round(units / ups - free, 4)
    taxable = _d(r.get("taxable"))
    off = _d(r.get("item_discount"))
    scheme_pct = _d(r.get("scheme_pct"))
    gross = taxable + off
    if scheme_pct > 0 and scheme_pct < HUNDRED:
        scheme_amt = _paise(taxable * scheme_pct / (HUNDRED - scheme_pct))
    else:
        scheme_amt = ZERO
    disc_amt = max(ZERO, off - scheme_amt)
    disc_pct = float(_paise(disc_amt * HUNDRED / gross)) if gross > 0 else 0.0
    rate = round(float(gross) / packs, 4) if packs > 0 else 0.0
    out = {
        "qty": int(round(packs)),
        "free": int(round(free)),
        "rate": rate,
        "disc_pct": disc_pct,
        "scheme_pct": float(scheme_pct),
    }
    # The rate and disc % worked back from paise amounts can be a paisa off, so an unchanged
    # bill opened and saved again changed its amounts (a rate snapped to 2 decimals, a
    # disc % rounded). Take the nearest pair that gives back exactly the stored taxable and
    # discount, the 2-decimal rate first (Nov 2026).
    if packs > 0 and gross > 0:
        rates = [round(rate, 2)] + ([rate] if rate != round(rate, 2) else [])
        discs = [disc_pct] + [round(disc_pct + s, 2) for s in (-0.01, 0.01, -0.02, 0.02)
                              if 0 <= disc_pct + s <= 100]
        for rt in rates:
            for dp in discs:
                c = calc_line({"qty": out["qty"], "rate": rt, "disc_pct": dp,
                               "scheme_pct": float(scheme_pct), "gst_percent": 0})
                if (abs(c["taxable"] - float(taxable)) < 0.005
                        and abs(c["disc_amt"] + c["scheme_amt"] - float(off)) < 0.005):
                    out["rate"], out["disc_pct"] = rt, dp
                    return out
        out["rate"] = round(rate, 2) if abs(rate - round(rate, 2)) < 0.0051 else rate
    return out


def _online_line_rows(doc: dict) -> list[dict[str, Any]]:
    """An Online sale document's items as the rows load_sale reads Offline (sales_items
    columns, the medicine's as m_*): the line fields come from the item (the server's
    extra_fields), name / type / unit / stock from the batch."""
    meds: dict[int, dict] = {}
    rows = []
    for it in _doc_items(doc):
        mid = _int(it.get("medicine_id") or it.get("id"))
        if mid > 0 and mid not in meds:
            meds[mid] = _online_medicine(mid, catalog_first=True)
        m = meds.get(mid) or {}
        rows.append({
            **it,
            "medicine_id": mid,
            "m_name": m.get("name") or it.get("name") or it.get("medicine_name") or "",
            "m_type": m.get("type") or it.get("type") or "",
            "m_unit": m.get("unit") if m.get("unit") not in (None, "") else it.get("unit"),
            "m_batch": m.get("batch_no") or "",
            "m_expiry": m.get("expiry_date") or "",
            "m_hsn": m.get("hsn_code") or "",
            "m_mrp": m.get("mrp"),
            "m_stock": m.get("stock_qty") if m.get("stock_qty") is not None else m.get("stock"),
            "m_manufacturer": m.get("manufacturer") or "",
        })
    return rows


def load_sale(conn, sale_id: Any) -> dict[str, Any]:
    """A saved wholesale invoice: header, party and lines as the screen edits them, and
    the invoice figures as stored."""
    sid = _int(sale_id)
    if _online():
        s = dict(_online_sale_doc(sid))
    else:
        cur = conn.execute("SELECT * FROM sales WHERE id=?", (sid,))
        s = _row_dict(cur, cur.fetchone())
    if not s or int(s.get("deleted") or 0):
        return {"ok": False, "error": "Bill not found."}
    if str(s.get("invoice_mode") or "").lower() != WHOLESALE:
        return {"ok": False, "code": "retail_bill",
                "error": "This is a retail bill: open it in retail mode."}
    if _online():
        rows = _online_line_rows(s)
    else:
        cur = conn.execute(
            "SELECT si.*, m.name AS m_name, m.type AS m_type, m.unit AS m_unit, "
            "m.batch_no AS m_batch, m.expiry_date AS m_expiry, m.hsn_code AS m_hsn, "
            "m.mrp AS m_mrp, m.stock_qty AS m_stock "
            "FROM sales_items si LEFT JOIN medicines m ON m.id = si.medicine_id "
            "WHERE si.sale_id=? AND COALESCE(si.deleted,0)=0 ORDER BY si.id", (sid,))
        rows = [_row_dict(cur, r) for r in cur.fetchall()]
    lines = []
    for r in rows:
        ups = units_per_pack(r.get("m_type"), r.get("m_unit"))
        back = line_from_row(r, ups)
        lines.append({
            "id": int(r.get("medicine_id") or 0),
            "name": str(r.get("m_name") or ""),
            "batch": str(r.get("batch_no") or r.get("m_batch") or ""),
            "expiry": str(r.get("expiry_date") or r.get("m_expiry") or ""),
            "hsn_code": str(r.get("hsn_code") or r.get("m_hsn") or ""),
            "type": str(r.get("m_type") or ""),
            "unit": str(r.get("m_unit") or "1"),
            "units_per_pack": ups,
            "stock_packs": round(_f(r.get("m_stock")) / ups, 2),
            "rate_tier": str(r.get("rate_tier") or ""),
            "gst_percent": _f(r.get("gst_percent")),
            "mrp": _f(r.get("m_mrp")),
            "taxable": _f(r.get("taxable")),
            "gst_amt": _f(r.get("gst_amt")),
            "amount": _f(r.get("amount")),
            **back,
        })
    p = party(conn, s.get("customer_id")) or {"id": int(s.get("customer_id") or 0), "name": ""}
    from core.fy_serial import display_sales_bill_no

    return {
        "ok": True,
        "sale_id": sid,
        "bill_no": display_sales_bill_no(s.get("bill_no")),
        "bill_date": str(s.get("bill_date") or "")[:10],
        "party": p,
        "customer_id": int(s.get("customer_id") or 0),
        "buyer_gstin": str(s.get("buyer_gstin") or ""),
        "buyer_dl": str(s.get("buyer_dl") or ""),
        "place_of_supply": str(s.get("place_of_supply") or ""),
        "due_date": str(s.get("due_date") or ""),
        "transport": str(s.get("transport") or ""),
        "lr_no": str(s.get("lr_no") or ""),
        "eway_bill_no": str(s.get("eway_bill_no") or ""),
        "taxable_total": _f(s.get("taxable_total")),
        "cgst_total": _f(s.get("cgst_total")),
        "sgst_total": _f(s.get("sgst_total")),
        "igst_total": _f(s.get("igst_total")),
        "rounding": _f(s.get("rounding")),
        "total_amount": _f(s.get("total_amount")),
        "cash_paid": _f(s.get("cash_paid")),
        "online_paid": _f(s.get("online_paid")),
        "due_amount": _f(s.get("due_amount")),
        "items": lines,
    }


def invoice_context(conn, sale_id: Any) -> dict[str, Any]:
    """Everything the tax invoice prints, from the saved bill. The line figures and the
    totals are the ones stored with it; the HSN summary is summed from the lines."""
    sale = load_sale(conn, sale_id)
    if not sale.get("ok"):
        raise ValueError(sale.get("error") or f"Sale id {sale_id} not found")
    shop = shop_profile(conn)
    pos = sale["place_of_supply"] or sale["party"].get("state_code") or shop["state"]
    # The split the bill was SAVED with: its stored totals say CGST+SGST or IGST. Worked out
    # again from today's shop GSTIN, a bill saved while the shop had none (or another state)
    # printed IGST on its lines beside an IGST total of 0.00 (Nov 2026).
    if _f(sale.get("igst_total")) > 0:
        intra = False
    elif _f(sale.get("cgst_total")) + _f(sale.get("sgst_total")) > 0:
        intra = True
    else:
        intra = is_intra_state(pos, shop["state"])
    lines = []
    hsn: dict[tuple[str, float], dict[str, Decimal]] = {}
    for it in sale["items"]:
        gst = _d(it["gst_amt"])
        cgst, sgst = split_half(gst) if intra else (ZERO, ZERO)
        igst = ZERO if intra else gst
        lines.append({**it, "cgst": float(cgst), "sgst": float(sgst), "igst": float(igst)})
        key = (it["hsn_code"], float(it["gst_percent"]))
        h = hsn.setdefault(key, {"taxable": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO})
        h["taxable"] += _d(it["taxable"])
        h["cgst"] += cgst
        h["sgst"] += sgst
        h["igst"] += igst
    summary = [{
        "hsn_code": code, "gst_percent": pct, "taxable": float(h["taxable"]),
        "cgst_rate": pct / 2 if intra else 0.0, "cgst": float(h["cgst"]),
        "sgst_rate": pct / 2 if intra else 0.0, "sgst": float(h["sgst"]),
        "igst_rate": 0.0 if intra else pct, "igst": float(h["igst"]),
        "tax": float(h["cgst"] + h["sgst"] + h["igst"]),
    } for (code, pct), h in sorted(hsn.items())]
    party_ = dict(sale["party"])
    extras = _invoice_extras(conn, sale, lines, shop)
    return {
        **extras,
        **sale,
        "shop": shop,
        "buyer": {
            "name": party_.get("legal_name") or party_.get("name") or "",
            "address": party_.get("address") or "",
            "phone": party_.get("phone") or "",
            "gstin": sale["buyer_gstin"],
            "dl_numbers": sale["buyer_dl"],
            "state_code": party_.get("state_code") or state_from_gstin(sale["buyer_gstin"]),
            "state_name": state_name(party_.get("state_code")
                                     or state_from_gstin(sale["buyer_gstin"])),
        },
        "intra_state": intra,
        "place_of_supply": pos,
        "place_of_supply_name": state_name(pos),
        "lines": lines,
        "hsn_summary": summary,
        "grand_total": sale["total_amount"],
        "round_off": sale["rounding"],
        "amount_in_words": amount_in_words(sale["total_amount"]),
        **_bill_heading(conn),
    }


def _bill_heading(conn) -> dict[str, Any]:
    """Tax Invoice or Bill of Supply, the shop's own setting (core/bill_heading.py):
    bill_of_supply and the composition dealer's supply_declaration for the renderer."""
    try:
        from core.bill_heading import load_bill_heading

        info = load_bill_heading(conn)
    except Exception:
        return {"bill_of_supply": False, "supply_declaration": ""}
    try:
        from core.bill_config import load_bill_print_settings

        line_on = bool(load_bill_print_settings().get("show_composition_line", False))
    except Exception:
        line_on = False
    # the composition line only when the shop ticks it (core/bill_heading.supply_declaration)
    return {"bill_of_supply": bool(info["bill_of_supply"]),
            "supply_declaration": str(info["supply_declaration"] or "") if line_on else ""}


DEFAULT_DECLARATION = (
    "Declaration :- I/We declare that this invoice shows actual price of the goods "
    "described and that all particulars are true and correct. Goods once sold will not be "
    "taken back or exchanged. Bills not paid by the due date will attract 24% interest. "
    "Subject to {city} jurisdiction only."
)


def _setting_text(conn, name: str) -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return str(row[0] if row else "").strip()
    except Exception:
        return ""


def _city(address: str) -> str:
    """The town of the shop's address: its last part that is not a PIN code or a state."""
    import re

    for part in reversed(re.split(r"[,\n]", str(address or ""))):
        word = re.sub(r"[\d\-\s]+$", "", part.strip()).strip(" .-")
        if word and word.upper() not in {"MAHARASHTRA", "INDIA", "MS", "M.S"}:
            return word.upper()
    return "LOCAL"


def declaration_text(conn, shop: dict) -> str:
    """The declaration under the GST table: the shop's own words (settings kv
    ``invoice_declaration``, ``{city}`` filled in) or the default."""
    text = _setting_text(conn, "invoice_declaration") or DEFAULT_DECLARATION
    return text.replace("{city}", _city(shop.get("address", "")))


# The wholesale bill's layout options (owner, 25 Dec 2026): store settings kv, "1" / "0",
# shown in Settings > Bill Text Lines on wholesale stores. The renderers read them from the
# invoice context (inv["disc_column"] ...); a bill printed without them looks as before.
#   wholesale_disc_column   a DISC% column on the classic GST invoice (each line's discount
#                           and scheme, in percent of its gross; the memo has one already)
#   wholesale_disc_percent  the percent beside the Discount and Bill Disc amounts in the totals
#   wholesale_customer_sign "Sign of Customer" at the foot of the classic invoice
WHOLESALE_PRINT_OPTIONS: dict[str, tuple[str, bool]] = {
    "wholesale_disc_column": ("disc_column", False),
    "wholesale_disc_percent": ("disc_percent", False),
    "wholesale_customer_sign": ("customer_sign", True),
}


def _flag(text: str, default: bool) -> bool:
    low = str(text or "").strip().lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    return default


def wholesale_print_options(conn) -> dict[str, bool]:
    """The layout options as the renderers want them: {"disc_column": .., "disc_percent": ..,
    "customer_sign": ..}, each the store's setting or its default."""
    return {key: _flag(_setting_text(conn, name), default)
            for name, (key, default) in WHOLESALE_PRINT_OPTIONS.items()}


def pack_text(unit: Any, ups: int) -> str:
    """The PACK column: 1x10 for a strip of ten, 100ML for a bottle, blank for a single."""
    u = str(unit or "").strip()
    if not u or u == "1":
        return ""
    if u.isdigit():
        return f"1x{u}" if int(ups or 1) > 1 else u
    return u.upper()


def _bill_payments(conn, sid: int, customer_id: int) -> list[dict[str, Any]]:
    """Payments that cleared this bill and carry a receipt number (core/bill_clearing).
    Online the ledger is on the server and this list is left empty (the bill prints without
    the receipt numbers, as it does before any payment)."""
    if _online():
        return []
    if customer_id <= 0 or "receipt_no" not in _cols(conn, "customer_payments"):
        return []
    try:
        from core.bill_clearing import party_ledger

        led = party_ledger(conn, "customer", customer_id)
    except Exception as exc:
        log.warning("wholesale invoice %s: payments not read: %s", sid, exc)
        return []
    by_pay: dict[int, Decimal] = {}
    for a in (led.get("result") or {}).get("applied") or []:
        if a.get("credit_kind") == "payment" and int(a.get("bill_id") or 0) == sid:
            pid = int(a.get("credit_id") or 0)
            by_pay[pid] = by_pay.get(pid, ZERO) + _d(a.get("amount"))
    out = []
    for pid, amount in sorted(by_pay.items()):
        row = conn.execute(
            "SELECT COALESCE(receipt_no,''), payment_date FROM customer_payments WHERE id=?",
            (pid,)).fetchone()
        if row and str(row[0] or "").strip() and amount > 0:
            out.append({"receipt_no": str(row[0]).strip(), "amount": float(amount),
                        "date": str(row[1] or "")[:10]})
    return out


def _invoice_extras(conn, sale: dict, lines: list[dict], shop: dict) -> dict[str, Any]:
    """What the printed invoice shows beyond the stored figures: MFG / PACK / gross per line,
    the returns settled in it (read as the retail bill reads them), the paid amount and the
    receipts that cleared it, the party's ledger balance after it, the declaration and the
    signature picture. Every amount is one the engine stored."""
    sid = int(sale["sale_id"])
    online_doc = _online_sale_doc(sid) if _online() else None
    if online_doc is not None:
        # the same items, in the same order, load_sale made the lines from
        extra = [(_f(it.get("item_discount")), str(it.get("manufacturer") or ""))
                 for it in _doc_items(online_doc)]
    else:
        extra = conn.execute(
            "SELECT COALESCE(si.item_discount,0), COALESCE(m.manufacturer,'') FROM sales_items si "
            "LEFT JOIN medicines m ON m.id = si.medicine_id "
            "WHERE si.sale_id=? AND COALESCE(si.deleted,0)=0 ORDER BY si.id", (sid,)).fetchall()
    sub = disc = ZERO
    for i, line in enumerate(lines):
        off = _d(extra[i][0]) if i < len(extra) else ZERO
        line["mfg"] = str(extra[i][1] or "") if i < len(extra) else ""
        line["pack"] = pack_text(line.get("unit"), int(line.get("units_per_pack") or 1))
        # GROSS AMT. = packs x rate, before the line's discount and scheme
        line["gross"] = float(_d(line.get("taxable")) + off)
        line["line_discount"] = float(off)
        sub += _d(line.get("taxable")) + off
        disc += off
    if online_doc is not None:
        row = tuple(_f(online_doc.get(k)) for k in
                    ("discount", "amount_paid", "previous_due", "previous_credit"))
    else:
        row = conn.execute(
            "SELECT COALESCE(discount,0), COALESCE(amount_paid,0), COALESCE(previous_due,0), "
            "COALESCE(previous_credit,0) FROM sales WHERE id=?", (sid,)).fetchone() or (0, 0, 0, 0)
    bill_disc, paid, prev_due, prev_credit = (_d(v) for v in row)

    # The returns settled in this bill (core/return_credit.returns_in_bill, qty in packs:
    # returns_in_sale), as the retail bill's Return rows (core/bill_output.bill_return_rows).
    returns: list[dict] = []
    returns_total = ZERO
    try:
        from dataclasses import asdict

        from core.bill_output import bill_return_rows
        from core.return_credit import returns_total as _returns_total

        rets = returns_in_sale(conn, sid)
        returns = [asdict(r) for r in bill_return_rows(rets)]
        returns_total = _d(_returns_total(rets))
    except Exception as exc:
        log.warning("wholesale invoice %s: returns not read: %s", sid, exc)

    total = _d(sale.get("total_amount"))
    party_total = total - returns_total
    # The party's balance after this bill, as the retail bill's Total Due works it out
    # (core/bill_render_utils.total_due_display) but signed: below zero the party is in credit.
    ledger = prev_due - prev_credit + party_total - paid
    signature = ""
    try:
        from core.bill_config import load_bill_print_settings

        if load_bill_print_settings().get("print_signature_image", True):
            from core.bill_context import _signature_to_base64

            signature = _signature_to_base64() or ""
    except Exception:
        signature = ""
    return {
        "sub_total": float(sub),
        "line_discount": float(disc),
        "bill_discount": float(bill_disc),
        "returns": returns,
        "returns_total": float(returns_total),
        "party_total": float(party_total),
        "party_total_words": amount_in_words(float(party_total)),
        "amount_paid": float(paid),
        "receipts": _bill_payments(conn, sid, int(sale.get("customer_id") or 0)),
        "ledger_balance": float(ledger),
        "pay_label": "CASH" if paid + returns_total >= total - Decimal("0.01") else "CREDIT",
        "total_items": len(lines),
        "total_qty": sum(int(it.get("qty") or 0) for it in lines),
        "declaration": declaration_text(conn, shop),
        "signature_src": signature,
        **wholesale_print_options(conn),
    }


def invoice_paper(settings: Optional[dict]) -> str:
    """The wholesale invoice is always A5 landscape (owner, 18 Oct 2026): on an A4 slot two
    of them share a portrait sheet ("A4"); on an A5 or A6 slot -- or any other -- it is a
    page of its own ("A5"). The button's own wholesale paper decides when it has one
    (core/bill_config.wholesale_paper, 31 Oct 2026), so the retail bill's paper and size
    on the same button never move it."""
    s = settings or {}
    own = str(s.get("wholesale_paper") or "").strip().upper()
    if own in ("A4", "A5"):
        return own
    paper = str(s.get("paper_size") or "").strip().upper()
    return "A4" if paper == "A4" else "A5"


def paper_mm(paper: str) -> tuple[float, float]:
    return (210.0, 148.0) if str(paper).upper() == "A5" else (210.0, 297.0)


def render_invoice_html(conn, sale_id: Any, *, paper: str = "A4") -> str:
    from bill_templates.wholesale_invoice import render_wholesale_invoice_html

    return render_wholesale_invoice_html(invoice_context(conn, sale_id), paper=paper)


def today_iso() -> str:
    return date.today().isoformat()
