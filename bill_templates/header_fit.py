"""The bill's header takes the height its shop details need (owner, 4 Dec 2026: "header
shrink pn kar header chi size automatic set vhayla havi header chya content nusar").

The header (shop name + address / e-mail / phone / GSTIN / DL / FSSAI on the left, bill
box on the right) had one fixed height for every shop. A shop with a long address and
five DL numbers ran past it and its last lines were printed over the medicine table.

Now:
  1. the lines are wrapped the way the bill wraps them and their height is added up;
  2. when that is more than the header has, the header grows into the medicine table's
     empty room -- never into the rows this page prints, so no bill moves to a new page;
  3. when the table has no room left, the shop's type gets smaller until it fits (not
     below MIN_SHOP_SCALE).

A shop whose details already fit gets the same bill as before, to the byte.
The Android app (core/bill/BillHeaderFit.kt) does the same sums; keep the two together.
"""
from __future__ import annotations

import html
import math
import re

PT_MM = 0.3528
# Average letter widths, as a part of the type size, a little wide on purpose (a line
# that wraps a word early costs a little room; one that wraps late runs over the table).
NAME_EM = 0.72     # the shop name: heavy capitals
LINE_EM = 0.56     # address / e-mail / phone / DL lines
META_EM = 0.62     # the bill box values (bold)
MIN_SHOP_SCALE = 0.62
STEP = 0.02


def _mm(value) -> float:
    try:
        return float(str(value or "").replace("mm", "").strip())
    except ValueError:
        return 0.0


def wrapped_lines(text: str, width_mm: float, size_pt: float, em: float) -> int:
    """Lines a text takes in a box `width_mm` wide: wrapped at spaces, as the bill wraps
    it. A word longer than the line keeps a line of its own."""
    words = str(text or "").split()
    if not words:
        return 0
    char_mm = size_pt * PT_MM * em
    room = max(1, int(width_mm / char_mm)) if char_mm > 0 else 1
    lines, used = 1, 0
    for w in words:
        n = len(w)
        if used == 0:
            used = n
        elif used + 1 + n <= room:
            used += 1 + n
        else:
            lines += 1
            used = n
        if used > room:   # a long word: wraps on its own when the bill allows it
            extra = math.ceil(used / room) - 1
            lines += extra
            used = used - extra * room
    return lines


def _texts(markup: str) -> list[str]:
    return [html.unescape(re.sub(r"<[^>]+>", " ", m)).strip()
            for m in re.findall(r"<div[^>]*>(.*?)</div>", markup or "", flags=re.S)]


def shop_height_mm(name: str, lines: list[str], width_mm: float, font_scale: float) -> float:
    """The left panel: padding 2 mm + 1 mm, the name (12.6 pt, line-height 1, 1.6 mm under
    it) and the detail lines (6.55 pt, line-height 1.16)."""
    h = 3.0
    if name:
        size = 12.6 * font_scale
        h += wrapped_lines(name, width_mm, size, NAME_EM) * size * PT_MM + 1.6
    size = 6.55 * font_scale
    for t in lines:
        h += wrapped_lines(t, width_mm, size, LINE_EM) * size * 1.16 * PT_MM
    return h


def invoice_height_mm(meta_rows: int, font_scale: float, blessing: bool) -> float:
    """The bill box: padding, blessing (5.1 pt), title (10.2 pt + 1.5 mm) and the rows
    (7 pt, line-height 1.18)."""
    h = 1.9
    if blessing:
        h += 5.1 * font_scale * PT_MM
    h += 10.2 * font_scale * 1.05 * PT_MM + 1.5
    h += meta_rows * 7.0 * font_scale * 1.18 * PT_MM
    return h


def table_needs_mm(rows: int, layout: dict, font_scale: float) -> float:
    """The medicine table's head and the rows this page prints (7.25 pt, line-height 1.02,
    0.44 mm padding; a little over what a row takes, for a name that wraps)."""
    row = 7.25 * font_scale * 1.02 * PT_MM + 0.44
    return _mm(layout.get("th_h")) + rows * row * 1.05 + 1.0


def fit_header(*, name: str, profile_markup: str, meta_rows: int, blessing: bool,
               item_rows: int, layout: dict, font_scale: float,
               room_mm: float = 0.0) -> tuple[dict, float]:
    """(layout, shop_scale): the layout with top_h / table_h moved when the header needs
    more room, and the factor for the shop panel's type (1.0 = as it was).

    room_mm: the height the medicine table really gets when it is more than table_h (the
    one-row footer gives the table what the footer does not need); 0 = table_h."""
    top = _mm(layout.get("top_h"))
    table = _mm(layout.get("table_h"))
    col = _mm(layout.get("shop_col"))
    if top <= 0 or table <= 0 or col <= 0:
        return layout, 1.0
    width = col - 4.6          # the panel's 2.3 mm padding each side
    lines = _texts(profile_markup)
    need_shop = shop_height_mm(name, lines, width, font_scale)
    need_inv = invoice_height_mm(meta_rows, font_scale, blessing)
    need = max(need_shop, need_inv)
    if need <= top + 0.05:
        return layout, 1.0
    room = max(table, room_mm or 0.0)
    spare = max(0.0, room - table_needs_mm(item_rows, layout, font_scale))
    grow = min(need - top, spare)
    out = dict(layout)
    if grow > 0.05:
        top += grow
        table = min(table, room - grow)
        out["top_h"] = f"{top:.2f}mm"
        out["table_h"] = f"{table:.2f}mm"
    scale = 1.0
    while scale - STEP >= MIN_SHOP_SCALE - 1e-9 and \
            shop_height_mm(name, lines, width, font_scale * scale) > top + 0.05:
        scale = round(scale - STEP, 4)
    return out, scale
