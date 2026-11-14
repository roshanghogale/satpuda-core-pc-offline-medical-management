"""A report PDF must come out even when Windows will not rename the finished .part file
(31 Oct 2026: "[WinError 5] Access is denied: '...pdf.part' -> '...pdf'" on the Doctor
Margin report -- the antivirus had the new file open), and even when the Exports folder
refuses files altogether ("Controlled folder access" guarding Documents)."""
from __future__ import annotations

import base64
import os
import tempfile
import unittest
from unittest import mock

import core.saved_files as sf


class RenameRefused(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="saved_files_")
        self.real_replace = os.replace

    def test_a_rename_refused_for_a_moment_is_tried_again(self):
        calls = []

        def busy_then_free(src, dst):
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            return self.real_replace(src, dst)

        with mock.patch("core.saved_files.os.replace", busy_then_free), mock.patch("time.sleep"):
            path = sf.save_bytes("report.pdf", b"%PDF-1.4 data", self.tmp)
        self.assertEqual(len(calls), 3)
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), b"%PDF-1.4 data")
        self.assertFalse(os.path.exists(path + ".part"))

    def test_a_rename_never_allowed_writes_the_real_name_directly(self):
        def refused(src, dst):
            raise PermissionError(5, "Access is denied")

        with mock.patch("core.saved_files.os.replace", refused), mock.patch("time.sleep"):
            path = sf.save_bytes("doctor_bill_profit.pdf", b"%PDF-1.4 data", self.tmp)
        self.assertTrue(path.endswith(".pdf"))
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), b"%PDF-1.4 data")
        self.assertFalse(os.path.exists(path + ".part"))
        self.assertEqual(sf._allowed(path), os.path.normcase(os.path.abspath(path)))

    def test_an_exports_folder_that_refuses_files_sends_them_elsewhere(self):
        guarded = os.path.join(self.tmp, "Documents", "Exports")
        other = os.path.join(self.tmp, "Satpuda Exports")
        real_save = sf.save_bytes

        def save(filename, raw, folder="", **kw):
            if not folder:
                raise PermissionError(5, "Access is denied", os.path.join(guarded, filename))
            return real_save(filename, raw, folder, **kw)

        with mock.patch("core.saved_files.save_bytes", save), \
                mock.patch("core.saved_files.fallback_dir", lambda: other):
            out = sf.save_base64("report.pdf", base64.b64encode(b"%PDF-1.4 data").decode())
        self.assertTrue(out["ok"], out)
        self.assertEqual(os.path.dirname(out["path"]), other)
        self.assertIn("refused", out["message"])

    def test_when_both_folders_refuse_the_first_reason_is_shown(self):
        def save(filename, raw, folder="", **kw):
            raise PermissionError(5, "Access is denied", folder or "Exports")

        with mock.patch("core.saved_files.save_bytes", save):
            out = sf.save_base64("report.pdf", base64.b64encode(b"x").decode())
        self.assertFalse(out["ok"])
        self.assertIn("Exports", out["error"])


if __name__ == "__main__":
    unittest.main()
