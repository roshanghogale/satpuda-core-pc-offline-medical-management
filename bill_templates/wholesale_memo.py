"""The wholesale invoice, "Tax invoice (memo)" style (owner, 31 Oct 2026): a second look for
the same invoice, picked in Settings > Sales Print Buttons on a wholesale store
(bill_print_settings "wholesale_invoice_style" = "memo"); bill_templates/wholesale_invoice.py
stays the default. Laid out like the distributor's invoice the owner sent:

    +-------------------------------+--------------------------------------+
    | SHOP NAME                     | Details Of Receiver (Billed To)      |
    | address, Ph.                  | PARTY NAME, address                  |
    | STATE        D.L. numbers     | D.L.No., GSTIN, State   CREDIT MEMO  |
    | GSTIN        FSSAI            |                  INV.NO. / INV.DT.   |
    |                               |  TAX INVOICE                         |
    +-----+----+----+-------+---+----+---+----+-----+-----+----+----+------+
    |M.R.P|Qty.|Free|Product|Mfr|Pack|HSN|Exp.|Batch|Disc.|RATE|GST%|Amount|
    +-------------------------------+--------------------------------------+
    | GST% Gross Disc Taxable CGST  | No of items N / qty    Gross         |
    | SGST, a row a rate on the bill|      Less Discount, Add GST Amount   |
    |                               |      Net Amt R/O                     |
    | Declaration                   |      For SHOP   Authorised signatory |
    +-------------------------------+--------------------------------------+
    LEDGER BAL. (under the box)

The figures are the classic invoice's, from the same ``invoice_context``: Amount is the
line's packs x rate (GROSS AMT.), Gross their sum, then the discounts, the GST, the round
off and any return to the party's total -- so both styles print the same money. A Bill of
Supply has no GST% column, no GST table and no GST row, its tax inside the rate and amount
(wholesale_invoice._line_cells). The pages, the A4 two-up sheet, the copy label and the
signature are the classic's own.
"""
from __future__ import annotations

from typing import Any

from core.bill_heading import BILL_OF_SUPPLY_TITLE
from bill_templates.wholesale_invoice import (
    _cls, _date, _e, _exp, _f, _line_cells, _m, _mb, _pct_label, _qty, _return_row,
    _row_entries, _signature, _sub_and_discount, _words,
)

STYLE_ID = "memo"

# Item-table rows one box holds (lines and Return rows alike).
ROWS_PER_PAGE = 16

_HEAD_MM = 31.0
_THEAD_MM = 5.0
_FOOT_MM = 40.0
_ROW_MM = 3.6


def _columns(supply: bool) -> list[tuple[str, str, str, str]]:
    cols = [
        ("mrp", "M.R.P.", "r", "6.6%"), ("qty", "Qty.", "r", "4.6%"),
        ("free", "Free", "r", "4.4%"), ("name", "Product", "l", ""),
        ("mfg", "Mfr", "l", "5.4%"), ("pack", "Pack", "l", "5.6%"),
        ("hsn", "HSN", "c", "7%"), ("exp", "Exp.", "c", "5.4%"),
        ("batch", "Batch", "l", "10%"), ("disc", "Disc.", "r", "5%"),
        ("rate", "RATE", "r", "6.6%"),
    ]
    if not supply:
        cols.append(("gst", "GST%", "r", "5.4%"))
    cols.append(("gross", "Amount", "r", "8.4%"))
    return cols


def _disc_pct(it: dict) -> str:
    """Disc. as the line's discount and scheme together, in percent of its gross."""
    from bill_templates.wholesale_invoice import _disc_pct as pct

    return pct(it, 1)


def _cells(it: dict, sr: int, supply: bool) -> dict[str, str]:
    cells = _line_cells(it, sr, supply)
    cells["mfg"] = cells["mfg"][:4]
    cells["disc"] = _disc_pct(it)
    cells["gst"] = f"{_f(it.get('gst_percent')):.2f}"
    return cells


