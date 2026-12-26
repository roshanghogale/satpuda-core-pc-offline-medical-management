"""The wholesale tax invoice on a dot matrix printer (owner, 20 Dec 2026: "dot matrix printer
var aal pahije, print same format jo sadhya ahe").

The PDF invoice (bill_templates/wholesale_invoice.py, and its "memo" look in
bill_templates/wholesale_memo.py) is a picture: on a 9-pin printer it prints slowly and
blurred. Here the same invoice is plain text -- the same boxes, columns, GST table and
totals, from the same ``invoice_context`` -- sent to the printer as ESC/P:

  * condensed letters (17 cpi): 136 characters across 8 inches;
  * 1/8 inch lines, a page of 48 lines = 6 inches: half a sheet of fan-fold paper,
    one invoice a page (A5 on the screen's invoice);
  * a bill with more rows than a page holds goes on over more pages, the totals on the
    last -- as the PDF does.

Both looks are here: "classic" (shop name, GST INVOICE (CREDIT), Buyer Name ...) and "memo"
(TAX INVOICE / CREDIT MEMO, M.R.P. first). The figures are the PDF's own, so the two never
differ. Nothing here prints: ``invoice_pages`` gives the text, ``render_escp`` the bytes.
"""
from __future__ import annotations

import html
import textwrap
from typing import Any

from bill_templates import wholesale_invoice as wi
from core.dot_matrix_print import _BOLD_OFF, _BOLD_ON, _ascii_safe, _fit_printed

# Characters across (17.14 cpi on an 8 inch print line) and lines down (6 inch at 1/8").
WIDTH = 136
PAGE_LINES = 48
# Item-table rows a page holds: what the page leaves after the header, rules and footer.
ROWS_PER_PAGE = 20
_HEAD_LINES = 8

# The shop's name in double width (RAW only; the Windows-driver path prints it bold).
_WIDE_ON = "---WIDE---"
_WIDE_OFF = "---NOWIDE---"


# ── small text helpers ────────────────────────────────────────────────────────

def _t(v: Any) -> str:
    """Plain printable text: the HTML helpers' escaping undone, then ASCII."""
    return _ascii_safe(html.unescape(str(v if v is not None else ""))).replace("\n", " ")


def _fit(s: Any, w: int, align: str = "l") -> str:
    s = _t(s)
    if len(s) > w:
        s = s[:w]
    if align == "r":
        return s.rjust(w)
    if align == "c":
        return s.center(w)
    return s.ljust(w)


def _bold(s: str) -> str:
    return f"{_BOLD_ON}{s}{_BOLD_OFF}" if s.strip() else s


def _wrap(s: Any, w: int, limit: int) -> list[str]:
    text = _t(s).strip()
    if not text:
        return []
    return textwrap.wrap(text, w)[:limit]


def _lr(left: Any, right: Any, w: int) -> str:
    """A label at the left and its value at the right of a w-wide cell."""
    right = _t(right)
    return _fit(left, max(0, w - len(right) - 1)) + " " + right if right else _fit(left, w)


def _rule(widths: list[int]) -> str:
    return "+" + "+".join("-" * w for w in widths) + "+"


def _row(cells: list[str]) -> str:
    """Cells already fitted to their widths, joined with the box's bars."""
    return "|" + "|".join(cells) + "|"


def _column(lines: list[str], w: int, height: int) -> list[str]:
    """A block of lines cut or padded to `height`, each `w` printed characters wide (bold
    marks kept and not counted; the double-width name line is already its width)."""
    out = [ln if _WIDE_ON in ln else _fit_printed(ln, w) for ln in lines[:height]]
    out += [" " * w] * (height - len(out))
    return out


def _wide_name(name: str, w: int, wide: bool) -> str:
    """The shop's name for a w-wide cell: double width when it fits (RAW), else bold."""
    name = _t(name).upper()
    if wide and 0 < len(name) * 2 <= w:
        return f"{_BOLD_ON}{_WIDE_ON}{name}{_WIDE_OFF}{' ' * (w - 2 * len(name))}{_BOLD_OFF}"
    return _bold(_fit(name, w))


# ── the item table, shared by both looks ──────────────────────────────────────

def _table_widths(cols: list[tuple[str, str, str, int]]) -> list[int]:
    fixed = sum(w for _k, _h, _a, w in cols if w)
    name_w = WIDTH - fixed - (len(cols) + 1)
    return [w or name_w for _k, _h, _a, w in cols]


def _return_cells(r: Any, cols: list[tuple[str, str, str, int]], widths: list[int]) -> str:
    """A return settled in this bill, as the PDF prints it: its "Return SR.." row, the
    medicines that came back as minus lines, then the return's total."""
    from types import SimpleNamespace

    from core.bill_render_utils import return_row_label, return_total_label

    row = SimpleNamespace(**r) if isinstance(r, dict) else r
    kind = getattr(row, "kind", "")
    amount = f"-{wi._f(getattr(row, 'amount', 0)):.2f}"
    inner = sum(widths) + len(widths) - 1
    if kind == "return":
        return _row([_bold(_fit(return_row_label(row), inner, "c"))])
    if kind == "total":
        last = widths[-1]
        return _row([_bold(_fit(return_total_label(row), inner - last - 1, "r")),
                     _bold(_fit(amount, last, "r"))])
    expiry = getattr(row, "expiry", "")
    cells = {
        "sr": str(getattr(row, "sr", "") or ""),
        "name": str(getattr(row, "name", "") or "").upper(),
        "batch": getattr(row, "batch", ""),
        "exp": wi._exp(expiry) if expiry else "",
        "mrp": wi._mb(getattr(row, "mrp", 0)),
        "qty": wi._qty(getattr(row, "qty", 0)),
        "gross": amount,
    }
    return _row([_fit(cells.get(k, ""), w, a) for (k, _h, a, _w), w in zip(cols, widths)])


def _table(inv: dict, entries: list, cols: list[tuple[str, str, str, int]], cell_fn) -> list[str]:
    widths = _table_widths(cols)
    out = [_rule(widths),
           _bold(_row([_fit(h, w, "c" if a == "c" else a) for (_k, h, a, _w), w in zip(cols, widths)])),
           _rule(widths)]
    for kind, data in entries:
        if kind == "item":
            it, sr = data
            cells = cell_fn(it, sr)
            out.append(_row([_fit(cells.get(k, ""), w, a)
                             for (k, _h, a, _w), w in zip(cols, widths)]))
        else:
            out.append(_return_cells(data, cols, widths))
    blank = _row([" " * w for w in widths])
    out += [blank] * (ROWS_PER_PAGE - len(entries))
    out.append(_rule(widths))
    return out


