# -*- coding: utf-8 -*-
"""2026-12-04: read_state takes the SQL mirror in one request; a key whose mirror is missing or older is read from its file."""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test")
import state


def obj(name, t):
    return {"name": name, "id": "x-" + name, "updated_at": t}


class StateSqlRead(unittest.TestCase):
    def setUp(self):
        self.gets = []
        self.listing = [obj("a.json", "2026-12-04T06:00:00.000Z"), obj("b.json", "2026-12-04T06:00:00.000Z"),
                        obj("c.json", "2026-12-04T06:00:00.000Z"), {"name": "folder", "id": None}]
        self.files = {k: {"state_key": k, "verdict": k.upper() + "-FILE", "needs_action": "no",
                          "checked_at": "2026-12-04 09:00", "payload": "{}", "writer": "gh:x"} for k in "abc"}
        self.sql = [
            {"state_key": "a", "verdict": "A-SQL", "needs_action": "no", "checked_at": "2026-12-04 09:00", "payload": "{}",
             "writer": "gh:x", "updated_at": "2026-12-04T06:00:01+00:00"},                  # fresh mirror -> used
            {"state_key": "b", "verdict": "B-OLD", "needs_action": "no", "checked_at": "2026-12-03 09:00", "payload": "{}",
             "writer": "gh:x", "updated_at": "2026-12-03T06:00:00+00:00"},                  # failed mirror -> file
            {"state_key": "s", "verdict": "S-SQL", "needs_action": "no", "checked_at": "2026-12-04 09:10", "payload": "{}",
             "writer": "gh:sql-guard", "updated_at": "2026-12-04T06:10:00+00:00"},          # SQL-only guard -> overlay
        ]
        test = self

        def fake_req(url, method="GET", headers=None, body=None, timeout=60):
            if "/rest/v1/ops_state" in url:
                rows = test.sql if "updated_at" in url else [r for r in test.sql if r["writer"].startswith(("gh:sql-", "claude:"))]
                return 200, json.dumps(rows)
            raise AssertionError(url)

        self._req, self._list, self._get, self._hh = state._req, state._list, state._get, state._h
        state._h = lambda extra=None: {}   # another test file may have imported state before the key was set
        state._req = fake_req
        state._list = lambda prefix: self.listing
        state._get = lambda path: (self.gets.append(path), self.files[path.split("/")[-1][:-5]])[1]
        self.addCleanup(self.restore)

    def restore(self):
        state._req, state._list, state._get, state._h = self._req, self._list, self._get, self._hh
        os.environ.pop("STATE_SQL_READ", None)

    def test_fresh_mirror_replaces_file_reads(self):
        keys, _ = state.read_state()
        self.assertEqual(keys["a"]["verdict"], "A-SQL")
        self.assertEqual(keys["b"]["verdict"], "B-FILE")
        self.assertEqual(keys["c"]["verdict"], "C-FILE")
        self.assertEqual(keys["s"]["verdict"], "S-SQL")
        self.assertEqual(sorted(self.gets), ["from-gh/b.json", "from-gh/c.json"])

    def test_rollback_reads_every_file(self):
        os.environ["STATE_SQL_READ"] = "0"
        keys, _ = state.read_state()
        self.assertEqual(keys["a"]["verdict"], "A-FILE")
        self.assertEqual(len(self.gets), 3)

    def test_overlay_writer_row_never_stands_in_for_a_file(self):
        self.sql.append({"state_key": "c", "verdict": "C-CLAUDE", "needs_action": "no", "checked_at": "2026-12-04 08:00",
                         "payload": "{}", "writer": "claude:mark", "updated_at": "2026-12-04T07:00:00+00:00"})
        keys, _ = state.read_state()
        self.assertIn("from-gh/c.json", self.gets)
        self.assertEqual(keys["c"]["verdict"], "C-FILE")   # file's checked_at is newer, as before

    def test_sql_error_falls_back_to_files(self):
        state._req = lambda *a, **k: (500, "boom")
        keys, _ = state.read_state()
        self.assertEqual(keys["a"]["verdict"], "A-FILE")
        self.assertEqual(len(self.gets), 3)


if __name__ == "__main__":
    unittest.main()
