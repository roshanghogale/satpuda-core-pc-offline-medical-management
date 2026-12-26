"""Sales bill save folder and PDF layout — stored in bill_print_settings.json."""

import os
import sys

# PDF layout when saving a sale (F5) / Print Sales single copy.
PDF_LAYOUT_TWO_COPIES = "two_copies"
PDF_LAYOUT_ONE_BOTTOM = "one_bottom"
PDF_LAYOUT_ONE_TOP = "one_top"
PDF_LAYOUT_ONE_A6 = "one_a6_landscape"

_PDF_LAYOUT_VALUES = (PDF_LAYOUT_TWO_COPIES, PDF_LAYOUT_ONE_BOTTOM, PDF_LAYOUT_ONE_TOP, PDF_LAYOUT_ONE_A6)


def _config_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(
            os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
            "VeterinaryApp",
        )
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "config",
    )


def _legacy_save_dir_path() -> str:
    return os.path.join(_config_dir(), "sales_bill_save_dir.txt")


def _legacy_pdf_layout_path() -> str:
    return os.path.join(_config_dir(), "sales_bill_pdf_layout.txt")


def _migrate_legacy_files() -> None:
    """One-time import from old .txt files into bill_print_settings.json."""
    from core.bill_config import DEFAULT_BILL_PRINT_SETTINGS, _bill_settings_path, save_bill_print_settings
    import json

    merged = dict(DEFAULT_BILL_PRINT_SETTINGS)
    try:
        settings_path = _bill_settings_path()
        if os.path.isfile(settings_path):
            with open(settings_path, encoding="utf-8-sig") as fh:
                stored = json.load(fh)
            if isinstance(stored, dict):
                merged.update(stored)
    except Exception:
        pass

    changed = False

    if not (merged.get("pdf_save_layout") or "").strip():
        try:
            path = _legacy_pdf_layout_path()
            if os.path.exists(path):
                raw = open(path, encoding="utf-8").read().strip().lower()
                if raw in _PDF_LAYOUT_VALUES:
                    merged["pdf_save_layout"] = raw
                    changed = True
        except Exception:
            pass

    if not (merged.get("sales_bill_save_dir") or "").strip():
        try:
            path = _legacy_save_dir_path()
            if os.path.exists(path):
                raw = open(path, encoding="utf-8").read().strip()
                if raw and os.path.isdir(raw):
                    merged["sales_bill_save_dir"] = raw
                    changed = True
        except Exception:
            pass

    if changed:
        save_bill_print_settings(merged)


def load_pdf_save_layout() -> str:
    """How saved PDFs are laid out (from bill_print_settings.json)."""
    _migrate_legacy_files()
    try:
        from core.bill_config import load_bill_print_settings
        raw = str(load_bill_print_settings().get("pdf_save_layout") or "").strip().lower()
        if raw in _PDF_LAYOUT_VALUES:
            return raw
    except Exception:
        pass
    return PDF_LAYOUT_TWO_COPIES


def save_pdf_save_layout(layout: str) -> None:
    val = (layout or "").strip().lower()
    if val not in _PDF_LAYOUT_VALUES:
        val = PDF_LAYOUT_TWO_COPIES
    from core.bill_config import load_bill_print_settings, save_bill_print_settings
    merged = load_bill_print_settings()
    merged["pdf_save_layout"] = val
    save_bill_print_settings(merged)


def pdf_save_layout_label(layout: str) -> str:
    if layout == PDF_LAYOUT_ONE_TOP:
        return "1 copy — top half only (A5 portrait, upright)"
    if layout == PDF_LAYOUT_ONE_BOTTOM:
        return "1 copy — bottom half only (A5 portrait, upright)"
    if layout == PDF_LAYOUT_ONE_A6:
        return "1 copy — A6 horizontal (148×105 mm; same bill as A5 bottom half)"
    return "2 copies — vertical, scissors cut in middle (default)"


def pdf_save_layout_from_label(label: str) -> str:
    """Map settings combo label back to layout key."""
    text = (label or "").strip()
    for val in _PDF_LAYOUT_VALUES:
        if pdf_save_layout_label(val) == text:
            return val
    return PDF_LAYOUT_TWO_COPIES


