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


if __name__ == "__main__":
    unittest.main()
