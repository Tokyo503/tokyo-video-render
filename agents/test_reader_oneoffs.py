# -*- coding: utf-8 -*-
"""2026-11-30: one-off test keys (t2-addons-*, t2-thumbtest) are never stalled heartbeats in the guard brief."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guards_ops  # noqa: E402


def key(verdict, at="2026-11-06 01:53"):
    return {"verdict": verdict, "checked_at": at, "needs_action": "no", "writer": "gh:addons", "payload": {}}


class ReaderOneOffs(unittest.TestCase):
    def test_one_offs_skipped(self):
        ops = {"t2-addons-habibi": key("HABIBI-CLEARER"), "t2-addons-transcribe": key("TRANSCRIBE-BETTER"),
               "t2-addons-anything-new": key("X-OK"), "t2-thumbtest": dict(key("THUMBTEST-OK"), writer="gh:youtube")}
        b = guards_ops.reader_brief([], ops)
        self.assertEqual(b["stale"], 0, b["stale_lines"])
        self.assertEqual(b["bad"], 0, b["bad_lines"])

    def test_real_heartbeat_still_stale(self):
        b = guards_ops.reader_brief([], {"t2-writer": dict(key("WRITER-OK"), writer="gh:writer")})
        self.assertEqual(b["stale"], 1)


if __name__ == "__main__":
    unittest.main()
