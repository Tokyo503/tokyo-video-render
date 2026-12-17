# -*- coding: utf-8 -*-
"""2026-12-01: ONLY_SLOT publishes one named slot outside the schedule; it never takes another slot."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publisher  # noqa: E402

OK = {"slot_id": "2026-12-02-2000-TT-OF1", "status": "Produced", "pillar": "Gaming", "title_seo": "صقر الواحة",
      "video_url": "https://github.com/x/y/releases/download/v-of-1/video.mp4"}


class OnlySlot(unittest.TestCase):
    def test_named_slot(self):
        other = dict(OK, slot_id="2026-11-30-0910-TT-G1")
        self.assertIs(publisher.only_slot([other, OK], OK["slot_id"]), OK)

    def test_never_another_slot(self):
        self.assertIsNone(publisher.only_slot([dict(OK, slot_id="x")], OK["slot_id"]))

    def test_published_or_incomplete_is_refused(self):
        for bad in (dict(OK, published_url="https://youtu.be/a"), dict(OK, video_url=""), dict(OK, status="Approved")):
            self.assertIsNone(publisher.only_slot([bad], OK["slot_id"]))


class SiteMedia(unittest.TestCase):
    URL = publisher.SITE_MEDIA + "oasis-falcon-trailer.mp4"

    def test_site_mp4(self):
        tag, asset, err = publisher.site_asset(self.URL, head=lambda u: "6465655")
        self.assertEqual((tag, err), ("site", ""))
        self.assertEqual(asset, {"id": "direct:" + self.URL, "size": 6465655})

    def test_small_or_odd_refused(self):
        self.assertEqual(publisher.site_asset(self.URL, head=lambda u: "500")[2], "no-usable-mp4")
        self.assertEqual(publisher.site_asset(publisher.SITE_MEDIA + "a.jpg", head=lambda u: "9999999")[2], "no-usable-mp4")
        self.assertEqual(publisher.site_asset(publisher.SITE_MEDIA + "../x.mp4", head=lambda u: "9999999")[2], "no-usable-mp4")

    def test_other_hosts_stay_on_releases(self):
        calls = []
        orig = publisher.gh_get_json
        publisher.gh_get_json = lambda path: (calls.append(path) or (404, {}))
        try:
            self.assertEqual(publisher.release_asset("https://example.com/media/x.mp4")[2], "no-tag")
            self.assertEqual(publisher.release_asset(OK["video_url"])[2], "bad-tag")
        finally:
            publisher.gh_get_json = orig
        self.assertEqual(calls, ["releases/tags/v-of-1"])


if __name__ == "__main__":
    unittest.main()
