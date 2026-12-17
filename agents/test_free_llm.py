# -*- coding: utf-8 -*-
"""2026-11-26: free text mode (FREE_TEXT) picks the free key/model only when switched on, and never calls Claude."""
import os, unittest
from unittest import mock

import free_llm, claude_llm


class FreeTextTest(unittest.TestCase):
    def test_off_by_default(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "paid", "GEMINI_FREE_API_KEY": "free"}, clear=True):
            self.assertFalse(free_llm.on())
            self.assertEqual(free_llm.gemini_key(), "paid")
            self.assertEqual(free_llm.gemini_model("gemini-3-flash-preview"), "gemini-3-flash-preview")

    def test_on_uses_free_key_and_model(self):
        env = {"FREE_TEXT": "1", "GEMINI_API_KEY": "paid", "GEMINI_FREE_API_KEY": "free"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(free_llm.gemini_key(), "free")
            self.assertEqual(free_llm.gemini_model("x"), free_llm.GEMINI_FREE_MODEL)
        with mock.patch.dict(os.environ, dict(env, GEMINI_FREE_MODEL="gemini-y"), clear=True):
            self.assertEqual(free_llm.gemini_model("x"), "gemini-y")

    def test_on_without_free_key_keeps_paid(self):
        with mock.patch.dict(os.environ, {"FREE_TEXT": "1", "GEMINI_API_KEY": "paid"}, clear=True):
            self.assertEqual(free_llm.gemini_key(), "paid")
            self.assertEqual(free_llm.gemini_model("x"), "x")

    def test_free_mode_skips_claude(self):
        with mock.patch.dict(os.environ, {"FREE_TEXT": "1", "ANTHROPIC_API_KEY": "k"}, clear=True), \
                mock.patch.object(claude_llm, "switch_on", return_value=True):
            self.assertIsNone(claude_llm.claude_model("writer"))

    def test_judge_prefers_groq_then_gemini(self):
        import common
        if not hasattr(common, "_groq"):   # another test module stubbed common in sys.modules
            self.skipTest("common is stubbed")
        with mock.patch.object(common, "_groq", return_value=None), \
                mock.patch.object(common, "_gemini", return_value="{}"):
            self.assertEqual(free_llm.judge("x")[:2], ("{}", "gemini"))
        with mock.patch.object(common, "_groq", return_value="g"), mock.patch.object(common, "_gemini") as gem:
            self.assertEqual(free_llm.judge("x")[:2], ("g", "groq"))
            gem.assert_not_called()

    def test_cloudflare_judge_between_groq_and_gemini(self):
        import common
        if not hasattr(common, "_groq"):
            self.skipTest("common is stubbed")
        env = {"CF_ACCOUNT_ID": "a", "CF_AI_TOKEN": "t"}
        ok = '{"choices": [{"message": {"content": "cf"}}]}'
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(common, "_groq", return_value=None), \
                mock.patch.object(common, "_req", return_value=(200, ok)) as req, \
                mock.patch.object(common, "_gemini") as gem:
            self.assertEqual(free_llm.judge("x")[:2], ("cf", "cloudflare"))
            self.assertIn("/accounts/a/ai/v1/chat/completions", req.call_args[0][0])
            self.assertEqual(req.call_args[0][3]["model"], free_llm.CF_JUDGE_MODEL)
            gem.assert_not_called()
        # spent neurons (429) -> Gemini
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(common, "_groq", return_value=None), \
                mock.patch.object(common, "_req", return_value=(429, "limit")), \
                mock.patch.object(common, "_gemini", return_value="gem"):
            self.assertEqual(free_llm.judge("x")[:2], ("gem", "gemini"))

    def test_cloudflare_judge_off(self):
        with mock.patch.dict(os.environ, {"CF_ACCOUNT_ID": "a", "CF_AI_TOKEN": "t", "CF_JUDGE": "0"}, clear=True):
            self.assertFalse(free_llm.cf_judge_on())
        with mock.patch.dict(os.environ, {"CF_ACCOUNT_ID": "a"}, clear=True):
            self.assertFalse(free_llm.cf_judge_on())
        with mock.patch.dict(os.environ, {"CF_ACCOUNT_ID": "a", "CF_AI_TOKEN": "t"}, clear=True):
            self.assertTrue(free_llm.cf_judge_on())


if __name__ == "__main__":
    unittest.main()
