"""
Style 1: GST Vertical Rotated Bill.

Matches the photographed pharmacy GST receipt: thick ruled box, 50/50 header,
dense medicine grid, one-line GST message, and fixed totals/signature block.
"""
from __future__ import annotations

from typing import Any, Dict

from core.bill_config import (
    A5_BILL_EXTRA_ROWS, BillContext, get_bill_body_padding, get_bill_content_scale,
)
from core import bill_heading
from core.bill_gst import gst_strip_figures
from core.bill_page_config import (
    get_classic_layout,
    print_toolbar_css,
    print_toolbar_html,
)
from core.bill_print_settings import load_bill_print_settings
from core.bill_render_utils import (
    esc, fmt_expiry_mm_yy, bill_due_display, return_row_label, return_total_label, total_due_display,
)


def _density_class(count: int, bonus: int = 0) -> str:
    # The new footer gives the table the rows it frees: the type shrinks that much later.
    count -= max(0, bonus)
    if count >= 18:
        return "density-max"
    if count >= 12:
        return "density-tight"
    if count >= 8:
        return "density-compact"
    return "density-normal"


def _nice_day_line(settings) -> str:
    return (settings.get("gst_day_line") or "HAVE A NICE DAY").strip() or "HAVE A NICE DAY"


def _is_tax_invoice(settings) -> bool:
    """The "legacy" template id: the classic layout titled TAX INVOICE."""
    return (settings.get("template") or "classic").lower() == "legacy"


def _show_gst_details(settings) -> bool:
    # A document titled Tax Invoice has to state its taxable value and tax. This used
    # to return False for the legacy template, so the Tax Invoice was the one bill with
    # no GST on it at all; it now follows "GST amount row" exactly like GST Invoice.
    return bool(settings.get("show_gst", True))


def _gst_shown(ctx, settings) -> bool:
    """GST is printed on this bill: the setting, a GST shop, and not a Bill of Supply
    (core/bill_heading.py -- a Bill of Supply states no tax at all)."""
    return bool(_show_gst_details(settings) and ctx.gst_enabled
                and not bill_heading.is_bill_of_supply(ctx, settings))


def _supply_declaration(ctx, settings) -> str:
    """A composition dealer's Bill of Supply declaration, "" on a carry-forward page and on
    any other bill."""
    if getattr(ctx, "is_continued", False):
        return ""
    return bill_heading.supply_declaration(ctx, settings).strip()


def _gst_calc_line(ctx, settings) -> str:
    """GST breakdown only (no 'have a nice day' suffix)."""
    if not _gst_shown(ctx, settings) or ctx.gst_amount <= 0:
        return ""

    # Taxable value and CGST/SGST after the bill discount -- see core.bill_gst.
    taxable, cgst, sgst = gst_strip_figures(ctx)
    rates = sorted({float(item.gst_percent or 0) for item in ctx.items if item.gst_percent})
    if len(rates) == 1 and rates[0] > 0:
        half_rate = rates[0] / 2
        return (
            f"GST {taxable:.2f}*{half_rate:g}+{half_rate:g}%="
            f"{sgst:.2f}SGST+{cgst:.2f}CGST"
        )
    return f"GST {taxable:.2f} = {sgst:.2f}SGST + {cgst:.2f}CGST"


def _gst_line(ctx, settings) -> str:
    nice = _nice_day_line(settings)
    calc = _gst_calc_line(ctx, settings)
    return f"{calc}, {nice}" if calc else nice


def _parse_layout_mm(value) -> float:
    try:
        return float(str(value or "").replace("mm", "").strip())
    except ValueError:
        return 12.0


def gross_total_to_show(ctx, settings) -> float:
    """The bill's total BEFORE the bill discount -- the sum of the Amount column -- when
    the shop asks for it ("Gross Total row", owner 17 Oct 2026). 0 when it is off, on a
    carry-forward page, or when it would only repeat the Total."""
    if not settings.get("show_gross_total", False) or getattr(ctx, "is_continued", False):
        return 0.0
    gross = float(getattr(ctx, "sub_total", 0) or 0)
    if gross <= 0 or abs(gross - float(ctx.grand_total or 0)) < 0.01:
        return 0.0
    return round(gross, 2)


def _gross_total_row(ctx, settings) -> str:
    gross = gross_total_to_show(ctx, settings)
    if not gross:
        return ""
    label = (settings.get("gross_total_label") or "Gross Total").strip()
    return f'<tr><td>{esc(label)}</td><td class="r">{gross:.2f}</td></tr>'


def _returns_total(ctx) -> float:
    """The Return total of this bill, 0 on a carry-forward page (it is on the last page)."""
    if getattr(ctx, "is_continued", False):
        return 0.0
    return round(float(getattr(ctx, "returns_total", 0) or 0), 2)


def returns_totals_figures(ctx) -> list[tuple[str, float]]:
    """("Return total", R) and ("Net to pay", Total - R) after the Total row, when returns
    were settled in this bill."""
    used = _returns_total(ctx)
    if used <= 0:
        return []
    return [("Return total", -used), ("Net to pay", round(float(ctx.grand_total or 0) - used, 2))]


def _sum_table_row_count(ctx, settings) -> int:
    rows = 1 if gross_total_to_show(ctx, settings) else 0
    if settings.get("show_discount", True) and float(getattr(ctx, "discount", 0) or 0) > 0:
        rows += 1
    if _gst_shown(ctx, settings) and float(ctx.gst_amount or 0) > 0:
        rows += 1
    if settings.get("show_total", True):
        rows += 1
    if _returns_total(ctx) > 0:
        rows += 2  # Return total, Net to pay
    if settings.get("show_customer_due", False):
        prev = float(getattr(ctx, "previous_due", 0) or 0)
        bill_due = _bill_due_display(ctx)
        total = _total_due_display(ctx)
        if prev > 0:
            rows += 1
        if bill_due > 0:
            rows += 1
        if total > 0:
            rows += 1
    return max(rows, 1)


def _bottom_row1_mm(ctx, settings, layout: dict, *, upright: bool = False) -> float:
    """Grow totals band when Prev/Bill/Total Due rows are shown."""
    base = _parse_layout_mm(layout.get("bottom_row1", "12mm"))
    rows = _sum_table_row_count(ctx, settings)
    if not upright:
        # The rotated copies' rows are as tall as their type: 9 pt (9.8 pt Total) with
        # 1 mm of padding, or the dense 7.4 / 8.2 pt from four rows on. The old flat
        # 3.1 mm a row was short of that, so on A4 the Total row ran out of its box.
        # The signature box under it gives way now, so ask for what the rows take.
        fs = _rotated_font_scale(settings, layout)
        pt_mm = 0.3528
        if rows >= 4:
            row_h, total_h = 7.4 * fs * pt_mm * 1.05 + 0.3, 8.2 * fs * pt_mm * 1.05 + 0.3
        else:
            row_h, total_h = 9.0 * fs * pt_mm + 1.0, 9.8 * fs * pt_mm + 1.0
        needed = (rows - 1) * row_h + total_h + 0.6
        return max(base, round(needed, 2))
    per_row = 3.0
    needed = rows * per_row + 1.4
    if rows >= 4:
        needed += 1.5
    return max(base, needed)


def _rotated_font_scale(settings, layout: dict) -> float:
    """The font scale render_classic_html uses for A5 landscape / A4 copies."""
    pct = float(settings.get("font_size_pct", 100) or 100)
    if str(layout.get("paper_size") or "").upper() == "A5":
        fs = max(0.75, min(1.1, pct / 100 * 0.92))
    else:
        fs = max(0.8, min(1.2, pct / 100))
    try:
        from core.bill_config import get_bill_content_scale

        fs *= float(get_bill_content_scale(settings) or 1.0)
    except Exception:
        pass
    return fs


def _medicine_columns(settings):
    cols = []
    mrp_hdr = (settings.get("medicine_mrp_header") or "MRP").strip()
    amt_hdr = (settings.get("medicine_amount_header") or "Amount").strip()
    if settings.get("show_sr_no", True):
        cols.append(("sr", "Sr.N", "c", "6%"))
    if settings.get("show_medicine_name", True):
        cols.append(("name", "Name of Medicine", "l", "37%"))
    if settings.get("show_batch", True):
        cols.append(("batch", "Batch no", "c", "15%"))
    if settings.get("show_expiry", True):
        cols.append(("expiry", "Exp", "c", "8%"))
    if settings.get("show_qty", True):
        cols.append(("qty", "QTY", "c", "7%"))
    if settings.get("show_mrp", True):
        cols.append(("mrp", mrp_hdr, "r", "13%"))
    if settings.get("show_line_amount", True):
        cols.append(("amount", amt_hdr, "r", "14%"))
    if not cols:
        cols = [("name", "Name of Medicine", "l", "100%")]
    return cols


def _item_rows(ctx, settings) -> str:
    cols = _medicine_columns(settings)
    rows = ""
    sr0 = int(getattr(ctx, "item_sr_offset", 0) or 0)
    for index, item in enumerate(ctx.items):
        mrp_val = float(item.rate or item.mrp or 0) if (
            (settings.get("medicine_mrp_header") or "").strip().upper() == "RATE"
        ) else float(item.mrp or item.rate or 0)
        cells = {
            "sr": str(sr0 + index + 1),
            "name": f"<b><i>{esc(item.name.upper())}</i></b>",
            "batch": f"<b><i>{esc(item.batch)}</i></b>",
            "expiry": f"<b><i>{esc(fmt_expiry_mm_yy(item.expiry) if item.expiry else '')}</i></b>",
            "qty": str(int(item.qty)) if float(item.qty or 0) == int(item.qty or 0) else str(item.qty),
            "mrp": f"<b><i>{mrp_val:.2f}</i></b>",
            "amount": f"{float(item.amount or 0):.2f}",
        }
        rows += "<tr>"
        for key, _label, align, _width in cols:
            cls = "med-name" if key == "name" else align
            rows += f'<td class="{cls}">{cells[key]}</td>'
        rows += "</tr>"
    rows += _return_rows(ctx, cols)
    rows += '<tr class="fill-row">'
    for _key, _label, align, _width in cols:
        rows += f'<td class="{align}"></td>'
    rows += "</tr>"
    return rows


