"""2026-12-05: the stage-1 guard (guards/guards.py) probes the key and model the fleet really uses in free mode."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "guards"))
import guards


class GuardProbe(unittest.TestCase):
    def setUp(self):
        self.env = dict(os.environ)
        os.environ.update({"GEMINI_API_KEY": "paid", "GEMINI_FREE_API_KEY": "free"})
        for k in ("GEMINI_FREE_MODEL", "GEMINI_GUARD_FREE"):
            os.environ.pop(k, None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self.env)

    def test_free_mode_probes_free_key_and_flash_lite(self):
        os.environ["FREE_TEXT"] = "1"
        url, key, label = guards.gemini_probe_target()
        self.assertEqual(key, "free")
        self.assertIn("gemini-3.5-flash-lite", url)
        self.assertIn("المجاني", label)

    def test_free_model_variable_is_followed(self):
        os.environ.update({"FREE_TEXT": "1", "GEMINI_FREE_MODEL": "gemini-x-lite"})
        self.assertIn("gemini-x-lite", guards.gemini_probe_target()[0])

    def test_rollback_switch(self):
        os.environ.update({"FREE_TEXT": "1", "GEMINI_GUARD_FREE": "0"})
        self.assertEqual(guards.gemini_probe_target()[:2], (guards.GEMINI_PROBE_URL, "paid"))

    def test_paid_mode_unchanged(self):
        os.environ["FREE_TEXT"] = ""
        self.assertEqual(guards.gemini_probe_target()[:2], (guards.GEMINI_PROBE_URL, "paid"))

    def test_free_mode_without_free_key_falls_back(self):
        os.environ["FREE_TEXT"] = "1"; os.environ.pop("GEMINI_FREE_API_KEY")
        self.assertEqual(guards.gemini_probe_target()[1], "paid")


if __name__ == "__main__":
    unittest.main()
