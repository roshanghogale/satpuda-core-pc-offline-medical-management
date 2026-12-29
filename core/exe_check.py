"""Are our program files still the ones the installer put here?

Radhaswami Medical (Paturda), 25-29 Dec 2026: the window closed on its own about
33 seconds after every start, on every build, only at that shop. Windows Error
Reporting placed the crash INSIDE SatpudaCore_Desktop.exe, at an address 0x83dfc
bytes PAST the end of the exe we shipped - the same distance in three different
builds. Something on that PC appends its own code to .exe files after they are
installed (a file-infecting virus does exactly this). Every update worked until
the next restart, when the fresh exe was rewritten again.

So at every engine start (a few seconds in, off the listen path, next to the
Windows-events collector) this module fingerprints the .exe files of the install:
size, sha256 and the PE header (link stamp, SizeOfImage, section names, bytes
after the last section). The first fingerprint of each install is remembered in
<logs>/exe_fingerprints.json; every later start is compared with it, and the
verdict goes to <logs>/exe_check.log and to the engine log (desktop_api.log).

The Tauri shell exe ends with its .reloc section and carries nothing after it,
so an extra section or appended bytes is flagged even on the very first start,
before any baseline exists. The engine exe is PyInstaller: its archive sits
after the sections by design, so only a CHANGE is reported for it.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import threading
from datetime import datetime
from typing import Dict, List, Optional

SHELL_EXE = "SatpudaCore_Desktop.exe"
FINGERPRINTS_NAME = "exe_fingerprints.json"
LOG_NAME = "exe_check.log"
_LOG_MAX = 512 * 1024

ADVICE = ("Something on this PC rewrites .exe files after they are installed - a "
          "file-infecting virus does this - and the window then closes on its own "
          "about 30 s after start. Run a full antivirus scan (Windows Security > Virus & "
          "threat protection > Scan options > Microsoft Defender Offline scan), then "
          "Satpuda installer > Repair / Reinstall. Bills and settings are not program "
          "files; they stay.")


def pe_summary(path: str) -> dict:
    """size, sha256 and PE header facts of one exe. Never raises: {'error': ...}."""
    out: dict = {"size": 0, "sha256": "", "pe_stamp": "", "size_of_image": 0,
                 "sections": [], "overlay": 0}
    try:
        h = hashlib.sha256()
        size = 0
        with open(path, "rb") as fh:
            head = fh.read(16384)
            h.update(head)
            size += len(head)
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                size += len(chunk)
        out["size"] = size
        out["sha256"] = h.hexdigest()
        if head[:2] != b"MZ" or len(head) < 0x40:
            out["error"] = "not a Windows exe (no MZ header)"
            return out
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        if head[pe:pe + 4] != b"PE\0\0":
            out["error"] = "no PE header"
            return out
        nsec = struct.unpack_from("<H", head, pe + 6)[0]
        stamp = struct.unpack_from("<I", head, pe + 8)[0]
        optsz = struct.unpack_from("<H", head, pe + 20)[0]
        out["pe_stamp"] = f"0x{stamp:08x}"
        out["size_of_image"] = struct.unpack_from("<I", head, pe + 24 + 56)[0]
        so = pe + 24 + optsz
        names: List[str] = []
        end = 0
        for i in range(nsec):
            base = so + 40 * i
            if base + 40 > len(head):
                break
            name = head[base:base + 8].rstrip(b"\0").decode("ascii", "replace")
            _vsz, _va, rsz, rptr = struct.unpack_from("<IIII", head, base + 8)
            names.append(name)
            end = max(end, rptr + rsz)
        out["sections"] = names
        out["overlay"] = max(0, size - end) if end else 0
    except Exception as exc:  # unreadable, locked, vanished
        out["error"] = str(exc)
    return out


def app_dir_from_engine() -> Optional[str]:
    """<install>\\app when the frozen engine runs from <install>\\app\\engine."""
    if not getattr(sys, "frozen", False):
        return None
    d = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.basename(d).lower() == "engine":
        return os.path.dirname(d)
    return d


def program_files(app_dir: str) -> List[str]:
    """The .exe files of the install, relative to app_dir: app\\, engine\\, tools\\."""
    out: List[str] = []
    for sub in ("", "engine", "tools"):
        d = os.path.join(app_dir, sub) if sub else app_dir
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if n.lower().endswith(".exe") and os.path.isfile(os.path.join(d, n)):
                out.append(os.path.join(sub, n) if sub else n)
    return out


def looks_tampered(rel_name: str, fp: dict) -> str:
    """Why this file cannot be the one we ship, or '' - known for the shell exe only."""
    if os.path.basename(rel_name).lower() != SHELL_EXE.lower() or fp.get("error"):
        return ""
    secs = fp.get("sections") or []
    if secs and secs[-1] != ".reloc":
        return f"an extra section '{secs[-1]}' sits after .reloc"
    if fp.get("overlay", 0) > 0:
        return f"{fp['overlay']:,} bytes are appended after the last section"
    return ""


def _n(v: int) -> str:
    return f"{v:,}"


def compare(rel_name: str, old: dict, new: dict) -> List[str]:
    """Human sentences for what changed between two fingerprints of one file."""
    diffs: List[str] = []
    if old.get("size") != new.get("size"):
        delta = int(new.get("size", 0)) - int(old.get("size", 0))
        diffs.append(f"size {_n(int(old.get('size', 0)))} -> {_n(int(new.get('size', 0)))} ({delta:+,})")
    if old.get("sha256") != new.get("sha256"):
        diffs.append(f"sha256 {str(old.get('sha256', ''))[:12]} -> {str(new.get('sha256', ''))[:12]}")
    if old.get("pe_stamp") != new.get("pe_stamp"):
        diffs.append(f"link stamp {old.get('pe_stamp')} -> {new.get('pe_stamp')}")
    if old.get("size_of_image") != new.get("size_of_image"):
        diffs.append(f"SizeOfImage 0x{int(old.get('size_of_image', 0)):x} -> 0x{int(new.get('size_of_image', 0)):x}")
    if (old.get("sections") or []) != (new.get("sections") or []):
        diffs.append(f"sections {old.get('sections')} -> {new.get('sections')}")
    if old.get("overlay") != new.get("overlay"):
        diffs.append(f"bytes after the last section {_n(int(old.get('overlay', 0)))} -> {_n(int(new.get('overlay', 0)))}")
    return diffs


def install_key() -> str:
    """One string per install/update/repair, from the installer's marker."""
    try:
        from core.github_updater import installed_build_record

        rec = installed_build_record() or {}
    except Exception:
        rec = {}
    if not rec:
        return "no-install-marker"
    return f"{rec.get('tag', '')}|{str(rec.get('sha256', ''))[:12]}|{rec.get('installedAt', '')}"