def _items_table(inv: dict, entries: list) -> str:
    supply = bool(inv.get("bill_of_supply"))
    cols = _columns(supply)
    colgroup = "".join(f"<col style='width:{w}'>" if w else "<col>" for _k, _h, _a, w in cols)
    head = "".join(f"<th class='{_cls(k, a)}'>{_e(h)}</th>" for k, h, a, _w in cols)
    body = []
    for kind, data in entries:
        if kind == "item":
            it, sr = data
            cells = _cells(it, sr, supply)
            body.append("<tr class='r'>" + "".join(
                f"<td class='{_cls(k, a)}'>{cells.get(k, '')}</td>" for k, _h, a, _w in cols)
                + "</tr>")
        else:
            body.append(_return_row(data, cols))
    filler = "<tr class='filler'>" + "".join("<td></td>" for _ in cols) + "</tr>"
    return (f"<table class='m-items'><colgroup>{colgroup}</colgroup><thead><tr>{head}</tr>"
            f"</thead><tbody>{''.join(body)}{filler}</tbody></table>")


def _gst_table(inv: dict) -> str:
    """GST% | Gross | Disc | Taxable | CGST | SGST (IGST for another state): a row for each
    rate on the bill."""
    intra = bool(inv.get("intra_state", True))
    rates: dict[float, dict[str, float]] = {}
    for it in inv.get("lines") or []:
        b = rates.setdefault(round(_f(it.get("gst_percent")), 2),
                             {"gross": 0.0, "disc": 0.0, "taxable": 0.0,
                              "cgst": 0.0, "sgst": 0.0, "igst": 0.0})
        b["gross"] += _f(it.get("gross"))
        b["disc"] += _f(it.get("line_discount"))
        for k in ("taxable", "cgst", "sgst", "igst"):
            b[k] += _f(it.get(k))
    head = ("<th>GST%</th><th class='n'>Gross</th><th class='n'>Disc</th>"
            "<th class='n'>Taxable</th>"
            + ("<th class='n'>CGST</th><th class='n'>SGST</th>" if intra
               else "<th class='n'>IGST</th>"))
    body = []
    for pct in sorted(rates):
        b = rates[pct]
        taxes = (f"<td class='n'>{_m(b['cgst'])}</td><td class='n'>{_m(b['sgst'])}</td>"
                 if intra else f"<td class='n'>{_m(b['igst'])}</td>")
        body.append(f"<tr><td>{pct:.2f}</td><td class='n'>{_m(b['gross'])}</td>"
                    f"<td class='n'>{_mb(b['disc']) or '-'}</td>"
                    f"<td class='n'>{_m(b['taxable'])}</td>{taxes}</tr>")
    return (f"<table class='m-gst'><thead><tr>{head}</tr></thead>"
            f"<tbody>{''.join(body)}</tbody></table>")


def _totals(inv: dict) -> str:
    supply = bool(inv.get("bill_of_supply"))
    gross, disc = _sub_and_discount(inv)
    rows: list[tuple[str, str]] = [("Gross :", _m(gross))]
    if abs(_f(disc)) >= 0.005:
        rows.append((_pct_label(inv, "Less Discount", disc, gross), _m(disc)))
    if abs(_f(inv.get("bill_discount"))) >= 0.005:
        rows.append((_pct_label(inv, "Less Bill Disc", inv.get("bill_discount"),
                                _f(gross) - _f(disc)), _m(inv.get("bill_discount"))))
    if not supply:
        tax = _f(inv.get("sgst_total")) + _f(inv.get("cgst_total")) + _f(inv.get("igst_total"))
        rows.append(("Add GST Amount", _m(tax)))
    if abs(_f(inv.get("round_off"))) >= 0.005:
        rows.append(("Round Off", _m(inv.get("round_off"))))
    ret = _f(inv.get("returns_total"))
    if ret:
        rows.append(("Less CR Note", _m(ret)))
    body = "".join(f"<tr><td>{_e(k)}</td><td class='n'>{v}</td></tr>" for k, v in rows)
    paid = []
    if _f(inv.get("amount_paid")) > 0.004:
        paid.append(f"Paid Rs {_m(inv.get('amount_paid'))}")
    for r in inv.get("receipts") or []:
        paid.append(f"Paid Rs {_m(r.get('amount'))} (Rcpt {_e(r.get('receipt_no'))})")
    body += "".join(f"<tr class='paid'><td colspan='2'>{p}</td></tr>" for p in paid[:2])
    net = (f"<div class='m-net'><span>Net Amt R/O</span>"
           f"<b>{_m(inv.get('party_total', inv.get('grand_total')))}</b></div>")
    return f"<table class='m-tot'>{body}</table>{net}"


