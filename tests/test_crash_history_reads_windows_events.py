"""core/crash_history: the wevtutil text parser and the windows_events.log writer."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import crash_history  # noqa: E402

SAMPLE = """Event[0]:
  Log Name: Application
  Source: Application Error
  Date: 2026-12-27T09:12:33.0000000Z
  Event ID: 1000
  Task: Application Crashing Events
  Level: Error
  Description:
Faulting application name: SatpudaCore_Desktop.exe, version: 0.1.0.0, time stamp: 0x00000000
Faulting module name: ntdll.dll, version: 10.0.26100.1
Exception code: 0xc0000005

Event[1]:
  Log Name: Application
  Source: Application Error
  Date: 2026-12-26T18:00:00.0000000Z
  Event ID: 1000
  Description:
Faulting application name: notepad.exe, version: 1.0
"""


def test_parser_reads_date_id_source_and_description():
    evs = crash_history.parse_wevtutil_text(SAMPLE)
    assert len(evs) == 2
    assert evs[0]["id"] == "1000"
    assert evs[0]["source"] == "Application Error"
    assert evs[0]["date"].startswith("2026-12-27")
    assert "SatpudaCore_Desktop.exe" in evs[0]["text"]
    assert "ntdll.dll" in evs[0]["text"]


def test_writer_keeps_only_our_app_and_names_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(crash_history, "_run", lambda args: SAMPLE if args[2] == "Application" else "")
    summary = crash_history.write_windows_events(str(tmp_path))
    text = (tmp_path / "windows_events.log").read_text(encoding="utf-8")
    assert "SatpudaCore_Desktop.exe" in text
    assert "notepad.exe" not in text
    assert "1 crash/hang entries" in summary
    assert "0 PC start/shutdown entries" in summary


def test_dates_are_written_as_plain_local_time_without_the_misleading_z():
    assert crash_history.nice_date("2026-12-29T15:14:06.7970000Z") == "2026-12-29 15:14:06"
    assert crash_history.nice_date("2026-12-29T15:14:06") == "2026-12-29 15:14:06"
