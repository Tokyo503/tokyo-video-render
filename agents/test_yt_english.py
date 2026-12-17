# -*- coding: utf-8 -*-
"""2026-12-05: English title/description localization on YouTube (+ captions once the sign-in allows); offline."""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yt_english as Y  # noqa: E402

VIDEO = {"id": "abcdefghijk", "snippet": {"title": "أقوى لعبة", "description": "وصف\n#ألعاب", "tags": ["a"],
                                         "categoryId": "20", "defaultLanguage": "ar", "defaultAudioLanguage": "ar"},
         "localizations": {"fr": {"title": "t", "description": "d"}}, "contentDetails": {"duration": "PT45S"}}


class Switch(unittest.TestCase):
    def test_on_by_default_and_rollback(self):
        self.assertTrue(Y.enabled({}))
        self.assertTrue(Y.enabled({"YT_ENGLISH": "1"}))
        self.assertFalse(Y.enabled({"YT_ENGLISH": "0"}))

    def test_days(self):
        self.assertEqual(Y.days({}), 3)
        self.assertEqual(Y.days({"YT_EN_DAYS": "30"}), 30)
        self.assertEqual(Y.days({"YT_EN_DAYS": "x"}), 3)
        self.assertEqual(Y.days({"YT_EN_DAYS": "999"}), 120)


class Parse(unittest.TestCase):
    def test_good(self):
        t, d, l = Y.parse('ok {"title": "Strongest game", "description": "Desc\\n#gaming", "lines": ["a", "b"]}', 2)
        self.assertEqual((t, d, l), ("Strongest game", "Desc\n#gaming", ["a", "b"]))

    def test_arabic_title_rejected(self):
        self.assertIsNone(Y.parse('{"title": "أقوى لعبة", "description": "", "lines": []}', 0))

    def test_line_count_mismatch_drops_lines_only(self):
        t, d, l = Y.parse('{"title": "Strongest game", "description": "x", "lines": ["a"]}', 2)
        self.assertEqual(l, [])

    def test_garbage(self):
        self.assertIsNone(Y.parse("no json", 0))


class Body(unittest.TestCase):
    def test_keeps_arabic_default_and_other_languages(self):
        b = Y.localized_body(VIDEO, "Strongest game", "Desc")
        self.assertEqual(b["snippet"]["title"], "أقوى لعبة")
        self.assertEqual(b["snippet"]["defaultLanguage"], "ar")
        self.assertEqual(b["localizations"]["en"], {"title": "Strongest game", "description": "Desc"})
        self.assertIn("fr", b["localizations"])
        self.assertNotIn("en", VIDEO["localizations"])   # input not mutated


class Srt(unittest.TestCase):
    def test_duration_and_timing(self):
        self.assertEqual(Y.iso_seconds("PT45S"), 45)
        self.assertEqual(Y.iso_seconds("PT1M5.5S"), 65.5)
        s = Y.srt(["Hello there.", "This is the second line."], 45)
        self.assertTrue(s.startswith("1\n00:00:00,300 --> "))
        self.assertIn("\n2\n", s)
        self.assertIn("00:00:44,550", s)   # ends just before the video does
        self.assertEqual(Y.srt([], 45), "")

    def test_sentences(self):
        self.assertEqual(Y.sentences("جملة أولى. جملة ثانية؟ ثالثة!"), ["جملة أولى.", "جملة ثانية؟", "ثالثة!"])

    def test_caption_multipart(self):
        ctype, data = Y.caption_request("abcdefghijk", "1\n00:00:00,300 --> 00:00:02,000\nHi\n")
        self.assertTrue(ctype.startswith("multipart/related; boundary="))
        self.assertIn(b'"language": "en"', data)
        self.assertIn(b"Hi", data)


