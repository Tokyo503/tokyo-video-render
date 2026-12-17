# -*- coding: utf-8 -*-
"""weekly 2026-11-29 #1: TikTok volume test - on odd Riyadh days 12-01..12-14 only the day's first 2 videos go to TikTok."""
import datetime as dt
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_URL", "http://x")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "x")
import publisher as P  # noqa: E402

R = dt.timezone(dt.timedelta(hours=3))


def at(d, h):
    return dt.datetime(2026, 12, d, h, 0, tzinfo=R)


def pub(d, h):
    return {"status": "Published", "published_at": at(d, h).astimezone(dt.timezone.utc).isoformat()}


class TtLight(unittest.TestCase):
    def test_arms_alternate_inside_the_window(self):
        days = [d for d in range(1, 15) if P.tt_light_day(at(d, 12), on=True)]
        self.assertEqual(len(days), 7)
        self.assertFalse(P.tt_light_day(at(d=days[0] + 1, h=12), on=True))
        self.assertFalse(P.tt_light_day(dt.datetime(2026, 11, 29, 12, tzinfo=R), on=True))
        self.assertFalse(P.tt_light_day(dt.datetime(2026, 12, 15, 12, tzinfo=R), on=True))

    def test_off_switch(self):
        self.assertFalse(any(P.tt_light_day(at(d, 12), on=False) for d in range(1, 15)))

    def test_first_two_of_a_light_day_go_to_tiktok(self):
        d = next(d for d in range(1, 15) if P.tt_light_day(at(d, 12), on=True))
        self.assertFalse(P.tt_light_skip([], at(d, 9), on=True))
        self.assertFalse(P.tt_light_skip([pub(d, 9)], at(d, 11), on=True))
        self.assertTrue(P.tt_light_skip([pub(d, 9), pub(d, 11)], at(d, 13), on=True))
        self.assertTrue(P.tt_light_skip([pub(d, 9), pub(d, 11), pub(d, 13)], at(d, 16), on=True))

    def test_yesterday_does_not_count_and_full_days_send_all(self):
        d = next(d for d in range(2, 15) if P.tt_light_day(at(d, 12), on=True))
        self.assertFalse(P.tt_light_skip([pub(d - 1, 13), pub(d - 1, 16)], at(d, 9), on=True))
        self.assertFalse(P.tt_light_skip([pub(d - 1, 9), pub(d - 1, 11), pub(d - 1, 13)], at(d - 1, 16), on=True))

    def test_switch_is_on_in_config(self):
        self.assertTrue(P.tt_light_day(at(1, 12)) or P.tt_light_day(at(2, 12)))


if __name__ == "__main__":
    unittest.main()