def _ledger(inv: dict) -> str:
    bal = _f(inv.get("ledger_balance"))
    return f"{abs(bal):.2f}" + (" Cr" if bal < -0.004 else "")


def _declaration(inv: dict) -> str:
    """The shop's declaration under its own "Declaration" heading: without the leading
    "Declaration :-" the text itself carries."""
    text = str(inv.get("declaration") or "").strip()
    low = text.lower()
    if low.startswith("declaration"):
        text = text[len("declaration"):].lstrip(" :-").strip()
    return text


def _dl_lines(text: Any) -> list[str]:
    return [p.strip() for p in str(text or "").split(",") if p.strip()]


def _box(inv: dict, entries: list, page: int, pages: int, copy_label: str) -> str:
    shop = inv.get("shop") or {}
    buyer = inv.get("buyer") or {}
    last = page == pages
    supply = bool(inv.get("bill_of_supply"))
    intra = bool(inv.get("intra_state", True))
    name = str(shop.get("name") or "")

    addr = " ".join(x for x in (str(shop.get("address") or "").upper(),
                                f"Ph. {shop.get('phone')}" if shop.get("phone") else "") if x)
    s_left = []
    if shop.get("state_name"):
        s_left.append(f"STATE : {_e(str(shop.get('state_name')).upper())}")
    if shop.get("gstin"):
        s_left.append(f"GSTIN : <b>{_e(shop.get('gstin'))}</b>")
    s_right = [_e(d) for d in _dl_lines(shop.get("dl_numbers"))]
    if shop.get("fssai"):
        s_right.append(f"FSSAI : {_e(shop.get('fssai'))}")
    left = (f"<div class='m-shop'>{_e(name.upper())}</div>"
            f"<div class='m-addr'>{_e(addr)}</div>"
            "<div class='m-two'>"
            f"<div>{''.join(f'<div>{x}</div>' for x in s_left)}</div>"
            f"<div>{''.join(f'<div>{x}</div>' for x in s_right)}</div></div>")

    r_lines = ["<div class='m-cap'>Details Of Receiver (Billed To)</div>",
               f"<div class='m-party'>{_e(str(buyer.get('name') or '').upper())}</div>"]
    if buyer.get("address"):
        r_lines.append(f"<div class='m-addr'>{_e(str(buyer.get('address')).upper())}</div>")
    if buyer.get("phone"):
        r_lines.append(f"<div>Ph. {_e(buyer.get('phone'))}</div>")
    if buyer.get("dl_numbers"):
        r_lines.append(f"<div>D.L.No. {_e(buyer.get('dl_numbers'))}</div>")
    if buyer.get("fssai"):
        r_lines.append(f"<div>FSSAI. {_e(buyer.get('fssai'))}</div>")
    r_lines.append(f"<div>GSTIN : <b>{_e(buyer.get('gstin'))}</b></div>")
    state = buyer.get("state_name") or ""
    if state:
        r_lines.append(f"<div>State : {_e(str(state).upper())}</div>")
    if not intra:
        code = inv.get("place_of_supply") or buyer.get("state_code") or ""
        if code:
            pos = inv.get("place_of_supply_name") or state
            r_lines.append(f"<div>Place of Supply : {_e(pos)} ({_e(code)})</div>")
    carry = [f"{label} : {_e(inv.get(key))}" for key, label in (
        ("transport", "Transport"), ("lr_no", "LR No."), ("eway_bill_no", "E-way Bill"))
        if str(inv.get(key) or "").strip()]
    if carry:
        r_lines.append(f"<div class='m-carry'>{'&nbsp;&nbsp;'.join(carry)}</div>")

    meta = [("INV.NO.", _e(inv.get("bill_no"))),
            ("INV.DT.", _e(_date(inv.get("bill_date")).replace("-", "/")))]
    if inv.get("due_date") and str(inv.get("due_date"))[:10] != str(inv.get("bill_date"))[:10]:
        meta.append(("DUE DT.", _e(_date(inv.get("due_date")).replace("-", "/"))))
    if pages > 1:
        meta.append(("PAGE", f"{page} of {pages}"))
    memo = f"{str(inv.get('pay_label') or 'CREDIT').upper()} MEMO"
    right_meta = (f"<div class='m-memo'>{_e(memo)}</div>" + "".join(
        f"<div class='m-meta'><span>{k} :</span><b>{v}</b></div>" for k, v in meta))
    title = BILL_OF_SUPPLY_TITLE if supply else "TAX INVOICE"

    if last:
        decl = str(inv.get("supply_declaration") or "")
        tax_block = (f"<div class='m-supply'>{_e(decl)}</div>" if decl else "") if supply \
            else _gst_table(inv)
        foot_left = f"{tax_block}<div class='m-words'>{_e(_words(inv))}</div>"
        foot_right = (f"<div class='m-count'>No of items <b>{int(inv.get('total_items') or 0)}</b>"
                      f" / <b>{_qty(inv.get('total_qty')) or 0}</b></div>{_totals(inv)}")
        ledger = f"<div class='m-ledger'>LEDGER BAL. : {_ledger(inv)}</div>"
    else:
        foot_left = f"<div class='m-cont'>Page {page} of {pages}</div>"
        foot_right = "<div class='m-cont'>Continued on next page ...</div>"
        ledger = ""
    label = f"<div class='copy-label'>{_e(copy_label)}</div>" if copy_label else ""
    sign = _signature(inv) if last else ""
    return f"""<div class="memo">
  <div class="m-head">
    <div class="m-h-left">{left}</div>
    <div class="m-h-right">
      <div class="m-recv">{''.join(r_lines)}</div>
      <div class="m-side">{right_meta}</div>
      <div class="m-title">{title}</div>
    </div>
  </div>
  <div class="m-body">{_items_table(inv, entries)}</div>
  <div class="m-foot">
    <div class="m-f-left">{foot_left}</div>
    <div class="m-f-right">{foot_right}</div>
    <div class="m-decl"><b>Declaration</b><div>{_e(_declaration(inv))}</div></div>
    <div class="m-sign">
      <div class="m-for">For {_e(name.upper())}</div>{sign}
      <div class="m-auth">Authorised signatory</div>
    </div>
  </div>
</div>{ledger}{label}"""


