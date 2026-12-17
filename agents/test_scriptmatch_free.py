"""scriptmatch uses the free judge chain under FREE_TEXT=1 and never needs the paid Gemini key (2026-12-17)."""
import importlib
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SLOT = {"slot": "s1", "hook": "h", "title": "t", "hashtags": "#x", "script": "body"}


def load(env):
    with mock.patch.dict(os.environ, env, clear=False):
        for k in ("GEMINI_API_KEY", "FREE_TEXT"):
            if k not in env:
                os.environ.pop(k, None)
        import scriptmatch
        return importlib.reload(scriptmatch)


class FreeJudge(unittest.TestCase):
    def test_free_mode_uses_free_llm_judge(self):
        sm = load({"SUPABASE_SERVICE_KEY": "k", "FREE_TEXT": "1"})
        fake = types.SimpleNamespace(judge=mock.Mock(return_value=("hook=match title=mismatch", "groq", "")))
        with mock.patch.dict(sys.modules, {"free_llm": fake}), mock.patch.object(sm, "http") as http:
            self.assertEqual(sm.judge(SLOT), "HOOK=MATCH TITLE=MISMATCH")
            http.assert_not_called()   # no direct Gemini call
        fake.judge.assert_called_once()

    def test_free_mode_reports_judge_error(self):
        sm = load({"SUPABASE_SERVICE_KEY": "k", "FREE_TEXT": "1"})
        fake = types.SimpleNamespace(judge=mock.Mock(return_value=(None, "", "free judges gave no answer (groq)")))
        with mock.patch.dict(sys.modules, {"free_llm": fake}):
            self.assertTrue(sm.judge(SLOT).startswith("ERROR free judges"))

    def test_main_needs_a_key_or_free_mode(self):
        sm = load({"SUPABASE_SERVICE_KEY": "k"})
        self.assertEqual(sm.main(), 2)            # no paid key, no FREE_TEXT -> refuse
        sm = load({"SUPABASE_SERVICE_KEY": "k", "FREE_TEXT": "1"})
        self.assertFalse(sm.GEMINI_KEY)
        self.assertTrue(sm.FREE)                  # free mode passes the key check without GEMINI_API_KEY


if __name__ == "__main__":
    unittest.main()
