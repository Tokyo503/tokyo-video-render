# -*- coding: utf-8 -*-
"""2026-12-18: a failed TikTok/Facebook/Instagram leg keeps its reason in the run note (E2's TT-FAIL had none)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publisher  # noqa: E402


class FailReason(unittest.TestCase):
    def test_json_message(self):
        self.assertEqual(publisher.fail_reason(400, '{"success": false, "message": "TikTok account not connected"}'),
                         "HTTP 400 TikTok account not connected")

    def test_plain_text_and_long_tokens_masked(self):
        r = publisher.fail_reason(401, "bad key " + "a" * 40 + "\n retry later")
        self.assertEqual(r, "HTTP 401 bad key … retry later")

    def test_capped(self):
        self.assertLessEqual(len(publisher.fail_reason(500, "x " * 500)), 200)

    def test_note_keeps_reason(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "publisher.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn('outcome[which + "_err"] = fail_reason(c3, t3)', src)


if __name__ == "__main__":
    unittest.main()
