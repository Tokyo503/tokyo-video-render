# -*- coding: utf-8 -*-
"""weekly 2026-11-29 #2: Gardening voice-overs at 32-38 words, GARDEN_SHORT=0 rolls back."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import narrator  # noqa: E402


class GardenShort(unittest.TestCase):
    def test_on_by_default_for_gardening_only(self):
        self.assertTrue(narrator.garden_short("Gardening", {}))
        self.assertFalse(narrator.garden_short("Anime", {}))
        self.assertFalse(narrator.garden_short("Gaming", {}))

    def test_rollback(self):
        self.assertFalse(narrator.garden_short("Gardening", {"GARDEN_SHORT": "0"}))
        self.assertTrue(narrator.garden_short("Gardening", {"GARDEN_SHORT": "1"}))

    def test_rule_replaces_the_long_rule_in_the_prompt(self):
        self.assertIn(narrator.LONG_RULE, narrator.PROMPT)
        p = narrator.PROMPT.replace(narrator.LONG_RULE, narrator.GARDEN_SHORT_RULE)
        self.assertIn("32", p)
        lo, hi = narrator.GARDEN_SHORT_RANGE
        self.assertTrue(lo <= 32 and 38 <= hi < 44)

    def test_length_ab_is_off(self):
        self.assertIsNone(narrator.length_ab_arm("2026-11-29-TT-G1", "Gardening"))


if __name__ == "__main__":
    unittest.main()