def apply_f5_save_pdf_layout(settings: dict | None = None) -> dict:
    """Layout for F5 / Save Bill — same as Print Sales 1 (Pharmacy Profile)."""
    from core.bill_config import get_print_slot_settings, load_bill_print_settings, apply_print_bill_layout

    base = get_print_slot_settings(load_bill_print_settings(), 1)
    if settings:
        base.update(settings)
    slot_cfg = (load_bill_print_settings().get("print_slot_1") or {})
    copies = int(slot_cfg.get("copies") or base.get("bill_copies") or 1) if isinstance(slot_cfg, dict) else 1
    return apply_print_bill_layout(base, print_slot_copies=copies)


def pdf_save_layout_combo_values() -> tuple[str, ...]:
    return tuple(pdf_save_layout_label(val) for val in _PDF_LAYOUT_VALUES)


def single_copy_pdf_layout(layout: str | None = None) -> str:
    """Normalize a stored layout to a valid single-copy option."""
    val = (layout or load_pdf_save_layout()).strip().lower()
    if val in (PDF_LAYOUT_ONE_BOTTOM, PDF_LAYOUT_ONE_A6):
        return val
    return PDF_LAYOUT_ONE_BOTTOM


def load_sales_bill_save_dir() -> str:
    """Custom folder for saved sales bills; empty = use Documents."""
    _migrate_legacy_files()
    try:
        from core.bill_config import load_bill_print_settings
        raw = str(load_bill_print_settings().get("sales_bill_save_dir") or "").strip()
        if raw and os.path.isdir(raw):
            return raw
    except Exception:
        pass
    return ""


def save_sales_bill_save_dir(directory: str) -> str:
    """Persist folder path in bill_print_settings.json."""
    from core.bill_config import load_bill_print_settings, save_bill_print_settings
    raw = (directory or "").strip()
    if raw:
        raw = os.path.abspath(os.path.normpath(raw))
        os.makedirs(raw, exist_ok=True)
        if not os.path.isdir(raw):
            raise ValueError(f"Could not create folder: {raw}")
    merged = load_bill_print_settings()
    merged["sales_bill_save_dir"] = raw
    save_bill_print_settings(merged)
    return raw


def _is_foreign_os_path(raw: str) -> bool:
    """True for a path that belongs to a different OS than the one running.

    The saved setting is shared between machines, so a Windows shop's
    "C:\\Users\\...\\Documents" travelled to a Mac and os.makedirs happily
    created a LITERAL folder called "C:\\Users\\rosha\\OneDrive\\Documents"
    inside the app directory. Bills were written there and nobody could find
    them. Reject the path instead and fall through to the real Documents folder.
    """
    raw = (raw or "").strip()
    if not raw:
        return False
    looks_windows = (len(raw) > 1 and raw[1] == ":") or raw.startswith("\\\\")
    if sys.platform == "win32":
        return not looks_windows and raw.startswith("/")
    return looks_windows


def _writable_dir(path: str) -> bool:
    """Can a bill be written here? A folder can exist and still refuse.

    A saved folder from another Windows account (the other user's Documents,
    copied with the settings or left from an old profile) exists, so makedirs
    said yes -- and every bill print then failed with "Permission denied" while
    writing Bill_<no>.html (2 Oct 2026). Such a folder now falls through to
    this PC's own Documents.
    """
    # One probe file, not tempfile.mkstemp: on Windows mkstemp retries a refusing
    # folder ~2 billion times, so the check itself would hang the print.
    probe = os.path.join(path, f".satpuda_write_test_{os.getpid()}")
    try:
        os.makedirs(path, exist_ok=True)
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def resolve_sales_bill_save_dir() -> str:
    """Directory to write bill files; creates custom folder when configured."""
    custom = load_sales_bill_save_dir()
    if _is_foreign_os_path(custom):
        custom = ""
    if custom and _writable_dir(custom):
        return custom
    # Also accept a configured path that exists on disk but failed isdir check earlier.
    try:
        from core.bill_config import load_bill_print_settings
        raw = str(load_bill_print_settings().get("sales_bill_save_dir") or "").strip()
        if raw and not _is_foreign_os_path(raw):
            path = os.path.abspath(os.path.normpath(raw))
            if _writable_dir(path):
                return path
    except Exception:
        pass
    # Documents, where a shop looks for its own papers. Bills used to land in
    # Downloads, among everything the browser ever fetched. A shop that chose
    # its own folder keeps it -- this is only the default.
    candidates = []
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        userprofile = os.environ.get("USERPROFILE", "") or home
        onedrive = os.environ.get("OneDrive", "")
        candidates.append(os.path.join(userprofile, "Documents"))
        if onedrive:
            candidates.append(os.path.join(onedrive, "Documents"))
    candidates.extend([
        os.path.join(home, "Documents"),
        os.path.join(home, "Downloads"),
        os.path.join(home, "download"),
    ])
    for path in candidates:
        if path and os.path.isdir(path) and _writable_dir(path):
            return path
    fallback = os.path.join(home, "Documents")
    os.makedirs(fallback, exist_ok=True)
    return fallback


