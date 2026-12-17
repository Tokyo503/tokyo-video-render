# -*- coding: utf-8 -*-
"""ACT_QUEUE=1 (free cloud runner): GitHub dispatch calls go to the Supabase act_queue; unset = unchanged."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


class ActQueue(unittest.TestCase):
    def test_repository_dispatch_is_queued(self):
        with mock.patch.dict(os.environ, {"ACT_QUEUE": "1"}), mock.patch.object(common, "sb") as sb:
            code, _ = common._req("https://api.github.com/repos/Tokyo503/tokyo-video-render/dispatches", "POST",
                                  {}, {"event_type": "render", "client_payload": {"slot_id": "s1"}})
        self.assertEqual(code, 204)
        sb.assert_called_once_with("POST", "act_queue", {"source": "agent", "event": "repository_dispatch",
                                   "workflow": None, "payload": {"action": "render", "client_payload": {"slot_id": "s1"}}},
                                   prefer="return=minimal")

    def test_workflow_dispatch_is_queued(self):
        with mock.patch.dict(os.environ, {"ACT_QUEUE": "1"}), mock.patch.object(common, "sb") as sb:
            common._req("https://api.github.com/repos/o/r/actions/workflows/agent-vault.yml/dispatches", "POST",
                        {}, {"ref": "main", "inputs": {"job": "notes"}})
        row = sb.call_args[0][2]
        self.assertEqual((row["event"], row["workflow"], row["payload"]), ("workflow_dispatch", "agent-vault.yml",
                                                                             {"inputs": {"job": "notes"}}))

    def test_off_by_default_and_other_calls_untouched(self):
        env = dict(os.environ); env.pop("ACT_QUEUE", None)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(common, "sb") as sb, \
                mock.patch.object(common.urllib.request, "urlopen", side_effect=OSError("net")):
            with self.assertRaises(OSError):
                common._req("https://api.github.com/repos/o/r/dispatches", "POST", {}, {"event_type": "render"})
        sb.assert_not_called()
        with mock.patch.dict(os.environ, {"ACT_QUEUE": "1"}), mock.patch.object(common, "sb") as sb, \
                mock.patch.object(common.urllib.request, "urlopen", side_effect=OSError("net")):
            with self.assertRaises(OSError):
                common._req("https://api.github.com/repos/o/r/releases", "POST", {}, {"tag_name": "x"})
        sb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
