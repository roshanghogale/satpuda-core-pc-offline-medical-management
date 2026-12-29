"""
Start the local Python API used by the Tauri desktop UI.

Usage (from repo root):
  python run_desktop_api.py

Then in another terminal:
  cd desktop
  npm run tauri dev
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import datetime

# Match main.py: point HTTPS at a real CA bundle before any request is made.
try:
    from core.ssl_utils import configure_ssl_certificates
    configure_ssl_certificates()
except Exception:
    pass

def _repo_root() -> str:
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        # Tauri standalone: .../SatpudaCore_Desktop_Win10/engine/SatpudaEngine.exe
        parent = os.path.dirname(exe_dir)
        if (
            os.path.basename(exe_dir).lower() == "engine"
            and os.path.isfile(os.path.join(parent, "SatpudaCore_Desktop.exe"))
        ):
            return parent
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


ROOT = _repo_root()
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _ensure_python_310() -> None:
    """Tauri `py -3` can launch 3.8; PEP 604 `X | None` types need 3.10+."""
    if getattr(sys, "frozen", False) or sys.version_info >= (3, 10):
        return
    local = os.environ.get("LOCALAPPDATA") or ""
    here = os.path.abspath(__file__)
    for ver in ("Python313", "Python312", "Python311", "Python310"):
        exe = os.path.join(local, "Programs", "Python", ver, "python.exe")
        if not os.path.isfile(exe):
            continue
        if os.path.normcase(os.path.abspath(exe)) == os.path.normcase(
            os.path.abspath(sys.executable)
        ):
            continue
        print(
            f"Re-launching desktop engine with {exe} "
            f"(need 3.10+, this is {sys.version.split()[0]})",
            flush=True,
        )
        raise SystemExit(subprocess.call([exe, here, *sys.argv[1:]]))
    print(
        f"ERROR: Desktop engine needs Python 3.10 or newer. "
        f"This process is {sys.version.split()[0]}. "
        f"Install Python 3.13 or run: py -3.13 run_desktop_api.py",
        flush=True,
    )
    raise SystemExit(1)


class _StampedStream:
    """stdout/stderr wrapper: every line starts with the local time. The engine log
    had no times at all, so "when did it stop" could not be answered (28 Dec 2026)."""

    def __init__(self, raw):
        self._raw = raw
        self._at_line_start = True

    def write(self, text):
        if not text:
            return 0
        out = []
        for piece in text.splitlines(True):
            if self._at_line_start and piece.strip():
                out.append(datetime.now().strftime("%Y-%m-%d %H:%M:%S "))
            out.append(piece)
            self._at_line_start = piece.endswith("\n")
        n = self._raw.write("".join(out))
        try:
            self._raw.flush()
        except Exception:
            pass
        return n

    def __getattr__(self, name):
        return getattr(self._raw, name)


def _install_engine_diagnostics() -> None:
    """Timestamps, a startup header, tracebacks for every thread, an exit line, and a
    heartbeat every 10 minutes -- so desktop_api.log shows how far the day got."""
    import atexit
    import threading
    import traceback

    if os.environ.get("SATPUDA_PLAIN_LOG") != "1":
        sys.stdout = _StampedStream(sys.stdout)
        sys.stderr = _StampedStream(sys.stderr)
    try:
        from core.app_version import version_label
        ver = version_label()
    except Exception:
        ver = "?"
    print(f"==== Satpuda engine starting: {ver} pid {os.getpid()} exe {sys.executable} ====", flush=True)

    def _hook(exc_type, exc, tb):
        print("UNHANDLED ERROR in main thread:\n" + "".join(traceback.format_exception(exc_type, exc, tb)), flush=True)
    sys.excepthook = _hook

    def _thook(args):
        print(f"UNHANDLED ERROR in thread {args.thread.name if args.thread else '?'}:\n"
              + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)), flush=True)
    threading.excepthook = _thook

    atexit.register(lambda: print("==== Satpuda engine exiting (Python shutdown; a kill by the window or "
                                  "another program leaves no such line) ====", flush=True))

    def _beat():
        while True:
            threading.Event().wait(600)
            print("[alive]", flush=True)
    threading.Thread(target=_beat, daemon=True, name="Heartbeat").start()


def main() -> int:
    _ensure_python_310()
    _install_engine_diagnostics()
    if getattr(sys, "frozen", False):
        from core.frozen_appdata_setup import setup_frozen_appdata

        setup_frozen_appdata(chdir=True)
        try:
            from core.crash_history import start_in_background
            from core.exe_check import start_in_background as start_exe_check
            from core.license_manager import _appdata_dir

            start_in_background(os.path.join(_appdata_dir(), "logs"))
            # Were our .exe files rewritten since the install? (Paturda, Dec 2026)
            start_exe_check(os.path.join(_appdata_dir(), "logs"))
        except Exception as exc:
            print(f"crash history not started: {exc}", flush=True)
    else:
        dev_root = os.path.dirname(os.path.abspath(__file__))
        os.chdir(dev_root)

    try:
        from core.layout_config import repair_layout_config_file

        repair_layout_config_file()
    except Exception:
        pass

    from core.desktop_bundle_imports import preload_desktop_services

    # Import heavy modules off the listen path so /api/health can bind sooner.
    threading.Thread(
        target=preload_desktop_services,
        daemon=True,
        name="PreloadDesktop",
    ).start()

    from core.store_manager import (
        ensure_registry_on_startup,
        ensure_startup_migration,
        get_active_db_path,
    )
    from core.sync_prefs import is_online_mode

    try:
        ensure_registry_on_startup()
        ensure_startup_migration()
    except Exception as exc:
        print(f"Store init warning: {exc}")

    try:
        from core.online_guard import start_connectivity_monitor

        start_connectivity_monitor()
    except Exception:
        pass

    if is_online_mode():
        # Same as main.py _init_database: Online is server-only.
        # Do not require (or open) stores/<key>/veterinary.db.
        # Migrate gate also runs inside start_desktop_api — do not duplicate it here.
        print("Online mode: server-only (local store DB ignored)", flush=True)
        print(f"Active store path (unused): {get_active_db_path()}", flush=True)
    else:
        db_path = get_active_db_path()
        print(f"Active DB: {db_path}", flush=True)
        if not os.path.isfile(db_path):
            try:
                from core.store_manager import ensure_active_store_db_exists

                db_path = ensure_active_store_db_exists()
                print(f"Created offline store DB: {db_path}", flush=True)
            except Exception as exc:
                print(
                    "ERROR: Database file not found. Open the Tk app once "
                    f"to create a store, then retry. ({exc})",
                    flush=True,
                )
                return 1

    from core.desktop_api import serve_forever_blocking

    serve_forever_blocking()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
