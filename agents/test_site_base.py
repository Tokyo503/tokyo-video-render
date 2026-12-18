# -*- coding: utf-8 -*-
"""2026-12-18: the public site's address comes from SITE_BASE (GitHub Pages stopped when the site repo went private)."""
import os, subprocess, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SiteBase(unittest.TestCase):
    def test_default_when_unset_or_bad(self):
        for v in (None, "", "  ", "http://tokyo503.pages.dev", "https://evil.com/x", "javascript:alert(1)", "https://a b.dev"):
            env = {} if v is None else {"SITE_BASE": v}
            self.assertEqual(common.site_base(env), "https://tokyo503.github.io", v)

    def test_new_host(self):
        self.assertEqual(common.site_base({"SITE_BASE": " https://tokyo503.pages.dev/ "}), "https://tokyo503.pages.dev")

    def _module_value(self, module, expr, site):
        env = dict(os.environ, SITE_BASE=site, SUPABASE_SERVICE_KEY="x")
        code = "import %s as m; print(%s)" % (module, expr)
        return subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.abspath(__file__)), env=env,
                              capture_output=True, text=True, timeout=60).stdout.strip()

    def test_publisher_and_youtube_follow(self):
        self.assertEqual(self._module_value("publisher", "m.GAME_URL", "https://tokyo503.pages.dev"),
                         "https://tokyo503.pages.dev/oasis-falcon/?ref=yt")
        self.assertEqual(self._module_value("publisher", "m.SITE_MEDIA", ""), "https://tokyo503.github.io/media/")
        self.assertEqual(self._module_value("youtube", "m.GAME_URL", "https://tokyo503.pages.dev"),
                         "https://tokyo503.pages.dev/oasis-falcon/")

    def test_old_link_still_counts_in_channel_description(self):
        out = self._module_value("youtube", "m.with_game_link('x https://tokyo503.github.io/oasis-falcon/ y')", "https://tokyo503.pages.dev")
        self.assertEqual(out, "None")

    def test_live_requests_send_a_user_agent(self):
        """Cloudflare Pages refuses urllib's default User-Agent with 403 (2026-12-18)."""
        y = open(os.path.join(ROOT, "agents", "youtube.py"), encoding="utf-8").read()
        self.assertIn("http(url, headers={'User-Agent': 'tokyo-fleet/1.0'})", y)
        p = open(os.path.join(ROOT, "agents", "publisher.py"), encoding="utf-8").read()
        self.assertEqual(p.count('"User-Agent": "tokyo-fleet/1.0"'), 3)   # HEAD, GET size fallback, download


if __name__ == "__main__":
    unittest.main()
