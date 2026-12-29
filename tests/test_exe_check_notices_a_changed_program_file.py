"""core/exe_check: the shop's program files are fingerprinted at every start and a
rewritten SatpudaCore_Desktop.exe (code appended after .reloc, the Paturda crash of
25-29 Dec 2026) is called out - on the first start by its shape, later by the change."""
from __future__ import annotations

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import exe_check  # noqa: E402


def make_pe(sections, stamp=0x6B325728, overlay=b"") -> bytes:
    """A minimal PE32+ file: DOS stub, COFF header, optional header, the given
    (name, bytes) sections laid out at 0x200 / 0x1000 alignment, then `overlay`."""
    e_lfanew = 0x80
    optsz = 240
    nsec = len(sections)
    falign, valign = 0x200, 0x1000
    hdr_end = e_lfanew + 4 + 20 + optsz + 40 * nsec
    first_raw = (hdr_end + falign - 1) // falign * falign
    raw, va, sec_hdrs, body = first_raw, 0x1000, b"", b""
    for name, data in sections:
        rsz = (len(data) + falign - 1) // falign * falign
        sec_hdrs += name.encode().ljust(8, b"\0") + struct.pack(
            "<IIIIIIHHI", len(data), va, rsz, raw, 0, 0, 0, 0, 0x60000020)
        body += data.ljust(rsz, b"\0")
        raw += rsz
        va += (len(data) + valign - 1) // valign * valign
    dos = (b"MZ" + b"\0" * (0x3C - 2) + struct.pack("<I", e_lfanew)).ljust(e_lfanew, b"\0")
    coff = struct.pack("<HHIIIHH", 0x8664, nsec, stamp, 0, 0, optsz, 0x22)
    opt = bytearray(optsz)
    struct.pack_into("<H", opt, 0, 0x20B)
    struct.pack_into("<I", opt, 56, va)          # SizeOfImage
    struct.pack_into("<I", opt, 60, first_raw)   # SizeOfHeaders
    pe = (dos + b"PE\0\0" + coff + bytes(opt) + sec_hdrs).ljust(first_raw, b"\0") + body
    return pe + overlay


CLEAN = [(".text", b"\x90" * 3000), (".rdata", b"r" * 700), (".reloc", b"\x01" * 100)]


def test_pe_summary_reads_the_header():
    path = os.path.join(os.path.dirname(__file__), "_tmp_clean.exe")
    try:
        open(path, "wb").write(make_pe(CLEAN))
        fp = exe_check.pe_summary(path)
    finally:
        os.remove(path)
    assert "error" not in fp
    assert fp["sections"] == [".text", ".rdata", ".reloc"]
    assert fp["pe_stamp"] == "0x6b325728"
    assert fp["size_of_image"] == 0x4000
    assert fp["overlay"] == 0
    assert fp["size"] > 3800 and len(fp["sha256"]) == 64


def _install(tmp_path, shell_bytes):
    app = tmp_path / "app"
    (app / "engine").mkdir(parents=True)
    (app / exe_check.SHELL_EXE).write_bytes(shell_bytes)
    # PyInstaller engine: its archive after the sections is normal, never an alarm.
    (app / "engine" / "SatpudaEngine.exe").write_bytes(make_pe(CLEAN, stamp=1) + b"PYZ" * 500)
    return str(app)


def test_first_start_records_later_starts_say_ok_and_a_rewrite_is_called_out(tmp_path):
    app = _install(tmp_path, make_pe(CLEAN))
    logs = str(tmp_path / "logs")

    first = exe_check.check(app, logs, "v1.0.14|b13f5b4b1234|2026-12-28")
    assert any("recorded 2 program files" in l for l in first)
    assert not any("!!!" in l for l in first)

    second = exe_check.check(app, logs, "v1.0.14|b13f5b4b1234|2026-12-28")
    assert any(l.startswith("[exe-check] OK") for l in second)

    # Overnight: a file infector appends ~540 KB of its own code to the shell exe.
    infected = make_pe(CLEAN + [(".vmp0", b"\xcc" * 0x83000)], stamp=0x6BE8D352)
    (tmp_path / "app" / exe_check.SHELL_EXE).write_bytes(infected)
    third = exe_check.check(app, logs, "v1.0.14|b13f5b4b1234|2026-12-28")
    alarm = [l for l in third if "!!!" in l]
    assert alarm, third
    text = " ".join(alarm)
    assert "CHANGED SINCE INSTALL" in text
    assert "SatpudaCore_Desktop.exe: size" in text
    assert "link stamp 0x6b325728 -> 0x6be8d352" in text
    assert "extra section '.vmp0'" in text
    assert "antivirus" in text
    # and the engine exe, whose overlay is by design, is not mentioned as an alarm
    assert "SatpudaEngine.exe" not in text

    log = (tmp_path / "logs" / exe_check.LOG_NAME).read_text(encoding="utf-8")
    assert log.count("[exe-check]") >= 3 and "CHANGED SINCE INSTALL" in log


def test_a_fresh_install_resets_the_baseline(tmp_path):
    app = _install(tmp_path, make_pe(CLEAN))
    logs = str(tmp_path / "logs")
    exe_check.check(app, logs, "v1.0.14|aaaa|2026-12-28")
    (tmp_path / "app" / exe_check.SHELL_EXE).write_bytes(
        make_pe([(".text", b"\x90" * 5000), (".reloc", b"\x01" * 80)], stamp=7))
    # the installer wrote a new marker -> new build, not tampering
    lines = exe_check.check(app, logs, "v1.0.14|bbbb|2026-12-29")
    assert any("recorded 2 program files" in l for l in lines)
    assert not any("!!!" in l for l in lines)


def test_bytes_appended_to_the_shell_are_flagged_on_the_very_first_start(tmp_path):
    app = _install(tmp_path, make_pe(CLEAN, overlay=b"\xcc" * 4096))
    lines = exe_check.check(app, str(tmp_path / "logs"), "k")
    assert any("4,096 bytes are appended after the last section" in l for l in lines)