def _chunks(inv: dict) -> list[list]:
    entries = wi._row_entries(inv)
    chunks = [entries[i:i + ROWS_PER_PAGE] for i in range(0, len(entries), ROWS_PER_PAGE)]
    return chunks or [[]]


def _paid_lines(inv: dict) -> list[str]:
    paid = []
    if wi._f(inv.get("amount_paid")) > 0.004:
        paid.append(f"Paid Rs {wi._m(inv.get('amount_paid'))}")
    for r in inv.get("receipts") or []:
        paid.append(f"Paid Rs {wi._m(r.get('amount'))} (Rcpt {_t(r.get('receipt_no'))})")
    return paid[:2]


def _unesc(lines: list[str]) -> list[str]:
    return [html.unescape(x) for x in lines]


# ── classic: SHOP | GST INVOICE | Buyer ───────────────────────────────────────

_C_HEAD = (55, 30, 47)          # + 4 bars = 136
_C_FOOT = (51, 38, 43)          # + 4 bars = 136
_C_FOOT_LINES = 13


def _classic_columns(intra: bool, supply: bool,
                     disc: bool = False) -> list[tuple[str, str, str, int]]:
    cols = [("sr", "S.", "r", 3), ("name", "PRODUCT NAME", "l", 0), ("mfg", "MFG.", "l", 8),
            ("pack", "PACK", "l", 6), ("hsn", "HSN", "c", 8), ("batch", "BATCH", "l", 10),
            ("exp", "EXP.", "c", 5), ("mrp", "MRP", "r", 8), ("qty", "QTY", "r", 5),
            ("free", "FREE", "r", 4), ("rate", "RATE", "r", 8)]
    if disc:    # the store's wholesale_disc_column setting (owner, 25 Dec 2026)
        cols.append(("disc", "DISC%", "r", 6))
    if supply:
        pass
    elif intra:
        cols += [("sgst", "SGST%", "r", 5), ("cgst", "CGST%", "r", 5)]
    else:
        cols += [("igst", "IGST%", "r", 6)]
    cols.append(("gross", "GROSS AMT.", "r", 10))
    return cols


def _classic_head(inv: dict, page: int, pages: int, wide: bool) -> list[str]:
    shop = inv.get("shop") or {}
    buyer = inv.get("buyer") or {}
    lw, mw, rw = _C_HEAD
    intra = bool(inv.get("intra_state", True))
    supply = bool(inv.get("bill_of_supply"))

    left = [_wide_name(shop.get("name") or "", lw, wide)]
    left += [x.upper() for x in _wrap(shop.get("address"), lw, 2)]
    if shop.get("phone"):
        left.append(f"Phone : {_t(shop.get('phone'))}")
    if shop.get("dl_numbers"):
        left.append(_bold(f"D.L. : {_t(shop.get('dl_numbers'))}"))
    if shop.get("gstin"):
        left.append(_bold(f"GSTIN : {_t(shop.get('gstin'))}"))

    title = wi.BILL_OF_SUPPLY_TITLE if supply else "GST INVOICE"
    mid = [_bold(_fit(title, mw, "c")), _fit(f"({_t(inv.get('pay_label') or 'CREDIT')})", mw, "c"), ""]
    meta = [("Invoice No.", inv.get("bill_no")), ("Date", wi._date(inv.get("bill_date")))]
    if inv.get("due_date") and str(inv.get("due_date"))[:10] != str(inv.get("bill_date"))[:10]:
        meta.append(("Due Date", wi._date(inv.get("due_date"))))
    if pages > 1:
        meta.append(("Page", f"{page} of {pages}"))
    mid += [" " + _fit(k, 11) + " : " + _bold(_t(v)) for k, v in meta]

    right = ["Buyer Name", _bold(f"M/s {_t(buyer.get('name') or '').upper()}")]
    right += [x.upper() for x in _wrap(buyer.get("address"), rw, 2)]
    right.append(f"PHONE NO. : {_t(buyer.get('phone'))}")
    right.append(_bold(f"D.L.No. : {_t(buyer.get('dl_numbers'))}"))
    right.append(_bold(f"Party GSTIN : {_t(buyer.get('gstin'))}"))
    if not intra:
        pos = inv.get("place_of_supply_name") or buyer.get("state_name") or ""
        code = inv.get("place_of_supply") or buyer.get("state_code") or ""
        if code:
            right.append(f"Place of Supply : {_t(pos)} ({_t(code)})")
    carry = [f"{label} : {_t(inv.get(key))}" for key, label in (
        ("transport", "Transport"), ("lr_no", "LR No."), ("eway_bill_no", "E-way Bill"))
        if str(inv.get(key) or "").strip()]
    if carry:
        right.append("  ".join(carry))

    rows = zip(_column(left, lw, _HEAD_LINES), _column(mid, mw, _HEAD_LINES),
               _column(right, rw, _HEAD_LINES))
    return [_rule([lw, mw, rw])] + [_row(list(r)) for r in rows]


def _classic_gst(inv: dict, w: int) -> list[str]:
    intra = bool(inv.get("intra_state", True))
    zero = {"taxable": 0.0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0}
    rates: dict[float, dict[str, float]] = {r: dict(zero) for r in wi._STANDARD_RATES}
    for it in inv.get("lines") or []:
        b = rates.setdefault(round(wi._f(it.get("gst_percent")), 2), dict(zero))
        for k in zero:
            b[k] = round(b[k] + wi._f(it.get(k)), 2)
    if intra:
        head = _fit("GST%", 6) + _fit("TAXABLE", 12, "r") + _fit("SGST", 10, "r") \
            + _fit("CGST", 10, "r") + _fit("TOTAL", 12, "r")
    else:
        head = _fit("GST%", 6) + _fit("TAXABLE", 14, "r") + _fit("IGST", 14, "r") \
            + _fit("TOTAL", 16, "r")
    out = [_bold(_fit(head, w))]
    for pct in sorted(rates):
        b = rates[pct]
        if intra:
            tax = b["sgst"] + b["cgst"]
            line = (_fit(f"{pct:.2f}", 6) + _fit(wi._mb(b["taxable"]), 12, "r")
                    + _fit(wi._mb(b["sgst"]), 10, "r") + _fit(wi._mb(b["cgst"]), 10, "r")
                    + _fit(wi._mb(b["taxable"] + tax), 12, "r"))
        else:
            tax = b["igst"]
            line = (_fit(f"{pct:.2f}", 6) + _fit(wi._mb(b["taxable"]), 14, "r")
                    + _fit(wi._mb(b["igst"]), 14, "r") + _fit(wi._mb(b["taxable"] + tax), 16, "r"))
        out.append(line)
    return out