def _return_rows(ctx, cols) -> str:
    """Returns settled in this bill, after the items (owner, 18 Oct 2026): a centred
    "Return SR1-7 17-10-2026" row across the table, the medicines that came back one per row
    like the items (batch, expiry, qty, MRP, minus amount), then the return's total. Not items:
    the GST and the Amount sums are the bill's own."""
    rows = ""
    keys = [key for key, _label, _align, _width in cols]
    before_amount = [k for k in keys if k != "amount"]
    for row in getattr(ctx, "returns", None) or []:
        amount = f"-{float(row.amount or 0):.2f}"
        if row.kind == "return":
            rows += (f'<tr class="ret-head"><td class="c ret-text" colspan="{len(keys) or 1}">'
                     f"<b>{esc(return_row_label(row))}</b></td></tr>")
            continue
        if row.kind == "total":
            span = len(before_amount) or 1
            rows += (f'<tr class="ret-total"><td class="r ret-text" colspan="{span}">'
                     f"<b>{esc(return_total_label(row))}</b></td>")
            if "amount" in keys:
                rows += f'<td class="r"><b>{amount}</b></td>'
            rows += "</tr>"
            continue
        qty = float(row.qty or 0)
        cells = {
            "sr": str(row.sr or ""),
            "name": f"<i>{esc(str(row.name or '').upper())}</i>",
            "batch": f"<i>{esc(row.batch)}</i>",
            "expiry": f"<i>{esc(fmt_expiry_mm_yy(row.expiry) if row.expiry else '')}</i>",
            "qty": str(int(qty)) if qty == int(qty) else f"{qty:g}",
            "mrp": f"<i>{float(row.mrp or 0):.2f}</i>" if float(row.mrp or 0) else "",
            "amount": amount,
        }
        if "name" not in keys:
            cells[keys[0]] = cells["name"]
        rows += '<tr class="ret-line">'
        for key, _label, align, _width in cols:
            cls = "med-name ret-text" if key == "name" else align
            rows += f'<td class="{cls}">{cells.get(key, "")}</td>'
        rows += "</tr>"
    return rows


def _medicine_table(ctx, settings) -> str:
    cols = _medicine_columns(settings)
    colgroup = "".join(f'<col style="width:{width}">' for _key, _label, _align, width in cols)
    header = "".join(
        f'<th class="{align}">{esc(label)}</th>' for _key, label, align, _width in cols
    )
    return f"""
      <table class="medicine-table">
        <colgroup>{colgroup}</colgroup>
        <thead><tr>{header}</tr></thead>
        <tbody>{_item_rows(ctx, settings)}</tbody>
      </table>"""


def _doctor_rows(ctx, settings) -> str:
    rows = ""
    if settings.get("show_doctor", True) and settings.get("show_doctor_name", True):
        rows += f"""
          <tr><td>Dr.NAME</td><td>:</td><td>{esc(ctx.doctor_name)}</td></tr>"""
    if settings.get("show_doctor", True) and settings.get("show_doctor_reg", True):
        rows += f"""
          <tr><td>Dr.Reg.</td><td>:</td><td>{esc(ctx.doctor_reg)}</td></tr>"""
    return rows


def _meta_rows(ctx, settings) -> str:
    rows = ""
    bill_no_label = (settings.get("meta_bill_no_label") or "BILL NO.").strip()
    party_label = (settings.get("meta_party_name_label") or "Pt.NAME").strip()
    party_addr_label = (settings.get("meta_party_address_label") or "Pt.ADD.").strip()
    date_label = (settings.get("meta_date_label") or "Date").strip()
    if settings.get("show_bill_no", True):
        rows += f"""
              <tr><td>{esc(bill_no_label)}</td><td>:</td><td>{esc(ctx.bill_no)}</td></tr>"""
    if settings.get("show_bill_date", True):
        bill_date = ctx.bill_date_landscape or ctx.bill_date
        rows += f"""
              <tr><td>{esc(date_label)}</td><td>:</td><td>{esc(bill_date)}</td></tr>"""
    if not settings.get("hide_party_meta"):
        ref = (getattr(ctx, "reference_line", None) or "").strip()
        if ref:
            rows += f"""
              <tr><td>Ref.</td><td>:</td><td>{esc(ref)}</td></tr>"""
        if settings.get("show_patient_name", True):
            rows += f"""
              <tr><td>{esc(party_label)}</td><td>:</td><td>{esc(ctx.cust_name)}</td></tr>"""
        if settings.get("show_patient_address", True):
            rows += f"""
              <tr><td>{esc(party_addr_label)}</td><td>:</td><td>{esc(ctx.cust_addr)}</td></tr>"""
        for label, value in getattr(ctx, "extra_meta_rows", None) or []:
            text = str(value or "").strip()
            if not text:
                continue
            rows += f"""
              <tr><td>{esc(str(label).strip())}</td><td>:</td><td>{esc(text)}</td></tr>"""
    rows += _doctor_rows(ctx, settings)
    return rows


def _terms(settings) -> str:
    return ""


def _sign_centred(settings) -> bool:
    """The signature box sits between the messages and the totals (owner, 18 Oct 2026);
    "right" keeps the old place under the totals."""
    return str(settings.get("signature_position") or "center").strip().lower() != "right"


def _shop_name_fit(name: str) -> str:
    """The shop's name sized to the signature box: an SVG whose text scales to the box's
    width, so a long name shrinks instead of being cut (owner, 18 Oct 2026). A long name
    of several words goes on two lines, split where the halves are most even."""
    name = " ".join(str(name or "").upper().split())
    if not name:
        return ""
    words = name.split(" ")
    lines = [name]
    if len(name) > 18 and len(words) > 1:
        best = None
        for i in range(1, len(words)):
            a, b = " ".join(words[:i]), " ".join(words[i:])
            score = max(len(a), len(b))
            if best is None or score < best[0]:
                best = (score, [a, b])
        lines = best[1]
    # Bold capitals (W, M, &) run up to ~0.75 em: the view box allows that and a margin,
    # and the box scales it to fit, so the widest name never touches the box's sides.
    width = max(len(s) for s in lines) * 7.6 + 8
    height = 12 * len(lines)
    texts = "".join(
        f'<text x="50%" y="{10 + 12 * i}" text-anchor="middle">{esc(s)}</text>'
        for i, s in enumerate(lines)
    )
    return (
        f'<svg class="sign-shop sign-shop-{len(lines)}" viewBox="0 0 {width:.0f} {height}" preserveAspectRatio="xMidYMax meet" '
        f'role="img" aria-label="{esc(name)}">{texts}</svg>'
    )


def _signature(ctx, settings) -> str:
    if not settings.get("show_signature", True):
        return ""
    sign_caption = (settings.get("signature_caption") or "SIGN OF Q.P.").strip()
    # In the middle the box is narrow: no "For SHOP" line. Its foot carries the shop's name,
    # sized to fit, in place of "SIGN OF Q.P.", and an uploaded signature covers the whole box
    # over it -- signed by hand on the shop's name (owner, 18 Oct 2026).
    centred = _sign_centred(settings)
    shop = esc(ctx.store_name.upper())
    sig_src = str(getattr(ctx, "signature_src", "") or "")
    signed = sig_src.startswith("data:image/") and settings.get("print_signature_image", True)
    if centred:
        img = ""
        if signed:
            # Each print its own small tilt, size and place: signed, not stamped (owner,
            # 18 Oct 2026). A test can pin it with settings["signature_look"].
            from core.bill_signature_look import natural_style

            look = settings.get("signature_look")
            style = look if isinstance(look, str) else natural_style()
            img = f'<img class="sign-img-cover" src="{sig_src}" alt="" style="{esc(style)}">'
        return f'<div class="sign-shop-box">{_shop_name_fit(ctx.store_name)}{img}</div>'
    # The old style: the uploaded signature sits in the gap left for a hand signature,
    # between "For SHOP" and the caption (owner, 17 Oct 2026).
    if signed:
        return f"""
        <div class="sign-stack">
        <div class="for-shop for-shop-signed">For {shop}</div>
        <div class="sign-img-wrap"><img class="sign-img" src="{sig_src}" alt=""></div>
        <div class="sign-label">{esc(sign_caption)}</div>
        </div>"""
    return f"""
        <div class="for-shop">For {shop}</div>
        <div class="sign-label">{esc(sign_caption)}</div>"""


def _has_upi_qr(ctx) -> bool:
    return bool(
        getattr(ctx, "show_upi_qr", False) and getattr(ctx, "upi_qr_src", "")
    )


def _nice_day_markup(settings) -> str:
    if not settings.get("show_gst_strip", True):
        return ""
    return f'<div class="nice-day-msg">{esc(_nice_day_line(settings))}</div>'


def _messages_col_markup(ctx, settings) -> str:
    """Two equal-height boxes: nice day on top, recovery wish below."""
    boxes = []
    if settings.get("show_gst_strip", True):
        boxes.append(
            f'<div class="msg-box">{esc(_nice_day_line(settings))}</div>'
        )
    if settings.get("show_recovery_wish", True):
        wish_text = (
            getattr(ctx, "recovery_wish_line", None)
            or settings.get("recovery_wish_line", "I WISH FOR YOUR SPEEDY RECOVERY.")
        )
        boxes.append(f'<div class="msg-box">{esc(wish_text)}</div>')
    return "".join(boxes)


def _wish_markup(ctx, settings) -> str:
    if not settings.get("show_recovery_wish", True):
        return ""
    wish_text = (
        getattr(ctx, "recovery_wish_line", None)
        or settings.get("recovery_wish_line", "I WISH FOR YOUR SPEEDY RECOVERY.")
    )
    return f'<div class="wish">{esc(wish_text)}</div>'


def _terms_zone_content(ctx, settings) -> str:
    return f"{_wish_markup(ctx, settings)}{_terms(settings)}"


def _upi_qr_block(ctx) -> str:
    if not _has_upi_qr(ctx):
        return ""
    amt = float(getattr(ctx, "upi_qr_amount", 0) or 0)
    return (
        f'<div class="upi-qr-wrap">'
        f'<img class="upi-qr" src="{ctx.upi_qr_src}" alt="UPI QR">'
        f'<div class="upi-amt">Scan &amp; Pay ₹{amt:.2f}</div>'
        f"</div>"
    )


