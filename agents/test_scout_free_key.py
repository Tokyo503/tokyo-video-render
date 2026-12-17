# -*- coding: utf-8 -*-
"""2026-12-06: the Sunday scout asks Gemini on the free key first in free mode; the repository key is the fallback."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scout

ENV = {"FREE_TEXT": "1", "GEMINI_FREE_API_KEY": "FREE", "GEMINI_API_KEY": "REPO"}


class ScoutFreeKey(unittest.TestCase):
    def test_free_mode_free_key_first(self):
        t = scout.gemini_targets(dict(ENV))
        self.assertEqual([lbl for _, lbl in t], ["free key, gemini-3.5-flash-lite", "repo key"])
        self.assertTrue(t[0][0].endswith("gemini-3.5-flash-lite:generateContent?key=FREE"))
        self.assertTrue(t[1][0].endswith("gemini-3-flash-preview:generateContent?key=REPO"))

    def test_model_variable(self):
        t = scout.gemini_targets(dict(ENV, GEMINI_FREE_MODEL="gemini-x-lite"))
        self.assertIn("/gemini-x-lite:generateContent?key=FREE", t[0][0])

    def test_rollback_and_paid_mode(self):
        self.assertEqual([l for _, l in scout.gemini_targets(dict(ENV, SCOUT_FREE_KEY="0"))], ["repo key"])
        self.assertEqual([l for _, l in scout.gemini_targets(dict(ENV, FREE_TEXT=""))], ["repo key"])

    def test_ask_falls_back_after_429(self):
        calls = []

        def fake(url, body, timeout):
            calls.append(url[-4:])
            if url.endswith("FREE"):
                return 429, '{"error": {"code": 429}}'
            return 200, '{"candidates": [{"content": {"parts": [{"text": "[]"}]}}]}'
        old = (scout._gpost, scout.claude_llm.claude_model, dict(os.environ))
        scout._gpost = fake
        scout.claude_llm.claude_model = lambda *a: None
        os.environ.update(ENV)
        try:
            text, _src, err = scout.ask("q")
        finally:
            scout._gpost, scout.claude_llm.claude_model = old[0], old[1]
            os.environ.clear(); os.environ.update(old[2])
        self.assertEqual(calls, ["FREE", "REPO"])
        self.assertEqual(err, "")
        self.assertEqual(text, "[]")


if __name__ == "__main__":
    unittest.main()