def _append_log(logs_dir: str, lines: List[str]) -> None:
    path = os.path.join(logs_dir, LOG_NAME)
    try:
        if os.path.isfile(path) and os.path.getsize(path) > _LOG_MAX:
            os.replace(path, path + ".1")
    except OSError:
        pass
    stamp = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
    with open(path, "a", encoding="utf-8") as fh:
        for line in lines:
            fh.write(f"{stamp} {line}\n")


def check(app_dir: str, logs_dir: str, key: str = "") -> List[str]:
    """Fingerprint the install's exes, compare with the remembered baseline of this
    install (or record one), append the verdict to exe_check.log, return the lines."""
    os.makedirs(logs_dir, exist_ok=True)
    files = program_files(app_dir)
    now: Dict[str, dict] = {rel: pe_summary(os.path.join(app_dir, rel)) for rel in files}
    base_path = os.path.join(logs_dir, FINGERPRINTS_NAME)
    baseline: dict = {}
    try:
        with open(base_path, encoding="utf-8") as fh:
            baseline = json.load(fh)
    except Exception:
        baseline = {}

    lines: List[str] = []
    alarms: List[str] = []
    for rel, fp in now.items():
        why = looks_tampered(rel, fp)
        if why:
            alarms.append(f"{rel} is not the file we ship: {why}")

    fresh = not baseline or baseline.get("install_key") != key or not isinstance(baseline.get("files"), dict)
    if fresh:
        with open(base_path, "w", encoding="utf-8") as fh:
            json.dump({"install_key": key, "recorded": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "files": now},
                      fh, indent=1)
        listing = ", ".join(f"{rel} {_n(int(fp.get('size', 0)))} B" for rel, fp in now.items())
        lines.append(f"[exe-check] recorded {len(now)} program files for install {key}: {listing}")
    else:
        old_files: Dict[str, dict] = baseline["files"]
        changed: List[str] = []
        for rel, fp in now.items():
            if rel not in old_files:
                changed.append(f"{rel} is new since the baseline")
                continue
            d = compare(rel, old_files[rel], fp)
            if d:
                changed.append(f"{rel}: " + "; ".join(d))
        for rel in old_files:
            if rel not in now:
                changed.append(f"{rel} is missing")
        if changed:
            alarms = [f"CHANGED SINCE INSTALL ({baseline.get('recorded', '?')}): " + " | ".join(changed)] + alarms
        else:
            lines.append(f"[exe-check] OK: {len(now)} program files unchanged since install "
                         f"{key} (recorded {baseline.get('recorded', '?')})")
    for a in alarms:
        lines.append(f"[exe-check] !!! {a}. {ADVICE}")
    _append_log(logs_dir, lines)
    return lines


def start_in_background(logs_dir: str, app_dir: Optional[str] = None) -> None:
    """Run check() about ten seconds after start, off the listen path. Windows, frozen only."""
    if not sys.platform.startswith("win"):
        return
    app_dir = app_dir or app_dir_from_engine()
    if not app_dir:
        return

    def _go() -> None:
        try:
            threading.Event().wait(10)
            for line in check(app_dir, logs_dir, install_key()):
                print(line, flush=True)
        except Exception as exc:  # never let diagnostics hurt the app
            print(f"[exe-check] skipped: {exc}", flush=True)

    threading.Thread(target=_go, daemon=True, name="ExeCheck").start()