def _bottom_zone_rows(ctx, settings, layout: dict, *, upright: bool = False) -> str:
    """Grid row sizes for the footer."""
    totals_h = _bottom_row1_mm(ctx, settings, layout, upright=upright)
    return f"{totals_h:.2f}mm 1fr"


def _footer_strip_text(ctx, settings) -> str:
    # A composition dealer's Bill of Supply prints its declaration where the GST was.
    declaration = _supply_declaration(ctx, settings)
    if declaration:
        return declaration
    custom = (
        getattr(ctx, "footer_strip_line", None)
        or settings.get("footer_strip_line")
        or ""
    ).strip()
    if custom:
        return custom
    return _gst_line(ctx, settings)


def _bottom_zone_markup(ctx, settings, layout: dict, *, upright: bool = False) -> str:
    continued = bool(getattr(ctx, "is_continued", False))
    strip_text = _footer_strip_text(ctx, settings) if not continued else ""
    gst_strip = (
        f'<div class="gst-strip">{esc(strip_text)}</div>'
        # The declaration prints even with the GST strip switched off: the law asks for it.
        if (settings.get("show_gst_strip", True) or _supply_declaration(ctx, settings)) and strip_text
        else '<div class="gst-strip"></div>'
    )
    show_disc = settings.get("show_discount", True)
    less_value = ctx.discount if (show_disc and ctx.discount > 0 and not continued) else 0.0
    disc_label = (settings.get("discount_label") or "DISC").strip()
    total_label = (settings.get("total_label") or "Total").strip()
    gst_total_row = (
        f'<tr><td>GST</td><td class="r">{ctx.gst_amount:.2f}</td></tr>'
        if _gst_shown(ctx, settings) and ctx.gst_amount > 0 and not continued
        else ""
    )
    totals_rows = "" if continued else _gross_total_row(ctx, settings)
    if less_value > 0:
        totals_rows += f'<tr><td>{esc(disc_label)}</td><td class="r">{less_value:.2f}</td></tr>'
    totals_rows += gst_total_row
    if settings.get("show_total", True):
        if continued:
            # Carry-forward page: page subtotal + Continued... (not full bill total).
            page_amt = float(getattr(ctx, "page_subtotal", 0) or 0)
            totals_rows += (
                f'<tr class="total"><td>Continued...</td>'
                f'<td class="r">{page_amt:.2f}</td></tr>'
            )
        else:
            totals_rows += (
                f'<tr class="total"><td>{esc(total_label)}</td><td class="r">{ctx.grand_total:.2f}</td></tr>'
            )
    for label, amount in returns_totals_figures(ctx):
        cls = ' class="total"' if label == "Net to pay" else ""
        totals_rows += f'<tr{cls}><td>{esc(label)}</td><td class="r">{amount:.2f}</td></tr>'
    if not continued:
        totals_rows += _due_totals_rows(ctx, settings)

    row_sizes = _bottom_zone_rows(ctx, settings, layout, upright=upright)
    sum_class = "sum-table sum-dense" if _sum_table_row_count(ctx, settings) >= 4 else "sum-table"
    upi = _has_upi_qr(ctx)
    zone_class = "bottom-zone bottom-zone-has-upi" if upi else "bottom-zone"
    if _sign_centred(settings) and settings.get("show_signature", True):
        return _one_row_footer(ctx, settings, layout, totals_rows, sum_class, upi, upright=upright)

    if upi:
        gst_only = _supply_declaration(ctx, settings) or _gst_calc_line(ctx, settings)
        gst_row = (
            f'<div class="gst-strip gst-strip-gst-only">{esc(gst_only)}</div>'
            if gst_only
            else ""
        )
        panel_class = "footer-left-panel"
        if not gst_only:
            panel_class += " footer-left-full"
        return f"""
      <div class="{zone_class}" style="grid-template-rows: {row_sizes};">
        {gst_row}
        <div class="totals-cell">
          <table class="{sum_class}">
            {totals_rows}
          </table>
        </div>
        <div class="{panel_class}">
          <div class="messages-col">{_messages_col_markup(ctx, settings)}</div>
          <div class="upi-qr-cell">{_upi_qr_block(ctx)}</div>
        </div>
        <div class="signature-cell">{_signature(ctx, settings)}</div>
      </div>"""

    return f"""
      <div class="{zone_class}" style="grid-template-rows: {row_sizes};">
        {gst_strip}
        <div class="totals-cell">
          <table class="{sum_class}">
            {totals_rows}
          </table>
        </div>
        <div class="terms-cell">
          {_terms_zone_content(ctx, settings)}
        </div>
        <div class="signature-cell">{_signature(ctx, settings)}</div>
      </div>"""


def _gst_detail_line(ctx, settings) -> str:
    """The GST working for the new footer: "Taxable 35.71 | SGST 6% 2.14 | CGST 6% 2.15"."""
    if not _gst_shown(ctx, settings) or ctx.gst_amount <= 0:
        return ""
    taxable, cgst, sgst = gst_strip_figures(ctx)
    rates = sorted({float(item.gst_percent or 0) for item in ctx.items if item.gst_percent})
    if len(rates) == 1 and rates[0] > 0:
        half = f"{rates[0] / 2:g}%"
        return f"Taxable {taxable:.2f} | SGST {half} {sgst:.2f} | CGST {half} {cgst:.2f}"
    return f"Taxable {taxable:.2f} | SGST {sgst:.2f} | CGST {cgst:.2f}"


def one_row_footer_mm(ctx, settings, layout: dict, *, upright: bool = False) -> float:
    """Height of the new footer: what the totals need, at least room for a signature
    (and the UPI code when there is one). The rest of the old footer goes to the table."""
    need = _bottom_row1_mm(ctx, settings, layout, upright=upright)
    need = max(need, 12.0 if upright else 11.0)
    if _has_upi_qr(ctx):
        need = max(need, 21.0)
    return round(need, 2)


def _one_row_footer(ctx, settings, layout, totals_rows, sum_class, upi, *, upright=False) -> str:
    """The new footer (owner, 18 Oct 2026): ONE row -- the GST working with HAVE A NICE DAY
    under it | the signature box | the totals. No empty second row: that height is given
    to the medicine table, which is why the signature moved to the middle."""
    continued = bool(getattr(ctx, "is_continued", False))
    msgs = []
    # A composition dealer's Bill of Supply: its declaration where the GST working was.
    declaration = _supply_declaration(ctx, settings)
    if declaration:
        msgs.append(f'<div class="ft-gst ft-supply">{esc(declaration)}</div>')
    if not continued and settings.get("show_gst_strip", True):
        custom = (getattr(ctx, "footer_strip_line", None) or settings.get("footer_strip_line") or "").strip()
        if custom:
            msgs.append(f'<div class="ft-nice">{esc(custom)}</div>')
        else:
            gst = _gst_detail_line(ctx, settings)
            if gst:
                msgs.append(f'<div class="ft-gst"><b>GST</b> {esc(gst)}</div>')
            msgs.append(f'<div class="ft-nice">{esc(_nice_day_line(settings))}</div>')
    if not continued:
        wish = _wish_markup(ctx, settings)
        if wish:
            msgs.append(wish)
    left = f'<div class="ft-msgs">{"".join(msgs)}</div>'
    if upi:
        left = f'<div class="ft-msgs-upi">{left}<div class="upi-qr-cell">{_upi_qr_block(ctx)}</div></div>'
    height = one_row_footer_mm(ctx, settings, layout, upright=upright)
    return f"""
      <div class="bottom-zone bottom-zone-one-row" style="height: {height:.2f}mm;">
        <div class="ft-left">{left}</div>
        <div class="signature-cell">{_signature(ctx, settings)}</div>
        <div class="totals-cell">
          <table class="{sum_class}">
            {totals_rows}
          </table>
        </div>
      </div>"""


def _profile_lines(ctx, settings) -> str:
    fssai = getattr(ctx, "fssai", "")
    lines = []
    if settings.get("show_store_address", True) and ctx.address:
        lines.append(f"<div>{esc(ctx.address)}</div>")
    if settings.get("show_store_email", True) and ctx.email:
        lines.append(f"<div>E-Mail : {esc(ctx.email)}</div>")
    if settings.get("show_store_phone", True) and ctx.phone:
        lines.append(f"<div>Phone : {esc(ctx.phone)}</div>")
    if settings.get("show_store_gstin", True) and ctx.gstin:
        lines.append(f"<div>GSTIN : {esc(ctx.gstin)}</div>")
    if settings.get("show_store_dl", True) and ctx.dl_no:
        lines.append(f"<div>DL.No. : {esc(ctx.dl_no)}</div>")
    # Both the Bill Fields tick AND the shop's own "Print FSSAI on sale bills"
    # profile setting, which had no reader at all before.
    if (
        settings.get("show_store_fssai", True)
        and getattr(ctx, "show_fssai_on_bill", False)
        and fssai
    ):
        lines.append(f"<div>FSSAI : {esc(fssai)}</div>")
    return "".join(lines)


def _left_panel_extra(ctx, settings) -> str:
    """Supplier / return details under the pharmacy block (left column)."""
    if not settings.get("show_party_on_left_panel"):
        return ""
    rows = getattr(ctx, "left_panel_lines", None) or []
    parts = []
    for label, value in rows:
        text = str(value or "").strip()
        if not text:
            continue
        parts.append(
            f'<div class="shop-party-line">'
            f'<span class="shop-party-lbl">{esc(str(label).strip())}</span> '
            f'{esc(text)}</div>'
        )
    if not parts:
        return ""
    return f'<div class="shop-party-block">{"".join(parts)}</div>'


