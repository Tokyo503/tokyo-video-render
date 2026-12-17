# -*- coding: utf-8 -*-
"""Round 87 #2 (2026-10-23): Facebook reels that nobody could see.

From 2026-10-10 to 2026-10-23 11:17 (Riyadh) Facebook reels went out through the owner's Meta app "Tokyo503 Publisher"
while it was still unpublished (development mode), and Meta shows what such an app posts only to people with a role
on it - every one of those reels has 0 plays. Their Facebook numbers say nothing about the content, so the learner,
the analysers and the weekly digest read them as "not measured" (None), never as 0. The list lives in the Supabase
table fb_blind (42 reels, filled once by the round 87 migration); the guard guard_fb_reach (pg_cron, t2-fbreach)
reads the same table.
"""
from common import sb, S, log

FIELDS = ("fb_views", "fb_likes", "fb_avg_watch_sec")
_IDS = []


def ids():
    """The blind reels' slot ids (read once per run; unreadable = an empty set, so nothing is hidden)."""
    if not _IDS:
        try:
            rows = sb("GET", "fb_blind?select=slot_id&limit=1000") or []
            _IDS.append(set(S(r.get("slot_id")) for r in rows if isinstance(r, dict)))
        except Exception as e:  # noqa: BLE001
            log("fb_blind: %s" % str(e)[:160])
            _IDS.append(set())
    return _IDS[0]


def clean(rows, blind=None):
    """Rows with the Facebook numbers of the blind reels emptied (None = not measured). Pure when blind is given."""
    b = ids() if blind is None else blind
    if not b:
        return rows
    out = []
    for r in rows:
        if S(r.get("slot_id")) in b:
            r = dict(r)
            for f in FIELDS:
                r[f] = None
        out.append(r)
    return out
