# -*- coding: utf-8 -*-
"""Tokyo 503 - round 24 #1 stage 2: the agent heartbeats the n8n sync used to derive, rebuilt from Supabase on GitHub.

The n8n sync (BdkhnzBKl1x0D94a, every 2 h) turned what the GitHub agents did into ops_state keys: t2-narrator,
t2-approver, t2-narration, the publisher keys (t2-facebook-send, t2-tiktok-send, publish-fail-*, t2-yt-pending,
publish-rule) and obsidian-inbox / obsidian-notes. This job derives the same keys from slot_history and the
agent-vault.yml runs, and writes them to from-gh/<key>.json with checked_at = WHEN THE AGENT ACTUALLY RAN (not when
this job ran), so a stopped agent goes stale on time however often this job runs.

While the sync still runs it writes the same keys later (its own run time), so read_state() keeps the sync's copy;
once the sync stops these are the only writers. needs_action is left empty so the guard reader keeps judging by the
verdict (NARRATION-FAIL, publish-fail-* FAIL stay red). A key that an agent writes itself with a newer time is never
overwritten. DRY_RUN=1 (default for manual runs) prints each key next to the current one and writes nothing.
"""
import datetime as dt, json, os, re
from common import sb, S, log, DRY_RUN, _req, SUPABASE_URL
from state import read_state, _h, BUCKET, _mirror

RIYADH = dt.timezone(dt.timedelta(hours=3))
NOW = dt.datetime.now(dt.timezone.utc)
SRC = 'github-actions beats.py (round 24 #1 stage 2)'
REPO = os.environ.get('GITHUB_REPOSITORY', 'Tokyo503/tokyo-video-render')
out = {}   # key -> (verdict, payload dict, datetime the agent ran)


def ts(v):
    try:
        d = dt.datetime.fromisoformat(S(v).replace('Z', '+00:00'))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def stamp(d):
    return d.astimezone(RIYADH).strftime('%Y-%m-%d %H:%M')