def _compact_supplier_bottom(ctx, settings, layout: dict, *, upright: bool = False) -> str:
    """Minimal footer for A6 supplier return/reorder — totals only."""
    total_label = (settings.get("total_label") or "Total").strip()
    disc_label = (settings.get("discount_label") or "DISC").strip()
    rows = _gross_total_row(ctx, settings)
    if float(ctx.discount or 0) > 0 and settings.get("show_discount", True):
        rows += f'<tr><td>{esc(disc_label)}</td><td class="r">{ctx.discount:.2f}</td></tr>'
    rows += (
        f'<tr class="total"><td>{esc(total_label)}</td>'
        f'<td class="r">{ctx.grand_total:.2f}</td></tr>'
    )
    note = (
        getattr(ctx, "footer_strip_line", None)
        or settings.get("footer_strip_line")
        or ""
    ).strip()
    note_html = f'<div class="compact-note">{esc(note)}</div>' if note else ""
    return f"""
      <div class="bottom-zone bottom-zone-compact">
        {note_html}
        <div class="totals-cell totals-cell-full">
          <table class="sum-table">{rows}</table>
        </div>
      </div>"""


def _bill_due_display(ctx) -> float:
    return bill_due_display(ctx)


def _total_due_display(ctx) -> float:
    return total_due_display(ctx)


def _due_totals_rows(ctx, settings) -> str:
    """Customer due lines on printed bill (optional setting)."""
    if not settings.get("show_customer_due", False):
        return ""
    rows = ""
    prev = float(getattr(ctx, "previous_due", 0) or 0)
    bill_due = _bill_due_display(ctx)
    total = _total_due_display(ctx)
    if total <= 0 and prev <= 0 and bill_due <= 0:
        return ""
    if prev > 0:
        rows += f'<tr><td>Prev Due</td><td class="r">{prev:.2f}</td></tr>'
    if bill_due > 0:
        rows += f'<tr><td>Bill Due</td><td class="r">{bill_due:.2f}</td></tr>'
    show_total = total > 0 and (prev > 0 or abs(total - bill_due) > 0.01)
    if show_total:
        rows += f'<tr><td>Total Due</td><td class="r">{total:.2f}</td></tr>'
    return rows


def _logo_markup(ctx, settings) -> str:
    if not getattr(ctx, "logo_src", ""):
        return ""
    parts = []
    if settings.get("show_logo_top_right", False):
        parts.append(f'<img class="bill-logo-tr" src="{ctx.logo_src}" alt="">')
    if settings.get("show_logo_center_watermark", False):
        opacity = max(5, min(80, int(settings.get("logo_watermark_opacity", 15) or 15))) / 100.0
        parts.append(
            f'<img class="bill-logo-wm" src="{ctx.logo_src}" alt="" '
            f'style="opacity:{opacity:.2f};">'
        )
    if not parts:
        return ""
    return f'<div class="bill-logo-layer">{"".join(parts)}</div>'


def _bill_copy(ctx, copy_label: str, settings, *, upright: bool = False, layout: dict | None = None) -> str:
    blessing = getattr(ctx, "blessing_line", None) or settings.get(
        "blessing_line", "SHREE GANESHAY NAMAH"
    )
    copy_id_html = f'<div class="copy-id">{esc(copy_label)}</div>' if copy_label else ""
    doc_title = (getattr(ctx, "document_title", None) or settings.get("document_title") or "").strip()
    if doc_title:
        inv_title = doc_title
    elif bill_heading.is_bill_of_supply(ctx, settings):
        inv_title = bill_heading.BILL_OF_SUPPLY_TITLE
    else:
        inv_title = "TAX INVOICE" if _is_tax_invoice(settings) else "GST INVOICE"
    store_name_html = (
        f'<div class="shop-name">{esc(ctx.store_name.upper())}</div>'
        if settings.get("show_store_name", True)
        else ""
    )
    logo_html = _logo_markup(ctx, settings)
    inv_class = "upright-invoice" if upright else "rotated-invoice"
    if _sign_centred(settings) and settings.get("show_signature", True) and not settings.get("compact_supplier_footer"):
        inv_class += " footer-one-row"
    layout = layout or {}
    if settings.get("compact_supplier_footer"):
        bottom_zone = _compact_supplier_bottom(ctx, settings, layout, upright=upright)
    else:
        bottom_zone = _bottom_zone_markup(ctx, settings, layout, upright=upright)

    hide_blessing = settings.get("hide_blessing") or settings.get("compact_supplier_footer")
    blessing_html = (
        f'<div class="inv-blessing">{esc(blessing)}</div>'
        if settings.get("show_blessing", True) and not hide_blessing
        else ""
    )

    shell_extra = " copy-shell-supplier" if settings.get("supplier_doc_compact") else ""
    # Print All's "Customer copy" / "Store copy" (owner, 17 Oct 2026): printed just under
    # the bill's bottom border, outside it. The frame is the invoice's own box and turns
    # with it, so "under" stays under the bill on rotated A4/A5 copies too.
    copy_tag = str(settings.get("copy_footer_label") or "").strip()
    copy_tag_html = (
        f'<div class="copy-tag-frame{"" if upright else " copy-tag-rotated"}">'
        f'<div class="copy-tag">{esc(copy_tag)}</div></div>'
        if copy_tag
        else ""
    )
    if copy_tag:
        shell_extra += " has-copy-tag"
    return f"""
  <section class="copy-shell{shell_extra}">
    {copy_id_html}
    <div class="{inv_class}">
      {logo_html}
      <div class="top-grid">
        <div class="shop-panel">
          {store_name_html}
          {_profile_lines(ctx, settings)}
          {_left_panel_extra(ctx, settings)}
        </div>
        <div class="invoice-panel">
          {blessing_html}
          <div class="inv-title">{inv_title}</div>
          <table class="meta-table">
            <tbody>{_meta_rows(ctx, settings)}
            </tbody>
          </table>
        </div>
      </div>

      <div class="table-zone">{_medicine_table(ctx, settings)}</div>

      {bottom_zone}
    </div>
    {copy_tag_html}
  </section>"""


def _separator() -> str:
    return """
  <div class="cut-separator" aria-hidden="true">
    <div class="cut-copy">
      <span class="scissors scissors-top">&#9986;</span>
      <span class="cut-text">CUT HERE</span>
      <span class="scissors scissors-bottom">&#9986;</span>
    </div>
  </div>"""


def _build_pdf_save_body(ctx, settings, pdf_layout: str, layout: dict) -> str:
    """A5 portrait / A6 landscape PDF: upright copies (no 90° rotation)."""
    one = _bill_copy(ctx, "", settings, upright=True, layout=layout)
    layout_key = (pdf_layout or "two_copies").lower()
    if layout_key == "one_a6_landscape":
        return f'<div class="bill-band band-a5p-bottom band-a6-full">{one}</div>'
    if layout_key == "one_top":
        return (
            f'<div class="bill-band band-a5p-half band-a5p-top-copy">{one}</div>'
            f'<div class="band-a5p-spacer" aria-hidden="true"></div>'
        )
    if layout_key != "one_bottom":
        return (
            f'<div class="bill-band band-a5p-half band-a5p-top-copy">{one}</div>'
            f'<div class="bill-band band-a5p-half band-a5p-bottom-copy">{one}</div>'
        )
    return (
        f'<div class="band-a5p-spacer" aria-hidden="true"></div>'
        f'<div class="bill-band band-a5p-half band-a5p-bottom">{one}</div>'
    )


def _build_classic_body_content(ctx, settings, paper: str, copies: int, layout: dict) -> str:
    """Lay out GST invoice copies for cut-friendly printing."""
    paper = (paper or "A5").upper()
    copies = max(1, int(copies or 1))
    if paper == "A5":
        copies = max(1, min(2, copies))
    else:
        copies = max(1, min(4, copies))

    one = _bill_copy(ctx, "", settings, layout=layout)

    def pair():
        return one + _separator() + one

    if paper == "A5":
        if copies == 1:
            pos = str(settings.get("a5_single_copy_position") or "bottom").strip().lower()
            if pos == "top":
                return f'<div class="bill-band band-a5 band-a5-top">{one}</div>'
            return f'<div class="bill-band band-a5 band-one">{one}</div>'
        return f'<div class="bill-band band-a5">{pair()}</div>'

    # A4 portrait — each band = one A5-landscape row (148mm tall), cut horizontally between bands
    if copies == 1:
        pos = str(settings.get("a4_single_copy_position") or "bottom").strip().lower()
        if pos == "top":
            return f'<div class="bill-band band-a4 band-a4-top">{one}</div>'
        return f'<div class="bill-band band-a4">{one}</div>'
    if copies == 2:
        two_layout = str(settings.get("a4_two_copy_layout") or "side_by_side").strip().lower()
        if two_layout in ("top_bottom", "stacked"):
            return (
                f'<div class="bill-band band-a4 band-single">{one}</div>'
                f'<div class="band-cut-h"></div>'
                f'<div class="bill-band band-a4 band-single">{one}</div>'
            )
        return f'<div class="bill-band band-a4">{pair()}</div>'
    if copies == 3:
        return (
            f'<div class="bill-band band-a4">{pair()}</div>'
            f'<div class="band-cut-h"></div>'
            f'<div class="bill-band band-a4 band-single">{one}</div>'
        )
    return (
        f'<div class="bill-band band-a4">{pair()}</div>'
        f'<div class="band-cut-h"></div>'
        f'<div class="bill-band band-a4">{pair()}</div>'
    )


def _scale_layout_mm(layout: dict, scale: float) -> dict:
    """Shrink invoice box dimensions only — never the paper page size."""
    if abs(scale - 1.0) < 0.001:
        return layout
    invoice_keys = frozenset({
        "inv_w", "inv_h", "top_h", "shop_col", "table_h", "meta_lbl",
        "bottom_row1", "totals_col", "cut_sep", "for_shop_mb", "th_h", "body_pad",
    })
    out = dict(layout)
    for key in invoice_keys:
        val = out.get(key)
        if val is None:
            continue
        s = str(val).strip()
        if not s.endswith("mm"):
            continue
        try:
            out[key] = f"{float(s[:-2]) * scale:.2f}mm"
        except ValueError:
            pass
    return out


def _zoom_css(layout: dict) -> str:
    """The A5 bill is the A6 bill drawn on a smaller page and zoomed to fill the paper
    (core/bill_page_config.A5_BILL_ZOOM); every other bill: nothing."""
    zoom = layout.get("zoom")
    if not zoom:
        return ""
    return f"\n  html {{ zoom: {float(zoom):g}; }}"