def _classic_totals(inv: dict, w: int) -> list[str]:
    intra = bool(inv.get("intra_state", True))
    ret = wi._f(inv.get("returns_total"))
    sub, disc = wi._sub_and_discount(inv)
    bill_disc = inv.get("bill_discount")
    rows = [("SUB TOTAL", wi._m(sub)),
            (wi._pct_label(inv, "Discount", disc, sub), wi._mb(disc)),
            (wi._pct_label(inv, "Bill Disc", bill_disc, wi._f(sub) - wi._f(disc)),
             wi._mb(bill_disc))]
    if inv.get("bill_of_supply"):
        pass
    elif intra:
        rows += [("SGST Value", wi._mb(inv.get("sgst_total"))),
                 ("CGST Value", wi._mb(inv.get("cgst_total")))]
    else:
        rows += [("IGST Value", wi._mb(inv.get("igst_total")))]
    rows += [("CR/DR", wi._mb(inv.get("round_off"))),
             ("CR/DR NOTE", f"{-ret:.2f}" if ret else "0.00")]
    out = [_lr(k, v, w) for k, v in rows]
    out.append("-" * w)
    out.append(_bold(_lr("PARTY TOTAL", wi._m(inv.get("party_total", inv.get("grand_total"))), w)))
    out += _paid_lines(inv)
    return out


def _classic_foot(inv: dict, page: int, pages: int) -> list[str]:
    lw, mw, rw = _C_FOOT
    h = _C_FOOT_LINES
    shop = inv.get("shop") or {}
    name = _t(shop.get("name") or "").upper()
    if page == pages:
        supply = bool(inv.get("bill_of_supply"))
        if supply:
            left = [_bold(x) for x in _wrap(inv.get("supply_declaration"), lw, 3)]
        else:
            left = _classic_gst(inv, lw)
        left += [_bold(x) for x in _wrap(wi._words(inv), lw, 2)]
        left += _wrap(inv.get("declaration"), lw, max(0, h - len(left)))
        mid = [f"Total Item / Quantity : {int(inv.get('total_items') or 0)} / "
               f"{wi._qty(inv.get('total_qty')) or 0}", ""]
        bank = _unesc(wi._bank_lines(shop))
        if bank:
            mid += [_bold("BANK DETAILS")] + bank[:4]
        mid += ["", _bold(f"LEDGER BAL. : {wi._ledger(inv)}")]
        mid = mid[:h - 1]
        cust = "Sign of Customer" if inv.get("customer_sign", True) else ""
        mid += [""] * (h - 1 - len(mid)) + [cust]
        right = _classic_totals(inv, rw)[:h - 1]
        right += [""] * (h - 1 - len(right)) + [_bold(_fit(f"For {name}", rw, "r"))]
    else:
        left = [f"Page {page} of {pages}"]
        mid = ["Continued on next page ..."]
        right = []
    rows = zip(_column(left, lw, h), _column(mid, mw, h), _column(right, rw, h))
    return [_row(list(r)) for r in rows] + [_rule([lw, mw, rw])]


def _classic_page(inv: dict, entries: list, page: int, pages: int, wide: bool) -> list[str]:
    supply = bool(inv.get("bill_of_supply"))
    cols = _classic_columns(bool(inv.get("intra_state", True)), supply,
                            bool(inv.get("disc_column")))

    def cells(it, sr):
        return {k: html.unescape(v) for k, v in wi._line_cells(it, sr, supply).items()}

    return (_classic_head(inv, page, pages, wide) + _table(inv, entries, cols, cells)
            + _classic_foot(inv, page, pages))


# ── memo: SHOP | Details Of Receiver ... CREDIT MEMO / TAX INVOICE ────────────

_M_HEAD = (67, 66)              # + 3 bars = 136
_M_FOOT_LINES = 7
_M_DECL_LINES = 5


def _memo_columns(supply: bool) -> list[tuple[str, str, str, int]]:
    cols = [("mrp", "M.R.P.", "r", 8), ("qty", "Qty.", "r", 5), ("free", "Free", "r", 4),
            ("name", "Product", "l", 0), ("mfg", "Mfr", "l", 4), ("pack", "Pack", "l", 6),
            ("hsn", "HSN", "c", 8), ("exp", "Exp.", "c", 5), ("batch", "Batch", "l", 10),
            ("disc", "Disc.", "r", 5), ("rate", "RATE", "r", 8)]
    if not supply:
        cols.append(("gst", "GST%", "r", 5))
    cols.append(("gross", "Amount", "r", 10))
    return cols


def _memo_head(inv: dict, page: int, pages: int, wide: bool) -> list[str]:
    from bill_templates import wholesale_memo as wm

    shop = inv.get("shop") or {}
    buyer = inv.get("buyer") or {}
    lw, rw = _M_HEAD
    intra = bool(inv.get("intra_state", True))
    supply = bool(inv.get("bill_of_supply"))

    addr = " ".join(x for x in (_t(shop.get("address") or "").upper(),
                                f"Ph. {_t(shop.get('phone'))}" if shop.get("phone") else "") if x)
    left = [_wide_name(shop.get("name") or "", lw, wide)]
    left += [_bold(x) for x in _wrap(addr, lw, 2)]
    s_left = []
    if shop.get("state_name"):
        s_left.append(f"STATE : {_t(shop.get('state_name')).upper()}")
    if shop.get("gstin"):
        s_left.append(f"GSTIN : {_t(shop.get('gstin'))}")
    s_right = [_t(d) for d in wm._dl_lines(shop.get("dl_numbers"))]
    if shop.get("fssai"):
        s_right.append(f"FSSAI : {_t(shop.get('fssai'))}")
    left.append("")
    for i in range(max(len(s_left), len(s_right))):
        a = s_left[i] if i < len(s_left) else ""
        b = s_right[i] if i < len(s_right) else ""
        left.append(_fit(a, 35) + _fit(b, lw - 35))

    side_w = 24
    recv_w = rw - side_w - 1
    recv = [_bold("Details Of Receiver (Billed To)"),
            _bold(_t(buyer.get("name") or "").upper())]
    recv += [x.upper() for x in _wrap(buyer.get("address"), recv_w, 2)]
    if buyer.get("phone"):
        recv.append(f"Ph. {_t(buyer.get('phone'))}")
    if buyer.get("dl_numbers"):
        recv.append(f"D.L.No. {_t(buyer.get('dl_numbers'))}")
    if buyer.get("fssai"):
        recv.append(f"FSSAI. {_t(buyer.get('fssai'))}")
    recv.append(f"GSTIN : {_t(buyer.get('gstin'))}")
    state = buyer.get("state_name") or ""
    if state:
        recv.append(f"State : {_t(state).upper()}")
    if not intra:
        code = inv.get("place_of_supply") or buyer.get("state_code") or ""
        if code:
            pos = inv.get("place_of_supply_name") or state
            recv.append(f"Place of Supply : {_t(pos)} ({_t(code)})")
    carry = [f"{label} : {_t(inv.get(key))}" for key, label in (
        ("transport", "Transport"), ("lr_no", "LR No."), ("eway_bill_no", "E-way Bill"))
        if str(inv.get(key) or "").strip()]
    if carry:
        recv.append("  ".join(carry))

    memo = f"{_t(inv.get('pay_label') or 'CREDIT').upper()} MEMO"
    side = [_bold(_fit(memo, side_w, "r"))]
    meta = [("INV.NO.", inv.get("bill_no")),
            ("INV.DT.", wi._date(inv.get("bill_date")).replace("-", "/"))]
    if inv.get("due_date") and str(inv.get("due_date"))[:10] != str(inv.get("bill_date"))[:10]:
        meta.append(("DUE DT.", wi._date(inv.get("due_date")).replace("-", "/")))
    if pages > 1:
        meta.append(("PAGE", f"{page} of {pages}"))
    for k, v in meta:
        v = _t(v)
        side.append(_fit(f"{k} :", side_w - len(v)) + _bold(v) if len(v) < side_w - 9
                    else _fit(f"{k} : {v}", side_w))

    title = wi.BILL_OF_SUPPLY_TITLE if supply else "TAX INVOICE"
    h = _HEAD_LINES
    recv_col = _column(recv, recv_w, h - 1)
    side_col = _column(side, side_w, h - 1)
    right = [a + " " + b for a, b in zip(recv_col, side_col)]
    right.append(_bold(_fit(title, rw, "c")))
    rows = zip(_column(left, lw, h), right)
    return [_rule([lw, rw])] + [_row(list(r)) for r in rows]


