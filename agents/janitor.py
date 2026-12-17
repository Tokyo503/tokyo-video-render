# -*- coding: utf-8 -*-
"""Tokyo 503 - round 24 #1 stage 2c: the ops-state janitor on GitHub (port of n8n yIyDalISPZ0SNyb9, Sun 04:30).

Send / thumbnail markers (sent-fb, sent-tt, thumb-) only stop a double send inside one publish cycle - hours - and, piling
up one per video, they slow every read_state(). The n8n janitor deleted the ones older than 30 days from the n8n table; that
table is frozen at the cutover, so this sweeps the ops-state bucket (from-gh/) with the same rule and writes t2-janitor like
the n8n one did, so the guards reader keeps its heartbeat. DRY_RUN=1 lists only.
"""
import datetime as dt, re
from common import S, log, DRY_RUN, _req, SUPABASE_URL, sb
from state import _list, _h, put_state, BUCKET

PREFIX = re.compile(r'^(sent-fb|sent-tt|thumb-)')
KEEP_DAYS = 30
EVENTS = re.compile(r'^(publish-fail-|t2-yt-pending|t2-rendercb|t2-captions-fail|t2-visuals-fail)')   # round 32 #8
KEEP_EVENT_DAYS = 7


def ts(v):
    try:
        d = dt.datetime.fromisoformat(S(v).replace('Z', '+00:00'))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def main():
    now = dt.datetime.now(dt.timezone.utc)
    cutoff, ev_cutoff = now - dt.timedelta(days=KEEP_DAYS), now - dt.timedelta(days=KEEP_EVENT_DAYS)
    when = lambda o: ts(o.get('updated_at') or o.get('created_at'))
    objs = [o for o in _list('from-gh') if o.get('id') and S(o.get('name')).endswith('.json')]
    markers = [o for o in objs if PREFIX.match(S(o.get('name')))]
    expired = [o for o in markers if when(o) and when(o) < cutoff]
    # round 32 #8: one-off failure events (a render that fell back to stock, a failed publish) are read for 24 h and then
    # only clutter the state; after 7 days they go too - from the bucket and from its SQL copy public.ops_state
    events = [o for o in objs if EVENTS.match(S(o.get('name'))) and when(o) and when(o) < ev_cutoff]
    log('janitor: %d keys in from-gh, %d markers (%d older than %d days), %d old events (> %d days), DRY_RUN=%s'
        % (len(objs), len(markers), len(expired), KEEP_DAYS, len(events), KEEP_EVENT_DAYS, DRY_RUN))
    for o in (expired + events)[:15]:
        log('  expired %s (%s)' % (S(o.get('name')), S(o.get('updated_at'))[:16]))
    if DRY_RUN:
        log('  [dry-run] nothing deleted, t2-janitor not written')
        return
    gone = expired + events
    if gone:
        code, txt = _req(SUPABASE_URL + '/storage/v1/object/' + BUCKET, 'DELETE', _h({'Content-Type': 'application/json'}),
                         {'prefixes': ['from-gh/' + S(o.get('name')) for o in gone]})
        if code >= 300:
            raise RuntimeError('storage DELETE -> HTTP %d: %s' % (code, txt[:200]))
    if events:
        try:
            sb('DELETE', 'ops_state?state_key=in.(%s)' % ','.join(S(o.get('name'))[:-5] for o in events))
        except Exception as e:  # noqa: BLE001 - the bucket is the source; the SQL copy follows at the next mirror
            log('  ops_state copy not cleaned: %s' % e)
    put_state('t2-janitor', 'JANITOR-OK', {'markers_total': len(markers), 'deleted': len(expired), 'keep_days': KEEP_DAYS,
                                           'events_deleted': [S(o.get('name'))[:-5] for o in events], 'event_keep_days': KEEP_EVENT_DAYS,
                                           'store': 'ops-state bucket (from-gh/); old events also from public.ops_state',
                                           'source': 'github-actions janitor.py (round 24 #1, round 32 #8)',
                                           'note': 'علامات sent-/thumb- تمنع تكرار الإرسال ساعات معدودة، فما تجاوز 30 يوماً يُحذف؛ وأحداث الفشل (رندر سقط للستوك، نشر فشل) تنقرا 24 ساعة وتنحذف بعد 7 أيام'},
              needs_action='no', writer='gh:janitor')
    log('  deleted %d marker(s) + %d event(s), t2-janitor written' % (len(expired), len(events)))


if __name__ == '__main__':
    main()
