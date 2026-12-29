"""What Windows itself saw of the last days: our app crashing or hanging, and the PC
shutting down or restarting. Written next to the engine log at every start so the
shop's "the app closed on its own" has something to read (owner, 28 Dec 2026).

Two queries through wevtutil (present on every Windows since Vista, no admin needed for
the Application and System logs):
  * Application log: Application Error / Application Hang / Windows Error Reporting
    events whose text names our processes (app.exe, the engine, WebView2).
  * System log: 41 (lost power), 1074 (a process asked for shutdown/restart, e.g. Windows
    Update), 6005/6006 (event log started/stopped = boot/shutdown), 6008 (dirty shutdown).
Output: <logs>/windows_events.log (rewritten each run, newest first) and one summary line
on stdout for desktop_api.log.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from datetime import datetime

OUR_NAMES = ("satpuda", "msedgewebview2", "webview2")
_WEEK_MS = 7 * 24 * 3600 * 1000


def _run(args: list[str]) -> str:
    proc = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=40, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
    )
    return proc.stdout or ""


def parse_wevtutil_text(text: str) -> list[dict]:
    """wevtutil /f:text output -> [{date, id, source, text}] in the order given."""
    events: list[dict] = []
    cur: dict | None = None
    desc_lines: list[str] = []
    in_desc = False

    def close() -> None:
        if cur is not None:
            cur["text"] = " ".join(x.strip() for x in desc_lines if x.strip())[:600]
            events.append(cur)

    for line in text.splitlines():
        if line.startswith("Event["):
            close()
            cur = {"date": "", "id": "", "source": "", "text": ""}
            desc_lines = []
            in_desc = False
            continue
        if cur is None:
            continue
        if in_desc:
            desc_lines.append(line)
            continue
        m = re.match(r"\s*(Date|Event ID|Source):\s*(.*)$", line)
        if m:
            key = {"Date": "date", "Event ID": "id", "Source": "source"}[m.group(1)]
            cur[key] = m.group(2).strip()
        elif re.match(r"\s*Description:", line):
            in_desc = True
            desc_lines.append(line.split(":", 1)[1])
    close()
    return events


def _app_events() -> list[dict]:
    q = ("*[System[Provider[@Name='Application Error' or @Name='Application Hang' "
         f"or @Name='Windows Error Reporting'] and TimeCreated[timediff(@SystemTime) <= {_WEEK_MS}]]]")
    evs = parse_wevtutil_text(_run(["wevtutil", "qe", "Application", f"/q:{q}", "/rd:true", "/c:300", "/f:text"]))
    return [e for e in evs if any(n in e["text"].lower() for n in OUR_NAMES)]


def _system_events() -> list[dict]:
    q = ("*[System[(EventID=41 or EventID=1074 or EventID=6005 or EventID=6006 or EventID=6008) "
         f"and TimeCreated[timediff(@SystemTime) <= {_WEEK_MS}]]]")
    return parse_wevtutil_text(_run(["wevtutil", "qe", "System", f"/q:{q}", "/rd:true", "/c:100", "/f:text"]))


_MEANING = {
    "41": "PC lost power or was switched off without shutdown",
    "1074": "shutdown/restart asked for by a program or user",
    "6005": "Windows started",
    "6006": "Windows shut down normally",
    "6008": "previous shutdown was unexpected",
}


def nice_date(raw: str) -> str:
    """wevtutil's '2026-12-29T15:14:06.7970000Z' -> '2026-12-29 15:14:06'. The time is
    the PC's local time already; the Z it prints is not UTC (checked against our own
    logs, 29 Dec 2026), so it only misled whoever read the file."""
    return re.sub(r"\.\d+Z?$", "", raw.strip()).replace("T", " ")


def write_windows_events(logs_dir: str) -> str:
    """Write windows_events.log; return the one-line summary."""
    app = _app_events()
    sysev = _system_events()
    out = os.path.join(logs_dir, "windows_events.log")
    lines = [f"Windows events about Satpuda Core, last 7 days, written {datetime.now():%Y-%m-%d %H:%M:%S}", ""]
    lines.append(f"== Our app crashing or hanging (Application log): {len(app)} ==")
    for e in app:
        lines.append(f"{nice_date(e['date'])}  [{e['source']} {e['id']}]  {e['text']}")
    lines.append("")
    lines.append(f"== PC start / shutdown / restart (System log): {len(sysev)} ==")
    for e in sysev:
        lines.append(f"{nice_date(e['date'])}  [{e['id']} {_MEANING.get(e['id'], '')}]  {e['text'][:200]}")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return (f"[crash-history] last 7 days: {len(app)} crash/hang entries about our app, "
            f"{len(sysev)} PC start/shutdown entries -> {out}")


def start_in_background(logs_dir: str) -> None:
    """Run write_windows_events a few seconds after start, off the listen path. Windows only."""
    if not sys.platform.startswith("win"):
        return

    def _go() -> None:
        try:
            threading.Event().wait(8)
            print(write_windows_events(logs_dir), flush=True)
        except Exception as exc:  # never let diagnostics hurt the app
            print(f"[crash-history] skipped: {exc}", flush=True)

    threading.Thread(target=_go, daemon=True, name="CrashHistory").start()