def _memo_gst(inv: dict, w: int) -> list[str]:
    intra = bool(inv.get("intra_state", True))
    rates: dict[float, dict[str, float]] = {}
    for it in inv.get("lines") or []:
        b = rates.setdefault(round(wi._f(it.get("gst_percent")), 2),
                             {"gross": 0.0, "disc": 0.0, "taxable": 0.0,
                              "cgst": 0.0, "sgst": 0.0, "igst": 0.0})
        b["gross"] += wi._f(it.get("gross"))
        b["disc"] += wi._f(it.get("line_discount"))
        for k in ("taxable", "cgst", "sgst", "igst"):
            b[k] += wi._f(it.get(k))
    taxes = ("CGST", "SGST") if intra else ("IGST",)
    head = (_fit("GST%", 6) + _fit("Gross", 11, "r") + _fit("Disc", 10, "r")
            + _fit("Taxable", 11, "r") + "".join(_fit(t, 10, "r") for t in taxes))
    out = [_bold(_fit(head, w))]
    for pct in sorted(rates):
        b = rates[pct]
        vals = [b["cgst"], b["sgst"]] if intra else [b["igst"]]
        out.append(_fit(f"{pct:.2f}", 6) + _fit(wi._m(b["gross"]), 11, "r")
                   + _fit(wi._mb(b["disc"]) or "-", 10, "r") + _fit(wi._m(b["taxable"]), 11, "r")
                   + "".join(_fit(wi._m(v), 10, "r") for v in vals))
    return out


def _memo_totals(inv: dict, w: int) -> list[str]:
    supply = bool(inv.get("bill_of_supply"))
    gross, disc = wi._sub_and_discount(inv)
    rows: list[tuple[str, str]] = [("Gross :", wi._m(gross))]
    if abs(wi._f(disc)) >= 0.005:
        rows.append((wi._pct_label(inv, "Less Discount", disc, gross), wi._m(disc)))
    if abs(wi._f(inv.get("bill_discount"))) >= 0.005:
        rows.append((wi._pct_label(inv, "Less Bill Disc", inv.get("bill_discount"),
                                   wi._f(gross) - wi._f(disc)), wi._m(inv.get("bill_discount"))))
    if not supply:
        tax = (wi._f(inv.get("sgst_total")) + wi._f(inv.get("cgst_total"))
               + wi._f(inv.get("igst_total")))
        rows.append(("Add GST Amount", wi._m(tax)))
    if abs(wi._f(inv.get("round_off"))) >= 0.005:
        rows.append(("Round Off", wi._m(inv.get("round_off"))))
    ret = wi._f(inv.get("returns_total"))
    if ret:
        rows.append(("Less CR Note", wi._m(ret)))
    pad = 20
    out = [" " * pad + _lr(k, v, w - pad - 1) for k, v in rows]
    out += [" " * pad + p for p in _paid_lines(inv)]
    out.append(_bold(" " * pad + _lr("Net Amt R/O",
                                       wi._m(inv.get("party_total", inv.get("grand_total"))),
                                       w - pad - 1)))
    return out


def _memo_foot(inv: dict, page: int, pages: int) -> tuple[list[str], str]:
    """The footer box and the line under it (LEDGER BAL.)."""
    from bill_templates import wholesale_memo as wm

    lw, rw = _M_HEAD
    shop = inv.get("shop") or {}
    name = _t(shop.get("name") or "").upper()
    h = _M_FOOT_LINES
    last = page == pages
    if last:
        supply = bool(inv.get("bill_of_supply"))
        left = ([_bold(x) for x in _wrap(inv.get("supply_declaration"), lw, 3)] if supply
                else _memo_gst(inv, lw))
        left = left[:h - 2] + [_bold(x) for x in _wrap(wi._words(inv), lw, 2)]
        totals = _memo_totals(inv, rw)
        # Net Amt R/O is the last line and always printed; a long list loses a paid line.
        right = ([f"No of items {int(inv.get('total_items') or 0)} / "
                  f"{wi._qty(inv.get('total_qty')) or 0}"] + totals[:-1])[:h - 1] + totals[-1:]
        text = wm._declaration(inv)
        decl = _wrap(f"Declaration : {text}", lw, _M_DECL_LINES) if text else []
        if decl:
            decl[0] = _BOLD_ON + "Declaration" + _BOLD_OFF + decl[0][len("Declaration"):]
        sign = ([_bold(_fit(f"For {name}", rw, "r"))] + [""] * (_M_DECL_LINES - 2)
                + [_fit("Authorised signatory", rw, "r")])
        under = f"LEDGER BAL. : {wi._ledger(inv)}"
    else:
        left = [f"Page {page} of {pages}"]
        right = ["Continued on next page ..."]
        decl, sign, under = [], [], ""
    rows = [_row(list(r)) for r in zip(_column(left, lw, h), _column(right, rw, h))]
    rows.append(_rule([lw, rw]))
    rows += [_row(list(r)) for r in zip(_column(decl, lw, _M_DECL_LINES),
                                         _column(sign, rw, _M_DECL_LINES))]
    rows.append(_rule([lw, rw]))
    return rows, under