def invoice_boxes(inv: dict, copy_label: str = "") -> list[str]:
    """One invoice as its boxes (an A5 landscape each): ROWS_PER_PAGE rows a box."""
    entries = _row_entries(inv)
    chunks = [entries[i:i + ROWS_PER_PAGE] for i in range(0, len(entries), ROWS_PER_PAGE)]
    chunks = chunks or [[]]
    return [_box(inv, chunk, i, len(chunks), copy_label) for i, chunk in enumerate(chunks, 1)]


def css() -> str:
    """The memo box; the sheet, halves, cut line and copy label are the classic's."""
    return f"""
.memo {{ height: 100%; border: 0.3mm solid #000; display: flex; flex-direction: column;
         font-family: 'Courier New', Courier, monospace; font-size: 7.4pt; line-height: 1.16; }}
.m-head {{ height: {_HEAD_MM}mm; flex: 0 0 auto; display: grid;
           grid-template-columns: 51% 49%; border-bottom: 0.3mm solid #000; overflow: hidden; }}
.m-h-left {{ padding: 1.2mm 1.6mm; overflow: hidden; }}
.m-h-right {{ border-left: 0.3mm solid #000; padding: 1mm 1.6mm; position: relative;
              overflow: hidden; display: grid; grid-template-columns: 1fr auto;
              grid-template-rows: 1fr auto; column-gap: 2mm; }}
.m-shop {{ font-weight: 700; font-size: 12.5pt; line-height: 1.05; white-space: nowrap;
           overflow: hidden; margin-bottom: 0.6mm; }}
.m-addr {{ font-weight: 700; max-height: 2.4em; overflow: hidden; }}
.m-two {{ display: grid; grid-template-columns: 52% 48%; margin-top: 1mm; color: #222; }}
.m-two > div > div {{ white-space: nowrap; overflow: hidden; }}
.m-recv {{ grid-row: 1 / span 2; overflow: hidden; }}
.m-recv > div {{ white-space: nowrap; overflow: hidden; }}
.m-cap {{ font-weight: 700; }}
.m-party {{ font-weight: 700; font-size: 8.4pt; }}
.m-carry {{ font-size: 6.6pt; }}
.m-side {{ text-align: right; white-space: nowrap; }}
.m-memo {{ font-weight: 700; margin-bottom: 0.8mm; }}
.m-meta {{ display: flex; justify-content: space-between; gap: 2mm; }}
.m-title {{ position: absolute; left: 0; right: 0; bottom: 0.6mm; text-align: center;
            font-weight: 700; font-size: 13pt; letter-spacing: 0.5px; pointer-events: none; }}
.m-body {{ flex: 1 1 auto; min-height: 0; position: relative; }}
.m-items {{ position: absolute; top: 0; left: 0; width: 100%; height: 100%;
            border-collapse: collapse; table-layout: fixed; }}
.m-items th {{ height: {_THEAD_MM}mm; font-weight: 700; padding: 0 0.8mm;
               border-bottom: 0.3mm solid #000; border-right: 0.3mm solid #000;
               white-space: nowrap; overflow: hidden; }}
.m-items th.t, .m-items th.l {{ text-align: left; }}
.m-items th.n {{ text-align: right; }}
.m-items th.c {{ text-align: center; }}
.m-items td {{ border-right: 0.3mm solid #000; padding: 0 0.8mm; white-space: nowrap;
               overflow: hidden; text-overflow: clip; vertical-align: top; }}
.m-items th:last-child, .m-items td:last-child {{ border-right: 0; }}
.m-items tr.r td {{ height: {_ROW_MM}mm; line-height: {_ROW_MM}mm; }}
.m-items tr.filler td {{ height: 100%; }}
.m-items td.t {{ text-overflow: ellipsis; }}
.m-items td.n, .m-items td.rt {{ text-align: right; }}
.m-items td.c {{ text-align: center; }}
.m-items tr.ret-line td {{ font-style: italic; }}
.m-foot {{ height: {_FOOT_MM}mm; flex: 0 0 auto; display: grid; border-top: 0.3mm solid #000;
           grid-template-columns: 47% 53%; grid-template-rows: 1fr 13.5mm; }}
.m-f-left {{ margin: 0.8mm 1mm 0.8mm 0.8mm; border: 0.3mm solid #000; overflow: hidden; }}
.m-f-right {{ padding: 0.6mm 1.6mm 0; overflow: hidden; }}
.m-gst {{ width: 100%; border-collapse: collapse; font-size: 6.8pt; }}
.m-gst th {{ font-weight: 400; text-align: left; padding: 0.3mm 0.6mm;
             border-bottom: 0.3mm solid #000; }}
.m-gst td {{ padding: 0 0.6mm; height: 3mm; }}
.m-gst .n {{ text-align: right; }}
.m-supply {{ font-weight: 700; text-align: center; padding: 2mm 1.2mm; }}
.m-words {{ font-weight: 700; font-size: 6.8pt; padding: 0.6mm; }}
.m-count {{ margin-bottom: 0.6mm; }}
.m-tot {{ width: 100%; border-collapse: collapse; }}
.m-tot td {{ padding: 0 0.4mm; height: 3.1mm; white-space: nowrap; }}
.m-tot td:first-child {{ padding-left: 26%; }}
.m-tot td.n {{ text-align: right; }}
.m-tot tr.paid td {{ font-size: 6.4pt; text-align: right; padding-left: 0; }}
.m-net {{ display: flex; justify-content: space-between; align-items: baseline;
          margin-top: 0.8mm; padding-left: 26%; font-weight: 700; }}
.m-net b {{ font-size: 11.5pt; }}
.m-decl {{ margin: 0 1mm 0.8mm 0.8mm; border: 0.3mm solid #000; padding: 0.4mm 0.8mm;
           overflow: hidden; font-size: 5.8pt; line-height: 1.1; }}
.m-decl b {{ font-size: 7.4pt; }}
.m-sign {{ position: relative; text-align: right; padding: 0 1.6mm 0.8mm;
           display: flex; flex-direction: column; justify-content: space-between; }}
.m-for {{ font-weight: 700; font-size: 8pt; white-space: nowrap; overflow: hidden; }}
.m-auth {{ position: relative; z-index: 1; }}
.m-sign .sign-img {{ position: absolute; right: 18%; bottom: 1.6mm; height: 10mm;
                     max-width: 40mm; object-fit: contain; z-index: 2;
                     transform-origin: 50% 85%; }}
.m-ledger {{ position: absolute; left: 6mm; bottom: 0.6mm; font: 700 6.5pt 'Courier New',
             monospace; }}
.m-cont {{ padding: 2mm; font-style: italic; }}
"""