# Sub-folders of the shop's save folder (owner, 19 Oct 2026: "for bills and exports there
# should be separate folders inside the selected folder so the user can find files easily;
# in the bills folder a date-wise folder, so today's bills are in today's folder"):
#
#   <save folder>\Bills\2026-10-19\Bill_123.pdf     sales bills, by the BILL's date
#   <save folder>\Purchase Bills\...                 documents for a supplier (reorder lists)
#   <save folder>\Returns\...                        sales and purchase return slips
#   <save folder>\Exports\..._2026-10-19_14-32.pdf   reports, CSV / Excel / PDF exports,
#                                                    GST reports, Print All "Save PDF"
#
# Each is made when something is first saved into it. Files saved before (bills at the top
# level, reports\, supplier_docs\, sales_returns\) stay where they are.
BILLS_FOLDER = "Bills"
PURCHASE_BILLS_FOLDER = "Purchase Bills"
RETURNS_FOLDER = "Returns"
EXPORTS_FOLDER = "Exports"


def _save_subdir(*parts: str) -> str:
    path = os.path.join(resolve_sales_bill_save_dir(), *parts)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def bill_day_folder_name(bill_date=None) -> str:
    """YYYY-MM-DD of a bill date as the app keeps it ("2026-10-19", "2026-10-19 14:05:00")
    or prints it ("19/10/26", "19-10-2026"); today when there is none or it cannot be read."""
    import datetime as _dt
    import re

    if isinstance(bill_date, _dt.datetime):
        return bill_date.strftime("%Y-%m-%d")
    if isinstance(bill_date, _dt.date):
        return bill_date.isoformat()
    raw = str(bill_date or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", raw)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})(?!\d)", raw)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if y < 100:
                y += 2000
        else:
            y = mo = d = 0
    try:
        return _dt.date(y, mo, d).isoformat()
    except ValueError:
        return _dt.date.today().isoformat()


def resolve_bills_save_dir() -> str:
    """<save folder>\\Bills -- the day folders sit inside it."""
    return _save_subdir(BILLS_FOLDER)


def resolve_bill_day_save_dir(bill_date=None) -> str:
    """<save folder>\\Bills\\<YYYY-MM-DD of the bill>: a reprint of an old bill lands in its
    own day's folder, not today's."""
    return _save_subdir(BILLS_FOLDER, bill_day_folder_name(bill_date))


def resolve_returns_save_dir() -> str:
    """<save folder>\\Returns -- sales return and purchase return slips."""
    return _save_subdir(RETURNS_FOLDER)


def resolve_purchase_bills_save_dir() -> str:
    """<save folder>\\Purchase Bills -- documents for a supplier (reorder lists)."""
    return _save_subdir(PURCHASE_BILLS_FOLDER)


def resolve_exports_save_dir() -> str:
    """<save folder>\\Exports -- reports and every CSV / Excel / PDF export."""
    return _save_subdir(EXPORTS_FOLDER)


def resolve_supplier_doc_save_dir() -> str:
    """Documents for a supplier (reorder lists) -- <save folder>\\Purchase Bills."""
    return resolve_purchase_bills_save_dir()


def resolve_sales_report_save_dir() -> str:
    """Schedule / sales report PDFs -- <save folder>\\Exports."""
    return resolve_exports_save_dir()


def schedule_report_save_folder_hint() -> str:
    """Human-readable folder path for schedule report PDFs."""
    return resolve_sales_report_save_dir()