def _memo_page(inv: dict, entries: list, page: int, pages: int, wide: bool) -> tuple[list[str], str]:
    from bill_templates import wholesale_memo as wm

    supply = bool(inv.get("bill_of_supply"))
    cols = _memo_columns(supply)

    def cells(it, sr):
        return {k: html.unescape(v) for k, v in wm._cells(it, sr, supply).items()}

    foot, under = _memo_foot(inv, page, pages)
    return _memo_head(inv, page, pages, wide) + _table(inv, entries, cols, cells) + foot, under


# ── distributor: the fan-fold distributor bill (owner's sample, 20 Dec 2026) ────
#
#   D.L.NO.       SHOP NAME (bold)            phones      GSTIN : ...
#                 address, centred                        State Name & Code / STATE (27)
#                                                                          TAX INVOICE
#   ...................................................................................
#   To, PARTY      Details of Receiver (Billed to)                         CREDIT MEMO
#       address                                                     INV.NO.: SCB1
#                  D.L.NO. : ...                                    INV.DT.: 20/12/2026
#   ...................................................................................
#   HSN CODE GST % M.R.P. NAME OF PRODUCT  PACK MFG BATCH NO EXP.DT QTY FREE RATE AMOUNT
#   rows (Total B/f.. on a following page, Total C/f.. at the foot of a page that goes on)
#   CGST% SGST% Gross Discount Taxable CGST SGST | For SHOP | No of Items | Gross Amt.
#   ---------------------   Signature   ----------                CGST / SGST Amount
#   Amount of Tax subject to Reverse Charges : 0.00   R/o.   Net Amount :  total
#   Invoice Amount In Words / Declaration (small letters)
#
# No ruled box and no vertical bars: dotted lines and underlined headings, as the sample.
# 15 cpi, 120 across; the small lines 17 cpi, 136 across; lines 32/216 inch, a 6 inch page
# holds 40.

D_WIDTH = 120
D_SMALL_WIDTH = 136
D_PAGE_LINES = 40
D_SPACING_216 = 32
_UL_ON = "---UL---"
_UL_OFF = "---NOUL---"
_SMALL = "---SMALL---"
_D_HEAD_LINES = 11
_D_FOOT_LINES = 13
D_ROWS_PER_PAGE = D_PAGE_LINES - _D_HEAD_LINES - _D_FOOT_LINES     # 16

# (key, header, align, width); single spaces between, 120 in all.
_D_COLS = [("hsn", "HSN CODE", "l", 9), ("gst", "GST %", "r", 6), ("mrp", "M.R.P.", "r", 7),
           ("name", "NAME OF PRODUCT", "l", 32), ("pack", "PACK", "l", 7), ("mfg", "MFG", "l", 4),
           ("batch", "BATCH NO", "l", 10), ("exp", "EXP.DT", "l", 6), ("qty", "QTY", "r", 5),
           ("free", "FREE", "r", 4), ("rate", "RATE", "r", 9), ("gross", "AMOUNT", "r", 10)]


def _d_col_start(key: str) -> int:
    col = 0
    for k, _h, _a, w in _D_COLS:
        if k == key:
            return col
        col += w + 1
    return 0


def _wrapfmt(text: str, fmt: str) -> str:
    if not text.strip():
        return text
    if "u" in fmt:
        text = f"{_UL_ON}{text}{_UL_OFF}"
    if "b" in fmt:
        text = f"{_BOLD_ON}{text}{_BOLD_OFF}"
    return text


def _segs(*segs: tuple, width: int = D_WIDTH) -> str:
    """A line of text pieces at their columns: (column, text[, "b" bold / "u" underlined]).
    A piece that would overlap the one before moves right; nothing passes the width."""
    out = ""
    cur = 0
    for seg in sorted((s for s in segs if s and str(s[1] or "").strip()), key=lambda s: s[0]):
        col = max(int(seg[0]), cur)
        fmt = seg[2] if len(seg) > 2 else ""
        raw = str(seg[1])
        if _UL_ON in raw or _BOLD_ON in raw:
            # already formatted (a GST table row): placed whole, its marks not counted
            out += " " * (col - cur) + raw
            cur = col + len(raw.replace(_UL_ON, "").replace(_UL_OFF, "")
                            .replace(_BOLD_ON, "").replace(_BOLD_OFF, ""))
            continue
        text = _t(raw)[:max(0, width - col)]
        if not text:
            continue
        out += " " * (col - cur) + _wrapfmt(text, fmt)
        cur = col + len(text)
    return out


def _right(text: Any, end: int) -> tuple:
    """A piece that ends at column `end` (exclusive)."""
    text = _t(text)
    return (max(0, end - len(text)), text)


def _dots(width: int = D_WIDTH) -> str:
    return "." * width


