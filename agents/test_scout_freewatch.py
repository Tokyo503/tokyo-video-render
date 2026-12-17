# -*- coding: utf-8 -*-
"""2026-11-27: the weekly scout warns when a free tier the fleet uses ends (nejib1/Free-LLM changelog)."""
import datetime as dt, os, sys, unittest

sys.path.insert(0, os.path.dirname(__file__))
if "common" in sys.modules and not hasattr(sys.modules["common"], "_gpost"):
    del sys.modules["common"]   # another test module left a stub of common behind
import scout

SAMPLE = """# Free tier changelog

## November 2026

### November 26, 2026

- ⛔ **[Inferaft](https://free-llm.com/provider/inferaft)** — free tier ended
- ⛔ **[Groq](https://free-llm.com/provider/groq-cloud)** — free tier ended

### November 23, 2026

- ➖ **[Google AI Studio](https://free-llm.com/provider/google-ai-studio)** — no longer free: Gemini 2.5 Flash-Lite, Gemini 2.5 Flash
- ➖ **[Cloudflare Workers AI](https://free-llm.com/provider/cloudflare-workers-ai)** — no longer free: GPT-OSS 120B

### October 1, 2026

- ⛔ **[Cloudflare Workers AI](https://free-llm.com/provider/cloudflare-workers-ai)** — free tier ended
"""


class FreeWatchTest(unittest.TestCase):
    def test_only_our_providers_and_models_recent(self):
        got = scout.free_tier_watch(dt.date(2026, 11, 27), SAMPLE)
        self.assertEqual([g["date"] for g in got], ["2026-11-26", "2026-11-23"])
        self.assertIn("Groq", got[0]["title"])
        self.assertIn("GPT-OSS 120B", got[1]["what"])
        self.assertNotIn("](", got[0]["what"])
        self.assertTrue(all(g["confirmed"] and g["url"].startswith("https://github.com/nejib1/") for g in got))

    def test_nothing_when_quiet(self):
        self.assertEqual(scout.free_tier_watch(dt.date(2026, 12, 30), SAMPLE), [])


if __name__ == "__main__":
    unittest.main()
