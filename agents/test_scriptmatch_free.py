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


class ConfirmTitles(unittest.TestCase):
    def setUp(self):
        self.sm = load({"SUPABASE_SERVICE_KEY": "k", "FREE_TEXT": "1"})

    def slot(self, sid, status, title="كول أوف ديوتي"):
        return {"slot": sid, "status": status, "title": title, "hook": "h", "hashtags": "", "script": "s"}

    def test_rendered_title_kept_when_second_verdict_matches(self):
        a, b = self.slot("a", "Produced"), self.slot("b", "Approved")
        plan = [("title", a), ("title", b)]
        title_only = [{"slot": "a", "title": "x"}, {"slot": "b", "title": "y"}]
        judge = mock.Mock(return_value="HOOK=MATCH TITLE=MATCH")
        plan2, t2, kept = self.sm.confirm_titles(plan, title_only, judge)
        self.assertEqual([sl["slot"] for _, sl in plan2], ["b"])   # Approved: first verdict stands
        self.assertEqual([x["slot"] for x in t2], ["b"])
        self.assertEqual([k["slot"] for k in kept], ["a"])
        judge.assert_called_once_with(a)                         # only the rendered slot is judged again

    def test_rendered_title_cleared_when_both_agree(self):
        a = self.slot("a", "Scheduled")
        plan2, t2, kept = self.sm.confirm_titles([("title", a)], [{"slot": "a", "title": "x"}],
                                                 mock.Mock(return_value="HOOK=MATCH TITLE=MISMATCH"))
        self.assertEqual(len(plan2), 1)
        self.assertEqual(kept, [])

    def test_garbage_and_hook_resets_never_rejudged(self):
        g, h = self.slot("g", "Produced", title="wait, selection: x"), self.slot("h", "Produced")
        judge = mock.Mock(return_value="HOOK=MATCH TITLE=MATCH")
        plan2, _, kept = self.sm.confirm_titles([("title", g), ("hook", h)], [{"slot": "g", "title": "x"}], judge)
        self.assertEqual(len(plan2), 2)
        judge.assert_not_called()

    def test_judge_error_keeps_title(self):
        a = self.slot("a", "Produced")
        plan2, _, kept = self.sm.confirm_titles([("title", a)], [{"slot": "a", "title": "x"}],
                                                mock.Mock(return_value="ERROR free judges gave no answer"))
        self.assertEqual(plan2, [])          # unsure -> do not wipe the title of a finished video
        self.assertEqual(len(kept), 1)


if __name__ == "__main__":
    unittest.main()
