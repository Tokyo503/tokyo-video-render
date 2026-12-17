# -*- coding: utf-8 -*-
"""2026-12-01: the monthly music job keeps the current beds unless MUSIC_PAID=1 (Lyria is paid)."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import music_beds  # noqa: E402


class MusicFree(unittest.TestCase):
    def test_default_keeps_beds(self):
        self.assertTrue(music_beds.paid_off({}))
        self.assertTrue(music_beds.paid_off({"MUSIC_PAID": "0"}))

    def test_rollback_calls_lyria(self):
        self.assertFalse(music_beds.paid_off({"MUSIC_PAID": "1"}))

    def test_no_lyria_call_and_green(self):
        import types
        calls, states = [], []
        orig_lyria, orig_state = music_beds.lyria, sys.modules.get("state")
        music_beds.lyria = lambda *a: calls.append(a)
        st = types.ModuleType("state"); st.put_state = lambda *a, **k: states.append((a, k))
        sys.modules["state"] = st
        os.environ.pop("MUSIC_PAID", None)
        try:
            music_beds.main()   # returns, no SystemExit
        finally:
            music_beds.lyria = orig_lyria
            if orig_state is None: sys.modules.pop("state", None)
            else: sys.modules["state"] = orig_state
        self.assertEqual(calls, [])
        self.assertEqual(states[0][0][:2][1], "MUSIC-KEPT-FREE")
        self.assertEqual(states[0][1]["needs_action"], "no")


if __name__ == "__main__":
    unittest.main()
