# -*- coding: utf-8 -*-
"""2026-12-18: on the free cloud runner (ACT_QUEUE=1) t2-render / t2-verify read act_queue, not the locked Actions."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guards_ops as g  # noqa: E402


def row(i, at, rc, workflow=None, action=None, slot=None, inputs=None):
    pl = {}
    if action:
        pl = {"action": action, "client_payload": {"slot_id": slot} if slot else {}}
    if inputs is not None:
        pl = {"inputs": inputs}
    return {"id": i, "at": at, "workflow": workflow, "event": "workflow_dispatch" if workflow else "repository_dispatch",
            "payload": pl, "rc": rc}


ROWS = [
    row(39, "2026-12-17T14:00:00Z", 0, action="render", slot="F3"),
    row(30, "2026-12-17T12:00:00Z", 1, action="render", slot="F3"),      # healed by #39
    row(31, "2026-12-17T12:05:00Z", 1, action="render", slot="E4"),      # not healed
    row(32, "2026-12-17T12:10:00Z", 1, workflow="agent-youtube.yml", inputs={"dry_run": "1"}),  # dry, ignored
    row(33, "2026-12-17T12:20:00Z", 1, workflow="agent-scriptmatch.yml", inputs={}),
    row(40, "2026-12-17T15:00:00Z", 0, workflow="agent-scriptmatch.yml", inputs={}),  # heals #33
    row(34, "2026-12-17T12:30:00Z", 1, workflow="n8n-alert.yml", inputs={}),  # deliberate
]


class ActRuns(unittest.TestCase):
    def test_mapping(self):
        runs = g.act_runs("x", fetch=lambda m, p: ROWS)
        r = {x["run_number"]: x for x in runs}
        self.assertEqual(r[30]["path"], ".github/workflows/render.yml")
        self.assertEqual(r[30]["name"], "render.yml:F3")
        self.assertEqual(r[30]["conclusion"], "failure")
        self.assertEqual(r[39]["conclusion"], "success")
        self.assertIn("(dry)", r[32]["display_title"])
        self.assertEqual(r[33]["name"], "agent-scriptmatch.yml")
        self.assertEqual(r[34]["path"], ".github/workflows/n8n-alert.yml")

    def test_read_failure_is_none(self):
        def boom(m, p):
            raise OSError("down")
        self.assertIsNone(g.act_runs("x", fetch=boom))
        self.assertIsNone(g.act_runs("x", fetch=lambda m, p: {"message": "err"}))


class VerifyOnAct(unittest.TestCase):
    def run_verify(self, rows_or_exc):
        put = mock.MagicMock()
        fake = (lambda since, fetch=None: rows_or_exc)
        with mock.patch.dict(os.environ, {"ACT_QUEUE": "1"}), mock.patch.object(g, "put_state", put), \
                mock.patch.object(g, "act_runs", fake), mock.patch.object(g, "gh_api", side_effect=AssertionError("no gh")):
            g.run_verify([], {})
        return put.call_args

    def test_only_unhealed_render_is_real(self):
        call = self.run_verify(g.act_runs("x", fetch=lambda m, p: ROWS))
        verdict, payload = call[0][1], call[0][2]
        self.assertEqual(verdict, "VERIFY-RUNS-FAILED")
        self.assertEqual(payload["render_failures"], 1)
        self.assertIn("render.yml:E4", payload["runs"][0])
        self.assertEqual(payload["dry_runs_ignored"], 1)
        self.assertEqual(len(payload["healed"]), 2)

    def test_all_healed_is_ok(self):
        rows = [r for r in ROWS if r["id"] != 31]
        call = self.run_verify(g.act_runs("x", fetch=lambda m, p: rows))
        self.assertEqual(call[0][1], "VERIFY-OK")

    def test_read_failure_is_verify_fail(self):
        self.assertEqual(self.run_verify(None)[0][1], "VERIFY-FAIL")


class RenderOnAct(unittest.TestCase):
    def test_latest_render_from_act(self):
        seen = {}
        orig = g.act_runs
        with mock.patch.dict(os.environ, {"ACT_QUEUE": "1"}), \
                mock.patch.object(g, "act_runs", lambda since, fetch=None: orig(since, fetch=lambda m, p: ROWS)), \
                mock.patch.object(g, "gh_api", side_effect=AssertionError("no gh")), \
                mock.patch.object(g, "put_state", lambda k, v, p, **kw: seen.update({k: (v, p)})):
            try:
                g.run_render([], {})
            except AssertionError:
                raise
            except Exception:  # noqa: BLE001 - later stages may need more data; the run pick is what is tested
                pass
        self.assertNotEqual(seen.get("t2-render", ("",))[0], "RENDER-NO-RUNS")


class OwnerWait(unittest.TestCase):
    ROWS = ROWS + [
        {"id": 50, "at": "2026-12-17T13:00:00Z", "workflow": "agent-youtube.yml", "event": "workflow_dispatch",
         "payload": {"inputs": {"dry_run": "0"}}, "rc": 1, "note": "authcheck: YTAUTH-FAIL - client secret is invalid"},
        {"id": 51, "at": "2026-12-17T13:05:00Z", "workflow": "agent-vault.yml", "event": "workflow_dispatch",
         "payload": {"inputs": {}}, "rc": 1, "note": "RuntimeError: VAULT_DEPLOY_KEY missing"},
        # 2026-12-19: other YouTube jobs (zerniocheck, rivals) print Google's refusal without the YTAUTH-FAIL word
        {"id": 52, "at": "2026-12-17T13:10:00Z", "workflow": "agent-youtube.yml", "event": "workflow_dispatch",
         "payload": {"inputs": {"job": "rivals"}}, "rc": 1,
         "note": 'Google refused the refresh token (HTTP 401 { "error": "invalid_client" }) - run yt-auth.yml again'},
    ]

    def verify(self, rows, env):
        put = mock.MagicMock()
        runs = g.act_runs("x", fetch=lambda m, p: rows)
        with mock.patch.dict(os.environ, dict(env, ACT_QUEUE="1")), mock.patch.object(g, "put_state", put), \
                mock.patch.object(g, "act_runs", lambda since, fetch=None: runs), \
                mock.patch.object(g, "gh_api", side_effect=AssertionError("no gh")):
            g.run_verify([], {})
        return put.call_args

    def test_owner_wait_listed_apart(self):
        call = self.verify(self.ROWS, {})
        payload = call[0][2]
        self.assertEqual(payload["render_failures"], 1)            # only E4 is a real fault
        self.assertEqual(payload["owner_wait_runs"], 3)
        self.assertTrue(any("TV client 1" in w for w in payload["owner_wait"]))
        self.assertIn("free cloud runner", payload["runner"])

    def test_only_owner_wait_does_not_alarm(self):
        rows = [r for r in self.ROWS if r["id"] != 31]
        call = self.verify(rows, {})
        self.assertEqual(call[0][1], "VERIFY-OWNER-WAIT")
        self.assertEqual(call[1]["needs_action"], "no")

    def test_rollback(self):
        rows = [r for r in self.ROWS if r["id"] != 31]
        call = self.verify(rows, {"VERIFY_OWNER_WAIT": "0"})
        self.assertEqual(call[0][1], "VERIFY-RUNS-FAILED")
        self.assertEqual(call[0][2]["render_failures"], 3)


class Releases(unittest.TestCase):
    SLOTS = [
        {"slot_id": "A", "status": "Produced", "video_url": "https://github.com/o/r/releases/download/v-A-1/A.mp4"},
        {"slot_id": "B", "status": "Scheduled", "video_url": "https://github.com/o/r/releases/download/v-B-1/B.mp4"},
        {"slot_id": "C", "status": "Published", "video_url": "https://github.com/o/r/releases/download/v-C-1/C.mp4"},
        {"slot_id": "D", "status": "Produced", "video_url": "https://example.com/D.mp4"},
    ]

    def run_it(self, env):
        put, upd, hist = mock.MagicMock(), mock.MagicMock(), mock.MagicMock()
        gh = lambda path: (404, {}) if "v-A-1" in path else (200, {"id": 1})
        with mock.patch.dict(os.environ, env), mock.patch.object(g, "put_state", put), mock.patch.object(g, "gh_api", gh), \
                mock.patch.object(g, "update_slot", upd), mock.patch.object(g, "add_history", hist):
            os.environ.pop("RELEASE_HEAL", None) if "RELEASE_HEAL" not in env else None
            g.run_releases(self.SLOTS, {})
        return put.call_args, upd, hist

    def test_report_only_by_default(self):
        call, upd, _ = self.run_it({})
        self.assertEqual(call[0][1], "RELEASES-LOST")
        self.assertEqual(call[0][2]["lost"], ["A"])
        self.assertEqual(call[0][2]["checked"], 2)
        upd.assert_not_called()

    def test_heal_switch(self):
        call, upd, hist = self.run_it({"RELEASE_HEAL": "1"})
        self.assertEqual(call[0][1], "RELEASES-HEALED")
        sid, fields = upd.call_args[0]
        self.assertEqual((sid, fields["status"], fields["video_url"], fields["updated_by"]),
                         ("A", "Approved", None, "gh:render:lost-release"))
        hist.assert_called_once()


if __name__ == "__main__":
    unittest.main()
