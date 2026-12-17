# -*- coding: utf-8 -*-
"""الدور 22 #4: اختبارات قواعد المعتمِد والراوي — تعمل في Workflow Security بلا شبكة ولا مفاتيح.

تحمي ثلاثة أشياء من أي تعديل مستقبلي:
1) كاشف توجيه المشاهدة (approver.DIRECTIVE) يمسك «شوفوا المشهد» ولا يمسك السرد العادي.
2) قبول إعادة الصياغة (approver.fixed_narration): قريبة الطول، خالية من التوجيه، ومختلفة عن الأصل.
3) الراوي يستعمل نفس الكاشف ونفس التنظيف، وموجّهه ما زال يقبل format.
common وstate يُستبدلان ببدائل صامتة حتى لا يُلمس Supabase أو Gemini.
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_BEFORE = dict(sys.modules)   # 2026-12-01: the stubs below are put back after the imports (see the end of this block)
_common = types.ModuleType("common")
for _name in ("get_slots", "update_slot", "add_history", "llm", "log", "sb", "sig", "_gemini", "_req", "_avoid_sync_window"):
    setattr(_common, _name, lambda *a, **k: None)
_common.S = lambda v: "" if v is None else str(v)
_common.DRY_RUN = True
sys.modules["common"] = _common
_state = types.ModuleType("state")
_state.put_state = lambda *a, **k: None
_state.read_state = lambda *a, **k: ({}, None)
_state._get = lambda *a, **k: None
_state._list = lambda *a, **k: []
sys.modules["state"] = _state

import approver  # noqa: E402
import narrator  # noqa: E402

# 2026-12-01: approver and narrator keep the stubbed names they imported; sys.modules goes back to how it was, so the
# other test files in the same `unittest discover` run import the real common/state (test_free_chain failed 5 tests on
# the stub's missing GEMINI_DEAD whenever it ran after this file).
for _k in [k for k in sys.modules if k not in _BEFORE]:
    del sys.modules[_k]
sys.modules.update(_BEFORE)

BASE = ("في الحلقة الأخيرة قرر البطل يواجه أخوه بعد سنين من الهروب والخوف والندم "
        "وكل اللي يعرفون القصة توقعوا نهاية سعيدة لكن الكاتب كان له رأي ثاني تماماً "
        "{x} يتغير كل شي في ثواني ويصير الجمهور كله منقسم بين مصدوم ومعجب "
        "قولوا لنا رأيكم في التعليقات")
DIRECTED = BASE.format(x="شوفوا المشهد هذا كيف")
NARRATED = BASE.format(x="اللحظة هذي اللي فيها")


class DirectiveDetector(unittest.TestCase):
    def test_catches_viewing_directives(self):
        for s in ("شوفوا المشهد هذا كيف ينهار",
                  "لاحظوا اللقطة اللي بعدها",
                  "ركزوا على هذا المشهد",
                  "شوف هذي اللقطة",
                  "تابعوا المقطع للنهاية",
                  "المشهد اللي قدامكم يختصر كل شي",
                  "اللقطة الي تشوفونه الحين"):
            self.assertIsNotNone(approver.DIRECTIVE.search(s), s)

    def test_ignores_plain_narration(self):
        for s in ("تشوف خطتك تتنفذ قدام عينك",
                  "شاف أصحابه يموتون واحد ورا الثاني",
                  "اللحظة اللي يموت فيها كانت صادمة",
                  "المشهد الأخير في الموسم غيّر كل شي",
                  "اللعبة فيها أكثر من مئة مقطع موسيقي"):
            self.assertIsNone(approver.DIRECTIVE.search(s), s)


class RephraseAcceptance(unittest.TestCase):
    def check(self, old, fix):
        return approver.fixed_narration({"narration": old}, {"fix": fix})

    def test_accepts_close_clean_rephrase(self):
        self.assertEqual(self.check(DIRECTED, NARRATED), NARRATED)

    def test_rejects_rephrase_that_keeps_the_directive(self):
        self.assertEqual(self.check(DIRECTED, DIRECTED + " وبس"), "")

    def test_rejects_identical_empty_or_short(self):
        self.assertEqual(self.check(DIRECTED, DIRECTED), "")
        self.assertEqual(self.check(DIRECTED, ""), "")
        self.assertEqual(self.check(DIRECTED, "اللحظة اللي يموت فيها"), "")
        self.assertEqual(self.check("", NARRATED), "")

    def test_rejects_length_drift(self):
        half = " ".join(NARRATED.split()[: len(NARRATED.split()) // 2])
        self.assertEqual(self.check(DIRECTED, half), "")
        self.assertEqual(self.check(DIRECTED, NARRATED + " " + NARRATED), "")


class NarratorRules(unittest.TestCase):
    def test_uses_the_approver_detector(self):
        self.assertIs(narrator.DIRECTIVE, approver.DIRECTIVE)

    def test_prompt_forbids_directives_and_still_formats(self):
        self.assertIn("شوفوا", narrator.PROMPT)
        text = narrator.PROMPT.format(anime_rule="", hook="خطاف", script="سكربت")
        self.assertIn("خطاف", text)

    def test_retry_note_and_clean(self):
        self.assertTrue(narrator.RETRY_NOTE.startswith(chr(10) * 2))
        raw = "  أول" + chr(34) + " ثاني" + chr(10) + chr(9) + "ثالث" + chr(92) + "رابع  "
        self.assertEqual(narrator.clean(raw), "أول ثاني ثالث رابع")



class DispatcherFallbackGate(unittest.TestCase):
    """Round 25 #2: a narration the dispatcher writes itself (-RR copies) gets the approver's directive check."""
    SLOT = {"slot_id": "2026-08-11-0153-YT-1-RR", "pillar": "Gaming", "hook": "خطاف تجريبي طويل بما يكفي للفحص",
            "script": "سكربت " * 40, "version": 3}

    def run_with(self, replies):
        import dispatcher
        calls = []
        def fake(prompt, **k):
            calls.append(prompt)
            return replies[min(len(calls), len(replies)) - 1], "gemini"
        dispatcher.llm = fake
        # 2026-12-01: the cover lookup (agents/cover.py) went to the network and its text providers - 30 s per test
        # in CI; it is not what these tests check, so it is stubbed for the call
        real_cover = dispatcher.cover_for
        dispatcher.cover_for = lambda *a, **k: ""
        self.addCleanup(setattr, dispatcher, "cover_for", real_cover)
        return dispatcher.prepare(dict(self.SLOT), [self.SLOT]), calls

    def test_directive_twice_is_not_fired(self):
        p, calls = self.run_with([DIRECTED, DIRECTED])
        self.assertEqual(len(calls), 2)
        self.assertFalse(p["valid"])
        self.assertEqual(p["error"], "directive")

    def test_directive_then_clean_is_fired(self):
        p, calls = self.run_with([DIRECTED, NARRATED])
        self.assertEqual(len(calls), 2)
        self.assertTrue(p["valid"])

    def test_clean_first_time_needs_one_call(self):
        p, calls = self.run_with([NARRATED])
        self.assertEqual(len(calls), 1)
        self.assertTrue(p["valid"])

    def test_gardening_gets_generated_visuals(self):
        import dispatcher
        self.assertIn("Gardening", dispatcher.AI_VISUALS)


