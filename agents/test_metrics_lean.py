# -*- coding: utf-8 -*-
"""Round 113: offline tests for the opt-in METRICS_FRESH_DAYS filter in uploadpost_agents.lean()."""
import datetime as dt
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
os.environ.setdefault("UPLOAD_POST_API_KEY", "test")

import uploadpost_agents as U  # noqa: E402

R = U.RIYADH
FRIDAY = dt.datetime(2026, 11, 6, 6, 30, tzinfo=R)
SUNDAY = dt.datetime(2026, 11, 8, 6, 30, tzinfo=R)
ROWS = [({"slot_id": "new", "published_at": "2026-11-05T06:00:26+00:00"}, "1"),
        ({"slot_id": "edge", "published_at": "2026-10-24T04:00:00+00:00"}, "2"),
        ({"slot_id": "old", "published_at": "2026-09-01T06:00:00+00:00"}, "3"),
        ({"slot_id": "undated", "published_at": None}, "4")]


def ids(rows):
    return [r["slot_id"] for r, _ in rows]


class LeanTests(unittest.TestCase):
    def test_off_by_default_measures_everything(self):
        with mock.patch.dict(os.environ, {"METRICS_FRESH_DAYS": ""}):
            self.assertEqual(U.lean(ROWS, "t", now=FRIDAY), ROWS)

    def test_fresh_days_keeps_recent_and_undated(self):
        self.assertEqual(ids(U.lean(ROWS, "t", now=FRIDAY, days=14)), ["new", "edge", "undated"])
        self.assertEqual(ids(U.lean(ROWS, "t", now=FRIDAY, days=3)), ["new", "undated"])

    def test_sunday_is_a_full_pass(self):
        self.assertEqual(U.lean(ROWS, "t", now=SUNDAY, days=3), ROWS)

    def test_bad_variable_means_off(self):
        for v in ("abc", "-5", "0"):
            with mock.patch.dict(os.environ, {"METRICS_FRESH_DAYS": v}):
                self.assertEqual(U.fresh_days(), 0)
        with mock.patch.dict(os.environ, {"METRICS_FRESH_DAYS": "21"}):
            self.assertEqual(U.fresh_days(), 21)


if __name__ == "__main__":
    unittest.main(verbosity=2)
