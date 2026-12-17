# -*- coding: utf-8 -*-
'''Tokyo 503 — hook-motion experiment on Actions (round 20).

JOB=falguard : guard for the fal.ai motion arm -> ops_state t2-fal (FAL-OK / FAL-LOW / FAL-FAIL).
               1) asks fal's account-billing endpoint for the balance. That endpoint wants an admin-scoped key; with an
                  ordinary API key it answers 401/403 and the balance is reported as unreadable, not as a fault.
               2) reads the render results (Supabase slot_history, changed_by gh:render:result) for motion_mode.
                  A motion render that fell back to a still (hook-fallback) means fal refused (empty balance, bad key)
                  or timed out. The render never fails on this, so without this key the experiment would silently
                  turn into stills and spoil the comparison. A scheduled run with FAL-FAIL / FAL-LOW ends red, so
                  GitHub's failure e-mail is the alert (the guard readers pick the key up as well).
JOB=motionab : weekly read of the experiment -> ops_state t2-motionab (the weekly digest prints its summary).
               Published Anime/Gaming slots rendered after the switch-on, split by the motion_mode of their latest
               render: hook (animated scene 1) against off (stills). Fallback renders are counted apart and left out.
DRY_RUN=1 prints and writes nothing.
'''
import datetime as dt, json, os
from common import sb, _req, S, log, DRY_RUN
from state import put_state

FAL_KEY = os.environ.get('FAL_KEY', '')
LOW_USD = float(os.environ.get('FAL_LOW_USD') or 3)   # about 12 motion videos left
COST_USD = 0.25                                        # Wan 2.5 image-to-video, 480p, 5 s (the hook motion until 2026-10-06)
# round 35: from 2026-10-06 the hook motion is made in the render with ffmpeg (free) and fal only draws the three stills
# with FLUX [schnell] (~0.006$ each at 864x1536), so a render costs about 0.018$ on fal
CAMERA_FROM = '2026-10-05T21:00:00'                    # Riyadh midnight of 2026-10-06
FLUX_RENDER_USD = 0.018
START_UTC = '2026-09-27T23:00:00Z'                     # motion_experiment switched ON (commit 6435196)
MIN_N = 10                                             # round 27 #4: measured videos per arm before the result counts (was 8)
ROLLOUT_PTS, STOP_PTS = 5, 1                           # round 27 #4: hold3 delta (points) to roll motion out / to stop it
ROLLOUT_AT = '2026-10-12T15:00:00'                     # round 52 #1: motion_experiment=ALL from here (UTC, after that day's batch)
MOVING = ('hook', 'all', 'all-partial')                # round 52 #1b: motion modes where the video really moves
WINDOW_H = 48
NL = chr(10)
TOPUP_USD = float(os.environ.get('FAL_TOPUP_USD') or 25)   # his top-up of 2026-09-28 (update on the next top-up)
TOPUP_AT = os.environ.get('FAL_TOPUP_AT') or '2026-09-27T22:50:00Z'
PRE_SPENT = float(os.environ.get('FAL_PRE_SPENT', '0.25'))  # spent before the anchor and not in slot_history (0 after a fresh anchor)


def experiment_on():
    return experiment_mode() in ('ON', 'ALL')


def experiment_mode():
    '''round 52 #1: ON = the 50/50 A/B, ALL = rolled out to every render, anything else = OFF.'''
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json')
    try:
        with open(p, encoding='utf-8') as f:
            m = S(json.load(f).get('motion_experiment')).upper()
        return m if m in ('ON', 'ALL') else 'OFF'
    except Exception as e:  # noqa: BLE001 — an unreadable file means the dispatcher treats the experiment as OFF too
        log('experiments.json unreadable (%s) — motion experiment treated as OFF' % e)
        return 'OFF'


def num(v):
    try:
        x = float(v)
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def fal_balance():
    '''(balance in USD or None, short reason when unreadable).'''
    if not FAL_KEY:
        return None, 'FAL_KEY missing'
    try:
        code, txt = _req('https://api.fal.ai/v1/account/billing?expand=credits', 'GET',
                         {'Authorization': 'Key ' + FAL_KEY, 'Accept': 'application/json'})
    except Exception as e:  # noqa: BLE001
        return None, 'network: %s' % str(e)[:80]
    if code != 200:
        return None, 'HTTP %d' % code
    try:
        credits = json.loads(txt).get('credits') or {}
        return float(credits.get('current_balance')), ''
    except (TypeError, ValueError, AttributeError):
        return None, 'unreadable reply'