class PillarMix(unittest.TestCase):
    """Round 25 #4: the 7-day pillar share against 40/30/30."""
    def rows(self, g, a, gd, now):
        import datetime as dt
        at = (now - dt.timedelta(days=1)).isoformat()
        out = []
        for p, n in (("Gaming", g), ("Anime", a), ("Gardening", gd)):
            out += [{"pillar": p, "render_submitted_at": at} for _ in range(n)]
        out.append({"pillar": "Gaming", "render_submitted_at": (now - dt.timedelta(days=9)).isoformat()})  # outside the window
        return out

    def test_todays_mix_drifts(self):
        import guards_ops
        v, counts, shares, drift, line = guards_ops.pillar_mix(self.rows(17, 7, 4, guards_ops.NOW), guards_ops.NOW)
        self.assertEqual(counts, {"Gaming": 17, "Anime": 7, "Gardening": 4})
        self.assertEqual(v, "PILLARMIX-DRIFT")
        self.assertIn("ألعاب 61%", line)

    def test_balanced_and_few(self):
        import guards_ops
        import pillars   # round 95: a mix right on the split in config/pillars.json, whatever the owner picks
        g, a, gd = (round(20 * pillars.SPLIT[p]) for p in ("Gaming", "Anime", "Gardening"))
        self.assertEqual(guards_ops.pillar_mix(self.rows(g, a, gd, guards_ops.NOW), guards_ops.NOW)[0], "PILLARMIX-OK")
        self.assertEqual(guards_ops.pillar_mix(self.rows(5, 0, 0, guards_ops.NOW), guards_ops.NOW)[0], "PILLARMIX-FEW-OK")

    def test_settling_after_a_split_change(self):
        """Round 83 #2: in the first week after a split change, the renders since the change decide."""
        import datetime as dt
        import guards_ops
        now = guards_ops.NOW
        since = now - dt.timedelta(hours=12)
        drift = {"Gaming": 0.16, "Anime": -0.2, "Gardening": 0.04}
        fresh = lambda p: {"pillar": p, "render_submitted_at": (now - dt.timedelta(hours=1)).isoformat()}
        old = {"pillar": "Gaming", "render_submitted_at": (now - dt.timedelta(days=2)).isoformat()}
        self.assertEqual(guards_ops.mix_settling([old], now, since, drift), (True, {"Gaming": 0, "Anime": 0, "Gardening": 0}))
        self.assertTrue(guards_ops.mix_settling([fresh("Anime"), fresh("Anime"), fresh("Gardening"), fresh("Gardening"), old], now, since, drift)[0])
        self.assertFalse(guards_ops.mix_settling([fresh("Gaming"), fresh("Gaming"), fresh("Anime")], now, since, drift)[0])


