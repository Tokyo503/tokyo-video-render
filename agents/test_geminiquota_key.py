"""2026-11-29: the Gemini quota probe checks the key the agents really use."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
import guards_ops


class ProbeKey(unittest.TestCase):
    def setUp(self):
        self.env = dict(os.environ)
        os.environ.update({"GEMINI_API_KEY": "paid", "GEMINI_FREE_API_KEY": "free"})
        os.environ.pop("GEMINI_FREE_MODEL", None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self.env)

    def test_free_mode_probes_free_key_and_model(self):
        os.environ["FREE_TEXT"] = "1"
        url, key, name = guards_ops.probe_target()
        self.assertEqual(key, "free")
        self.assertIn("gemini-3.5-flash-lite", url)
        self.assertIn("GEMINI_FREE_API_KEY", name)

    def test_paid_mode_unchanged(self):
        os.environ["FREE_TEXT"] = ""
        url, key, _ = guards_ops.probe_target()
        self.assertEqual((url, key), (guards_ops.GEMINI_URL, "paid"))


if __name__ == "__main__":
    unittest.main()
