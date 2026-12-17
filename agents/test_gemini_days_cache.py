# -*- coding: utf-8 -*-
"""2026-12-09: the Gemini budget guard reuses finished days from its last run instead of re-reading every usage file."""
import datetime as dt, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
import spend

TODAY = dt.date(2026, 12, 9)


def row(day, usd=0.1):
    return {"day": day, "text_usd": 0.0, "calls": 0, "render_usd": usd, "renders": 4, "usd": usd,
            "avg_s": None, "max_s": 0, "timeouts": 0}


PREV = {"days": [row("2026-12-06"), row("2026-12-07"), row("2026-12-08"), row("2026-12-09"), {"day": "2026-12-05"}]}


class GeminiDaysCache(unittest.TestCase):
    def test_only_days_before_yesterday(self):
        out = spend.closed_days(TODAY, env={}, prev=PREV)
        self.assertEqual(sorted(out), ["2026-12-06", "2026-12-07"])   # 12-08 (yesterday) and today are counted again

    def test_incomplete_rows_are_not_reused(self):
        self.assertNotIn("2026-12-05", spend.closed_days(TODAY, env={}, prev=PREV))

    def test_rollback(self):
        self.assertEqual(spend.closed_days(TODAY, env={"GEMINI_DAYS_CACHE": "0"}, prev=PREV), {})

    def test_no_previous_payload(self):
        self.assertEqual(spend.closed_days(TODAY, env={}, prev={}), {})

    def test_run_gemini_counts_only_uncached_days(self):
        counted = []
        orig = (spend.closed_days, spend.day_cost, spend.put_state, spend.ANCHOR_USD, spend.ANCHOR_AT)
        now = dt.datetime.now(spend.RIYADH).date()
        spend.closed_days = lambda today: {(now - dt.timedelta(days=k)).isoformat(): row((now - dt.timedelta(days=k)).isoformat())
                                          for k in range(2, 6)}
        spend.day_cost = lambda d: (counted.append(d), row(d))[1]
        spend.put_state = lambda *a, **k: None
        spend.ANCHOR_USD, spend.ANCHOR_AT = "18.44", (now - dt.timedelta(days=5)).isoformat() + "T00:00:00+03:00"
        os.environ["FREE_TEXT"] = "1"
        try:
            spend.run_gemini()
        finally:
            spend.closed_days, spend.day_cost, spend.put_state, spend.ANCHOR_USD, spend.ANCHOR_AT = orig
            os.environ.pop("FREE_TEXT", None)
        self.assertEqual(counted, [(now - dt.timedelta(days=1)).isoformat(), now.isoformat()])


if __name__ == "__main__":
    unittest.main()