def _d_head(inv: dict, page: int, pages: int) -> list[str]:
    shop = inv.get("shop") or {}
    buyer = inv.get("buyer") or {}
    supply = bool(inv.get("bill_of_supply"))
    W = D_WIDTH

    dls = [d.strip() for d in str(shop.get("dl_numbers") or "").split(",") if d.strip()]
    left = [f"D.L.NO. {_t(dls[0])}"] + [f"        {_t(d)}" for d in dls[1:]] if dls else []
    name = _t(shop.get("name") or "").upper()
    centre = [_wrap(name, 44, 1)[0] if name else ""] + [
        x.upper() for x in _wrap(shop.get("address"), 44, 3)]
    phones = [p.strip() for p in str(shop.get("phone") or "").replace("/", ",").split(",")
              if p.strip()]
    right = []
    if shop.get("gstin"):
        right.append(f"GSTIN : {_t(shop.get('gstin'))}")
    state = _t(shop.get("state_name") or "").upper()
    code = _t(shop.get("state") or shop.get("state_code") or "")
    if state:
        right += ["State Name & Code", f"{state} ({code})" if code else state]
    lines = []
    for n in range(4):
        segs = [(0, left[n] if n < len(left) else "")]
        if n < len(centre) and centre[n]:
            c = centre[n]
            segs.append((26 + max(0, (44 - len(c)) // 2), c, "b" if n == 0 else ""))
        if n < len(phones):
            segs.append((72, phones[n]))
        if n < 3 and n < len(right):
            segs.append((90, right[n]))
        if n == 3:
            title = wi.BILL_OF_SUPPLY_TITLE if supply else "TAX INVOICE"
            segs.append(_right(title, W) + ("b",))
        lines.append(_segs(*segs))
    lines.append(_dots())

    memo = f"{_t(inv.get('pay_label') or 'CREDIT').upper()} MEMO"
    b_addr = [x.upper() for x in _wrap(buyer.get("address"), 40, 2)]
    b_dl = _t(buyer.get("dl_numbers") or "")
    gstin = _t(buyer.get("gstin") or "")
    meta = [("INV.NO.:", _t(inv.get("bill_no")))]
    if inv.get("due_date") and str(inv.get("due_date"))[:10] != str(inv.get("bill_date"))[:10]:
        meta.append(("DUE DT.:", wi._date(inv.get("due_date")).replace("-", "/")))
    if pages > 1:
        meta.append(("PAGE :", f"{page} of {pages}"))
    meta = meta[:2]
    while len(meta) < 2:
        meta.append(("", ""))
    meta.append(("INV.DT.:", wi._date(inv.get("bill_date")).replace("-", "/")))

    def _meta(k, v):
        if not v:
            return None
        return (W - len(k) - 1 - len(v), f"{k} ", ""), (W - len(v), v, "b")

    rows = [
        [(0, "To, "), (4, _t(buyer.get("name") or "").upper(), "b"),
         (46, "Details of Receiver (Billed to)", "u"), _right(memo, W) + ("b",)],
        [(4, b_addr[0] if b_addr else "")],
        [(4, b_addr[1] if len(b_addr) > 1 else "")],
        [(4, f"GSTIN : {gstin}" if gstin else ""),
         (46, f"D.L.NO. : {b_dl}" if b_dl else "")],
    ]
    for n, (k, v) in enumerate(meta):
        pair = _meta(k, v)
        if pair:
            rows[n + 1] += list(pair)
    if not inv.get("intra_state", True):
        pos = _t(inv.get("place_of_supply_name") or buyer.get("state_name") or "")
        code = _t(inv.get("place_of_supply") or buyer.get("state_code") or "")
        if code and not b_addr[1:]:
            rows[2].append((4, f"Place of Supply : {pos} ({code})"))
    lines += [_segs(*r) for r in rows]
    lines.append(_dots())
    head = " ".join(_fit(h, w, a) for _k, h, a, w in _D_COLS)
    lines.append(_wrapfmt(head, "u"))
    return lines


def _d_cells(it: dict, sr: int) -> dict[str, str]:
    supply = False
    cells = {k: html.unescape(v) for k, v in wi._line_cells(it, sr, supply).items()}
    cells["gst"] = f"{wi._f(it.get('gst_percent')):.2f}"
    cells["mfg"] = cells.get("mfg", "")[:4]
    return cells


def _d_row(cells: dict) -> str:
    return " ".join(_fit(cells.get(k, ""), w, a) for k, _h, a, w in _D_COLS).rstrip()


def _d_entry_amount(kind: str, data: Any) -> float:
    if kind == "item":
        it, _sr = data
        g = it.get("gross")
        return wi._f(g if g is not None else wi._f(it.get("qty")) * wi._f(it.get("rate")))
    row = data if isinstance(data, dict) else vars(data)
    return -wi._f(row.get("amount")) if row.get("kind") not in ("return", "total") else 0.0


def _d_entry_line(inv: dict, kind: str, data: Any) -> str:
    from types import SimpleNamespace

    from core.bill_render_utils import return_row_label, return_total_label

    if kind == "item":
        it, sr = data
        cells = _d_cells(it, sr)
        if inv.get("bill_of_supply"):
            cells["gst"] = ""
            cells["rate"] = html.unescape(wi._line_cells(it, sr, True)["rate"])
            cells["gross"] = html.unescape(wi._line_cells(it, sr, True)["gross"])
        return _d_row(cells)
    row = SimpleNamespace(**data) if isinstance(data, dict) else data
    k = getattr(row, "kind", "")
    amount = f"-{wi._f(getattr(row, 'amount', 0)):.2f}"
    if k == "return":
        return _segs((_d_col_start("name"), return_row_label(row), "b"))
    if k == "total":
        return _segs(_right(return_total_label(row), _d_col_start("gross") - 1) + ("b",),
                     _right(amount, D_WIDTH) + ("b",))
    expiry = getattr(row, "expiry", "")
    return _d_row({"name": str(getattr(row, "name", "") or "").upper(),
                   "batch": getattr(row, "batch", ""),
                   "exp": wi._exp(expiry) if expiry else "",
                   "mrp": wi._mb(getattr(row, "mrp", 0)),
                   "qty": wi._qty(getattr(row, "qty", 0)), "gross": amount})


def _d_chunks(inv: dict) -> list[list]:
    """Pages of rows: a following page gives a row to "Total B/f..", a page that goes on
    gives its last row to "Total C/f..", so every page holds D_ROWS_PER_PAGE rows."""
    left = wi._row_entries(inv)
    chunks: list[list] = []
    while True:
        cap = D_ROWS_PER_PAGE - (1 if chunks else 0)
        if len(left) <= cap:
            chunks.append(left)
            return chunks
        chunks.append(left[:cap - 1])
        left = left[cap - 1:]


def _d_carry_line(label: str, amount: float) -> str:
    return _segs((_d_col_start("exp"), label), _right(f"{amount:.2f}", D_WIDTH), width=D_WIDTH)


def _d_gst_block(inv: dict) -> list[str]:
    """CGST% SGST% Gross Discount Taxable CGST SGST: a row for each rate on the bill."""
    intra = bool(inv.get("intra_state", True))
    rates: dict[float, dict[str, float]] = {}
    for it in inv.get("lines") or []:
        b = rates.setdefault(round(wi._f(it.get("gst_percent")), 2),
                             {"gross": 0.0, "disc": 0.0, "taxable": 0.0,
                              "cgst": 0.0, "sgst": 0.0, "igst": 0.0})
        b["gross"] += wi._f(it.get("gross"))
        b["disc"] += wi._f(it.get("line_discount"))
        for k in ("taxable", "cgst", "sgst", "igst"):
            b[k] += wi._f(it.get(k))
    if intra:
        head = (_fit("CGST%", 6) + _fit("SGST%", 6) + _fit("Gross", 10, "r")
                + _fit("Discount", 9, "r") + _fit("Taxable", 10, "r") + _fit("CGST", 8, "r")
                + _fit("SGST", 7, "r"))
    else:
        head = (_fit("IGST%", 6) + _fit("Gross", 12, "r") + _fit("Discount", 10, "r")
                + _fit("Taxable", 12, "r") + _fit("IGST", 10, "r"))
    out = [_wrapfmt(head, "u")]
    for pct in sorted(rates):
        b = rates[pct]
        if intra:
            out.append(_fit(f"{pct / 2:.2f}", 6) + _fit(f"{pct / 2:.2f}", 6)
                       + _fit(wi._m(b["gross"]), 10, "r") + _fit(wi._mb(b["disc"]) or "-", 9, "r")
                       + _fit(wi._m(b["taxable"]), 10, "r") + _fit(wi._m(b["cgst"]), 8, "r")
                       + _fit(wi._m(b["sgst"]), 7, "r"))
        else:
            out.append(_fit(f"{pct:.2f}", 6) + _fit(wi._m(b["gross"]), 12, "r")
                       + _fit(wi._mb(b["disc"]) or "-", 10, "r")
                       + _fit(wi._m(b["taxable"]), 12, "r") + _fit(wi._m(b["igst"]), 10, "r"))
    return out


def _d_totals(inv: dict) -> list[tuple[str, str]]:
    supply = bool(inv.get("bill_of_supply"))
    gross, disc = wi._sub_and_discount(inv)
    rows = [("Gross Amt.", wi._m(gross))]
    # The label sits at column 100 of 120 with the amount at the right, so the percent
    # takes a short form: "Disc 14.50%".
    short = "{label} {pct:.2f}%"
    if abs(wi._f(disc)) >= 0.005:
        rows.append((wi._pct_label(inv, "Less Disc.", disc, gross, short)
                     .replace("Less Disc. ", "Disc "), wi._m(disc)))
    if abs(wi._f(inv.get("bill_discount"))) >= 0.005:
        rows.append((wi._pct_label(inv, "Bill Disc.", inv.get("bill_discount"),
                                   wi._f(gross) - wi._f(disc), short)
                     .replace("Bill Disc. ", "B.Disc "), wi._m(inv.get("bill_discount"))))
    if not supply:
        if inv.get("intra_state", True):
            rows += [("CGST Amount", wi._m(inv.get("cgst_total"))),
                     ("SGST Amount", wi._m(inv.get("sgst_total")))]
        else:
            rows.append(("IGST Amount", wi._m(inv.get("igst_total"))))
    ret = wi._f(inv.get("returns_total"))
    if ret:
        rows.append(("Less CR Note", wi._m(ret)))
    return rows


def _d_words(inv: dict) -> str:
    text = str(inv.get("party_total_words") or inv.get("amount_in_words") or "").strip()
    return text[len("Rupees "):] if text.startswith("Rupees ") else text


def _d_foot(inv: dict, page: int, pages: int, copy_label: str) -> list[str]:
    W = D_WIDTH
    shop = inv.get("shop") or {}
    name = _t(shop.get("name") or "").upper()
    label = _t(copy_label).strip()
    out = [_segs((60, label, "b")) if label else ""]
    if page != pages:
        out.append(_segs(_right("Continued on next page ...", W)))
        return out + [""] * (_D_FOOT_LINES - len(out))
    supply = bool(inv.get("bill_of_supply"))
    gst = ([_t(x) for x in _wrap(inv.get("supply_declaration"), 56, 3)] if supply
           else _d_gst_block(inv))
    totals = _d_totals(inv)
    items = (f"No of Items {int(inv.get('total_items') or 0)}/ "
             f"{wi._qty(inv.get('total_qty')) or 0}")
    block = 6                     # the GST table / totals rows
    for n in range(block):
        segs = []
        if n < len(gst):
            segs.append((0, gst[n]))        # already formatted (underline kept)
        if n == 0:
            if len(f"For {name}") <= 21:
                segs.append((58, f"For {name}"))
            segs.append((80, items, "u"))
        if n < len(totals):
            k, v = totals[n]
            segs += [(100, k), _right(v, W)]
        line = _segs(*segs)
        out.append(line)
    for_shop = f"For {name}"
    if len(for_shop) <= 21:
        out.append(_segs((0, "-" * 48), (56, "Signature"), (98, "-" * 22)))
    else:   # a long name: in full at the right of the signature line
        out.append(_segs((0, "-" * 48), (52, "Signature"), _right(for_shop[:56], W)))
    out.append(_segs((0, "Amount of Tax subject to Reverse Charges : 0.00"),
                     (80, f"R/o. {wi._m(inv.get('round_off'))}"),
                     (96, "Net Amount :"),
                     _right(wi._m(inv.get("party_total", inv.get("grand_total"))), W) + ("bu",)))
    small = [f"Invoice Amount In Words :  {_d_words(inv)}"]
    decl = _t(inv.get("declaration") or "").strip()
    low = decl.lower()
    if low.startswith("declaration"):
        decl = decl[len("declaration"):].lstrip(" :-").strip()
    if decl:
        wrapped = textwrap.wrap(decl, D_SMALL_WIDTH - 16)[:3]
        small.append("Declaration : " + wrapped[0])
        small += ["              " + x for x in wrapped[1:]]
    out += [_SMALL + _fit(x, D_SMALL_WIDTH).rstrip() for x in small]
    out = out[:_D_FOOT_LINES]
    return out + [""] * (_D_FOOT_LINES - len(out))


def _distributor_pages(inv: dict, copy_label: str) -> list[str]:
    chunks = _d_chunks(inv)
    pages = []
    carried = 0.0
    for i, chunk in enumerate(chunks, 1):
        lines = _d_head(inv, i, len(chunks))
        if i > 1:
            lines.append(_d_carry_line("Total B/f..", carried))
        for kind, data in chunk:
            lines.append(_d_entry_line(inv, kind, data))
            carried = round(carried + _d_entry_amount(kind, data), 2)
        rows = len(chunk) + (1 if i > 1 else 0)
        if i < len(chunks):
            lines += [""] * (D_ROWS_PER_PAGE - 1 - rows)
            lines.append(_d_carry_line("Total C/f..", carried))
        else:
            lines += [""] * (D_ROWS_PER_PAGE - rows)
        lines += _d_foot(inv, i, len(chunks), copy_label)
        pages.append("\n".join(lines[:D_PAGE_LINES]))
    return pages


# ── pages ─────────────────────────────────────────────────────────────────────

def invoice_pages(inv: dict, *, style: str | None = None, copy_label: str = "",
                  wide: bool = True) -> list[str]:
    """One invoice as its pages of text: PAGE_LINES lines each, WIDTH characters across
    (bold and double-width marks not counted). ``wide`` puts the shop's name in double
    width -- the RAW printer only; the Windows-driver path prints it bold."""
    style = wi.invoice_style(style)
    if style == "distributor":
        return _distributor_pages(inv, copy_label)
    memo = style == "memo"
    chunks = _chunks(inv)
    pages: list[str] = []
    label = _t(copy_label).strip()
    for i, chunk in enumerate(chunks, 1):
        if memo:
            lines, under = _memo_page(inv, chunk, i, len(chunks), wide)
        else:
            lines, under = _classic_page(inv, chunk, i, len(chunks), wide), ""
        tail = _fit(under, WIDTH - len(label) - 1) + " " + label if label else _fit(under, WIDTH)
        lines.append(_bold(tail.rstrip()) if tail.strip() else "")
        lines += [""] * (PAGE_LINES - len(lines))
        pages.append("\n".join(lines[:PAGE_LINES]))
    return pages


def printed_width(line: str) -> int:
    """Characters a line takes on paper: marks free, double-width letters two each."""
    n = 0
    wide = False
    i = 0
    marks = (_BOLD_ON, _BOLD_OFF, _UL_ON, _UL_OFF, _SMALL)
    while i < len(line):
        if line.startswith(_WIDE_ON, i):
            wide, i = True, i + len(_WIDE_ON)
            continue
        if line.startswith(_WIDE_OFF, i):
            wide, i = False, i + len(_WIDE_OFF)
            continue
        mark = next((m for m in marks if line.startswith(m, i)), None)
        if mark:
            i += len(mark)
            continue
        n += 2 if wide else 1
        i += 1
    return n


# ── ESC/P ─────────────────────────────────────────────────────────────────────

def _encode(line: str) -> bytes:
    """Bold as double-strike (ESC G / ESC H): on a 9-pin printer emphasised (ESC E) cannot
    print condensed, and would push a bold line past the page's edge."""
    out = line.replace(_BOLD_ON, "\x1bG").replace(_BOLD_OFF, "\x1bH")
    out = out.replace(_WIDE_ON, "\x1bW\x01").replace(_WIDE_OFF, "\x1bW\x00")
    out = out.replace(_UL_ON, "\x1b-\x01").replace(_UL_OFF, "\x1b-\x00")
    if out.startswith(_SMALL):
        # a small line (17 cpi) in a 15 cpi page, then back to 15 cpi
        return b"\x1bP\x0f" + out[len(_SMALL):].encode("cp437", errors="replace") + b"\x12\x1bg"
    return out.encode("cp437", errors="replace")


def render_escp(pages: list[str], style: str | None = None) -> bytes:
    """The RAW job, a form feed after each page landing on the next page's top (the page's
    last line has no line feed, so the feed never skips a blank page).
    classic / memo: condensed draft, 1/8 inch lines, a 48-line page.
    distributor: 15 cpi draft (small lines 17 cpi), 32/216 inch lines, a 6 inch page."""
    out = bytearray()
    out += b"\x1b@"            # init
    out += b"\x1bx\x00"        # draft: one pass, fast
    if style == "distributor":
        out += b"\x1bg"        # 15 cpi: 120 across 8 inches
        out += bytes([0x1B, 0x33, D_SPACING_216])   # 32/216 inch lines
        out += b"\x1bC\x00\x06"                    # page length 6 inches
    else:
        out += b"\x1bP"            # 10 cpi base ...
        out += b"\x0f"             # ... condensed: 17.14 cpi, 136 across 8 inches
        out += b"\x1b0"            # 1/8 inch lines
        out += bytes([0x1B, 0x43, PAGE_LINES])  # page length in lines (after the spacing)
    out += b"\x1bO"            # no skip-over-perforation: every line of the page prints
    out += b"\x1bU\x00"
    for text in pages:
        lines = text.split("\n")
        for n, line in enumerate(lines):
            out += _encode(line)
            out += b"\r" if n == len(lines) - 1 else b"\r\n"
        out += b"\x0c"
    out += b"\x1bH\x1b-\x00\x12"  # double-strike, underline, condensed off
    return bytes(out)


def gdi_text(pages: list[str]) -> str:
    """The Windows-driver fallback's text: form feeds between pages, no double width."""
    marks = (_WIDE_ON, _WIDE_OFF, _UL_ON, _UL_OFF, _SMALL)

    def clean(p: str) -> str:
        for m in marks:
            p = p.replace(m, "")
        return p

    return "\f".join(clean(p) for p in pages)


def print_invoice(inv: dict, printer: str, *, copies: int = 1, copy_label: str = "",
                  style: str | None = None, settings: dict | None = None) -> None:
    """Print one wholesale invoice on the dot matrix printer: RAW ESC/P, the Windows
    driver's text when RAW is off or fails -- the retail bill's order
    (core/dot_matrix_print.print_dot_matrix_bill)."""
    from core.dot_matrix_print import DotMatrixPrintError, gdi_placement_for
    from core.printer_manager import PrinterError, PrinterManager

    def _log(msg: str, level: str = "INFO") -> None:
        try:
            from core.print_log import print_log
            print_log(msg, level=level)
        except Exception:
            pass

    copies = max(1, min(int(copies or 1), 10))
    style = wi.invoice_style(style)
    errors: list[str] = []
    gdi_first = PrinterManager.should_use_dot_matrix_gdi(printer)
    if not gdi_first:
        try:
            payload = render_escp(invoice_pages(inv, style=style, copy_label=copy_label), style)
            _log(f'wholesale dot_matrix RAW printer="{printer}" bill={inv.get("bill_no")} '
                 f'bytes={len(payload)} copies={copies}')
            PrinterManager.print_raw_escp(payload, printer, copies=copies)
            return
        except PrinterError as exc:
            errors.append(f"RAW ESC/P: {exc}")
            _log(f"wholesale RAW failed: {exc}", level="WARN")
    try:
        text = gdi_text(invoice_pages(inv, style=style, copy_label=copy_label, wide=False))
        _log(f'wholesale dot_matrix GDI printer="{printer}" bill={inv.get("bill_no")}')
        PrinterManager.print_text_gdi(
            text, printer, copies=copies, paper_size="A5", scale_pct=100.0,
            placement=gdi_placement_for(settings, "A5") or {},
        )
        return
    except PrinterError as exc:
        errors.append(f"GDI text: {exc}")
    if gdi_first:
        try:
            PrinterManager.print_raw_escp(
                render_escp(invoice_pages(inv, style=style, copy_label=copy_label), style),
                printer, copies=copies)
            return
        except PrinterError as exc:
            errors.append(f"RAW fallback: {exc}")
    raise DotMatrixPrintError("; ".join(errors))