class GeminiSlowness(unittest.TestCase):
    """Round 25 #5: slow Gemini is a warning before it becomes a failure."""
    def test_rules(self):
        import spend
        self.assertFalse(spend.slowness([{"max_s": 40, "timeouts": 0}, {"max_s": 55, "timeouts": 1}])[0])
        self.assertTrue(spend.slowness([{"max_s": 40, "timeouts": 1}, {"max_s": 55, "timeouts": 1}])[0])
        self.assertTrue(spend.slowness([{"max_s": 151, "timeouts": 0}])[0])
        self.assertFalse(spend.slowness([])[0])


class SinglePillarSplit(unittest.TestCase):
    """Round 31 #3: the pillar split lives only in config/pillars.json (read through agents/pillars.py), and every
    agent file still compiles - a syntax error in an agent no test imports used to surface only when it ran."""
    HERE = os.path.dirname(os.path.abspath(__file__))

    def test_config_is_valid(self):
        import pillars
        self.assertEqual(set(pillars.SPLIT), {"Gaming", "Anime", "Gardening"})
        self.assertAlmostEqual(sum(pillars.SPLIT.values()), 1.0, places=3)
        self.assertEqual(pillars.LABEL, "/".join("%d" % round(pillars.SPLIT[p] * 100) for p in pillars.PILLARS))

    def test_no_agent_holds_its_own_split(self):
        import glob
        import re
        pat = re.compile(r"""['"]Gaming['"]\s*:\s*0?\.\d""")
        bad = []
        for path in sorted(glob.glob(os.path.join(self.HERE, "*.py"))):
            if os.path.basename(path) in ("pillars.py", "test_agent_rules.py"):
                continue
            with open(path, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    if pat.search(line):
                        bad.append("%s:%d" % (os.path.basename(path), n))
        self.assertEqual(bad, [], "pillar split copied outside config/pillars.json: %s" % bad)

    def test_every_agent_compiles(self):
        import glob
        for path in sorted(glob.glob(os.path.join(self.HERE, "*.py"))):
            with open(path, encoding="utf-8") as fh:
                compile(fh.read(), path, "exec")


class Lanes84(unittest.TestCase):
    """Round 84: Gaming news newest first and sent back after 7 days, kitchen-scrap Gardening, One Piece one in four."""
    def test_rules(self):
        import datetime as dt
        import lanes
        g_old = {"pillar": "Gaming", "production_brief": "موسمي من 2026-10-09: Hellraiser"}
        g_new = {"pillar": "Gaming", "production_brief": "موسمي من 2026-10-19: DayZ"}
        self.assertLess(lanes.news_key(g_new), lanes.news_key(g_old))
        self.assertEqual(lanes.news_key({"pillar": "Anime", "production_brief": "موسمي من 2026-10-17: x"}), 0)
        self.assertTrue(lanes.news_stale(g_old, dt.date(2026, 10, 20)))
        self.assertFalse(lanes.news_stale(g_new, dt.date(2026, 10, 20)))
        self.assertEqual(lanes.opens({"production_brief": lanes.unnews(g_old["production_brief"])}), "")
        rs = {"pillar": "Gardening", "hook": "قبل ما تروح سوق المزارعين في موسم الرياض", "production_brief": "موسمي من 2026-10-19: موسم الرياض"}
        wasm = {"pillar": "Gardening", "hook": "تقويم الوسم للي يزرع في البيت", "production_brief": "موسمي من 2026-10-14: الوسم"}
        self.assertTrue(lanes.timely_first(rs))
        self.assertFalse(lanes.timely_first(wasm))
        self.assertTrue(lanes.timely_first(g_new))
        garlic, mint = {"hook": "عشرة أغصان ثوم من فص واحد"}, {"hook": "النعناع في الحر"}
        self.assertIs(lanes.lane_first([mint, garlic], [mint, mint], lanes.is_scrap, lanes.SCRAP_SHARE)[0], garlic)
        self.assertIs(lanes.lane_first([mint, garlic], [garlic, mint], lanes.is_scrap, lanes.SCRAP_SHARE)[0], mint)
        op = {"hook": "أظلم آرك في ون بيس ما فيه معركة"}
        self.assertIs(lanes.lane_first([mint, op], [mint] * 4, lanes.is_onepiece, lanes.ONEPIECE_SHARE)[0], op)

    def test_gaming_cap(self):
        import pillars
        self.assertEqual(pillars.caps()["Gaming"], 4)


class Round85(unittest.TestCase):
    """Round 85: renders follow ready stock; famous Anime and trending seeds take turns."""
    def test_full_pillar_sits_out(self):
        import dispatcher
        mk = lambda sid, p, st="Approved", v="": {"slot_id": sid, "pillar": p, "status": st, "video_url": v, "published_url": ""}
        ready = [mk("g%d" % i, "Gaming", "Scheduled", "v") for i in range(6)] + [mk("a%d" % i, "Anime", "Scheduled", "v") for i in range(2)]
        ok = [mk("A1", "Anime"), mk("A2", "Anime"), mk("A3", "Anime"), mk("G1", "Gaming"), mk("G2", "Gaming")]
        picks = dispatcher.balanced(ready + ok, [], ok)
        self.assertEqual([r["slot_id"] for r in picks], ["A1", "A2", "A3"])

    def test_thinnest_pillar_first(self):
        import dispatcher
        mk = lambda sid, p, st="Approved", v="": {"slot_id": sid, "pillar": p, "status": st, "video_url": v, "published_url": ""}
        ready = [mk("a%d" % i, "Anime", "Scheduled", "v") for i in range(4)] + [mk("g1", "Gaming", "Scheduled", "v")]
        ok = [mk("A1", "Anime"), mk("A2", "Anime"), mk("G1", "Gaming"), mk("G2", "Gaming"), mk("D1", "Gardening")]
        picks = dispatcher.balanced(ready + ok, [], ok)
        self.assertEqual(picks[0]["slot_id"], "D1")   # Gardening: 0 ready days
        self.assertIn("G1", [r["slot_id"] for r in picks])

    def test_famous_and_trending_take_turns(self):
        import lanes
        t = lambda i: {"slot_id": "2026-10-10-0700-TT-19959%d" % i, "production_brief": "[بذرة آلية — تحتاج مراجعة] موسم يُعرض الآن ويتصدّر الرواج: X"}
        f = lambda i: {"slot_id": "2026-10-13-0308-TT-E%d" % i, "production_brief": "[بذرة آلية — تحتاج مراجعة] أنمي (فكرة دائمة): Naruto"}
        self.assertTrue(lanes.is_trending_anime(t(1)))
        self.assertTrue(lanes.is_famous_anime(f(1)))
        order = lanes.alternate([t(1), t(2), t(3), f(1)], lanes.is_famous_anime, True)
        self.assertEqual([r["slot_id"][-1] for r in order], ["1", "1", "2", "3"])
        self.assertTrue(lanes.is_famous_anime(order[0]))

    def test_fb_evening_arm_2026_11_27(self):
        import datetime as dt, publisher as P
        at = lambda h: dt.datetime.fromisoformat(h).replace(tzinfo=P.RIYADH)
        self.assertEqual(P.fb_minutes(at("2026-11-28T09:00")), 600)   # even day in the window: to 19:00
        self.assertEqual(P.fb_minutes(at("2026-11-29T09:00")), 45)    # odd day: as before
        self.assertEqual(P.fb_minutes(at("2026-11-28T18:30")), 45)    # too close to 19:00: as before
        self.assertEqual(P.fb_minutes(at("2026-12-12T09:00")), 45)    # after the window

    def test_famous_only_window_2026_11_27(self):
        import datetime as dt, lanes
        # weekly report 2026-11-27 #3: niche Anime stays out of the writer for the rest of the year
        self.assertGreater(lanes.FAMOUS_ONLY_UNTIL, dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc))


