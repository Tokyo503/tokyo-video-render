# -*- coding: utf-8 -*-
"""2026-11-29 scout: offline tests for Instagram reels_skip_rate collection (meta_fb.ig_extra + skip_summary)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
os.environ.setdefault("UPLOAD_POST_API_KEY", "test")

import meta_fb  # noqa: E402
import uploadpost_agents as U  # noqa: E402

OK = {"data": [{"name": "reels_skip_rate", "values": [{"value": 41.5}]},
               {"name": "reposts", "values": [{"value": 2}]},
               {"name": "crossposted_views", "values": [{"value": "x"}]}]}


class IgExtra(unittest.TestCase):
    def setUp(self):
        self.sec = mock.patch.object(meta_fb, "secret", lambda n: "tok").start()
        self.addCleanup(mock.patch.stopall)

    def test_reads_numbers_only(self):
        with mock.patch.object(meta_fb, "_graph", return_value=(200, OK)):
            self.assertEqual(meta_fb.ig_extra("1"), {"reels_skip_rate": 41.5, "reposts": 2})

    def test_refusal_is_soft(self):
        with mock.patch.object(meta_fb, "_graph", return_value=(400, {"error": {"message": "bad metric"}})):
            out = meta_fb.ig_extra("1")
        self.assertNotIn("reels_skip_rate", out)
        self.assertIn("reels_skip_rate: bad metric", out["_error"])

    def test_one_refused_name_keeps_the_others(self):
        def graph(path, params, method="POST"):
            if "," in params["metric"] or params["metric"] == "reposts":
                return 400, {"error": {"message": "Fatal", "code": 1}}
            return 200, {"data": [{"name": params["metric"], "values": [{"value": 7}]}]}
        with mock.patch.object(meta_fb, "_graph", side_effect=graph):
            out = meta_fb.ig_extra("1")
        self.assertEqual(out["reels_skip_rate"], 7)
        self.assertNotIn("reposts", out)
        self.assertTrue(out["_error"].startswith("reposts: Fatal"))

    def test_crash_is_soft(self):
        with mock.patch.object(meta_fb, "_graph", side_effect=RuntimeError("net")):
            out = meta_fb.ig_extra("1")
        self.assertNotIn("reels_skip_rate", out)
        self.assertIn("net", out["_error"])

    def test_switch_off(self):
        with mock.patch.dict(os.environ, {"IG_EXTRA": "0"}), mock.patch.object(meta_fb, "_graph") as g:
            self.assertEqual(meta_fb.ig_extra("1"), {})
            g.assert_not_called()


class SkipSummary(unittest.TestCase):
    def test_median_by_pillar(self):
        s = U.skip_summary([("Anime", 40.0, "a"), ("Anime", 50.0, "b"), ("Gaming", 60.0, "c")])
        self.assertEqual(s["n"], 3)
        self.assertEqual(s["median"], 50.0)
        self.assertEqual(s["by_pillar"]["Anime"], {"n": 2, "median": 45.0})
        self.assertEqual(s["by_slot"]["c"], 60.0)

    def test_empty(self):
        self.assertEqual(U.skip_summary([]), {"n": 0, "median": None, "by_pillar": {}, "by_slot": {}})


if __name__ == "__main__":
    unittest.main()