def render_results(since_iso, order='desc'):
    '''Render results from slot_history: [{slot, at, motion, run}] in the requested order.'''
    rows = sb('GET', 'slot_history?changed_by=eq.gh:render:result&changed_at=gte.%s'
                     '&select=slot_id,changed_at,note&order=changed_at.%s&limit=1000' % (since_iso, order)) or []
    out = []
    for r in rows if isinstance(rows, list) else []:
        try:
            note = json.loads(r.get('note') or '{}') or {}
        except (TypeError, ValueError):
            note = {}
        out.append({'slot': S(r.get('slot_id')), 'at': S(r.get('changed_at')),
                    'motion': S(note.get('motion_mode')) or 'off', 'run': S(note.get('run'))})
    return out


def judge_fal(on, bal, bal_why, results):
    '''(verdict, needs_action, summary, detail) — pure, so it can be tested without the network.'''
    motion = [r for r in results if r['motion'].startswith(('hook', 'all'))]   # round 52 #1b: + the Gaming scenes arm
    ok = [r for r in motion if r['motion'] in MOVING]
    fell = [r for r in motion if r['motion'] == 'hook-fallback']
    no_stills = [r for r in motion if r['motion'] == 'hook-no-stills']
    latest = motion[0] if motion else None
    left = int(bal // FLUX_RENDER_USD) if bal is not None else None   # round 35: renders (three FLUX stills each)
    bal_txt = (('الرصيد %s%.2f$ (يكفي نحو %d رندر)' % ('التقديري ' if bal_why else '', bal, left)) if bal is not None else
               'الرصيد غير مقروء بمفتاح الـ API العادي (%s) — المراقبة من نتائج الرندر، وfal نفسه يرسل إيميل عند 10$' % bal_why)
    counts = 'آخر %d ساعة: %d رندر بحركة ناجحة، %d سقط للصورة الثابتة' % (WINDOW_H, len(ok), len(fell))
    detail = {'experiment': 'ON' if on else 'OFF', 'balance_usd': bal, 'videos_left': left, 'balance_note': bal_why,
              'motion_ok': [r['slot'] for r in ok], 'fallback': [r['slot'] for r in fell],
              'no_stills': [r['slot'] for r in no_stills], 'latest': latest}
    if not on:
        return 'FAL-OK', 'no', 'تجربة الحركة مطفأة — لا شيء يُراقَب. ' + bal_txt, detail
    if (latest and latest['motion'] == 'hook-fallback') or len(fell) >= 2:
        return ('FAL-FAIL', 'yes',
                'فيديوهات الحركة تطلع صوراً ثابتة — غالباً رصيد fal خلص أو المفتاح انرفض. اشحن من '
                'https://fal.ai/dashboard/billing . ' + counts + '. ' + bal_txt, detail)
    if bal is not None and bal < LOW_USD:
        return ('FAL-LOW', 'yes', 'رصيد fal قرب يخلص — اشحن من https://fal.ai/dashboard/billing . '
                + bal_txt + '. ' + counts, detail)
    return 'FAL-OK', 'no', counts + '. ' + bal_txt, detail


def run_falguard():
    on = experiment_on()
    bal, why = fal_balance()
    if bal is None:   # fal refuses an ordinary key the balance: estimate it from the motion renders since the top-up
        res = render_results(TOPUP_AT, 'asc')
        spent = sum(1 for r in res if r['motion'] == 'hook' and r['at'] < CAMERA_FROM)
        flux = sum(1 for r in res if r['at'] >= CAMERA_FROM)
        bal = round(TOPUP_USD - PRE_SPENT - COST_USD * spent - FLUX_RENDER_USD * flux, 2)
        why = 'تقدير: شحن %g$ يوم %s ناقص %d فيديو حركة على fal و%d رندر صور FLUX' % (TOPUP_USD, TOPUP_AT[:10], spent, flux)
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=WINDOW_H)).strftime('%Y-%m-%dT%H:%M:%SZ')
    results = render_results(since, 'desc')
    verdict, na, summary, detail = judge_fal(on, bal, why, results)
    log('falguard: %s — %s' % (verdict, summary))
    detail['summary'] = summary
    put_state('t2-fal', verdict, detail, needs_action=na, writer='gh:motion')
    if verdict != 'FAL-OK' and not DRY_RUN:
        raise SystemExit('t2-fal = %s' % verdict)


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def arm_stats(rows):
    tt = [r for r in rows if num(r.get('tiktok_hold3')) is not None]
    yt = [r for r in rows if num(r.get('yt_avg_view_pct')) is not None]
    return {'published': len(rows), 'n_tiktok': len(tt), 'n_youtube': len(yt),
            'hold3': mean([num(r['tiktok_hold3']) for r in tt]),
            'avg_watch': mean([num(r.get('tiktok_avg_watch')) for r in tt if num(r.get('tiktok_avg_watch')) is not None]),
            'yt_pct': mean([num(r['yt_avg_view_pct']) for r in yt])}


