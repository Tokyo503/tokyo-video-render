# -*- coding: utf-8 -*-
"""2026-12-01: the publish plan counts the 14:15 render's picks (PUBPLAN_RENDER=0 rolls back)."""
import datetime as dt, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guards_ops  # noqa: E402

R = guards_ops.RIYADH


def approved(i, pillar):
    return {"slot_id": "2026-11-2%d-0910-TT-T%d" % (i, i), "status": "Approved", "pillar": pillar,
            "hook": "خطاف طويل بما يكفي للاختبار %d" % i, "title_seo": "عنوان %d" % i,
            "script": "نص " * 60, "format": "short"}


ROWS = [approved(1, "Anime"), approved(2, "Gaming"), approved(3, "Gardening"), approved(4, "Anime")]


class PubPlanRender(unittest.TestCase):
    def setUp(self):
        os.environ.pop("PUBPLAN_RENDER", None)

    def test_midday_counts_the_render(self):
        now = dt.datetime(2026, 11, 30, 13, 31, tzinfo=R)
        at, extra = guards_ops.render_ahead(ROWS, now, {})
        self.assertEqual(at, dt.datetime(2026, 11, 30, 14, 30, tzinfo=R))
        self.assertEqual(len(extra), 4)
        plan = guards_ops.pub_plan(ROWS, now)
        self.assertEqual([g.hour for g, _ in plan], [16, 9, 11, 13])
        self.assertTrue(all(r is not None and r.get("_from_render") for _, r in plan))

    def test_after_render_waits_for_tomorrow(self):
        now = dt.datetime(2026, 11, 30, 16, 5, tzinfo=R)
        at, _ = guards_ops.render_ahead(ROWS, now, {})
        self.assertEqual(at, dt.datetime(2026, 12, 1, 14, 30, tzinfo=R))
        plan = guards_ops.pub_plan(ROWS, now)   # 09/11/13 tomorrow come before that render: still a real gap
        self.assertTrue(all(r is None for _, r in plan[:3]))

    def test_rollback(self):
        now = dt.datetime(2026, 11, 30, 13, 31, tzinfo=R)
        self.assertEqual(guards_ops.render_ahead(ROWS, now, {"PUBPLAN_RENDER": "0"}), (None, []))
        os.environ["PUBPLAN_RENDER"] = "0"
        try:
            self.assertTrue(all(r is None for _, r in guards_ops.pub_plan(ROWS, now)))
        finally:
            os.environ.pop("PUBPLAN_RENDER", None)

    def test_nothing_to_render_is_still_a_gap(self):
        now = dt.datetime(2026, 11, 30, 13, 31, tzinfo=R)
        self.assertTrue(all(r is None for _, r in guards_ops.pub_plan([], now)))

    def test_rows_not_changed(self):
        rows = [dict(r) for r in ROWS]
        guards_ops.pub_plan(rows, dt.datetime(2026, 11, 30, 13, 31, tzinfo=R))
        self.assertEqual(rows, ROWS)


if __name__ == "__main__":
    unittest.main()