def _a5_bill_note(layout: dict, count: int = 0) -> str:
    key = layout.get("a5_bill")
    if count:
        return (f"{count} different A5 bills on A4 portrait" if key == "a5_bill_two"
                else "1 A5 bill on A5 landscape")
    return {
        "a5_bill_one": "1 A5 bill on A5 landscape — full page",
        "a5_bill_two": "2 A5 bills on A4 portrait — cut centre",
        "a5_bill_top": "1 A5 bill on A4 portrait — top half",
    }.get(key, "1 A5 bill on A4 portrait — bottom half")


def _page_rows(ctx) -> int:
    """Medicine-table rows one bill prints: its lines, and its returns with their head and
    total rows."""
    returns = len(getattr(ctx, "returns", None) or [])
    return len(ctx.items or []) + (returns + 2 if returns else 0)


def _table_room_mm(ctx, settings, layout) -> float:
    """With the one-row footer the medicine table takes the whole box under the header
    except the footer (and the borders): its real room, more than table_h."""
    if not (_sign_centred(settings) and settings.get("show_signature", True)
            and not settings.get("compact_supplier_footer")):
        return 0.0
    upright = bool(settings.get("for_pdf_save"))
    inv_h = _parse_layout_mm(layout.get("inv_h"))
    top = _parse_layout_mm(layout.get("top_h"))
    return max(0.0, inv_h - top - one_row_footer_mm(ctx, settings, layout, upright=upright) - 1.5)


def _fit_header_layout(ctx, settings, layout, font_scale):
    from bill_templates.header_fit import fit_header

    show_name = settings.get("show_store_name", True)
    blessing = settings.get("show_blessing", True) and not (
        settings.get("hide_blessing") or settings.get("compact_supplier_footer"))
    rows = int(settings.get("_batch_max_rows") or 0) or _page_rows(ctx)
    try:
        return fit_header(
            name=(ctx.store_name or "").upper() if show_name else "",
            profile_markup=_profile_lines(ctx, settings) + _left_panel_extra(ctx, settings),
            meta_rows=_meta_rows(ctx, settings).count("<tr"),
            blessing=bool(blessing),
            item_rows=rows,
            layout=layout,
            font_scale=font_scale,
            room_mm=_table_room_mm(ctx, settings, layout),
        )
    except Exception:
        return layout, 1.0