def judge_motionab(on, latest_by_slot, slots):
    '''(payload) — pure. latest_by_slot: {slot_id: motion_mode of its latest render since the switch-on}.'''
    pub = [r for r in slots if S(r.get('published_url')) and S(r.get('pillar')) in ('Anime', 'Gaming', 'Gardening')
           and S(r.get('slot_id')) in latest_by_slot]
    arm = lambda m: [r for r in pub if latest_by_slot[S(r['slot_id'])] == m]
    hook, still = arm_stats(arm('hook')), arm_stats(arm('off'))
    fell = len(arm('hook-fallback'))
    readable = hook['n_tiktok'] >= MIN_N and still['n_tiktok'] >= MIN_N
    pct = lambda v: '—' if v is None else '%d٪' % round(v * 100)
    sec = lambda v: '—' if v is None else '%.1f ث' % v
    ytp = lambda v: '—' if v is None else '%d٪' % round(v)
    side = lambda name, s: '%s: %d منشور · تيك توك %d بقياس · hold3 %s · متوسط مشاهدة %s · يوتيوب %s' % (
        name, s['published'], s['n_tiktok'], pct(s['hold3']), sec(s['avg_watch']), ytp(s['yt_pct']))
    delta = None
    if hook['hold3'] is not None and still['hold3'] is not None:
        delta = round((hook['hold3'] - still['hold3']) * 100)
    decision = 'WAIT'
    if readable:
        # round 27 #4: the decision rule fixed in advance (2026-10-03)
        decision = 'ROLLOUT' if delta >= ROLLOUT_PTS else ('STOP' if delta <= STOP_PTS else 'KEEP')
        advice = {'ROLLOUT': 'القرار: عمّم الحركة على كل الفيديوهات', 'STOP': 'القرار: أوقف الحركة ووفّر فلوسها',
                  'KEEP': 'القرار: كمّل التجربة أسبوع ثاني (الفرق بين الحدّين)'}[decision]
        verdict_txt = 'النتيجة مقروءة: فرق hold3 (متحرك − ثابت) %+d نقطة — %s' % (delta, advice)
    else:
        verdict_txt = 'تحتاج %d فيديو بقياس تيك توك لكل جهة (الآن متحرك %d / ثابت %d)' % (MIN_N, hook['n_tiktok'], still['n_tiktok'])
    summary = NL.join([verdict_txt, '• ' + side('متحرك', hook), '• ' + side('ثابت', still)])
    if fell:
        summary += NL + '• %d فيديو طلب حركة وسقط للثابت (مستبعد من المقارنة)' % fell
    return {'switch': 'ON' if on else 'OFF', 'readable': readable, 'hold3_delta_points': delta, 'decision': decision,
            'rule': 'عمّم لو الفرق %d نقاط أو أكثر، أوقف لو %d أو أقل، على %d فيديو بقياس لكل جهة' % (ROLLOUT_PTS, STOP_PTS, MIN_N),
            'hook': hook, 'still': still, 'fallback': fell, 'min_n': MIN_N, 'since': START_UTC, 'summary': summary}