class Round86(unittest.TestCase):
    """Round 86 #2: the Gemini rate while Claude's credit is out."""
    def test_moved_rate_prices_claude_tokens_at_gemini(self):
        import spend
        days = [{"calls": 40, "in": 400000, "out": 40000}, {"calls": 1, "in": 10, "out": 1},
                {"calls": 50, "in": 600000, "out": 60000}]
        want = round(((400000 * spend.PRICE_IN + 40000 * spend.PRICE_OUT) + (600000 * spend.PRICE_IN + 60000 * spend.PRICE_OUT)) / 1e6 / 2 * spend.EST_FACTOR, 4)
        self.assertEqual(spend.moved_rate(days), want)
        self.assertEqual(spend.moved_rate([{"calls": 0}]), 0.0)

    def test_rate_while_claude_is_out(self):
        import spend
        full = [{"usd": 0.2}, {"usd": 0.2}, {"usd": 0.5}]
        last = round(0.5 * spend.EST_FACTOR, 3)
        self.assertEqual(spend.claude_off_rate(0.1, full, 30, 0.3), round(max(0.1, last) + 0.3, 3))   # yesterday was Claude's
        self.assertEqual(spend.claude_off_rate(0.1, full, 0, 0.3), round(max(0.1, last), 3))         # Gemini already holds it
        self.assertEqual(spend.claude_off_rate(None, [], 30, 0.3), 0.3)