def render_classic_html(ctx: BillContext, settings: Dict[str, Any] | None = None) -> str:
    settings = settings or load_bill_print_settings()
    for_pdf_save = bool(settings.get("for_pdf_save"))
    if for_pdf_save:
        from core.bill_page_config import get_pdf_save_layout
        pdf_layout = settings.get("pdf_save_layout") or "two_copies"
        layout = get_pdf_save_layout(pdf_layout)
        paper = (layout.get("paper_size") or "A5").upper()
        if settings.get("supplier_doc_compact"):
            layout = dict(layout)
            layout["top_h"] = "36.00mm"
            layout["table_h"] = "44.00mm"
            layout["bottom_row1"] = "9.00mm"
    else:
        layout = get_classic_layout(settings.get("paper_size", "A5"))
        paper = layout["paper_size"]
    body_pad = get_bill_body_padding(settings, layout["body_pad"])
    from core.bill_config import get_bill_layout_copies, get_bill_size_mode, BILL_SIZE_DOT_MATRIX
    content_scale = get_bill_content_scale(settings)
    if content_scale != 1.0:
        layout = _scale_layout_mm(layout, content_scale)

    if for_pdf_save:
        font_scale = max(0.78, min(1.0, settings.get("font_size_pct", 100) / 100 * 0.9))
        pdf_layout = layout.get("pdf_layout") or "two_copies"
        copies = int(layout.get("pdf_copies") or 2)
        if layout.get("a5_bill"):
            copies_note = _a5_bill_note(layout)
        elif copies >= 2:
            copies_note = "2 upright bills on A5 portrait — cut centre"
        elif pdf_layout == "one_a6_landscape":
            copies_note = "1 upright bill on A6 landscape — full page"
        elif pdf_layout == "one_top":
            copies_note = "1 upright bill on A5 portrait — top half"
        else:
            copies_note = "1 upright bill on A5 portrait — bottom half"
    elif paper == "A5":
        font_scale = max(0.75, min(1.1, settings.get("font_size_pct", 100) / 100 * 0.92))
        copies = get_bill_layout_copies(settings, paper)
        copies_note = f"{copies} bill(s) on A5 landscape — cut centre if 2"
    else:
        font_scale = max(0.8, min(1.2, settings.get("font_size_pct", 100) / 100))
        copies = get_bill_layout_copies(settings, paper)
        copies_note = f"{copies} bill(s) on A4 portrait — cut between bands"
    if get_bill_size_mode(settings) == BILL_SIZE_DOT_MATRIX and content_scale != 1.0:
        copies_note += f" · dot matrix {int(round(content_scale * 100))}%"
    elif content_scale != 1.0 and settings.get("for_pdf_save"):
        copies_note += f" · fit {int(round(content_scale * 100))}%"
    if content_scale != 1.0:
        font_scale *= content_scale
    # The header as tall as the shop's details (owner, 4 Dec 2026), see header_fit.
    shop_scale = 1.0
    if not settings.get("supplier_doc_compact"):
        layout, shop_scale = _fit_header_layout(ctx, settings, layout, font_scale)
    border = max(0.5, min(2.0, float(settings.get("border_thickness", 1.0))))
    outer_border = round(border * 1.45, 2)
    grid_border = round(max(0.65, border * 0.9), 2)
    logo_tr_top = max(0.0, min(25.0, float(settings.get("logo_top_right_margin_top", 1.2) or 1.2)))
    logo_tr_right = max(0.0, min(25.0, float(settings.get("logo_top_right_margin_right", 1.5) or 1.5)))
    from core.bill_config import one_row_footer_bonus
    # An A5 bill's taller table keeps its type as big for its extra rows as well.
    density = _density_class(len(ctx.items) + len(getattr(ctx, "returns", None) or []),
                             one_row_footer_bonus(settings)
                             + (A5_BILL_EXTRA_ROWS if layout.get("a5_bill") else 0))
    batch_body = settings.get("_batch_body_override")
    if batch_body:
        body_content = batch_body
        page_mode = settings.get("_batch_page_mode", "a4-portrait")
        page_align = settings.get("_batch_page_align", "")
        copies_note = settings.get("_batch_copies_note", copies_note)
    elif for_pdf_save:
        pdf_layout = layout.get("pdf_layout") or "two_copies"
        body_content = _build_pdf_save_body(ctx, settings, pdf_layout, layout)
    else:
        body_content = _build_classic_body_content(ctx, settings, paper, copies, layout)
    toolbar = print_toolbar_html(layout["toolbar_hint"], copies_note)
    if batch_body:
        pass
    elif for_pdf_save:
        page_mode = "a6-landscape" if paper == "A6" else "a5-portrait"
        pdf_layout_key = layout.get("pdf_layout") or "two_copies"
        if (layout.get("pdf_copies") or 2) >= 2:
            page_align = " for-pdf-save a5-pdf-two"
        elif pdf_layout_key == "one_a6_landscape":
            page_align = " for-pdf-save a5-pdf-one-a6"
        elif pdf_layout_key == "one_top":
            page_align = " for-pdf-save a5-pdf-one-top"
        else:
            page_align = " for-pdf-save a5-pdf-one-bottom"
    else:
        page_mode = "a4-portrait" if paper == "A4" else "a5-landscape"
        # A4 with 1–2 copies uses bottom half by default; anchor bands there for counter printers.
        a4_pos = str(settings.get("a4_single_copy_position") or "bottom").strip().lower()
        if paper == "A4" and copies == 1 and a4_pos == "top":
            page_align = " a4-band-top"
        else:
            a4_align_bottom = paper == "A4" and copies <= 2
            page_align = " a4-band-bottom" if a4_align_bottom else ""

    dm_class = " dot-matrix-bill" if get_bill_size_mode(settings) == BILL_SIZE_DOT_MATRIX else ""

    return f"""<!DOCTYPE html>
<html lang="en" class="preview-mode">
<head>
<meta charset="UTF-8">
<title>Bill - {esc(ctx.bill_no)}</title>
<style>
  {layout["page_css"]}
  {print_toolbar_css(body_pad)}
  html.preview-mode .bill-page {{
    width: {layout["body_w"]};
    height: {layout["body_h"]};
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {layout["body_w"]};
    height: {layout["body_h"]};
    max-width: {layout["body_w"]};
    max-height: {layout["body_h"]};
    overflow: hidden;
    background: transparent;
  }}
  body {{
    color: #000;
    font-family: Arial, 'Nirmala UI', sans-serif;
    font-size: {7.1 * font_scale:.2f}pt;
    display: flex;
    flex-direction: column;
    align-items: stretch;
    padding: {body_pad};
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }}
  .bill-page {{
    width: 100%;
    height: 100%;
    display: flex;
    flex-direction: column;
    flex: 1 1 auto;
    min-height: 0;
  }}
  body.a4-portrait.a4-band-bottom .bill-page {{
    justify-content: flex-end;
  }}
  body.a4-portrait.a4-band-top .bill-page {{
    justify-content: flex-start;
  }}
  body.a5-pdf-one-bottom .bill-page {{
    justify-content: flex-start;
  }}
  body.a5-pdf-one-top .bill-page {{
    justify-content: flex-start;
  }}
  .band-a5p-spacer {{
    flex: 0 0 50%;
    width: 100%;
    min-height: 0;
    height: 50%;
    max-height: 50%;
  }}
  body.for-pdf-save.a5-pdf-one-bottom .band-a5p-bottom {{
    flex: 0 0 50%;
    width: 100%;
    min-height: 0;
    height: 50%;
    max-height: 50%;
    box-sizing: border-box;
    padding: 2mm 3mm 3.5mm 4.5mm;
  }}
  body.for-pdf-save.a5-pdf-one-top .band-a5p-top-copy {{
    flex: 0 0 50%;
    width: 100%;
    min-height: 0;
    height: 50%;
    max-height: 50%;
    box-sizing: border-box;
    padding: 2mm 3mm 3.5mm 4.5mm;
  }}
  body.for-pdf-save.a5-pdf-one-a6 .band-a6-full {{
    flex: 1 1 100%;
    width: 100%;
    min-height: 0;
    height: 100%;
    max-height: 100%;
    box-sizing: border-box;
    padding: 2mm 3mm 3.5mm 4.5mm;
  }}
  body.for-pdf-save.dot-matrix-bill.a5-pdf-one-bottom .band-a5p-bottom,
  body.for-pdf-save.dot-matrix-bill.a5-pdf-one-top .band-a5p-top-copy,
  body.for-pdf-save.dot-matrix-bill.a5-pdf-one-a6 .band-a6-full {{
    padding: 2.5mm 2.5mm 4mm 5.5mm;
  }}
  body.for-pdf-save .copy-shell {{
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    width: 100%;
    height: 100%;
  }}
  body.for-pdf-save .upright-invoice {{
    position: relative;
    left: auto;
    top: auto;
    transform: none;
    flex: 0 0 auto;
    max-width: 100%;
    max-height: 100%;
  }}
  body.for-pdf-save.a5-pdf-one-top .band-a5p-top-copy .upright-invoice {{
    transform: rotate(180deg);
    transform-origin: center center;
  }}
  /* The copy tag turns with the bill (owner, 18 Oct 2026): it stayed upright and so printed
     above the turned bill's top edge, upside down to it. */
  body.for-pdf-save.a5-pdf-one-top .band-a5p-top-copy .copy-tag-frame {{
    transform: translate(-50%, -50%) rotate(180deg);
  }}
  body.a5-pdf-one-a6 .bill-page {{
    justify-content: flex-start;
  }}
  body.for-pdf-save.a5-pdf-two .bill-page {{
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    overflow: hidden;
  }}
  body.for-pdf-save.a5-pdf-two .band-a5p-half {{
    flex: 0 0 50%;
    width: 100%;
    height: 50%;
    max-height: 50%;
    min-height: 50%;
    box-sizing: border-box;
    overflow: hidden;
    padding: 1.5mm 3mm;
  }}
  body.for-pdf-save.a5-pdf-two .band-a5p-top-copy {{
    border-bottom: 1pt dashed #000;
    padding-bottom: 2mm;
  }}
  body.for-pdf-save.a5-pdf-two .band-a5p-bottom-copy {{
    padding-top: 2mm;
  }}
  body.for-pdf-save.dot-matrix-bill.a5-pdf-two .band-a5p-half {{
    padding: 2mm 2.5mm 2.5mm 4.5mm;
  }}
  .band-a6-landscape {{
    flex: 1 1 100%;
    width: 100%;
    height: 100%;
    min-height: 0;
  }}
  .bill-band {{
    display: flex;
    flex-direction: row;
    align-items: stretch;
    width: 100%;
    min-height: 0;
  }}
  .band-a5 {{
    flex: 1 1 auto;
    height: 100%;
  }}
  .band-a4 {{
    flex: 0 0 50%;
    height: 50%;
    max-height: 50%;
  }}
  .band-a5p-half {{
    flex: 0 0 50%;
    height: 50%;
    max-height: 50%;
    width: 100%;
  }}
  body.for-pdf-save .band-a5p-half .copy-shell {{
    flex: 1 1 100%;
    max-width: 100%;
    width: 100%;
  }}
  .band-cut-h {{
    flex: 0 0 5mm;
    width: 100%;
    min-height: 5mm;
    height: 5mm;
    position: relative;
    border: none;
    background: transparent;
    overflow: visible;
    align-self: stretch;
  }}
  .band-cut-h::before {{
    content: "";
    position: absolute;
    left: 2mm;
    right: 2mm;
    top: 50%;
    transform: translateY(-50%);
    border-top: 1pt dashed #000;
    pointer-events: none;
  }}
  .band-cut-h::after {{
    content: "CUT HERE";
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    background: #fff;
    padding: 0 1.8mm;
    font-size: {5.5 * font_scale:.2f}pt;
    font-weight: 900;
    line-height: 1;
    white-space: nowrap;
    z-index: 1;
  }}
  .band-cut-scissors::after {{
    content: "\\2702  CUT HERE  \\2702";
    font-size: {6.5 * font_scale:.2f}pt;
    padding: 0 2.2mm;
  }}
  .upright-invoice {{
    position: absolute;
    left: 50%;
    top: 50%;
    width: {layout["inv_w"]};
    height: {layout["inv_h"]};
    transform: translate(-50%, -50%);
    transform-origin: center center;
    border: {outer_border:.2f}pt solid #000;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    background: #fff;
  }}
  .band-a4.band-single .copy-shell:first-child {{
    flex: 0 0 50%;
    max-width: 50%;
  }}
  .band-a5.band-one .copy-shell {{
    flex: 0 0 50%;
    max-width: 50%;
  }}
  .copy-shell {{
    position: relative;
    flex: 1 1 0;
    height: 100%;
    min-width: 0;
    overflow: hidden;
  }}
  .copy-id {{
    position: absolute;
    left: 1.4mm;
    bottom: 0.4mm;
    font-size: {6.0 * font_scale:.2f}pt;
    font-weight: 800;
    transform: rotate(-90deg);
    transform-origin: left bottom;
    white-space: nowrap;
  }}
  .copy-tag-frame {{
    position: absolute;
    left: 50%;
    top: 50%;
    width: {layout["inv_w"]};
    height: {layout["inv_h"]};
    transform: translate(-50%, -50%);
    transform-origin: center center;
    pointer-events: none;
    z-index: 3;
  }}
  .copy-tag-frame.copy-tag-rotated {{
    transform: translate(-50%, -50%) rotate(90deg);
  }}
  /* A copy label under a turned bill: the bill and its label move 1.6 mm toward the bill's
     top, so the label is not cut at the sheet's edge (owner, 18 Oct 2026). */
  .has-copy-tag > .rotated-invoice,
  .has-copy-tag > .copy-tag-frame.copy-tag-rotated {{
    transform: translate(calc(-50% + 1.6mm), -50%) rotate(90deg);
  }}
  .copy-tag {{
    position: absolute;
    left: 0;
    right: 0;
    top: 100%;
    margin-top: 0.5mm;
    text-align: center;
    font-size: {7.0 * font_scale:.2f}pt;
    font-weight: 800;
    letter-spacing: 0.6pt;
    line-height: 1;
    white-space: nowrap;
  }}
  .rotated-invoice {{
    position: absolute;
    left: 50%;
    top: 50%;
    width: {layout["inv_w"]};
    height: {layout["inv_h"]};
    transform: translate(-50%, -50%) rotate(90deg);
    transform-origin: center center;
    border: {outer_border:.2f}pt solid #000;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    background: #fff;
  }}
  .bill-logo-layer {{
    position: absolute;
    inset: 0;
    z-index: 1;
    pointer-events: none;
    overflow: hidden;
  }}
  .bill-logo-tr {{
    position: absolute;
    top: {logo_tr_top:.1f}mm;
    right: {logo_tr_right:.1f}mm;
    max-height: 11mm;
    max-width: 16mm;
    object-fit: contain;
  }}
  .bill-logo-wm {{
    position: absolute;
    left: 50%;
    top: 52%;
    transform: translate(-50%, -50%);
    max-height: 42mm;
    max-width: 50mm;
    object-fit: contain;
  }}
  .top-grid {{
    position: relative;
    z-index: 2;
    display: grid;
    grid-template-columns: {layout["shop_col"]} 1fr;
    height: {layout["top_h"]};
    border-bottom: {grid_border:.2f}pt solid #000;
    flex-shrink: 0;
  }}
  .shop-panel {{
    padding: 2mm 2.3mm 1mm;
    border-right: {grid_border:.2f}pt solid #000;
    line-height: 1.16;
    font-size: {6.55 * font_scale * shop_scale:.2f}pt;
    overflow: hidden;
  }}
  .shop-name {{
    font-size: {12.6 * font_scale * shop_scale:.2f}pt;
    line-height: 1;
    font-weight: 900;
    margin-bottom: 1.6mm;
  }}
  .shop-party-block {{
    margin-top: 1.1mm;
    padding-top: 0.9mm;
    border-top: {grid_border:.2f}pt solid #000;
    font-size: {5.85 * font_scale:.2f}pt;
    line-height: 1.12;
  }}
  .shop-party-line {{
    margin-bottom: 0.35mm;
  }}
  .shop-party-lbl {{
    font-weight: 900;
  }}
  .copy-shell-supplier .shop-panel {{
    padding: 1.4mm 2mm 0.8mm;
    font-size: {5.9 * font_scale:.2f}pt;
    line-height: 1.1;
  }}
  .copy-shell-supplier .shop-name {{
    font-size: {11.2 * font_scale:.2f}pt;
    margin-bottom: 1mm;
  }}
  .copy-shell-supplier .shop-party-block {{
    margin-top: 0.8mm;
    padding-top: 0.7mm;
    font-size: {5.5 * font_scale:.2f}pt;
    line-height: 1.08;
  }}
  .copy-shell-supplier .shop-party-line {{
    margin-bottom: 0.25mm;
  }}
  .bottom-zone-compact {{
    grid-template-columns: 1fr !important;
    grid-template-rows: auto minmax(7mm, auto) !important;
  }}
  .bottom-zone-compact .compact-note {{
    grid-column: 1 / -1;
    padding: 0.45mm 1.2mm;
    border-bottom: {grid_border:.2f}pt solid #000;
    font-size: {5.6 * font_scale:.2f}pt;
    line-height: 1.08;
    font-weight: 700;
    white-space: normal;
  }}
  .bottom-zone-compact .totals-cell-full {{
    grid-column: 1 / -1;
    grid-row: 2 / 3;
    border-bottom: none;
  }}
  .invoice-panel {{
    padding: 1.2mm 2.2mm 0.7mm;
    overflow: hidden;
  }}
  .inv-blessing {{
    text-align: center;
    font-size: {5.1 * font_scale:.2f}pt;
    line-height: 1;
    font-weight: 700;
  }}
  .inv-title {{
    text-align: center;
    font-size: {10.2 * font_scale:.2f}pt;
    line-height: 1.05;
    font-weight: 900;
    margin-bottom: 1.5mm;
  }}
  .meta-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: {7.0 * font_scale:.2f}pt;
    line-height: 1.18;
    font-weight: 700;
  }}
  .meta-table td:first-child {{ width: {layout["meta_lbl"]}; font-weight: 700; }}
  .meta-table td:nth-child(2) {{ width: 3mm; text-align: center; }}
  .meta-table td:last-child {{ font-weight: 700; }}
  .table-zone {{
    position: relative;
    z-index: 2;
    height: {layout["table_h"]};
    flex-shrink: 0;
    display: flex;
  }}
  .medicine-table {{
    width: 100%;
    height: 100%;
    table-layout: fixed;
    border-collapse: collapse;
  }}
  .medicine-table th,
  .medicine-table td {{
    border-right: {grid_border:.2f}pt solid #000;
    padding: 0.22mm 0.75mm;
    vertical-align: top;
    overflow-wrap: anywhere;
  }}
  .medicine-table th {{
    height: {layout["th_h"]};
    border-bottom: {grid_border:.2f}pt solid #000;
    font-size: {7.0 * font_scale:.2f}pt;
    font-weight: 900;
    line-height: 1.05;
    white-space: nowrap;
  }}
  .medicine-table td {{
    font-size: {7.25 * font_scale:.2f}pt;
    line-height: 1.02;
  }}
  .medicine-table tbody td,
  .medicine-table tbody tr + tr td {{
    border-top: 0 !important;
    border-bottom: 0 !important;
  }}
  .medicine-table th:last-child,
  .medicine-table td:last-child {{ border-right: 0; }}
  .medicine-table .med-name {{ font-weight: 900; }}
  .medicine-table tr.ret-head td {{ border-top: 1px solid #000 !important; border-bottom: 1px solid #000 !important;
    text-align: center; font-weight: 700; letter-spacing: 0.02em; }}
  .medicine-table tr.ret-line .ret-text {{ font-weight: 600; }}
  .medicine-table tr.ret-total td {{ border-top: 1px solid #000 !important; font-weight: 700; }}
  .medicine-table .fill-row td {{
    height: 100%;
    padding: 0;
    vertical-align: top;
  }}
  .density-compact .medicine-table td {{ padding-top: 0.14mm; padding-bottom: 0.14mm; }}
  .density-tight .medicine-table td {{
    padding-top: 0.08mm;
    padding-bottom: 0.08mm;
    font-size: {6.2 * font_scale:.2f}pt;
    line-height: 1;
  }}
  .density-max .medicine-table td {{
    padding-top: 0.02mm;
    padding-bottom: 0.02mm;
    font-size: {5.5 * font_scale:.2f}pt;
    line-height: 0.96;
  }}
  .bottom-zone {{
    position: relative;
    z-index: 2;
    flex: 1;
    min-height: 0;
    border-top: {grid_border:.2f}pt solid #000;
    display: grid;
    grid-template-columns: 1fr {layout["totals_col"]};
    grid-template-rows: {layout["bottom_row1"]} 1fr;
  }}
  .gst-strip {{
    grid-column: 1 / 2;
    grid-row: 1 / 2;
    padding: 1.1mm 1.4mm;
    border-right: {grid_border:.2f}pt solid #000;
    border-bottom: {grid_border:.2f}pt solid #000;
    font-size: {6.25 * font_scale:.2f}pt;
    line-height: 1.1;
    white-space: nowrap;
    overflow: hidden;
  }}
  .totals-cell {{
    grid-column: 2 / 3;
    grid-row: 1 / 2;
    border-bottom: {grid_border:.2f}pt solid #000;
    overflow: hidden;
  }}
  .upright-invoice .sum-table {{
    font-size: {7.2 * font_scale:.2f}pt;
  }}
  .upright-invoice .sum-table td {{
    padding: 0.18mm 0.65mm;
    line-height: 1.02;
  }}
  .upright-invoice .sum-table .total td {{
    font-size: {7.8 * font_scale:.2f}pt;
  }}
  .sum-table {{
    width: 100%;
    height: 100%;
    border-collapse: collapse;
    font-size: {9.0 * font_scale:.2f}pt;
  }}
  .sum-table td {{
    padding: 0.5mm 1.1mm;
    line-height: 1;
  }}
  .sum-table .total td {{
    font-size: {9.8 * font_scale:.2f}pt;
    font-weight: 900;
  }}
  /* Four or more total rows (Gross Total, Prev/Bill/Total Due) in the rotated
     copies' short box: smaller rows, or Total is the one cut off. */
  .rotated-invoice .sum-table.sum-dense {{
    font-size: {7.4 * font_scale:.2f}pt;
  }}
  .rotated-invoice .sum-table.sum-dense td {{
    padding: 0.15mm 1.1mm;
    line-height: 1.05;
  }}
  .rotated-invoice .sum-table.sum-dense .total td {{
    font-size: {8.2 * font_scale:.2f}pt;
  }}
  .terms-cell {{
    grid-column: 1 / 2;
    grid-row: 2 / 3;
    padding: 3mm 2mm 1mm;
    border-right: {grid_border:.2f}pt solid #000;
    font-size: {6.6 * font_scale:.2f}pt;
    line-height: 1.35;
  }}
  .wish {{
    font-size: {8.0 * font_scale:.2f}pt;
    font-weight: 700;
    margin-bottom: 1.4mm;
  }}
  .bottom-zone-has-upi .gst-strip-gst-only {{
    padding: 0.7mm 1.2mm;
    font-size: {5.8 * font_scale:.2f}pt;
    line-height: 1.05;
    white-space: normal;
    overflow: hidden;
    overflow-wrap: break-word;
    word-break: break-word;
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
  }}
  .footer-left-panel {{
    grid-column: 1 / 2;
    grid-row: 2 / 3;
    display: grid;
    grid-template-columns: 1fr 27mm;
    align-items: stretch;
    min-height: 0;
    border-right: {grid_border:.2f}pt solid #000;
    overflow: hidden;
  }}
  .footer-left-panel.footer-left-full {{
    grid-row: 1 / 3;
    border-top: 0;
  }}
  .messages-col {{
    display: grid;
    grid-template-rows: 1fr 1fr;
    align-content: stretch;
    padding: 0;
    border-right: {grid_border:.2f}pt solid #000;
    overflow: hidden;
    min-width: 0;
    height: 100%;
    min-height: 0;
  }}
  .msg-box {{
    display: flex;
    align-items: flex-start;
    justify-content: flex-start;
    padding: 0.5mm 1.4mm 0;
    text-align: left;
    font-size: {6.6 * font_scale:.2f}pt;
    font-weight: 700;
    line-height: 1.1;
    overflow: hidden;
    white-space: nowrap;
    border-bottom: {grid_border:.2f}pt solid #000;
    min-height: 0;
    height: auto;
    max-height: none;
  }}
  .msg-box:last-child {{
    border-bottom: 0;
  }}
  .bottom-zone-has-upi .msg-box {{
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    white-space: normal;
    overflow-wrap: break-word;
    word-break: break-word;
  }}
  .bottom-zone-has-upi .upi-qr-cell {{
    grid-column: auto;
    grid-row: auto;
    padding: 0;
    border-top: 0;
    border-right: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    min-height: 0;
    height: 100%;
  }}
  .bottom-zone-has-upi .signature-cell {{
    grid-column: 2 / 3;
    grid-row: 2 / 3;
    padding: 1.8mm 1.5mm 0.6mm;
  }}
  .terms-title {{
    display: inline-block;
    font-size: {8.2 * font_scale:.2f}pt;
    font-style: italic;
    font-weight: 900;
    text-decoration: underline;
    margin-bottom: 2.6mm;
  }}
  .no-return-line {{
    margin-bottom: 0.7mm;
  }}
  .signature-cell {{
    grid-column: 2 / 3;
    grid-row: 2 / 3;
    padding: 2.7mm 1.5mm 0.6mm;
    text-align: center;
    font-size: {8.5 * font_scale:.2f}pt;
    font-weight: 900;
    line-height: 1.15;
  }}
  /* "For SHOP" at the top, the caption at the bottom, the gap between them whatever
     the box allows -- so a short box (A4 copies, extra total rows) shrinks the gap
     instead of cutting the caption off the bill. */
  .signature-cell {{
    display: flex;
    flex-direction: column;
    min-height: 0;
    overflow: hidden;
  }}
  .for-shop {{
    margin-bottom: 0;
    flex: 0 0 auto;
  }}
  .signature-cell .sign-label {{
    margin-top: auto;
    flex: 0 0 auto;
  }}
  .sign-label {{
    font-size: {8.8 * font_scale:.2f}pt;
  }}
  /* The new footer (owner, 18 Oct 2026): one row -- messages | signature | totals --
     as tall as the totals need; the medicine table grows into the height it frees. */
  .footer-one-row .table-zone {{
    height: auto;
    flex: 1 1 auto;
    min-height: {layout["table_h"]};
  }}
  .bottom-zone.bottom-zone-one-row {{
    flex: 0 0 auto;
    display: grid;
    grid-template-columns: 1fr calc({layout["totals_col"]} * 0.72) {layout["totals_col"]};
    grid-template-rows: 1fr;
  }}
  .bottom-zone-one-row .ft-left {{
    border-right: {grid_border:.2f}pt solid #000;
    padding: 1mm 1.4mm;
    overflow: hidden;
    min-width: 0;
  }}
  .bottom-zone-one-row .ft-msgs {{
    display: flex;
    flex-direction: column;
    gap: 0.8mm;
    height: 100%;
  }}
  .bottom-zone-one-row .ft-gst {{
    font-size: {6.2 * font_scale:.2f}pt;
    line-height: 1.15;
  }}
  .bottom-zone-one-row .ft-nice {{
    font-size: {7.6 * font_scale:.2f}pt;
    font-weight: 900;
    letter-spacing: 0.02em;
  }}
  .bottom-zone-one-row .wish {{ margin: 0; }}
  .bottom-zone-one-row .ft-msgs-upi {{
    display: grid;
    grid-template-columns: 1fr 20mm;
    height: 100%;
  }}
  .bottom-zone-one-row .signature-cell {{
    grid-column: auto;
    grid-row: auto;
    border-right: {grid_border:.2f}pt solid #000;
    padding: 1mm 1mm 0.6mm;
    justify-content: flex-end;
  }}
  .bottom-zone-one-row .signature-cell .sign-stack {{ height: 100%; }}
  /* The middle box: the shop's name at its foot, never wider than the box, and the
     uploaded signature over the whole box (transparent PNG), as if signed on the name. */
  .bottom-zone-one-row .signature-cell:has(.sign-img-cover) {{ overflow: visible; z-index: 3; }}
  .sign-shop-box {{
    position: relative;
    flex: 1 1 auto;
    display: flex;
    flex-direction: column;
    justify-content: flex-end;
    min-height: 0;
    height: 100%;
  }}
  .sign-shop {{
    display: block;
    width: 100%;
    height: auto;
    max-height: {9.5 * font_scale * 1.2:.2f}pt;
    font-family: Arial, 'Segoe UI', Helvetica, sans-serif;
    font-weight: 900;
    font-size: 10px;
    fill: #000;
    position: relative;
    z-index: 1;
  }}
  .sign-shop.sign-shop-2 {{ max-height: {2 * 8.8 * font_scale * 1.2:.2f}pt; }}
  /* Across the whole box; a signature wider than the box is tall may rise above it, as a
     hand signature does over the line, so it takes the box's full width. */
  .sign-img-cover {{
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    width: 100%;
    height: 165%;
    object-fit: contain;
    object-position: center bottom;
    z-index: 2;
  }}
  .bottom-zone-one-row .totals-cell {{
    grid-column: auto;
    grid-row: auto;
    border-bottom: 0;
  }}
  .bottom-zone-one-row .sum-table {{ height: auto; }}
  .for-shop.for-shop-signed {{
    margin-bottom: 0;
  }}
  /* The picture takes the gap a hand signature would, and shrinks when the box is
     shorter (A4 copies), so the caption under it is never pushed out. */
  .sign-stack {{
    flex: 1 1 auto;
    display: flex;
    flex-direction: column;
    min-height: 0;
  }}
  .sign-img-wrap {{
    flex: 1 1 auto;
    min-height: 0;
    position: relative;
    overflow: visible;
  }}
  /* Always signature-sized; where the box is short (A4 copies) the picture runs
     over the words above and below it, as a hand signature would. */
  .sign-img {{
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    height: {layout["for_shop_mb"]};
    width: auto;
    max-width: 92%;
    object-fit: contain;
  }}
  .sign-stack .for-shop,
  .sign-stack .sign-label {{
    position: relative;
    z-index: 1;
  }}
  .upi-qr-wrap {{
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    margin: 0;
    flex-shrink: 0;
    width: 100%;
    height: 100%;
    padding: 1mm 0.6mm;
    box-sizing: border-box;
  }}
  .upi-qr {{
    width: 18mm;
    height: 18mm;
    object-fit: contain;
    display: block;
    margin: 0 auto;
  }}
  .upi-amt {{
    font-size: {5.6 * font_scale:.2f}pt;
    font-weight: 900;
    line-height: 1.05;
    margin-top: 0.4mm;
    text-align: center;
    white-space: nowrap;
  }}
  .cut-separator {{
    position: relative;
    flex: 0 0 {layout["cut_sep"]};
    height: 100%;
  }}
  .cut-separator::before {{
    content: "";
    position: absolute;
    left: 50%;
    top: 0;
    bottom: 0;
    width: 0;
    transform: translateX(-50%);
    border-left: 1pt dashed #000;
  }}
  .cut-copy {{
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 0.6mm;
    padding: 0.8mm 0.4mm;
    background: #fff;
    font-size: {5.3 * font_scale:.2f}pt;
    font-weight: 900;
    text-align: center;
    white-space: nowrap;
    z-index: 1;
  }}
  .cut-text {{
    writing-mode: vertical-rl;
    text-orientation: mixed;
    background: #fff;
    padding: 0.7mm 0.35mm;
  }}
  .scissors {{
    display: block;
    font-size: {8.0 * font_scale:.2f}pt;
    line-height: 1;
    transform: rotate(45deg);
    transform-origin: center;
  }}
  .c {{ text-align: center; }}
  .r {{ text-align: right; }}
  .l {{ text-align: left; }}
  @media print {{
    {layout["page_css"]}
    html, body {{
      width: {layout["body_w"]} !important;
      height: {layout["body_h"]} !important;
      overflow: hidden !important;
    }}
    html.preview-mode, html.preview-mode body {{
      background: transparent !important;
    }}
  }}{_zoom_css(layout)}
</style>
</head>
<body class="{density} {page_mode}{page_align}{dm_class}">
{toolbar}
<div class="bill-page">{body_content}</div>
</body>
</html>"""