def history(flt, hours):
    since = (NOW - dt.timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ')
    rows = sb('GET', 'slot_history?select=slot_id,changed_by,note,changed_at&changed_by=%s&changed_at=gte.%s'
                     '&order=changed_at.asc&limit=1000' % (flt, since)) or []
    return [r for r in rows if ts(r.get('changed_at'))]


def last_batch(rows, gap_min=45):
    """The rows of the agent's most recent run: everything within gap_min of its newest row."""
    if not rows:
        return []
    t_last = max(ts(r['changed_at']) for r in rows)
    return [r for r in rows if (t_last - ts(r['changed_at'])).total_seconds() <= gap_min * 60]


def newest(rows):
    return max(ts(r['changed_at']) for r in rows)


def note_of(r):
    try:
        o = json.loads(r.get('note') or '{}')
    except ValueError:
        return {}
    return o if isinstance(o, dict) else {}


def narrator():
    b = last_batch(history('like.gh:narrator*', 30))
    if b:
        out['t2-narrator'] = ('NARRATOR-OK', {
            'source': SRC, 'written': [r['slot_id'] for r in b if r['changed_by'] == 'gh:narrator'],
            'back_to_writer': [r['slot_id'] for r in b if r['changed_by'] == 'gh:narrator:back-to-writer'],
            'note': 'التعليق الصوتي يُكتب على GitHub بعد الكاتب (من slot_history، وقت النبضة = وقت تشغيل الراوي)'}, newest(b))


def approver():
    b = last_batch(history('like.gh:approver*', 30))
    if not b:
        return
    last = {}
    for r in b:   # ascending: the newest decision per slot wins
        last[r['slot_id']] = r['changed_by']
    hooks = {}
    if any(by not in ('gh:approver', 'gh:approver:risk') for by in last.values()):
        ids = ','.join('"%s"' % s.replace('"', '') for s in last)
        hooks = {S(x.get('slot_id')): S(x.get('hook')) for x in (sb('GET', 'slots?select=slot_id,hook&slot_id=in.(%s)' % ids) or [])}
    dup_of = lambda h: (re.search(r'\((\d{4}-\d{2}[^)]*)\)', h or '') or [None, ''])[1]
    decisions = []
    for sid, by in last.items():
        if by == 'gh:approver':
            decisions.append({'slot': sid, 'risk': 'none', 'dup_of': '', 'reason': by})
        elif by == 'gh:approver:risk':
            decisions.append({'slot': sid, 'risk': 'high', 'dup_of': '', 'reason': by})
        else:
            decisions.append({'slot': sid, 'risk': 'none', 'dup_of': dup_of(hooks.get(sid)), 'reason': 'gh:approver:duplicate-recycle'})
    out['t2-approver'] = ('APPROVER-RAN', {
        'source': SRC, 'approved': sum(1 for d in decisions if d['risk'] == 'none' and not d['dup_of']),
        'quarantined': sum(1 for d in decisions if d['risk'] == 'high'),
        'duplicates': [{'slot': d['slot'], 'dup_of': d['dup_of']} for d in decisions if d['dup_of']],
        'unjudged': [], 'rule': 'فشل الفرز يعني حجراً لا اعتماداً — الغموض لا يمرّ', 'decisions': decisions}, newest(b))


def narration():
    b = last_batch(history('eq.gh:dispatch', 30), 30)
    if not b:
        return
    batch = []
    for r in b:
        o = note_of(r)
        err = o.get('error') or ('SKIP — رجع للكاتب' if o.get('skip') else ('تعليق قصير أو إعلاني أو فارغ' if o.get('valid') is False else 'الحجز سبقه تعديل'))
        batch.append({'slot': r['slot_id'], 'pillar': o.get('pillar') or '', 'voice': o.get('voice') or '', 'voice_arm': o.get('voice_arm') or 'off',
                      'narration_source': o.get('narration_source') or '', 'narration_len': int(o.get('narration_len') or 0),
                      'rerender': bool(o.get('rerender')), 'caption_style': o.get('caption_style') or 'vars-default',
                      'fired': bool(o.get('fired')), 'error': err})
    fired = [x for x in batch if x['fired']]
    out['t2-narration'] = ('NARRATION-OK' if fired else 'NARRATION-FAIL', {
        'source': SRC, 'batch': [{k: x[k] for k in ('slot', 'pillar', 'voice', 'voice_arm', 'narration_source', 'narration_len', 'rerender', 'caption_style')} for x in fired],
        'not_fired': [{'slot': x['slot'], 'pillar': x['pillar'], 'error': x['error']} for x in batch if not x['fired']],
        'voice_ab': any(x['voice_arm'] != 'off' for x in batch),
        'note': 'دفعة الرندر من مرسِل GitHub (slot_history gh:dispatch). narration_source=approved يعني المنطوق هو المعتمَد؛ render-fallback = تعليق احتياطي'}, newest(b))


def publish():
    for r in history('eq.gh:publish', 30):   # ascending: the newest note per key wins
        o, slot, t = note_of(r), r['slot_id'], ts(r['changed_at'])
        base = {'airtable': slot, 'source': SRC}
        if o.get('fb') in ('FB-QUEUED', 'FB-FAIL'):
            out['t2-facebook-send'] = (o['fb'], dict(base, gemini='publish-fb', github='stage=fb-send'), t)
        if o.get('tt') in ('TT-QUEUED', 'TT-FAIL'):
            out['t2-tiktok-send'] = (o['tt'], dict(base, gemini='publish-tt', github='stage=tt-send'), t)
        if o.get('yt') == 'YT-OK':
            out['publish-fail-upload'] = ('UPLOAD-CLEAR', {'note': 'آخر نشر ليوتيوب نجح (ناشر GitHub)', 'slot': slot, 'source': SRC}, t)
        if o.get('yt') == 'FAIL' and o.get('stage') == 'youtube':
            out['publish-fail-upload'] = ('FAIL', dict(base, gemini='publish', github='stage=upload', attempt=o.get('attempt')), t)
        if o.get('yt') == 'FAIL' and o.get('stage') in ('download', 'release'):
            out['publish-fail-download'] = ('FAIL', dict(base, gemini='publish', github='stage=' + S(o.get('stage')), attempt=o.get('attempt')), t)
        if o.get('yt') == 'BAD-TAG':
            out['publish-fail-tag'] = ('FAIL', dict(base, gemini='publish', github='stage=tag'), t)
        if o.get('yt') == 'YT-PENDING':
            out['t2-yt-pending'] = ('YT-PENDING', {'slot': slot, 'request_id': o.get('request_id') or '', 'source': SRC,
                                                   'note': 'رفع يوتيوب عبر Upload-Post ما زال جارياً؛ يحلّه ناشر GitHub في تشغيله التالي'}, t)
        if o.get('rule'):
            out['publish-rule'] = ('RULE-PUBLISHED', {'rule': o['rule'], 'queue_depth': o.get('queue_depth'), 'not_yet_due': o.get('not_yet_due'),
                                                      'fresh_depth': o.get('fresh_depth'), 'legacy_depth': o.get('legacy_depth'),
                                                      'layer_this_run': o.get('layer'), 'held_degraded': o.get('held_degraded') or [],
                                                      'source': 'الناشر agents/publisher.py على GitHub — عبر beats.py'}, t)


def vault():
    code, txt = _req('https://api.github.com/repos/%s/actions/workflows/agent-vault.yml/runs?per_page=30' % REPO, 'GET',
                     {'Authorization': 'Bearer ' + os.environ.get('GH_TOKEN', ''), 'Accept': 'application/vnd.github+json'}, timeout=30)
    if code != 200:
        raise RuntimeError('agent-vault runs HTTP %d' % code)
    ok = [x for x in (json.loads(txt).get('workflow_runs') or []) if x.get('conclusion') == 'success']
    last = lambda kind: next((x for x in ok if S(x.get('display_title')) == 'vault-' + kind), None)
    inb = last('inbox')
    if inb:
        out['obsidian-inbox'] = ('INBOX-OK', {'source': SRC, 'last_run': inb.get('updated_at'), 'run': inb.get('html_url'),
                                              'note': 'مدخل Obsidian على GitHub كل ساعتين: ملاحظات 00-Inbox بـ type: idea تصير سلوتات Idea'}, ts(inb.get('updated_at')))
    cands = [x for x in (last('notes'), last('refresh')) if x]
    if cands:
        n = max(cands, key=lambda x: S(x.get('updated_at')))
        out['obsidian-notes'] = ('NOTES-OK', {'source': SRC, 'last_run': n.get('updated_at'), 'run': n.get('html_url'),
                                              'note': 'ملاحظات الفيديوهات من GitHub يومياً 23:35، وتحديث القياسات الأحد 04:05'}, ts(n.get('updated_at')))


def write(key, verdict, payload, when):
    body = {'state_key': key, 'verdict': verdict, 'needs_action': '', 'checked_at': stamp(when),
            'payload': json.dumps(payload, ensure_ascii=False), 'writer': 'gh:beats'}
    code, txt = _req(SUPABASE_URL + '/storage/v1/object/' + BUCKET + '/from-gh/' + key + '.json', 'POST',
                     _h({'Content-Type': 'application/json', 'x-upsert': 'true', 'cache-control': 'max-age=0'}), body)
    if code >= 300:
        raise RuntimeError('storage PUT %s -> HTTP %d: %s' % (key, code, txt[:200]))
    _mirror(body)   # round 31: also into the SQL table public.ops_state (Claude's read path), as put_state does


def main():
    failed = []
    for part in (narrator, approver, narration, publish, vault):
        try:
            part()
        except Exception as e:  # noqa: BLE001 - one source down must not hide the other heartbeats
            log('beats: %s failed: %s' % (part.__name__, str(e)[:200]))
            failed.append(part.__name__)
    cur, age = read_state()
    log('beats: %d keys derived, mirror age %s h, DRY_RUN=%s' % (len(out), '?' if age is None else '%.1f' % age, DRY_RUN))
    written = 0
    for key in sorted(out):
        verdict, payload, when = out[key]
        c = cur.get(key) or {}
        cw, cat = S(c.get('writer')), S(c.get('checked_at'))
        mine = stamp(when)
        skip = cw.startswith('gh:') and cw != 'gh:beats' and cat >= mine
        log('  %-22s %-16s %s | now %-16s %s %s%s' % (key, verdict, mine, S(c.get('verdict'))[:16], cat, cw or '?',
                                                   '  -> kept (agent wrote it itself, newer)' if skip else ''))
        if skip or DRY_RUN:
            continue
        write(key, verdict, payload, when)
        written += 1
    log('beats: %d written%s' % (written, ' (dry run)' if DRY_RUN else ''))
    if failed:
        raise SystemExit('beats: failed parts: ' + ', '.join(failed))


if __name__ == '__main__':
    main()