def scenes_on():
    """Round 52 #1b: the Gaming scenes test switch (config/experiments.json scenes_experiment)."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json')
    try:
        with open(p, encoding='utf-8') as f:
            return S(json.load(f).get('scenes_experiment')).upper() == 'ON'
    except Exception:  # noqa: BLE001
        return False


def judge_scenes(after, slots):
    """Round 52 #1b - pure. Gaming renders after the rollout: the camera move on all three scenes ('all') against scene 1
    only ('hook'), the same rule as the motion test (+ROLLOUT_PTS rolls it out to Gaming, STOP_PTS or less stops it)."""
    last = {}
    for r in after:   # oldest first: a re-render's later result wins
        last[r['slot']] = r['motion']
    g = [r for r in slots if S(r.get('pillar')) == 'Gaming' and S(r.get('published_url'))
         and last.get(S(r.get('slot_id'))) in ('all', 'hook')]
    a = arm_stats([r for r in g if last[S(r['slot_id'])] == 'all'])
    h = arm_stats([r for r in g if last[S(r['slot_id'])] == 'hook'])
    delta = round((a['hold3'] - h['hold3']) * 100) if a['hold3'] is not None and h['hold3'] is not None else None
    readable = a['n_tiktok'] >= MIN_N and h['n_tiktok'] >= MIN_N
    decision = ('ROLLOUT' if delta >= ROLLOUT_PTS else 'STOP' if delta <= STOP_PTS else 'KEEP') if readable else 'WAIT'
    pct = lambda v: '—' if v is None else '%d٪' % round(v * 100)
    advice = {'ROLLOUT': 'القرار: عمّمها على الألعاب', 'STOP': 'القرار: أوقفها', 'KEEP': 'كمّل أسبوع ثاني',
              'WAIT': 'القرار بعد %d فيديو لكل جهة' % MIN_N}[decision]
    line = ('• الألعاب، حركة على المشاهد الثلاث (المفتاح %s): ثلاث مشاهد %d بقياس تيك توك، hold3 %s · المشهد الأول بس %d، hold3 %s — %s'
            % ('ON' if scenes_on() else 'OFF', a['n_tiktok'], pct(a['hold3']), h['n_tiktok'], pct(h['hold3']), advice))
    return {'all': a, 'hook': h, 'delta': delta, 'readable': readable, 'decision': decision, 'line': line}


def run_motionab():
    mode = experiment_mode()
    on = mode in ('ON', 'ALL')
    latest, after = {}, []
    for r in render_results(START_UTC, 'asc'):   # oldest first, so a re-render's later result wins
        if mode == 'ALL' and S(r.get('at'))[:19] >= ROLLOUT_AT:   # round 52 #1: the comparison stays frozen at the rollout
            after.append(r)
            continue
        latest[r['slot']] = r['motion']
    slots = sb('GET', 'slots?select=slot_id,pillar,status,published_url,tiktok_hold3,tiktok_avg_watch,tiktok_views,'
                      'yt_avg_view_pct,views&pillar=in.(Anime,Gaming,Gardening)') or []
    payload = judge_motionab(on, latest, slots if isinstance(slots, list) else [])
    log('motionab: %d renders since the switch-on' % len(latest) + NL + payload['summary'])
    if mode == 'ALL':   # round 52 #1: rolled out - keep the last comparison, watch that renders really move
        still = [r for r in after if r['motion'] not in MOVING]
        payload.update({'switch': 'ALL', 'decision': 'DONE', 'readable': False, 'rolled_out_at': ROLLOUT_AT,
                        'after_rollout': len(after), 'after_not_moving': [r['slot'] for r in still][:20]})
        payload['summary'] = (('الحركة معمّمة على كل الفيديوهات من 2026-10-12 (الدور 52، القاعدة تحققت) — بعدها %d رندر، %d منها طلع بدون حركة'
                               % (len(after), len(still))) + NL + 'آخر قراءة قبل التعميم: ' + payload['summary'])
        scenes = judge_scenes(after, slots if isinstance(slots, list) else [])   # round 52 #1b
        payload['scenes'] = scenes
        payload['summary'] += NL + scenes['line']
        verdict = {'ROLLOUT': 'MOTIONAB-SCENES-ROLLOUT', 'STOP': 'MOTIONAB-SCENES-STOP'}.get(scenes['decision'], 'MOTIONAB-ALL-OK')
        put_state('t2-motionab', verdict, payload, needs_action='no' if verdict == 'MOTIONAB-ALL-OK' else 'yes', writer='gh:motion')
        return
    verdict = {'ROLLOUT': 'MOTIONAB-ROLLOUT', 'STOP': 'MOTIONAB-STOP'}.get(payload['decision'], 'MOTIONAB-OK')
    put_state('t2-motionab', verdict, payload, needs_action='yes' if payload['readable'] else 'no', writer='gh:motion')


if __name__ == '__main__':
    job = S(os.environ.get('JOB')) or 'falguard'
    log('motion job=%s dry_run=%s' % (job, DRY_RUN))
    if job in ('motionab', 'all'):
        run_motionab()
    gem = ''
    if job in ('falguard', 'all', 'gemini'):
        try:   # round 21 #1: the Gemini balance guard rides on the fal guard's clock slots (09:00 and 15:40)
            import spend
            gem = spend.run_gemini()
        except Exception as e:  # noqa: BLE001 — never let it block the fal guard
            log('gemini budget guard failed: %s' % e)
        try:   # round 45 #6: the Claude credit guard (t2-claude) rides on the same clock slots
            import spend
            spend.run_claude()
        except Exception as e:  # noqa: BLE001 - never let it block the fal guard
            log('claude credit guard failed: %s' % e)
    if job in ('falguard', 'all'):
        run_falguard()
    if gem == 'GEMINI-BUDGET-LOW' and not DRY_RUN:
        raise SystemExit('t2-gemini-budget = GEMINI-BUDGET-LOW')
