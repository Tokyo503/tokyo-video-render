# -*- coding: utf-8 -*-
"""Round 110: offline tests for the official TikTok Content Posting API leg (tiktok_direct.py) and its place in up_post."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
os.environ.setdefault("UPLOAD_POST_API_KEY", "test")

import tiktok_direct as td  # noqa: E402

FIELDS = [("user", "u"), ("platform[]", "tiktok"), ("title", "SEO title"),
          ("tiktok_title", "سؤال يقسم فانز ون بيس #anime"), ("description", "desc"), ("is_ai_generated", "true"),
          ("scheduled_date", "2026-11-06T12:00:00Z"), ("request_id", "gh-tt-x")]
VIDEO = b"0" * 4096
ENV = {"TIKTOK_CLIENT_KEY": "k", "TIKTOK_CLIENT_SECRET": "s", "TIKTOK_REFRESH_TOKEN": "r"}


class Transport:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, url, method, headers, data=None, timeout=300):
        self.calls.append((method, url, headers, data))
        for (m, part), ans in self.answers.items():
            if m == method and part in url:
                return ans.pop(0) if isinstance(ans, list) else ans
        raise AssertionError("unexpected request %s %s" % (method, url))


def happy(levels=("SELF_ONLY",), statuses=("PROCESSING_UPLOAD", "PUBLISH_COMPLETE")):
    return Transport({
        ("POST", "oauth/token/"): (200, json.dumps({"access_token": "AT"})),
        ("POST", "creator_info/query/"): (200, json.dumps({"data": {"privacy_level_options": list(levels)}})),
        ("POST", "video/init/"): (200, json.dumps({"data": {"publish_id": "p_1", "upload_url": "https://up.tt/x"}})),
        ("PUT", "https://up.tt/x"): (201, ""),
        ("POST", "status/fetch/"): [(200, json.dumps({"data": {"status": s}})) for s in statuses]})


class TikTokDirectTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, ENV); p.start(); self.addCleanup(p.stop)
        q = mock.patch.object(td.time, "sleep"); q.start(); self.addCleanup(q.stop)

    def test_unaudited_app_posts_private_and_completes(self):
        t = happy()
        with mock.patch.object(td, "_req", t):
            code, txt = td.post(FIELDS, VIDEO)
        self.assertEqual(code, 200)
        out = json.loads(txt)
        self.assertEqual((out["privacy"], out["status"], out["request_id"]), ("SELF_ONLY", "PUBLISH_COMPLETE", "ttdirect:p_1"))
        init = json.loads(next(c for c in t.calls if "video/init/" in c[1])[3])
        self.assertEqual(init["post_info"]["title"], "سؤال يقسم فانز ون بيس #anime")   # the TikTok caption, not the SEO title
        self.assertTrue(init["post_info"]["is_aigc"])
        self.assertEqual(init["source_info"], {"source": "FILE_UPLOAD", "video_size": 4096, "chunk_size": 4096,
                                               "total_chunk_count": 1})
        put = next(c for c in t.calls if c[0] == "PUT")
        self.assertEqual(put[2]["Content-Range"], "bytes 0-4095/4096")
        self.assertEqual(put[3], VIDEO)

    def test_audited_app_posts_public(self):
        with mock.patch.object(td, "_req", happy(levels=("PUBLIC_TO_EVERYONE", "SELF_ONLY"))):
            _, txt = td.post(FIELDS, VIDEO)
        self.assertEqual(json.loads(txt)["privacy"], "PUBLIC_TO_EVERYONE")

    def test_processing_failure_falls_back(self):
        with mock.patch.object(td, "_req", happy(statuses=("FAILED",))):
            code, txt = td.post(FIELDS, VIDEO)
        self.assertGreaterEqual(code, 400)
        self.assertFalse(json.loads(txt)["success"])

    def test_not_set_up_falls_back_without_any_request(self):
        t = Transport({})
        with mock.patch.dict(os.environ, {"TIKTOK_REFRESH_TOKEN": ""}), mock.patch.object(td, "_req", t):
            code, _ = td.post(FIELDS, VIDEO)
        self.assertEqual(code, 503)
        self.assertEqual(t.calls, [])

    def test_refused_token_falls_back(self):
        t = Transport({("POST", "oauth/token/"): (400, json.dumps({"error": {"code": "invalid_grant"}}))})
        with mock.patch.object(td, "_req", t):
            code, _ = td.post(FIELDS, VIDEO)
        self.assertEqual(code, 503)

    def test_init_error_falls_back(self):
        t = happy()
        t.answers[("POST", "video/init/")] = (403, json.dumps({"error": {"code": "spam_risk_too_many_posts"}}))
        with mock.patch.object(td, "_req", t):
            code, txt = td.post(FIELDS, VIDEO)
        self.assertEqual(code, 403)
        self.assertIn("spam_risk_too_many_posts", txt)

    def test_oversized_video_is_refused_before_upload(self):
        t = Transport({("POST", "oauth/token/"): (200, json.dumps({"access_token": "AT"}))})
        with mock.patch.object(td, "_req", t), mock.patch.object(td, "MAX_ONE_CHUNK", 100):
            code, _ = td.post(FIELDS, VIDEO)
        self.assertEqual(code, 413)


class UpPostTikTokOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import publisher
        cls.pub = publisher

    def _run(self, on, answer):
        p = self.pub
        with mock.patch.object(p.tiktok_direct, "switch_on", return_value=on), \
             mock.patch.object(p.tiktok_direct, "post", return_value=answer) as dpost, \
             mock.patch.object(p.tiktok_direct, "report"), \
             mock.patch.object(p.yt_direct, "switch_on", return_value=True), \
             mock.patch.object(p.yt_direct, "post") as ytpost, \
             mock.patch.object(p.zernio, "switch_on", return_value=True), \
             mock.patch.object(p.zernio, "post", return_value=(200, json.dumps({"success": True}))) as zpost, \
             mock.patch.object(p.zernio, "report"):
            code, txt = p.up_post(FIELDS, VIDEO)
        ytpost.assert_not_called()   # the YouTube direct leg never touches a TikTok post
        return code, txt, dpost, zpost

    def test_direct_first(self):
        code, txt, dpost, zpost = self._run(True, (200, json.dumps({"success": True, "via": "tiktok_direct"})))
        self.assertIn("tiktok_direct", txt)
        zpost.assert_not_called()

    def test_failure_falls_through(self):
        code, _, dpost, zpost = self._run(True, (503, json.dumps({"success": False})))
        self.assertEqual(code, 200)
        zpost.assert_called_once()

    def test_switch_off(self):
        _, _, dpost, zpost = self._run(False, (200, "{}"))
        dpost.assert_not_called()
        zpost.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