class FreeTextSpend(unittest.TestCase):
    """2026-11-26: calls on the no-billing key (FREE_TEXT=1) are not paid Gemini spend."""
    def test_free_file_costs_nothing(self):
        import spend
        self.assertEqual(spend.file_cost({"free": 1, "calls": 9, "in": 10 ** 6, "out": 10 ** 6}), 0.0)
        self.assertEqual(spend.file_cost({"priced": True, "usd": 0.03, "in": 10 ** 6}), 0.03)
        self.assertEqual(spend.file_cost({"in": 10 ** 6, "out": 0}), spend.PRICE_IN)

    def test_rate_reads_only_free_days(self):
        import spend
        days = [{"day": "2026-11-25", "calls": 40, "usd": 0.48}, {"day": "2026-11-26", "calls": 30, "usd": 0.26},
                {"day": "2026-11-27", "calls": 4, "usd": 0.02}, {"day": "2026-11-28", "calls": 2, "usd": 0.01}]
        v, na, _, d = spend.judge(2.5, days[:2], "2026-11-27", None, "2026-11-27")
        self.assertEqual((v, d["rate_usd_day"]), ("GEMINI-BUDGET-OK", None))   # no free day yet: no paid rate
        v, na, _, d = spend.judge(2.5, days, "2026-11-28", None, "2026-11-27")
        self.assertEqual(d["rate_usd_day"], round(0.02 * spend.EST_FACTOR, 3))
        self.assertEqual(spend.judge(2.5, days[:2], "2026-11-27")[0], "GEMINI-BUDGET-LOW")   # paid mode unchanged


class Round86Bought(unittest.TestCase):
    """Round 86 follow-up: the Claude guard on a bought balance (plan is Pro, no monthly credit)."""
    def test_no_balance_tells_where_to_buy(self):
        import datetime as dt, spend
        v, na, s, d = spend.judge_purchased([], [], dt.date(2026, 10, 23), "credit", True)
        self.assertEqual((v, na), ("CLAUDE-CREDIT-OUT", "yes"))
        self.assertIn(spend.BUY_URL, s)

    def test_bought_balance_ok_then_low(self):
        import datetime as dt, spend
        day = lambda n, usd: {"day": "2026-10-%02d" % n, "usd": usd, "calls": 40, "fails": 0}
        top = [{"usd": 30, "at": "2026-10-24"}]
        v, na, s, d = spend.judge_purchased(top, [day(24, 1.0), day(25, 1.0), day(26, 1.0), day(27, 0.2)], spend.dt.date(2026, 10, 27), "ok", True)
        self.assertEqual(v, "CLAUDE-OK")
        self.assertEqual(d["balance_usd"], 26.8)
        self.assertEqual(d["days_left"], 26.8)
        v, na, s, d = spend.judge_purchased(top, [day(24, 9.0), day(25, 9.0), day(26, 9.0)], spend.dt.date(2026, 10, 27), "ok", True)
        self.assertEqual(v, "CLAUDE-CREDIT-LOW")


