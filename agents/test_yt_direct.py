# -*- coding: utf-8 -*-
"""Round 110: offline tests for the free YouTube Data API leg (yt_direct.py) and its place in publisher.up_post.

No network, no secrets: the HTTP transport, the sign-in and the switches are stubbed. Proves that
  - the Upload-Post field list maps to a correct videos.insert body,
  - a good upload returns a 2xx answer publisher.yt_id() reads,
  - quota / HTTP / sign-in failures return non-2xx (the publisher then falls back),
  - up_post tries the direct leg first and falls through to Zernio when it fails, and never calls it when the switch is off.
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
os.environ.setdefault("UPLOAD_POST_API_KEY", "test")

import yt_direct  # noqa: E402

FIELDS = [("user", "u"), ("platform[]", "youtube"), ("title", "ون بيس: كلمتين قلبت عصر القراصنة"),
          ("description", "وصف #anime"), ("categoryId", "24"), ("privacyStatus", "public"),
          ("containsSyntheticMedia", "true"), ("selfDeclaredMadeForKids", "false"), ("embeddable", "true"),
          ("defaultLanguage", "ar"), ("async_upload", "true"), ("request_id", "gh-yt-x"),
          ("tags[]", "انمي"), ("tags[]", "ون بيس"), ("first_comment", "مين أقوى؟")]
VIDEO = b"\x00\x00\x00\x18ftypmp42" + b"0" * 2048


class Transport:
    """Records every request; answers from a script keyed by (method, url prefix)."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, url, method, headers, data=None, timeout=600):
        self.calls.append((method, url, headers, data))
        for (m, prefix), ans in self.answers.items():
            if m == method and url.startswith(prefix):
                return ans
        raise AssertionError("unexpected request %s %s" % (method, url))


def ok_transport():
    return Transport({("POST", yt_direct.UPLOAD): (200, {"Location": "https://upload.example/session1"}, ""),
                      ("PUT", "https://upload.example/session1"): (201, {}, json.dumps({"id": "AbCdEfGhIjK"})),
                      ("POST", yt_direct.API + "commentThreads"): (200, {}, "{}")})


class MetadataTests(unittest.TestCase):
    def test_fields_map_to_videos_insert(self):
        body, comment = yt_direct.metadata(FIELDS)
        self.assertEqual(body["snippet"]["title"], "ون بيس: كلمتين قلبت عصر القراصنة")
        self.assertEqual(body["snippet"]["categoryId"], "24")
        self.assertEqual(body["snippet"]["defaultLanguage"], "ar")
        self.assertEqual(body["snippet"]["tags"], ["انمي", "ون بيس"])
        self.assertEqual(body["status"], {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                                          "containsSyntheticMedia": True, "embeddable": True})
        self.assertEqual(comment, "مين أقوى؟")

    def test_title_is_capped_at_youtube_limit(self):
        body, _ = yt_direct.metadata([("title", "x" * 150)])
        self.assertEqual(len(body["snippet"]["title"]), 100)


class PostTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(yt_direct, "_auth", return_value={"Authorization": "Bearer t"})
        p.start(); self.addCleanup(p.stop)

    def test_good_upload_returns_video_id_the_publisher_reads(self):
        t = ok_transport()
        with mock.patch.object(yt_direct, "_req", t):
            code, txt = yt_direct.post(FIELDS, VIDEO)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(txt)["video_id"], "AbCdEfGhIjK")
        self.assertTrue(json.loads(txt)["request_id"].startswith("ytdirect:"))
        import re  # same patterns as publisher.yt_id()
        self.assertEqual(re.search(r"(?:youtu\.be/|watch\?v=|shorts/)([A-Za-z0-9_-]{11})", txt).group(1), "AbCdEfGhIjK")
        methods = [c[0] for c in t.calls]
        self.assertEqual(methods, ["POST", "PUT", "POST"])           # start, bytes, first comment
        self.assertEqual(t.calls[0][2]["X-Upload-Content-Length"], str(len(VIDEO)))
        self.assertEqual(t.calls[1][3], VIDEO)

    def test_quota_exceeded_falls_back(self):
        err = json.dumps({"error": {"errors": [{"reason": "quotaExceeded"}]}})
        t = Transport({("POST", yt_direct.UPLOAD): (403, {}, err)})
        with mock.patch.object(yt_direct, "_req", t):
            code, txt = yt_direct.post(FIELDS, VIDEO)
        self.assertEqual(code, 403)
        self.assertIn("quotaExceeded", txt)
        self.assertFalse(json.loads(txt)["success"])

    def test_upload_without_video_id_falls_back(self):
        t = Transport({("POST", yt_direct.UPLOAD): (200, {"Location": "https://upload.example/s"}, ""),
                       ("PUT", "https://upload.example/s"): (200, {}, "{}")})
        with mock.patch.object(yt_direct, "_req", t):
            code, _ = yt_direct.post(FIELDS, VIDEO)
        self.assertGreaterEqual(code, 400)

    def test_comment_failure_never_fails_the_upload(self):
        t = ok_transport()
        t.answers[("POST", yt_direct.API + "commentThreads")] = (403, {}, json.dumps({"error": {"message": "x"}}))
        with mock.patch.object(yt_direct, "_req", t), \
             mock.patch.object(yt_direct, "zernio_comment", return_value=False) as zc:
            code, _ = yt_direct.post(FIELDS, VIDEO)
        self.assertEqual(code, 200)
        zc.assert_called_once_with("AbCdEfGhIjK", "مين أقوى؟")   # round 113: the 403 goes to Zernio's inbox

    def test_direct_comment_ok_skips_zernio(self):
        with mock.patch.object(yt_direct, "_req", ok_transport()), \
             mock.patch.object(yt_direct, "zernio_comment") as zc:
            yt_direct.post(FIELDS, VIDEO)
        zc.assert_not_called()


