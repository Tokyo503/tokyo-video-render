# -*- coding: utf-8 -*-
"""2026-12-01: Oasis Falcon link in Gaming YouTube descriptions only; GAME_LINK=0 rolls back."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publisher  # noqa: E402

publisher._WEEK_TOP["v"] = 0   # tests stay offline: no weekly best score unless a test injects one

ROW = {"pillar": "Gaming", "caption": "كابشن", "cta": "تابعنا", "hashtags": "#ألعاب #gaming", "title_seo": "عنوان"}


class GameLink(unittest.TestCase):
    def test_gaming_youtube_description_has_the_link(self):
        self.assertEqual(publisher.game_line(ROW, {}), publisher.GAME_LINE)
        os.environ.pop("GAME_LINK", None)
        d = publisher.texts(ROW)["description"]
        self.assertIn(publisher.GAME_URL, d)
        self.assertTrue(d.endswith("#ألعاب #gaming"))   # hashtags stay last

    def test_other_platforms_untouched(self):
        os.environ.pop("GAME_LINK", None)
        t = publisher.texts(ROW)
        for k in ("tt_description", "fb_description"):
            self.assertNotIn(publisher.GAME_URL, t[k])

    def test_other_pillars_untouched(self):
        for p in ("Anime", "Gardening", ""):
            self.assertEqual(publisher.game_line(dict(ROW, pillar=p), {}), "")

    def test_rollback(self):
        self.assertEqual(publisher.game_line(ROW, {"GAME_LINK": "0"}), "")
        self.assertEqual(publisher.game_line(ROW, {"GAME_LINK": "1"}), publisher.GAME_LINE)

    def test_no_link_no_change(self):
        os.environ["GAME_LINK"] = "0"
        try:
            self.assertEqual(publisher.texts(ROW)["description"], "كابشن\n\nتابعنا\n\n#ألعاب #gaming")
        finally:
            os.environ.pop("GAME_LINK", None)


class WeekTop(unittest.TestCase):
    def test_line_with_best_score_no_name(self):
        line = publisher.game_line(ROW, {}, top=12400)
        self.assertTrue(line.startswith(publisher.GAME_LINE))
        self.assertIn("12,400", line)

    def test_no_score_no_line(self):
        self.assertEqual(publisher.game_line(ROW, {}, top=0), publisher.GAME_LINE)

    def test_fetch_reads_best_of_last_7_days(self):
        seen = []
        def fetch(url, method, headers):
            seen.append((url, headers))
            return 200, '[{"score": 9150}]'
        import datetime as dt
        now = dt.datetime(2026, 12, 8, 12, tzinfo=dt.timezone.utc)
        self.assertEqual(publisher.week_top({}, fetch=fetch, now=now), 9150)
        self.assertIn("created_at=gte.2026-12-01T12:00:00Z", seen[0][0])
        self.assertIn("select=score&", seen[0][0])   # never the name
        self.assertEqual(seen[0][1]["apikey"], publisher.BOARD_KEY)

    def test_errors_and_rollback_give_zero(self):
        self.assertEqual(publisher.week_top({}, fetch=lambda *a: (500, "x")), 0)
        self.assertEqual(publisher.week_top({}, fetch=lambda *a: (200, "[]")), 0)
        def boom(*a):
            raise OSError("down")
        self.assertEqual(publisher.week_top({}, fetch=boom), 0)
        self.assertEqual(publisher.week_top({"GAME_TOP": "0"}, fetch=lambda *a: (200, '[{"score": 5}]')), 0)


class ChannelLink(unittest.TestCase):
    def setUp(self):
        import youtube
        self.yt = youtube

    def test_appends_once(self):
        a = self.yt.with_game_link("قناة أنمي وألعاب وزراعة")
        self.assertTrue(a.startswith("قناة أنمي وألعاب وزراعة\n\n"))
        self.assertTrue(a.endswith(self.yt.GAME_URL))
        self.assertIsNone(self.yt.with_game_link(a))

    def test_empty_description(self):
        self.assertEqual(self.yt.with_game_link(""), self.yt.GAME_DESC_LINE)

    def test_link_without_slash_counts(self):
        self.assertIsNone(self.yt.with_game_link("x https://tokyo503.github.io/oasis-falcon y"))


if __name__ == "__main__":
    unittest.main()