class Round87(unittest.TestCase):
    """Round 87 #2: Facebook reels sent while the Meta app was unpublished count as not measured."""
    def test_blind_reels_lose_their_facebook_numbers_only(self):
        import fbblind
        rows = [{"slot_id": "a", "fb_views": 0, "fb_likes": 0, "views": 50}, {"slot_id": "b", "fb_views": 220, "views": 9}]
        out = fbblind.clean(rows, {"a"})
        self.assertIsNone(out[0]["fb_views"])
        self.assertIsNone(out[0]["fb_likes"])
        self.assertEqual(out[0]["views"], 50)
        self.assertEqual(out[1]["fb_views"], 220)
        self.assertEqual(rows[0]["fb_views"], 0)   # the caller's rows are not changed
        self.assertIs(fbblind.clean(rows, set()), rows)


class Round88(unittest.TestCase):
    """Round 88 #2: length A/B - two arms inside each pillar, only inside the test window."""
    def test_length_ab_arms(self):
        cfg = {"switch": "ON", "from": "2026-10-24", "to": "2026-11-06"}
        self.assertIsNone(narrator.length_ab_arm("x", "Anime", "2026-10-23", cfg))
        self.assertIsNone(narrator.length_ab_arm("x", "Anime", "2026-10-25", {"switch": "OFF"}))
        arms = [narrator.length_ab_arm("2026-10-%02d-TT-%d" % (d, i), "Gaming", "2026-10-25", cfg) for d in range(1, 29) for i in range(4)]
        names = [a[3] for a in arms]
        self.assertTrue(30 < names.count("short19") < 82)
        g = narrator.length_ab_arm("g", "Gardening", "2026-10-25", cfg)
        self.assertEqual((g[1], g[2]), (32, 36) if g[3] == "short19" else (42, 44))


class FirstSentence(unittest.TestCase):
    """Round 40 #1: the first sentence ends within 12 words (TikTok 3-second hold 0.26 short against 0.195 run-on)."""
    def test_rule(self):
        self.assertTrue(approver.first_sentence_ok("اقتل أصعب وحوش إلدن رينج بضربة وحدة. ممنوع تلبس دروع."))
        self.assertTrue(approver.first_sentence_ok("كيف تتبخر جيوشك بلمحة بصر؟ السر في التشكيلة."))
        self.assertFalse(approver.first_sentence_ok(NARRATED))
        self.assertFalse(approver.first_sentence_ok(
            "ودّع مدينتك وابني غيرها من الصفر مع كل جولة جديدة في Against the Storm ابنِ مئات المدن."))
        self.assertFalse(approver.first_sentence_ok(""))
        self.assertIs(narrator.first_sentence_ok, approver.first_sentence_ok)
        self.assertIn("عشر كلمات", narrator.PROMPT)
        self.assertTrue(narrator.FIRST_NOTE.startswith(chr(10) * 2))


class StaleMonth(unittest.TestCase):
    """Round 32 #2: seasonal gardening text must not speak of a month that has passed."""
    def test_gardening_past_month(self):
        r = {"pillar": "Gardening", "script": "قبل لا تخلص رطوبة سبتمبر"}
        self.assertEqual(approver.stale_month(r, 10), "سبتمبر")
        self.assertEqual(approver.stale_month(dict(r, script="رطوبة شهر تسعة"), 10), "شهر تسعة")
        self.assertEqual(approver.stale_month(dict(r, script="رطوبة هالأيام"), 10), "")
        self.assertEqual(approver.stale_month(dict(r, script="ازرعه في نوفمبر"), 10), "")
        self.assertEqual(approver.month_name(10), "أكتوبر")

    def test_other_pillars_untouched(self):
        self.assertEqual(approver.stale_month({"pillar": "Gaming", "script": "نزلت في سبتمبر"}, 10), "")