class ZernioCommentTests(unittest.TestCase):
    def _z(self, on=True, acc="acc1", answer=(200, {"success": True})):
        import zernio
        return mock.patch.multiple(zernio, KEY="k", switch_on=mock.Mock(return_value=on),
                                   account_id=mock.Mock(return_value=acc), _call=mock.Mock(return_value=answer))

    def test_posts_top_level_comment_on_the_video(self):
        import zernio
        with self._z():
            self.assertTrue(yt_direct.zernio_comment("AbCdEfGhIjK", "مين أقوى؟"))
            path, method, body = zernio._call.call_args[0][:3]
        self.assertEqual((path, method), ("/inbox/comments/AbCdEfGhIjK", "POST"))
        self.assertEqual(body, {"accountId": "acc1", "message": "مين أقوى؟"})
        self.assertNotIn("commentId", body)

    def test_zernio_off_posts_nothing(self):
        import zernio
        with self._z(on=False):
            self.assertFalse(yt_direct.zernio_comment("AbCdEfGhIjK", "x"))
            zernio._call.assert_not_called()

    def test_zernio_error_is_swallowed(self):
        import zernio
        with self._z(answer=(404, {"error": "post not found"})):
            self.assertFalse(yt_direct.zernio_comment("AbCdEfGhIjK", "x"))
        with self._z(), mock.patch.object(zernio, "_call", side_effect=OSError("reset")):
            self.assertFalse(yt_direct.zernio_comment("AbCdEfGhIjK", "x"))

    def test_no_sign_in_falls_back(self):
        with mock.patch.object(yt_direct, "_auth", return_value=None):
            code, txt = yt_direct.post(FIELDS, VIDEO)
        self.assertEqual(code, 503)
        self.assertFalse(json.loads(txt)["success"])

    def test_auth_turns_sys_exit_into_none(self):
        mock.patch.stopall()
        fake = mock.MagicMock()
        fake.access_token.side_effect = SystemExit("refresh token not readable")
        with mock.patch.dict(sys.modules, {"youtube": fake}):
            self.assertIsNone(yt_direct._auth())


class UpPostOrderTests(unittest.TestCase):
    """publisher.up_post: direct leg first when switched on, Zernio next, and nothing new when switched off."""

    @classmethod
    def setUpClass(cls):
        import publisher
        cls.publisher = publisher

    def _run(self, direct_on, direct_answer):
        pub = self.publisher
        with mock.patch.object(pub.yt_direct, "switch_on", return_value=direct_on), \
             mock.patch.object(pub.yt_direct, "post", return_value=direct_answer) as dpost, \
             mock.patch.object(pub.yt_direct, "report") as drep, \
             mock.patch.object(pub.zernio, "switch_on", return_value=True), \
             mock.patch.object(pub.zernio, "post", return_value=(200, json.dumps({"video_id": "ZzZzZzZzZzZ"}))) as zpost, \
             mock.patch.object(pub.zernio, "report"):
            code, txt = pub.up_post(FIELDS, VIDEO)
        return code, txt, dpost, drep, zpost

    def test_direct_success_skips_zernio(self):
        code, txt, dpost, drep, zpost = self._run(True, (200, json.dumps({"video_id": "AbCdEfGhIjK",
                                                                           "url": "https://youtu.be/AbCdEfGhIjK"})))
        self.assertEqual(code, 200)
        self.assertIn("AbCdEfGhIjK", txt)
        dpost.assert_called_once()
        drep.assert_called_once_with(True)
        zpost.assert_not_called()

    def test_direct_failure_falls_through_to_zernio(self):
        code, txt, dpost, drep, zpost = self._run(True, (403, json.dumps({"success": False, "error": "quotaExceeded"})))
        self.assertEqual(code, 200)
        self.assertIn("ZzZzZzZzZzZ", txt)
        dpost.assert_called_once()
        self.assertFalse(drep.call_args[0][0])
        zpost.assert_called_once()

    def test_switch_off_never_touches_direct(self):
        code, txt, dpost, drep, zpost = self._run(False, (200, "{}"))
        dpost.assert_not_called()
        zpost.assert_called_once()

    def test_tiktok_never_uses_direct_youtube(self):
        pub = self.publisher
        tt = [("platform[]", "tiktok"), ("title", "x")]
        with mock.patch.object(pub.yt_direct, "switch_on", return_value=True), \
             mock.patch.object(pub.yt_direct, "post") as dpost, \
             mock.patch.object(pub.zernio, "switch_on", return_value=True), \
             mock.patch.object(pub.zernio, "post", return_value=(200, "{}")), \
             mock.patch.object(pub.zernio, "report"):
            pub.up_post(tt, VIDEO)
        dpost.assert_not_called()

    def test_status_of_a_direct_upload_needs_no_network(self):
        code, txt = self.publisher.up_status("ytdirect:AbCdEfGhIjK")
        self.assertEqual(code, 200)
        self.assertEqual(self.publisher.yt_id(txt), "AbCdEfGhIjK")


if __name__ == "__main__":
    unittest.main(verbosity=2)
