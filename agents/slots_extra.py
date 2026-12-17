# -*- coding: utf-8 -*-
"""Tokyo 503 - round 24 #1 stage 2b: slots-extra from Supabase (parallel copy + parity check).

The n8n sync uploads ops-state/slots-extra.json every 2 h: per slot the actual voice, the rendered duration and the narration
fingerprint (narration_for), which lived only in n8n; the learner and the weekly digest read it. Since stage 1 voice and
duration_sec are Supabase columns (render.yml writes them), and Supabase only ever stores a narration that matches the current
script, so its fingerprint is sig(script). This builds the same file from Supabase as slots-extra.gh.json - the readers keep
the n8n file until the cutover - and writes the key extra-parity: how many slots differ from the n8n copy, per field, with
examples. A few days at zero = the readers can switch. DRY_RUN=1 prints only.
"""
import datetime as dt
from common import sb, S, sig, log, DRY_RUN, _req, SUPABASE_URL
from state import put_state, _get, _h, BUCKET

FIELDS = ('voice', 'duration_sec', 'narration_for')


def build():
    rows = sb('GET', 'slots?select=slot_id,voice,duration_sec,narration,script&limit=5000') or []
    extra = {}
    for r in rows:
        sid = S(r.get('slot_id'))
        if not sid or sid.startswith('probe-'):
            continue
        v = S(r.get('voice')) or None
        d = r.get('duration_sec')
        d = float(d) if d not in (None, '') else None
        nf = sig(r.get('script')) if S(r.get('narration')) else None
        if v or d is not None or nf:
            extra[sid] = {'voice': v, 'duration_sec': d, 'narration_for': nf}
    return extra


def same(f, x, y):
    if f == 'duration_sec':
        if x is None or y is None:
            return x is None and y is None
        try:
            return abs(float(x) - float(y)) < 0.06
        except (TypeError, ValueError):
            return False
    return S(x) == S(y)


def compare(gh, n8n):
    diff = dict((f, []) for f in FIELDS)
    for sid in sorted(set(gh) | set(n8n)):
        a, b = gh.get(sid) or {}, n8n.get(sid) or {}
        for f in FIELDS:
            if not same(f, a.get(f), b.get(f)):
                diff[f].append({'slot': sid, 'supabase': a.get(f), 'n8n': b.get(f)})
    return diff


def main():
    gh = build()
    n8n_off, n8n = True, {}   # round 31 #8: the n8n sync is gone (switched off 2026-10-05) - no parity any more
    diff = compare(gh, n8n)
    slots = sorted(set(x['slot'] for f in FIELDS for x in diff[f]))
    by = dict((f, len(diff[f])) for f in FIELDS)
    log('slots-extra: supabase %d slots, n8n %d slots, %d differ %s, DRY_RUN=%s' % (len(gh), len(n8n), len(slots), by, DRY_RUN))
    for f in FIELDS:
        for x in diff[f][:3]:
            log('  %-13s %-40s supabase=%s | n8n=%s' % (f, x['slot'], x['supabase'], x['n8n']))
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    body = {'source': 'supabase slots (voice, duration_sec, sig(script) when a narration is stored) - agents/slots_extra.py',
            'generated_at': now, 'count': len(gh), 'slots': gh}
    payload = {'gh_slots': len(gh), 'n8n_slots': len(n8n), 'differing_slots': len(slots), 'by_field': by,
               'examples': dict((f, diff[f][:5]) for f in FIELDS if diff[f]),
               'note': 'مقارنة نسخة Supabase من الصوت والمدة وبصمة المنطوق بنسخة n8n (slots-extra.json). صفر فروقات لعدة أيام = المتعلّم والموجز يتحولان لنسخة Supabase.'}
    if DRY_RUN:
        log('  [dry-run] slots-extra.gh.json and extra-parity not written')
        return
    code, txt = _req(SUPABASE_URL + '/storage/v1/object/' + BUCKET + '/slots-extra.gh.json', 'POST',
                     _h({'Content-Type': 'application/json', 'x-upsert': 'true', 'cache-control': 'max-age=0'}), body)
    if code >= 300:
        raise RuntimeError('storage PUT slots-extra.gh.json -> HTTP %d: %s' % (code, txt[:200]))
    if n8n_off:
        payload = {'gh_slots': len(gh), 'note': 'مزامنة n8n متوقفة من 2026-10-05 — slots-extra.gh.json من Supabase هو المرجع الوحيد للمتعلّم والمحللات والملخص الأسبوعي.'}
    put_state('extra-parity', 'EXTRA-GH-OK' if n8n_off else ('EXTRA-MATCH' if not slots else 'EXTRA-DIFF'), payload, needs_action='no', writer='gh:extra')
    log('  written: slots-extra.gh.json + extra-parity')


if __name__ == '__main__':
    main()
