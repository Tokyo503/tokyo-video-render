"""2026-11-29: free text chain - Gemini, Groq, then Cloudflare; a 402 from Gemini ends Gemini for the run."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
import common


class FreeChain(unittest.TestCase):
    def setUp(self):
        self.env = dict(os.environ)
        os.environ.update({"FREE_TEXT": "1", "CF_ACCOUNT_ID": "a", "CF_AI_TOKEN": "t"})
        os.environ.pop("CF_TEXT", None); os.environ.pop("CF_JUDGE", None)
        common.GEMINI_DEAD[0] = False

    def tearDown(self):
        os.environ.clear(); os.environ.update(self.env)
        common.GEMINI_DEAD[0] = False

    def names(self):
        return [n for n, _ in common._chain()]

    def test_free_order_with_cloudflare(self):
        self.assertEqual(self.names(), ["gemini", "groq", "cloudflare"])

    def test_cf_text_rollback(self):
        os.environ["CF_TEXT"] = "0"
        self.assertEqual(self.names(), ["gemini", "groq"])

    def test_paid_order_unchanged(self):
        os.environ["FREE_TEXT"] = ""
        self.assertEqual(self.names(), ["groq", "gemini"])

    def test_402_skips_gemini(self):
        common.GEMINI_DEAD[0] = True
        os.environ["GEMINI_API_KEY"] = "k"
        self.assertIsNone(common._gemini("p", 0.2, 10))

    def test_falls_through_to_cloudflare(self):
        orig = (common._gemini, common._groq, common.free_llm._cloudflare)
        try:
            common._gemini = lambda *a, **k: None
            common._groq = lambda *a, **k: None
            common.free_llm._cloudflare = lambda p, m: "جواب"
            # _chain reads the module attributes at call time
            out, name = common.llm("p", retries=0)
            self.assertEqual((out, name), ("جواب", "cloudflare"))
        finally:
            common._gemini, common._groq, common.free_llm._cloudflare = orig


if __name__ == "__main__":
    unittest.main()
