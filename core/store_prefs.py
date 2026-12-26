"""Each store keeps its own copy of the PC's shop settings files (owner, 14 Nov 2026).

Retail and its wholesale store are two stores on one PC, and the bill print settings,
billing columns, sales form, UPI, printer, bill folder, export and startup-alert settings were
files of the PC: changing one store's changed the other's. ``store_file(base, name)`` is the
path of ``name`` for the store that is open: ``<base>/store_prefs/<store key>/<name>``.

The first time a store reads one of these on this build, it starts from the PC's file as it
was (so no shop loses its settings with the update); from then on each store writes only its
own copy. With no store open the PC's file is used, as before.

PC settings that are not the shop's -- theme, font size, voice, updates, the sync mode --
stay one per PC and do not come through here.
"""
from __future__ import annotations

import logging
import os
import shutil

log = logging.getLogger(__name__)

DIR_NAME = "store_prefs"


def _store_key() -> str:
    try:
        from core.store_manager import get_active_store_key

        return str(get_active_store_key() or "").strip()
    except Exception:
        return ""


def _safe(key: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in key)


def store_dir(base_dir: str, store_key: str | None = None) -> str:
    """The open store's settings folder under ``base_dir`` ("" with no store)."""
    key = _store_key() if store_key is None else str(store_key or "").strip()
    if not key:
        return ""
    return os.path.join(base_dir, DIR_NAME, _safe(key))


def store_file(base_dir: str, filename: str, store_key: str | None = None) -> str:
    """Path of ``filename`` for the open store (see the module doc)."""
    shared = os.path.join(base_dir, filename)
    folder = store_dir(base_dir, store_key)
    if not folder:
        return shared
    path = os.path.join(folder, filename)
    try:
        # Callers write straight to the path (as they did to the PC's folder).
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        pass
    if not os.path.exists(path) and os.path.isfile(shared):
        try:
            tmp = path + ".copying"
            shutil.copy2(shared, tmp)
            os.replace(tmp, path)
        except OSError as exc:
            # Unreadable / locked: the store's own file is made on its next save.
            log.warning("store settings %s: first copy failed: %s", filename, exc)
    return path


def ensure_parent(path: str) -> None:
    """Make the folder of a settings file before it is written."""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
