# -*- coding: utf-8 -*-
"""Weekly report 2026-11-28 (approved by the owner): offline tests for the fourth-video pillar (publisher.pick, #3)
and the writer's deadline lane helper (lanes.deadline_near, #1). No network, no keys."""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
os.environ.setdefault("UPLOAD_POST_API_KEY", "test")

import lanes  # noqa: E402
import publisher  # noqa: E402

NOW = dt.datetime(2026, 11, 28, 13, 0, tzinfo=dt.timezone.utc)   # 16:00 Riyadh, the day's fourth run


def ready(slot, pillar):
    return {"slot_id": slot, "status": "Produced", "pillar": pillar, "title_seo": "t",
            "video_url": "https://x/download/v-a-120/v.mp4", "published_url": ""}


def published(slot, pillar, hours_ago):
    return {"slot_id": slot, "status": "Published", "pillar": pillar, "published_url": "https://y",
            "published_at": (NOW - dt.timedelta(hours=hours_ago)).isoformat()}


class FourthVideoPillarTests(unittest.TestCase):
    def rows(self, *queue):
        done = [published("p1", "Anime", 1), published("p2", "Gardening", 3), published("p3", "Anime", 5)]
        return done + list(queue)

    def test_gaming_leads_once_three_went_out(self):
        r, info = publisher.pick(self.rows(ready("a1", "Anime"), ready("g1", "Gaming"), ready("d1", "Gardening")), now=NOW)
        self.assertEqual(r["slot_id"], "g1")
        self.assertEqual(info["mix"]["day_full"]["first"], "g1")

    def test_anime_when_no_gaming_ready(self):
        r, _ = publisher.pick(self.rows(ready("d1", "Gardening"), ready("a1", "Anime")), now=NOW)
        self.assertEqual(r["slot_id"], "a1")

    def test_rollback_to_anime(self):
        old = publisher.DAY_FULL_FIRST
        publisher.DAY_FULL_FIRST = "Anime"
        try:
            r, _ = publisher.pick(self.rows(ready("g1", "Gaming"), ready("a1", "Anime")), now=NOW)
        finally:
            publisher.DAY_FULL_FIRST = old
        self.assertEqual(r["slot_id"], "a1")


class DeadlineLaneTests(unittest.TestCase):
    def test_near_inside_window(self):
        r = {"production_brief": "موسمي من 2026-11-28: ...\n\nآخر موعد نشر 2026-12-07"}
        self.assertTrue(lanes.deadline_near(r, dt.date(2026, 12, 1)))
        self.assertFalse(lanes.deadline_near(r, dt.date(2026, 11, 28)))   # 9 days left, over DEADLINE_DAYS
        self.assertFalse(lanes.deadline_near(r, dt.date(2026, 12, 8)))    # passed


if __name__ == "__main__":
    unittest.main()
