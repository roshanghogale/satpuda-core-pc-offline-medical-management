"""Alerts & Monitoring files open after they are saved, even after a restart (4 Dec 2026).

Owner: "alert and monitoring chya files ... pdf save keli tr te opench nahi hot". A file
the Exports folder refused was saved to fallback_dir(), which Open did not accept once the
app restarted, and on a PC where the Exports folder could not be made Open failed for every
file. Temp folders only; nothing is really opened.
"""
from __future__ import annotations

import base64
import os
import shutil
import tempfile
import unittest
from unittest import mock

from core import saved_files


class SavedFilesOpen(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="sf_home_")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.opened: list[str] = []
        for p in (
            mock.patch.object(saved_files, "fallback_dir",
                              return_value=os.path.join(self.home, "Satpuda Exports")),
            mock.patch.object(saved_files.os, "startfile", side_effect=self.opened.append, create=True),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _restart(self):
        with saved_files._lock:
            saved_files._SAVED.clear()

    def test_a_file_the_exports_folder_refused_still_opens_after_a_restart(self):
        def refuse(*_a, **_k):
            raise PermissionError("Controlled folder access")

        raw = base64.b64encode(b"%PDF-1.4 alerts").decode()
        with mock.patch.object(saved_files, "reports_dir", side_effect=refuse):
            res = saved_files.save_base64("alerts.pdf", raw)
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["path"].startswith(os.path.join(self.home, "Satpuda Exports")), res)
            self._restart()
            # Exports still refused after the restart: Open must not fail for that.
            self.assertEqual(saved_files.open_file(res["path"]), {"ok": True})
        self.assertEqual(len(self.opened), 1)

    def test_a_file_outside_the_save_folders_is_still_refused(self):
        stray = os.path.join(self.home, "elsewhere.pdf")
        with open(stray, "wb") as fh:
            fh.write(b"%PDF")
        with mock.patch.object(saved_files, "reports_dir", return_value=os.path.join(self.home, "Exports")):
            self.assertFalse(saved_files.open_file(stray)["ok"])
        self.assertEqual(self.opened, [])

    def test_the_alerts_file_name_carries_one_date(self):
        from datetime import datetime

        when = datetime(2026, 12, 4, 20, 20)
        self.assertEqual(saved_files.dated_name("alerts.pdf", when), "alerts_2026-12-04_20-20.pdf")
        # Saved again (a copy, a retry): never a second stamp.
        self.assertEqual(saved_files.dated_name("alerts_2026-12-04_20-20.pdf", when), "alerts_2026-12-04_20-20.pdf")


if __name__ == "__main__":
    unittest.main()