def _build_classic_body_multi(ctxs, settings, paper: str, layout: dict) -> str:
    """Lay out multiple different bills on one sheet (Print All / carry-forward)."""
    paper = (paper or "A5").upper()
    if not ctxs:
        return ""
    if paper == "A5":
        # Upright halves, as for two bills. The odd bill left at the end of a Print All
        # run used to fall through to the single-bill A5 landscape layout, which the
        # PDF step printed cut off (shop name and bill number off the page).
        pdf_layout = dict(layout)
        top = _bill_copy(ctxs[0], "", settings, upright=True, layout=pdf_layout)
        bottom = _bill_copy(ctxs[1], "", settings, upright=True, layout=pdf_layout) if len(ctxs) > 1 else ""
        return (
            f'<div class="bill-band band-a5p-half band-a5p-top-copy">{top}</div>'
            f'<div class="bill-band band-a5p-half band-a5p-bottom-copy">{bottom}</div>'
        )
    if len(ctxs) == 1:
        return _build_classic_body_content(ctxs[0], settings, paper, 1, layout)

    if paper == "A4":
        bills = [_bill_copy(ctx, "", settings, layout=layout) for ctx in ctxs[:4]]
        n = len(bills)
        two_layout = str(settings.get("a4_two_copy_layout") or "side_by_side").strip().lower()
        stacked = two_layout in ("top_bottom", "stacked", "top and bottom")

        def half_pair(left, right):
            if left and right:
                return left + _separator() + right
            return left or right or ""

        if n == 2:
            if stacked:
                return (
                    f'<div class="bill-band band-a4 band-single">{bills[0]}</div>'
                    f'<div class="band-cut-h"></div>'
                    f'<div class="bill-band band-a4 band-single">{bills[1]}</div>'
                )
            return f'<div class="bill-band band-a4">{half_pair(bills[0], bills[1])}</div>'

        if n == 3:
            return (
                f'<div class="bill-band band-a4">{half_pair(bills[0], bills[1])}</div>'
                f'<div class="band-cut-h"></div>'
                f'<div class="bill-band band-a4 band-single">{bills[2]}</div>'
            )

        # 4 bills — two side-by-side rows
        while len(bills) < 4:
            bills.append("")
        return (
            f'<div class="bill-band band-a4">{half_pair(bills[0], bills[1])}</div>'
            f'<div class="band-cut-h"></div>'
            f'<div class="bill-band band-a4">{half_pair(bills[2], bills[3])}</div>'
        )

    return _build_classic_body_content(ctxs[0], settings, paper, 1, layout)


