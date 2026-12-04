"""The loader scans the QR but nothing reaches the PC (owner, 4 Dec 2026).

The receiver (core/mobile_import_server.py, 9123-9132) had no firewall rule of its own: it
lived on the Windows "allow access" pop-up for the engine, which sits behind the app and
does not cover a Public network. The Mobile Import screen now says when the rule is
missing and offers one Windows prompt that opens only those ports, only to the shop's own
network. Nothing here changes the firewall: the prompt is mocked.
"""
import unittest
from unittest import mock

from core.lan import firewall
from core import desktop_mobile_import_service as svc


class TheRule(unittest.TestCase):
    def test_only_the_receiver_ports_only_the_shop_network(self):
        delete, add = firewall.mobile_commands()
        self.assertIn('delete rule name="Satpuda Core Mobile Import"', delete)
        for part in ("dir=in", "action=allow", "protocol=TCP", "localport=9123-9132",
                     "remoteip=localsubnet", "profile=any"):
            self.assertIn(part, add)

    def test_the_lan_rules_are_untouched(self):
        self.assertNotIn("Mobile", " ".join(firewall.commands(8790, 8791)))


class TheScreen(unittest.TestCase):
    def test_a_running_receiver_says_whether_phones_can_reach_it(self):
        for present in (True, False, None):
            with mock.patch.object(firewall, "mobile_rule_present", return_value=present):
                out = svc._answer("http://192.168.1.5:9123/mobile-import", 9123, True)
            self.assertIs(out["firewall_open"], present)

    def test_a_stopped_receiver_does_not_look(self):
        with mock.patch.object(firewall, "mobile_rule_present") as look:
            out = svc._answer("", 0, False)
        look.assert_not_called()
        self.assertIsNone(out["firewall_open"])

    def test_the_button_asks_windows_once(self):
        from core.desktop_settings_service import import_action

        with mock.patch.object(firewall, "ask_to_allow_mobile", return_value={"ok": True}) as ask:
            self.assertEqual(import_action(None, {"action": "allow_mobile_firewall"}), {"ok": True})
        ask.assert_called_once()


if __name__ == "__main__":
    unittest.main()
