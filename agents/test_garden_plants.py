# -*- coding: utf-8 -*-
"""Daily development 2026-11-30: a Gardening plant used in the last 30 days goes last; GARDEN_PLANT_DAYS=0 rolls back."""
import datetime as dt, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lanes  # noqa: E402

NOW = dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc)


def idea(sid, hook):
    return {"slot_id": sid, "pillar": "Gardening", "status": "Idea", "hook": hook}


class GardenPlants(unittest.TestCase):
    def test_plants_found(self):
        self.assertEqual(lanes.plants_of(idea("a", "ازرع ثوم من فص واحد")), {"ثوم"})
        self.assertEqual(lanes.plants_of(idea("b", "السبانخ والخس في بلكونتك")), {"سبانخ", "خس"})
        self.assertEqual(lanes.plants_of(idea("c", "خسارة نبتتك بسبب الموية")), set())   # «خسارة» is not lettuce

    def test_repeat_goes_last_fresh_keeps_order(self):
        recent = [{"pillar": "Gardening", "status": "Published", "published_at": "2026-11-20T09:00:00Z", "hook": "ثوم في كوب موية"},
                  {"pillar": "Gardening", "status": "Approved", "hook": "سبانخ في سطل"}]
        pool = [idea("1", "ثوم ثاني"), idea("2", "باذنجان في الشتا"), idea("3", "سبانخ بالظل"), idea("4", "زنجبيل من السوق")]
        out = lanes.garden_unrepeated(pool, lanes.recent(recent, "Gardening", NOW, 30))
        self.assertEqual([r["slot_id"] for r in out], ["2", "4", "1", "3"])

    def test_old_publish_does_not_count(self):
        recent = [{"pillar": "Gardening", "status": "Published", "published_at": "2026-10-01T09:00:00Z", "hook": "ثوم"}]
        pool = [idea("1", "ثوم"), idea("2", "خيار")]
        out = lanes.garden_unrepeated(pool, lanes.recent(recent, "Gardening", NOW, 30))
        self.assertEqual([r["slot_id"] for r in out], ["1", "2"])

    def test_nothing_dropped(self):
        recent = [{"pillar": "Gardening", "status": "Scripted", "hook": "ثوم وبصل"}]
        pool = [idea("1", "ثوم"), idea("2", "بصل")]
        self.assertEqual(len(lanes.garden_unrepeated(pool, recent)), 2)

    def test_switch(self):
        self.assertEqual(lanes.garden_plant_days({}), 30)
        self.assertEqual(lanes.garden_plant_days({"GARDEN_PLANT_DAYS": "0"}), 0)
        self.assertEqual(lanes.garden_plant_days({"GARDEN_PLANT_DAYS": "x"}), 30)


if __name__ == "__main__":
    unittest.main()