def render_classic_bill_html_multi(
    contexts: list,
    settings: Dict[str, Any] | None = None,
) -> str:
    """Render one printable page containing multiple different bills."""
    if not contexts:
        raise ValueError("No bills to render.")
    settings = dict(settings or load_bill_print_settings())
    paper = (settings.get("paper_size") or "A5").upper()
    from core.bill_config import BILL_FORMAT_A5, get_bill_format

    if get_bill_format(settings) == BILL_FORMAT_A5:
        # A5 bills: two different ones to an A4 sheet (halves, as two A6 bills on A5),
        # else one to an A5 page.
        from core.bill_page_config import get_pdf_save_layout

        key = "a5_bill_two" if paper == "A4" else "a5_bill_one"
        settings["for_pdf_save"] = True
        settings["orientation"] = "portrait"
        settings["pdf_save_layout"] = key
        layout = get_pdf_save_layout(key)
        if key == "a5_bill_two":
            body_content = _build_classic_body_multi(contexts, settings, "A5", layout)
            page_mode, page_align = "a5-portrait", " for-pdf-save a5-pdf-two"
        else:
            body_content = _build_pdf_save_body(contexts[0], settings, "one_a6_landscape", layout)
            page_mode, page_align = "a6-landscape", " for-pdf-save a5-pdf-one-a6"
        copies_note = _a5_bill_note(layout, len(contexts))
    elif paper == "A5":
        settings["for_pdf_save"] = True
        settings["orientation"] = "portrait"
        from core.bill_page_config import get_pdf_save_layout
        layout = get_pdf_save_layout("two_copies")
        body_content = _build_classic_body_multi(contexts, settings, paper, layout)
        page_mode = "a5-portrait"
        page_align = " for-pdf-save a5-pdf-two"
        copies_note = f"{len(contexts)} different bills on A5 portrait"
    else:
        from core.bill_page_config import get_classic_layout
        layout = get_classic_layout(paper)
        body_content = _build_classic_body_multi(contexts, settings, paper, layout)
        page_mode = "a4-portrait" if paper == "A4" else "a5-landscape"
        page_align = " a4-band-bottom" if paper == "A4" else ""
        copies_note = f"{len(contexts)} different bills on {paper}"

    return render_classic_html(contexts[0], {
        **settings,
        "_batch_body_override": body_content,
        "_batch_page_mode": page_mode,
        "_batch_page_align": page_align,
        "_batch_copies_note": copies_note,
        # Every bill on the sheet shares one header height: the fullest one decides.
        "_batch_max_rows": max(_page_rows(c) for c in contexts),
    })


def render_classic_bill_html(ctx: BillContext, settings: Dict[str, Any] | None = None) -> str:
    """Entry point used by bill_config.render_bill_html."""
    return render_classic_html(ctx, settings)
