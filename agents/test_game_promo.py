# -*- coding: utf-8 -*-
"""2026-12-05: Oasis Falcon end card on Gaming renders (|promo on VISUALS -> make_subs.py); GAME_PROMO=0 rolls back."""
import os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dispatcher  # noqa: E402

ROOT = os.path.dirname(HERE)


def subs(duration, promo):
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "s.ass")
        env = dict(os.environ, GAME_PROMO_CARD="1" if promo else "")
        subprocess.run([sys.executable, os.path.join(ROOT, "make_subs.py"), "جملة أولى. جملة ثانية.", "هوك", str(duration), out],
                       check=True, env=env, capture_output=True)
        return open(out, encoding="utf-8").read()


class GamePromo(unittest.TestCase):
    def test_tag_only_for_gaming(self):
        self.assertEqual(dispatcher.promo_tag("Gaming", {}), "|promo")
        for p in ("Anime", "Gardening", ""):
            self.assertEqual(dispatcher.promo_tag(p, {}), "")

    def test_rollback(self):
        self.assertEqual(dispatcher.promo_tag("Gaming", {"GAME_PROMO": "0"}), "")

    def test_end_card_in_last_seconds(self):
        ass = subs(24.0, True)
        line = [l for l in ass.splitlines() if ",Promo," in l]
        self.assertEqual(len(line), 1)
        self.assertTrue(line[0].startswith("Dialogue: 1,0:00:20.80,0:00:24.00,Promo"))
        self.assertIn("tokyo503.github.io/play", line[0])

    def test_no_card_without_flag_or_when_short(self):
        self.assertNotIn(",Promo,", subs(24.0, False))
        self.assertNotIn(",Promo,", subs(9.0, True))

    def test_render_sh_strips_flag_before_cover(self):
        sh = 'VISUALS="ai|promo|cover:https://x/y.jpg"; ' + "GAME_PROMO_CARD=\"\"" + open(os.path.join(ROOT, "render.sh"), encoding="utf-8").read().split("AI_OK=0")[0].split("GAME_PROMO_CARD=\"\"", 1)[1] + '\necho "$VISUALS;$COVER_URL;$GAME_PROMO_CARD"'
        r = subprocess.run(["bash", "-c", sh], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "ai;https://x/y.jpg;1")


if __name__ == "__main__":
    unittest.main()
