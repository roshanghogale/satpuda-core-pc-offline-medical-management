"""Sync mode preference — offline (local SQLite) vs online (server-only).

Only administrators may change sync mode (see database_tab Administrator panel).
Default: offline.
"""
from __future__ import annotations

import os

MODE_OFFLINE = 'offline'   # Local SQLite + Google Drive backup/restore
MODE_ONLINE = 'online'     # Server-only business data (no persistent store DB)
# Local SQLite copy kept in step with the server in the background (core/offline_first).
# Every local code path treats it as Offline: is_offline_mode() is True, is_online_mode() False.
MODE_OFFLINE_FIRST = 'offline_first'

_VALID = frozenset({MODE_OFFLINE, MODE_ONLINE, MODE_OFFLINE_FIRST})
_DEFAULT = MODE_OFFLINE
_FILENAME = 'sync_mode.txt'


def _appdata_dir() -> str:
    from core.license_manager import _appdata_dir as _dir
    return _dir()


def _path() -> str:
    return os.path.join(_appdata_dir(), _FILENAME)


def get_sync_mode() -> str:
    # A report an Online PC answers from its copy of the books (core/online_report_copy.py)
    # runs as Offline on that copy, in that request's thread only.
    try:
        from core.online_report_copy import mode_override

        forced = mode_override()
        if forced:
            return forced
    except Exception:
        pass
    try:
        p = _path()
        if os.path.isfile(p):
            mode = open(p, encoding='utf-8').read().strip().lower()
            if mode in _VALID:
                return mode
    except Exception:
        pass
    return _DEFAULT


def set_sync_mode(mode: str) -> None:
    mode = (mode or '').strip().lower()
    if mode not in _VALID:
        raise ValueError(f'Invalid sync mode: {mode}')
    previous = get_sync_mode()
    os.makedirs(os.path.dirname(_path()), exist_ok=True)
    with open(_path(), 'w', encoding='utf-8') as fh:
        fh.write(mode)
    if mode == MODE_OFFLINE_FIRST:
        clear_offline_first_on_open()
    if previous == MODE_OFFLINE and mode == MODE_ONLINE:
        # Server-only Online: no bootstrap download / watermark seed.
        try:
            from core.sync_bootstrap import clear_pending_bootstrap, mark_bootstrap_done
            clear_pending_bootstrap()
            mark_bootstrap_done()
        except Exception:
            pass
    if previous == MODE_ONLINE and mode == MODE_OFFLINE:
        # Leaving Online: ensure a local store DB exists for Offline work.
        try:
            from core.store_manager import ensure_active_store_db_exists
            ensure_active_store_db_exists()
        except Exception:
            try:
                from core.master_medicine_cloud import on_switch_to_offline_download
                on_switch_to_offline_download()
            except Exception as exc:
                print(f'[sync_prefs] Offline switch prep: {exc}')


# Owner, 13 Dec 2026: a NEW install opens in offline-first. A PC set up here as a new Online
# shop (the installer's sign-up, or "I already have a shop" on a fresh PC) gets this marker;
# while it is there and the PC is Online, the app runs the Online -> offline-first switch-over
# on opening (desktop_api._offline_first_auto). Reaching offline-first removes it. Shops that
# were already running never get it, so they stay on the mode they chose.
_FIRST_OPEN_FILE = 'offline_first_on_open.txt'


def _first_open_path() -> str:
    return os.path.join(_appdata_dir(), _FIRST_OPEN_FILE)


def mark_offline_first_on_open() -> None:
    try:
        os.makedirs(os.path.dirname(_first_open_path()), exist_ok=True)
        with open(_first_open_path(), 'w', encoding='utf-8') as fh:
            fh.write('new install: switch to offline-first when the app opens\n')
    except OSError:
        pass


def offline_first_on_open_pending() -> bool:
    try:
        return os.path.isfile(_first_open_path())
    except OSError:
        return False


def clear_offline_first_on_open() -> None:
    try:
        os.remove(_first_open_path())
    except OSError:
        pass


def is_offline_mode() -> bool:
    return get_sync_mode() in (MODE_OFFLINE, MODE_OFFLINE_FIRST)


def is_offline_first() -> bool:
    return get_sync_mode() == MODE_OFFLINE_FIRST


def is_online_mode() -> bool:
    return get_sync_mode() == MODE_ONLINE


def mode_label(mode: str | None = None) -> str:
    m = mode or get_sync_mode()
    return {
        MODE_OFFLINE: 'Offline — local SQLite + Google Drive',
        MODE_OFFLINE_FIRST: 'Offline-first — this PC works on its own copy and keeps it in step with the server',
        MODE_ONLINE: (
            'Online — server-only (no local store DB; '
            'migrate via Push or Drive restore→push→delete)'
        ),
    }.get(m, m)
