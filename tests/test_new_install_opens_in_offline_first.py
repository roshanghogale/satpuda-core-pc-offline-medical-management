"""A new install opens in offline-first (owner, 13 Dec 2026); a shop already running does not move.

A PC set up as a new Online shop carries a marker; while it is there the app's meta asks for the
Online -> offline-first switch-over on opening. Reaching offline-first removes it.
"""
from __future__ import annotations

import tempfile
import unittest
from unittest import mock

from core import desktop_api, sync_prefs


class NewInstallOpensInOfflineFirst(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = mock.patch.object(sync_prefs, "_appdata_dir", return_value=self._tmp.name)
        p.start()
        self.addCleanup(p.stop)
        k = mock.patch("core.store_link.get_local_android_key", return_value="SC-TEST-0001")
        k.start()
        self.addCleanup(k.stop)
        with open(sync_prefs._path(), "w", encoding="utf-8") as fh:
            fh.write("online")

    def test_a_shop_already_running_online_stays_online(self) -> None:
        self.assertFalse(desktop_api._offline_first_auto("online"))

    def test_a_new_install_asks_for_the_switch_on_opening(self) -> None:
        sync_prefs.mark_offline_first_on_open()
        self.assertTrue(desktop_api._offline_first_auto("online"))

    def test_only_an_online_pc_is_switched(self) -> None:
        sync_prefs.mark_offline_first_on_open()
        self.assertFalse(desktop_api._offline_first_auto("offline"))
        self.assertFalse(desktop_api._offline_first_auto("offline_first"))

    def test_no_key_no_switch(self) -> None:
        sync_prefs.mark_offline_first_on_open()
        with mock.patch("core.store_link.get_local_android_key", return_value=""):
            self.assertFalse(desktop_api._offline_first_auto("online"))

    def test_reaching_offline_first_ends_it(self) -> None:
        sync_prefs.mark_offline_first_on_open()
        sync_prefs.set_sync_mode(sync_prefs.MODE_OFFLINE_FIRST)
        self.assertFalse(sync_prefs.offline_first_on_open_pending())
        # Later chosen Online in Settings: not switched back on the next opening.
        sync_prefs.set_sync_mode(sync_prefs.MODE_ONLINE)
        self.assertFalse(desktop_api._offline_first_auto("online"))


if __name__ == "__main__":
    unittest.main()
