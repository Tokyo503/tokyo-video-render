# -*- coding: utf-8 -*-
"""2026-12-02: a re-render of a held video no longer takes one of the day's 4 new renders (RERENDER_EXTRA=0 rolls back)."""
import datetime as dt, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dispatcher  # noqa: E402


def approved(i, pillar):
    return {"slot_id": "2026-11-1%d-0910-TT-X%d" % (i, i), "status": "Approved", "pillar": pillar,
            "hook": "خطاف طويل بما يكفي للاختبار %d" % i, "title_seo": "عنوان %d" % i, "script": "نص " * 60, "format": "short"}


HELD = {"slot_id": "2026-11-28-0130-TT-TGA1", "status": "Produced", "pillar": "Gaming", "hook": "خطاف طويل بما يكفي للاختبار",
        "title_seo": "عنوان", "script": "نص " * 60, "format": "short", "caption_mode": "weighted",
        "video_url": "https://github.com/x/y/releases/download/v-a-1/a.mp4",
        "render_submitted_at": (dispatcher.NOW - dt.timedelta(days=1)).isoformat()}
ROWS = [approved(i, p) for i, p in enumerate(["Anime", "Gaming", "Gardening", "Anime", "Gaming", "Anime"])] + [HELD]


class RerenderExtra(unittest.TestCase):
    def setUp(self):
        os.environ.pop("RERENDER_EXTRA", None)

    def test_cap(self):
        self.assertEqual(dispatcher.pick_cap(0, {}), 4)
        self.assertEqual(dispatcher.pick_cap(1, {}), 5)
        self.assertEqual(dispatcher.pick_cap(5, {}), 6)
        self.assertEqual(dispatcher.pick_cap(1, {"RERENDER_EXTRA": "0"}), 4)

    def test_four_new_plus_the_rerender(self):
        picks = dispatcher.pick([dict(r) for r in ROWS])
        self.assertEqual(len(picks), 5)
        self.assertEqual(sum(1 for r in picks if r.get("_rerender")), 1)

    def test_rollback(self):
        os.environ["RERENDER_EXTRA"] = "0"
        try:
            self.assertEqual(len(dispatcher.pick([dict(r) for r in ROWS])), 4)
        finally:
            os.environ.pop("RERENDER_EXTRA", None)


if __name__ == "__main__":
    unittest.main()