class CommandOpening(unittest.TestCase):
    """Round 52 #2: a narration that opens with a command verb goes back to the narrator."""
    def test_rule(self):
        for s in ("اصنع برج فراولة من جيك موية. بس كذا.", "ودّع الملل في بلكونتك.", "جرّب هذي الحيلة في إلدن رينج.",
                  "«اقتل» أصعب وحش بضربة.", "لا تزرع النعناع في الصيف."):
            self.assertTrue(approver.command_opening(s), s)
        for s in ("سبعة أيام بس وتطلع شتلات الفلفل.", "تبغى تفتح معرض سياراتك؟ نزلت اللعبة.", "لا أحد توقع نهاية هالآرك.",
                  "كيف تتبخر جيوشك بلمحة بصر؟", ""):
            self.assertEqual(approver.command_opening(s), "", s)
        self.assertIs(narrator.command_opening, approver.command_opening)
        self.assertTrue(narrator.COMMAND_NOTE.startswith(chr(10) * 2))


class ReviewerHookFix(unittest.TestCase):
    """2026-11-26: the reviewer's in-place hook fix never opens (or starts a clause) with a command verb."""
    def test_rule(self):
        import reviewer
        self.assertEqual(reviewer.usable_hook_fix({"hook_fix": "اختبر سقي ذاتي يخلّي خيارك يطلع بسرعة في بلكونة الرياض"}), "")
        self.assertEqual(reviewer.usable_hook_fix({"hook_fix": "خيار البلكونة طلع بسرعة! جيب جيك موية وجرّبها"}), "")
        ok = "قطعة زنجبيل تتحول لشجيرة استوائية خلال أسبوعين بدون تكلفة"
        self.assertEqual(reviewer.usable_hook_fix({"hook_fix": ok}), ok)


class ScreenHook(unittest.TestCase):
    """Round 52: the send-back note appended to a hook never reaches the screen."""
    def test_strip(self):
        import dispatcher
        h = "تبغى تفتح معرض سياراتك؟ نزلت!" + chr(10) * 2 + "ملاحظة من المعتمِد: السكربت السابق فيه تفصيلة."
        self.assertEqual(dispatcher.screen_hook(h), "تبغى تفتح معرض سياراتك؟ نزلت!")
        self.assertEqual(dispatcher.screen_hook("خطاف عادي"), "خطاف عادي")


class VaultRepoMove(unittest.TestCase):
    """The vault moves to Tokyo503/tokyo503-vault; the old name stays as a fallback until the rename."""

    def test_new_name_first_old_name_fallback(self):
        import importlib
        os.environ.pop("VAULT_REPO", None)
        import vault_agents
        vault_agents = importlib.reload(vault_agents)
        self.assertEqual(vault_agents.VAULT_SSH_URLS, ["git@github.com:Tokyo503/tokyo503-vault.git",
                                                       "git@github.com:Tokyo503/Tokyo503.git"])

    def test_vault_repo_pins_one_name(self):
        import importlib
        os.environ["VAULT_REPO"] = "Tokyo503/tokyo503-vault"
        try:
            import vault_agents
            vault_agents = importlib.reload(vault_agents)
            self.assertEqual(vault_agents.VAULT_SSH_URLS, ["git@github.com:Tokyo503/tokyo503-vault.git"])
        finally:
            os.environ.pop("VAULT_REPO", None)


class DupRetireTest(unittest.TestCase):
    """Fleet check 2026-11-28: a slot recycled as a duplicate DUP_RETIRE times (default 2) is retired, 0 rolls back."""

    def test_default_and_rollback(self):
        old = os.environ.pop("DUP_RETIRE", None)
        try:
            self.assertEqual(approver.dup_retire_after(), 2)
            os.environ["DUP_RETIRE"] = "0"
            self.assertEqual(approver.dup_retire_after(), 0)
            os.environ["DUP_RETIRE"] = "x"
            self.assertEqual(approver.dup_retire_after(), 2)
        finally:
            os.environ.pop("DUP_RETIRE", None)
            if old is not None:
                os.environ["DUP_RETIRE"] = old

    def test_counts_history_and_soft_fails(self):
        real = approver.sb
        try:
            approver.sb = lambda *a, **k: [{"changed_by": "gh:approver:duplicate-recycle"}] * 3
            self.assertEqual(approver.dup_recycles("2026-11-20-0910-TT-Q2"), 3)
            def boom(*a, **k): raise RuntimeError("down")
            approver.sb = boom
            self.assertEqual(approver.dup_recycles("x"), 0)
        finally:
            approver.sb = real


if __name__ == "__main__":
    unittest.main()