class Run(unittest.TestCase):
    def setUp(self):
        self.calls, self.states = [], []
        self._slots, self._ca = Y.slots, Y.caption_auth
        self.addCleanup(setattr, Y, "slots", self._slots)
        self.addCleanup(setattr, Y, "caption_auth", self._ca)
        Y.caption_auth = lambda http: None
        self._cb = Y.captioned_before
        self.addCleanup(setattr, Y, "captioned_before", self._cb)
        Y.captioned_before = lambda: []
        Y.slots = lambda n: [{"youtube_video_id": "abcdefghijk", "narration": "جملة أولى. جملة ثانية؟"},
                             {"youtube_video_id": "zzzzzzzzzzz", "narration": "جملة. ثانية؟"}]
        Y.DRY_RUN = False

    def http(self, url, method="GET", headers=None, data=None):
        self.calls.append((method, url, data))
        if "tokeninfo" in url:
            return 200, json.dumps({"scope": "https://www.googleapis.com/auth/youtube"})
        if url.startswith(Y.YT + "videos?part=snippet,localizations,contentDetails"):
            done = dict(VIDEO, id="zzzzzzzzzzz", localizations={"en": {"title": "x"}})
            return 200, json.dumps({"items": [VIDEO, done]})
        if method == "PUT":
            return 200, "{}"
        return 500, "unexpected"

    def llm(self, p, t, m):
        return json.dumps({"title": "Strongest game", "description": "Desc", "lines": ["One.", "Two?"]}), "groq"

    def put(self, key, verdict, payload, **kw):
        self.states.append((key, verdict, payload))

    def test_localizes_only_missing_and_skips_captions_without_scope(self):
        out = Y.run({"Authorization": "Bearer t"}, self.http, self.llm, self.put, env={})
        self.assertEqual(out["localized"], ["abcdefghijk"])
        self.assertEqual(out["captioned"], [])
        puts = [c for c in self.calls if c[0] == "PUT"]
        self.assertEqual(len(puts), 1)
        self.assertFalse(any(Y.CAP_UPLOAD in c[1] for c in self.calls))
        self.assertEqual(self.states[0][:2], ("t2-yten", "YTEN-OK"))

    def test_captions_when_scope_allows(self):
        base = self.http

        def http(url, method="GET", headers=None, data=None):
            if "tokeninfo" in url:
                return 200, json.dumps({"scope": "https://www.googleapis.com/auth/youtube " + Y.FORCE_SSL})
            if url == Y.CAP_UPLOAD:
                self.calls.append((method, url, data))
                return 200, "{}"
            return base(url, method, headers, data)
        out = Y.run({"Authorization": "Bearer t"}, http, self.llm, self.put, env={})
        self.assertEqual(out["captioned"], ["abcdefghijk", "zzzzzzzzzzz"])

    def test_captions_with_second_sign_in(self):
        seen = []
        Y.caption_auth = lambda http: {"Authorization": "Bearer caption"}
        base = self.http

        def http(url, method="GET", headers=None, data=None):
            if url == Y.CAP_UPLOAD:
                seen.append(headers["Authorization"])
                return 200, "{}"
            return base(url, method, headers, data)
        out = Y.run({"Authorization": "Bearer t"}, http, self.llm, self.put, env={})
        self.assertEqual(out["captioned"], ["abcdefghijk", "zzzzzzzzzzz"])
        self.assertEqual(seen, ["Bearer caption", "Bearer caption"])

    def test_caption_only_for_localized_video_without_track(self):
        Y.caption_auth = lambda http: {"Authorization": "Bearer caption"}
        Y.captioned_before = lambda: ["old00000000"]
        base, posts = self.http, []

        def http(url, method="GET", headers=None, data=None):
            if url == Y.CAP_UPLOAD:
                posts.append(data)
                return 200, "{}"
            return base(url, method, headers, data)
        out = Y.run({"Authorization": "Bearer t"}, http, self.llm, self.put, env={})
        # abcdefghijk: localized + captioned; zzzzzzzzzzz: already English, caption only (no second PUT)
        self.assertEqual(out["localized"], ["abcdefghijk"])
        self.assertEqual(out["captioned"], ["abcdefghijk", "zzzzzzzzzzz"])
        self.assertEqual(len([c for c in self.calls if c[0] == "PUT"]), 1)
        self.assertEqual(out["captioned_all"], ["abcdefghijk", "zzzzzzzzzzz", "old00000000"])

    def test_already_captioned_is_left_alone(self):
        Y.caption_auth = lambda http: {"Authorization": "Bearer caption"}
        Y.captioned_before = lambda: ["zzzzzzzzzzz"]
        base = self.http

        def http(url, method="GET", headers=None, data=None):
            if url == Y.CAP_UPLOAD:
                return 200, "{}"
            return base(url, method, headers, data)
        out = Y.run({"Authorization": "Bearer t"}, http, self.llm, self.put, env={})
        self.assertEqual(out["captioned"], ["abcdefghijk"])

    def test_dry_run_writes_nothing(self):
        import state
        Y.DRY_RUN = True
        written, real = [], state.put_state
        state.put_state = lambda k, v, p, **kw: written.append((k, state.DRY_RUN))
        try:
            Y.run({"Authorization": "Bearer t"}, self.http, self.llm, self.put, env={})
        finally:
            Y.DRY_RUN = False
            state.put_state = real
        self.assertEqual(written, [("t2-yten-dry", False)])
        self.assertEqual(self.states, [])
        self.assertFalse(any(c[0] in ("PUT", "POST") for c in self.calls))

    def test_rollback(self):
        self.assertEqual(Y.run({}, self.http, self.llm, self.put, env={"YT_ENGLISH": "0"}), {"skipped": True})
        self.assertEqual(self.calls, [])


class CaptionAuth(unittest.TestCase):
    def setUp(self):
        self.stored = []
        self._sb = Y.sb
        self.addCleanup(setattr, Y, "sb", self._sb)

        def sb(method, path, body=None, prefer=None):
            if path == "rpc/yt_caption_auth":
                return {"client_id": "cid", "client_secret": "sec"}
            if path == "rpc/yt_caption_store":
                self.stored.append(body["p_token"])
                return True
        Y.sb = sb
        Y.DRY_RUN = False

    def http(self, handle="@tokyo_503", scope=None):
        def h(url, method="GET", headers=None, data=None):
            if url.endswith("/token"):
                return 200, json.dumps({"refresh_token": "r" * 30, "access_token": "a"})
            if "tokeninfo" in url:
                return 200, json.dumps({"scope": scope or Y.FORCE_SSL})
            if "channels" in url:
                return 200, json.dumps({"items": [{"snippet": {"customUrl": handle}}]})
            return 500, ""
        return h

    def test_stores_for_the_right_channel(self):
        self.assertEqual(Y.store_caption_sign_in(self.http(), "4/code"), "OK stored")
        self.assertEqual(self.stored, ["r" * 30])

    def test_wrong_channel_stores_nothing(self):
        self.assertIn("wrong channel", Y.store_caption_sign_in(self.http("@other"), "4/code"))
        self.assertEqual(self.stored, [])

    def test_missing_scope_stores_nothing(self):
        out = Y.store_caption_sign_in(self.http(scope="https://www.googleapis.com/auth/youtube"), "4/code")
        self.assertEqual(out, "token lacks youtube.force-ssl")
        self.assertEqual(self.stored, [])

    def test_no_code(self):
        self.assertEqual(Y.store_caption_sign_in(self.http(), ""), "client or code missing")


if __name__ == "__main__":
    unittest.main()
