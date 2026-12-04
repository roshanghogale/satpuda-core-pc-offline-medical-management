"""The offline-first worker renews its store token (4 Dec 2026).

A store session lasts 7 days. The worker took the token once, when it started, and used it for
ever: once it ran out every push was refused "Invalid or expired token" (401) until the app was
restarted, so the PC's bills reached neither the server nor the shop's phone (store 127 and two
more PCs on 4 Dec). Now each cycle takes the store's current token, and a 401 re-pairs.
"""
from __future__ import annotations

import unittest
from unittest import mock

from core.offline_first import client, worker as W


class _Cycle:
    def __init__(self, owner, fail_first: bool):
        self.owner = owner
        self.fail_first = fail_first
        self.seen = []

    def run_once(self):
        self.seen.append(client._token())
        if self.fail_first and len(self.seen) == 1:
            raise RuntimeError("Invalid or expired token")
        self.owner._stop.set()
        return {}

    def _c(self):
        raise RuntimeError("no file in this test")

    def close(self):
        pass


def _worker(fail_first=False):
    w = W.Worker.__new__(W.Worker)
    w.token = "OLD-EXPIRED"
    w.store_key = "Store_Test"
    w._stop = mock.MagicMock()
    stopped = {"v": False}
    w._stop.is_set.side_effect = lambda: stopped["v"]
    w._stop.set.side_effect = lambda: stopped.__setitem__("v", True)
    w._kick = mock.MagicMock()
    w.last = {}
    w.cycle = _Cycle(w, fail_first)
    return w


class WorkerRenewsItsToken(unittest.TestCase):
    def test_each_cycle_uses_the_stores_current_token(self):
        w = _worker()
        with mock.patch.object(W, "_active_store_key", return_value="Store_Test"), \
             mock.patch("core.server_api.store_token_for_active", return_value="NEW") as tok:
            w._run()
        self.assertEqual(w.cycle.seen, ["NEW"])
        tok.assert_called_with(force_pair=False)

    def test_a_refused_token_is_paired_again(self):
        w = _worker(fail_first=True)
        calls = []

        def token_for_active(force_pair=False):
            calls.append(force_pair)
            return "PAIRED" if force_pair else "STALE"

        with mock.patch.object(W, "_active_store_key", return_value="Store_Test"), \
             mock.patch("core.server_api.store_token_for_active", side_effect=token_for_active):
            w._run()
        self.assertEqual(calls, [False, True])
        self.assertEqual(w.cycle.seen, ["STALE", "PAIRED"])

    def test_never_another_stores_token(self):
        w = _worker()
        with mock.patch.object(W, "_active_store_key", return_value="Store_Other"), \
             mock.patch("core.server_api.store_token_for_active", return_value="OTHER") as tok:
            w._run()
        tok.assert_not_called()
        self.assertEqual(w.cycle.seen, ["OLD-EXPIRED"])

    def test_offline_keeps_the_token_it_has(self):
        w = _worker()
        with mock.patch.object(W, "_active_store_key", return_value="Store_Test"), \
             mock.patch("core.server_api.store_token_for_active", side_effect=OSError("offline")):
            w._run()
        self.assertEqual(w.cycle.seen, ["OLD-EXPIRED"])


if __name__ == "__main__":
    unittest.main()
