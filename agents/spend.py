# -*- coding: utf-8 -*-
'''Tokyo 503 — Gemini prepaid-balance guard (round 21 #1) -> ops_state t2-gemini-budget.

Google does not expose the AI Studio prepay balance to an API key, and at $0 every key stops at once (the
2026-09-24 outage). So the balance is estimated: an anchor (the balance he read on the billing page, and when)
minus what the fleet spent since. Spend = text agents' logged tokens (common.py writes usage/gemini/<day>/*.json
to the ops-state bucket at the end of each run) + a fixed estimate per render (images + TTS inside render.yml).
Prices are list prices; the estimate is only as good as they are, so the key says it is an estimate.
GEMINI-BUDGET-LOW (red run) when fewer than LOW_DAYS days are left at the recent daily rate.
'''
import datetime as dt, json, os
from common import sb, S, log, DRY_RUN
from state import put_state, _list, _get

ANCHOR_USD = os.environ.get('GEMINI_ANCHOR_USD') or ''          # balance read on the AI Studio billing page
ANCHOR_AT = os.environ.get('GEMINI_ANCHOR_AT') or ''            # when it was read, e.g. 2026-09-28T09:00:00+03:00
PRICE_IN = float(os.environ.get('GEMINI_PRICE_IN') or 0.50)     # USD per 1M input tokens (Gemini 3 Flash)
PRICE_OUT = float(os.environ.get('GEMINI_PRICE_OUT') or 3.00)   # USD per 1M output + thinking tokens
RENDER_AVG = float(os.environ.get('GEMINI_RENDER_AVG') or 0.11)  # per render: ~80% are AI-visuals (3 images + TTS ~0.13$), the rest TTS only
# round 35: from 2026-10-06 the stills come from FLUX on fal; Gemini only writes the three scene prompts and speaks
RENDER_AVG_FLUX = float(os.environ.get('GEMINI_RENDER_AVG_FLUX') or 0.02)
RENDER_LOGGED_FROM = '2026-10-10T21:00:00'   # round 47 #2: Riyadh midnight of 2026-10-11 - from here each render logs its own Gemini usage
FLUX_FROM = '2026-10-05T21:00:00'                              # Riyadh midnight of 2026-10-06
# 2026-10-18: Google's billing page showed 1.71x the spend the usage files counted (1.81$ vs 1.06$, 10-11 -> 10-18); round 46
# found about 2x. Spend and daily rate are scaled by this factor so the balance and days-left track the real bill.
EST_FACTOR = float(os.environ.get('GEMINI_EST_FACTOR') or 1.0)
# 2026-11-26: with FREE_TEXT=1 the text agents use the no-billing key, so the paid rate is read only from days that were
# fully free-text (the first full Riyadh day after the switch); older days were still paid text and would keep the
# balance guard red (and the fal motion guard with it) for days after the switch.
FREE_TEXT_FROM = os.environ.get('FREE_TEXT_FROM') or '2026-11-27'
LOW_DAYS = 7   # round 48 #4: a week's warning (was 3) - the real spend ran about twice the estimate until 2026-10-11
CLAUDE_WORK_CALLS = 5   # round 86 #2: a day with this many Claude calls was written by Claude
SLOW_MAX_S, SLOW_TIMEOUTS = 150, 2   # round 25 #5: one call over 150 s, or 2+ timeouts in today+yesterday = GEMINI-SLOW


def slowness(days):
    '''(slow, note) from the last two day rows. Pure. Slow is a warning for the brief, never a red run.'''
    last = days[-2:]
    tos = sum(int(d.get('timeouts') or 0) for d in last)
    mx = max([float(d.get('max_s') or 0) for d in last] or [0])
    if tos >= SLOW_TIMEOUTS or mx >= SLOW_MAX_S:
        return True, 'Gemini بطيء: %d انتهاء مهلة وأبطأ نداء %.0f ث في آخر يومين — الوكلاء الكبيرة (المعتمِد) أول من يتأثر' % (tos, mx)
    return False, 'سرعة Gemini طبيعية: أبطأ نداء %.0f ث، انتهاء مهلة %d في آخر يومين' % (mx, tos)
RIYADH = dt.timezone(dt.timedelta(hours=3))


def file_cost(u):
    '''USD of one usage file. Pure. Free-key files (FREE_TEXT=1, no-billing project) cost 0; render voice and images
    carry their own usd + priced (round 47 #2); the rest are text tokens at list prices.'''
    if u.get('free'):
        return 0.0
    if u.get('priced'):
        return float(u.get('usd') or 0)
    return (float(u.get('in') or 0) * PRICE_IN + float(u.get('out') or 0) * PRICE_OUT) / 1e6


def text_cost(day):
    '''(usd, calls) from the usage files the text agents wrote for one Riyadh day.'''
    usd, calls = 0.0, 0
    lat = {'secs': 0.0, 'max_s': 0.0, 'timeouts': 0}
    for o in _list('usage/gemini/%s/' % day) or []:
        name = S(o.get('name'))
        if not name.endswith('.json'):
            continue
        u = _get('usage/gemini/%s/%s' % (day, name)) or {}
        # round 47 #2: files priced at their own rates (render voice and images) carry usd + priced; the rest are text tokens
        usd += file_cost(u)
        calls += 0 if u.get('free') else int(u.get('calls') or 0)   # 2026-11-26: free-key calls are not paid calls
        lat['secs'] += float(u.get('secs') or 0)
        lat['max_s'] = max(lat['max_s'], float(u.get('max_s') or 0))
        lat['timeouts'] += int(u.get('timeouts') or 0)
    text_cost.lat = lat
    return usd, calls


def render_cost(since_iso, until_iso):
    rows = sb('GET', 'slot_history?changed_by=eq.gh:render:result&changed_at=gte.%s&changed_at=lt.%s'
                     '&select=slot_id,changed_at&limit=1000' % (since_iso, until_iso)) or []
    rows = rows if isinstance(rows, list) else []
    # round 47 #2: renders from RENDER_LOGGED_FROM are in the usage files (render-*.json), so the fixed guess stops there.
    # round 52 #4: each render is priced by its own time - the weekly digest asked for 7 days in one window and priced
    # all 30 renders at the old 0.11$ (3.30$ shown against ~0.1$ really spent).
    def price(at):
        at = S(at)[:19]
        return 0.0 if at >= RENDER_LOGGED_FROM else RENDER_AVG_FLUX if at >= FLUX_FROM else RENDER_AVG
    return sum(price(r.get('changed_at')) for r in rows), len(rows)


def day_cost(day):
    start = dt.datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=RIYADH)
    iso = lambda t: t.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    t_usd, calls = text_cost(day)
    lat = getattr(text_cost, 'lat', {}) or {}
    r_usd, renders = render_cost(iso(start), iso(start + dt.timedelta(days=1)))
    return {'day': day, 'text_usd': round(t_usd, 4), 'calls': calls, 'render_usd': round(r_usd, 4), 'renders': renders,
            'usd': round(t_usd + r_usd, 4),
            'avg_s': round(lat.get('secs', 0) / calls, 1) if calls else None, 'max_s': round(lat.get('max_s', 0), 1),
            'timeouts': int(lat.get('timeouts', 0))}


def judge(anchor_usd, days, today, claude_off=None, free_from=None):
    '''days: day_cost rows from the anchor day to today (oldest first). free_from: in free text mode, the first day
    whose rate counts (older days were paid text). Pure.'''
    full = [d for d in days if d['day'] < today and d['calls'] > 0 and (not free_from or d['day'] >= free_from)]
    rate = round(sum(d['usd'] for d in full[-3:]) / len(full[-3:]) * EST_FACTOR, 3) if full else None
    if claude_off is not None:   # round 86 #2: (Claude calls on the last full day, moved_rate)
        rate = claude_off_rate(rate, full, claude_off[0], claude_off[1])
    spent = round(sum(d['usd'] for d in days) * EST_FACTOR, 2)
    if anchor_usd is None:
        summary = ('الرصيد غير معروف بعد — أحتاج الرقم من صفحة الفوترة في AI Studio. الصرف التقديري: %s' %
                   ('%.2f$ في اليوم' % rate if rate is not None else 'لا بيانات يوم كامل بعد'))
        return 'GEMINI-BUDGET-OK', 'no', summary, {'rate_usd_day': rate, 'spent_since_logging': spent}
    bal = round(anchor_usd - spent, 2)
    left = round(bal / rate, 1) if rate else None
    summary = 'رصيد Gemini التقديري %.2f$ (من %.2f$ ناقص صرف %.2f$)' % (bal, anchor_usd, spent)
    if EST_FACTOR != 1.0:
        summary += ' (الصرف المسجّل × %.1f حسب صفحة الفوترة)' % EST_FACTOR
    summary += ('، يكفي نحو %s يوم بمعدل %.2f$ يومياً' % (left, rate)) if left is not None else '، المعدل اليومي لم يُحسب بعد'
    detail = {'balance_usd': bal, 'anchor_usd': anchor_usd, 'spent_usd': spent, 'rate_usd_day': rate, 'days_left': left}
    if claude_off is not None:   # round 86 #2
        summary += ' · Claude متوقف، والمعدل يحسب حساب النصوص اللي انتقلت لـGemini'
        detail.update({'claude_off': True, 'moved_usd_day': claude_off[1]})
    if bal <= 0 or (left is not None and left < LOW_DAYS):
        return ('GEMINI-BUDGET-LOW', 'yes', 'اشحن Gemini قبل ما يوقف الإنتاج كله — ' + summary +
                '. عند الصفر تتوقف كل مفاتيح Gemini مرة وحدة.', detail)
    return 'GEMINI-BUDGET-OK', 'no', summary, detail


# ---------------- round 86 #2: the Gemini rate while Claude's credit is out ----------------
# On 2026-10-23 the Max plan's API credit ran out and the writer, narrator, fact-check and reviewer moved to Gemini. The
# rate is a 3-day average of Gemini's own logs, so the moved text would show in it only days later and the low-balance
# warning would come late. While Claude is out the rate is at least the last full day, plus - while that day was still
# written by Claude - Claude's own daily tokens priced at Gemini's rates.
def moved_rate(claude_days):
    """Gemini USD/day (x EST_FACTOR) of the text Claude was writing: its tokens over its last (up to) 3 working days. Pure."""
    work = [d for d in claude_days if int(d.get('calls') or 0) >= CLAUDE_WORK_CALLS][-3:]
    if not work:
        return 0.0
    usd = sum((float(d.get('in') or 0) * PRICE_IN + float(d.get('out') or 0) * PRICE_OUT) / 1e6 for d in work)
    return round(usd / len(work) * EST_FACTOR, 4)


def claude_off_rate(rate, full, last_claude_calls, moved):
    """Daily Gemini rate while Claude is out. rate: the 3-day average (x EST_FACTOR) or None; full: day_cost rows of
    full days, oldest first; last_claude_calls: Claude calls on the last full day; moved: moved_rate(). Pure."""
    last = round(float(full[-1]['usd']) * EST_FACTOR, 3) if full else 0.0
    r = max(rate or 0.0, last)
    if last_claude_calls >= CLAUDE_WORK_CALLS:   # that day was still Claude's: Gemini's logs don't hold its text yet
        r += moved
    return round(r, 3)


def closed_days(today, env=None, prev=None):
    """{day: row} of the last run's per-day costs for days that are over (before yesterday, Riyadh), or {}.

    2026-12-09: run_gemini downloaded every usage file of every day since the anchor (2026-10-18) on each run - about 7 min
    on 12-08 and growing daily, so the motion falguard job hit its 10-minute limit and was cancelled on 12-09. A finished
    day does not change, so its row is taken from the previous t2-gemini-budget payload; yesterday and today are always
    counted again. GEMINI_DAYS_CACHE=0 rolls back to counting every day."""
    env = os.environ if env is None else env
    if S(env.get('GEMINI_DAYS_CACHE')) == '0':
        return {}
    if prev is None:
        try:
            rows = sb('GET', 'ops_state?state_key=eq.t2-gemini-budget&select=payload') or []
            prev = json.loads(rows[0]['payload']) if rows and S(rows[0].get('payload')) else {}
        except Exception as e:  # noqa: BLE001 - no cache means the old full count
            log('gemini budget: no cached days (%s)' % str(e)[:120])
            return {}
    cutoff = (today - dt.timedelta(days=1)).isoformat()
    keys = ('day', 'text_usd', 'calls', 'render_usd', 'renders', 'usd')
    out = {}
    for r in (prev or {}).get('days') or []:
        if isinstance(r, dict) and all(k in r for k in keys) and S(r.get('day')) < cutoff:
            out[S(r['day'])] = r
    return out


def run_gemini():
    now = dt.datetime.now(RIYADH)
    today = now.strftime('%Y-%m-%d')
    try:
        anchor_usd = float(ANCHOR_USD) if ANCHOR_USD else None
    except ValueError:
        anchor_usd = None
    start = (dt.datetime.fromisoformat(ANCHOR_AT).astimezone(RIYADH).date() if (anchor_usd is not None and ANCHOR_AT)
             else (now - dt.timedelta(days=3)).date())
    days, d = [], start
    cached = closed_days(now.date())
    while d <= now.date():
        key = d.strftime('%Y-%m-%d')
        days.append(cached.get(key) or day_cost(key))
        d += dt.timedelta(days=1)
    if cached:
        log('gemini budget: %d closed day(s) reused from the last run' % sum(1 for x in days if x['day'] in cached))
    claude_off = None
    import free_llm
    free = free_llm.on()   # the guard itself calls no Gemini, so the repository variable alone says text is on the free key
    try:   # round 86 #2: is Claude out right now? (run_claude probes again next; after a 'credit' answer that one is free)
        import claude_llm
        # 2026-11-26: not in free mode - Claude is off on purpose there and its text is on the free key, not this balance
        if not free and claude_llm.switch_on() and os.environ.get('ANTHROPIC_API_KEY', '').strip() and claude_llm.probe() in ('credit', 'key'):
            back = [claude_day((now.date() - dt.timedelta(days=k)).isoformat()) for k in range(7, 0, -1)]
            claude_off = (int(back[-1]['calls']), moved_rate(back))
            log('claude is out: last full day %d Claude calls, its text on Gemini ~%.3f$/day' % claude_off)
    except Exception as e:  # noqa: BLE001 - unknown counts as Claude working
        log('claude status for the Gemini rate: %s' % str(e)[:160])
    verdict, na, summary, detail = judge(anchor_usd, days, today, claude_off, FREE_TEXT_FROM if free else None)
    if free:
        summary += ' · وضع النص المجاني (FREE_TEXT=1): النصوص على المفتاح المجاني، والرصيد يصرف منه الرندر (الصوت) فقط'
        detail['free_text_from'] = FREE_TEXT_FROM
    slow, slow_note = slowness(days)
    if slow and verdict == 'GEMINI-BUDGET-OK':
        verdict, na = 'GEMINI-SLOW', 'yes'
    summary = summary + ' · ' + slow_note
    detail.update({'days': days, 'summary': summary, 'estimate': True,
                   'prices': {'in_per_m': PRICE_IN, 'out_per_m': PRICE_OUT, 'render_avg': RENDER_AVG}})
    log('gemini budget: %s — %s' % (verdict, summary))
    put_state('t2-gemini-budget', verdict, detail, needs_action=na, writer='gh:spend')
    return verdict



# ---------------- round 45 #6: the Claude API credit guard -> ops_state t2-claude ----------------
# The Max plan's monthly credit (config/experiments.json claude_text: credit_usd, credit_since, renew_day) minus what
# claude_llm logged (usage/claude/<day>/*.json at list prices - an estimate), plus one tiny Haiku probe that tells what
# the estimate cannot: key refused, or credit already spent (the fleet is then on Gemini until the renewal day).
def claude_day(day):
    """Claude usage of one Riyadh day: {'day', 'usd', 'calls', 'fails', 'by_agent'}."""
    usd, calls, fails, by = 0.0, 0, 0, {}
    tin, tout = 0, 0   # round 86 #2: tokens, so Claude's text can be priced at Gemini rates when it moves there
    for o in _list('usage/claude/%s/' % day) or []:
        name = S(o.get('name'))
        if not name.endswith('.json'):
            continue
        u = _get('usage/claude/%s/%s' % (day, name)) or {}
        x = float(u.get('usd') or 0)
        usd += x
        calls += int(u.get('calls') or 0)
        fails += int(u.get('fails') or 0)
        tin += int(u.get('in') or 0) + int(u.get('cache_w') or 0) + int(u.get('cache_r') or 0)
        tout += int(u.get('out') or 0)
        a = S(u.get('agent')) or S(u.get('workflow')) or name
        by[a] = round(by.get(a, 0.0) + x, 4)
    return {'day': day, 'usd': round(usd, 4), 'calls': calls, 'fails': fails, 'by_agent': by, 'in': tin, 'out': tout}


def credit_window(since, renew_day, today):
    """(start, end) of the current monthly credit: from the last renewal day (or the first grant) to the next. Pure."""
    import calendar
    on = lambda y, m: dt.date(y, m, min(renew_day, calendar.monthrange(y, m)[1]))
    last = on(today.year, today.month)
    if last > today:
        last = on(today.year, today.month - 1) if today.month > 1 else on(today.year - 1, 12)
    end = on(last.year, last.month + 1) if last.month < 12 else on(last.year + 1, 1)
    return max(since, last), end


def judge_claude(credit, days, today, end, probe, fallback_ok):
    """days: claude_day rows of the current credit window, oldest first. Pure."""
    spent = round(sum(d['usd'] for d in days), 2)
    full = [d for d in days if d['day'] < today.isoformat()][-3:]
    rate = round(sum(d['usd'] for d in full) / len(full), 3) if full else None
    left = max((end - today).days, 0)
    proj = round(spent + (rate or 0) * left, 2)
    detail = {'credit_usd': credit, 'spent_usd': spent, 'rate_usd_day': rate, 'projected_at_renewal': proj,
              'renews': end.isoformat(), 'days_to_renewal': left, 'probe': probe, 'gemini_fallback_ok': fallback_ok}
    s = 'رصيد Claude: صرف تقديري %.2f$ من %d$ منذ %s' % (spent, credit, days[0]['day'] if days else today.isoformat())
    s += ('، معدل %.2f$ باليوم، المتوقع عند التجديد (%s) %.2f$' % (rate, end.isoformat(), proj)) if rate is not None \
        else '، المعدل اليومي لم يُحسب بعد'
    two = days[-2:]
    f2, c2 = sum(d['fails'] for d in two), sum(d['calls'] for d in two)
    if probe == 'key':
        return ('CLAUDE-KEY-FAIL', 'yes', 'مفتاح Claude مرفوض أو ناقص — كل النصوص رجعت لـGemini. غالباً المفتاح tokyo-fleet '
                'انحذف أو تعطّل في Console، أو السر ANTHROPIC_API_KEY ناقص. ' + s, detail)
    if probe == 'credit':
        v, t = 'CLAUDE-CREDIT-OUT', 'رصيد Claude الشهري خلص أو انتهت صلاحيته — النصوص على Gemini تلقائياً لين يتجدد %s. ' % end.isoformat()
        if not fallback_ok:
            v, t = 'CLAUDE-FALLBACK-DOWN', t + 'وGemini نفسه متعطل الآن! '
        return v, 'yes', t + s, detail
    if not fallback_ok:
        return 'CLAUDE-FALLBACK-DOWN', 'yes', 'احتياط Gemini متعطل (حصة أو رصيد) — لو خلص رصيد Claude يوقف النص. ' + s, detail
    if spent >= 0.9 * credit or proj > credit:
        return 'CLAUDE-CREDIT-LOW', 'yes', s + ' — بيخلص قبل التجديد، وبعدها يكمّل Gemini تلقائياً', detail
    if f2 >= 3 and f2 > c2:
        return ('CLAUDE-FAILING', 'yes', 'نداءات Claude تفشل أكثر مما تنجح آخر يومين (%d فشل / %d نجاح) — النصوص ماشية '
                'على Gemini احتياطاً. ' % (f2, c2) + s, detail)
    if probe != 'ok':
        s += ' · فحص اليوم ما رجع جواب (%s)' % probe
    return 'CLAUDE-OK', 'no', s, detail


# ---------------- round 86 follow-up (2026-10-23): a bought Claude balance ----------------
# The plan went from Max 5x to Pro, so the monthly API credit stopped (October's grant shows Expired in the Console).
# the owner chose to buy API credits in the Console instead. config claude_text: credit_mode "purchased", topups
# [{"usd", "at"}], est_factor. The balance is an estimate (bought minus logged spend); the probe still tells the truth.
PURCHASED_LOW_DAYS = 7
BUY_URL = 'https://platform.claude.com/settings/billing'


def judge_purchased(topups, days, today, probe, fallback_ok, est=1.0):
    """topups: [{'usd', 'at'}]; days: claude_day rows from the first top-up, oldest first. Pure."""
    bought = round(sum(float(t.get('usd') or 0) for t in topups), 2)
    spent = round(sum(d['usd'] for d in days) * est, 2)
    full = [d for d in days if d['day'] < today.isoformat()][-3:]
    rate = round(sum(d['usd'] for d in full) / len(full) * est, 3) if full else None
    bal = round(bought - spent, 2)
    left = round(bal / rate, 1) if (rate and topups) else None
    detail = {'mode': 'purchased', 'bought_usd': bought, 'spent_usd': spent, 'balance_usd': bal, 'rate_usd_day': rate,
              'days_left': left, 'probe': probe, 'gemini_fallback_ok': fallback_ok}
    if topups:
        s = 'رصيد Claude المشترى: %.2f$ تقديري (شحنت %.2f$ وانصرف %.2f$)' % (bal, bought, spent)
        s += ('، يكفي نحو %s يوم بمعدل %.2f$ باليوم' % (left, rate)) if left is not None else ''
    else:
        s = 'ما سجّلت أي شحنة لرصيد Claude بعد'
    buy = ' اشحن من %s (زر Buy credits) وقل لـClaude «تم» مع المبلغ.' % BUY_URL
    two = days[-2:]
    f2, c2 = sum(d['fails'] for d in two), sum(d['calls'] for d in two)
    if probe == 'key':
        return 'CLAUDE-KEY-FAIL', 'yes', 'مفتاح Claude مرفوض أو ناقص — كل النصوص رجعت لـGemini. ' + s, detail
    if probe == 'credit':
        v = 'CLAUDE-CREDIT-OUT'
        t = ('رصيد Claude المشترى خلص' if topups else 'ما فيه رصيد Claude') + ' — النصوص على Gemini تلقائياً.' + buy + ' '
        if not fallback_ok:
            v, t = 'CLAUDE-FALLBACK-DOWN', t + 'وGemini نفسه متعطل الآن! '
        return v, 'yes', t + s, detail
    if not fallback_ok:
        return 'CLAUDE-FALLBACK-DOWN', 'yes', 'احتياط Gemini متعطل (حصة أو رصيد) — لو خلص رصيد Claude يوقف النص. ' + s, detail
    if topups and (bal <= 0.1 * bought or (left is not None and left < PURCHASED_LOW_DAYS)):
        return 'CLAUDE-CREDIT-LOW', 'yes', s + ' — قرّب يخلص، وبعدها يكمّل Gemini تلقائياً.' + buy, detail
    if f2 >= 3 and f2 > c2:
        return ('CLAUDE-FAILING', 'yes', 'نداءات Claude تفشل أكثر مما تنجح آخر يومين (%d فشل / %d نجاح) — النصوص ماشية '
                'على Gemini احتياطاً. ' % (f2, c2) + s, detail)
    if not topups:
        s = 'Claude شغال، بس ما سجّلت مبلغ الشحن — قل لـClaude كم شحنت عشان يحسب الرصيد.'
    if probe != 'ok':
        s += ' · فحص اليوم ما رجع جواب (%s)' % probe
    return 'CLAUDE-OK', 'no', s, detail


def run_claude():
    import claude_llm
    c = claude_llm.cfg()
    today = dt.datetime.now(RIYADH).date()
    import free_llm
    if free_llm.on():   # 2026-11-26 (approved by the owner): free text mode never calls Claude - no probe, no top-up advice
        put_state('t2-claude', 'CLAUDE-OFF-OK', {'summary': 'وضع النص المجاني (FREE_TEXT=1): Claude ما يُستدعى أبداً، ولا يحتاج شحن'},
                  needs_action='no', writer='gh:spend')
        return 'CLAUDE-OFF-OK'
    if not claude_llm.switch_on():
        put_state('t2-claude', 'CLAUDE-OFF-OK', {'summary': 'المفتاح claude_text مطفأ في config/experiments.json — كل النصوص على Gemini'},
                  needs_action='no', writer='gh:spend')
        return 'CLAUDE-OFF-OK'
    credit = float(c.get('credit_usd') or 100)
    try:
        since = dt.date.fromisoformat(S(c.get('credit_since')))
    except ValueError:
        since = today
    topups = [t for t in (c.get('topups') or []) if isinstance(t, dict)]
    if S(c.get('credit_mode')) == 'purchased':   # round 86 follow-up: a bought balance, no monthly window
        try:
            start = min(dt.date.fromisoformat(S(t.get('at'))) for t in topups) if topups else today
        except ValueError:
            start = today
        end = None
    else:
        start, end = credit_window(since, int(c.get('renew_day') or 22), today)
    days, d = [], start
    while d <= today:
        days.append(claude_day(d.isoformat()))
        d += dt.timedelta(days=1)
    probe = claude_llm.probe() if os.environ.get('ANTHROPIC_API_KEY', '').strip() else 'key'
    try:
        v = dict((S(r.get('state_key')), S(r.get('verdict'))) for r in
                 (sb('GET', 'ops_state?state_key=in.(t2-geminiquota,t2-gemini-budget)&select=state_key,verdict') or []))
    except Exception:  # noqa: BLE001 - unknown counts as working
        v = {}
    gq = v.get('t2-geminiquota', '')
    fallback_ok = (not gq or gq.endswith('-OK')) and v.get('t2-gemini-budget') != 'GEMINI-BUDGET-LOW'
    if end is None:   # round 86 follow-up
        verdict, na, summary, detail = judge_purchased(topups, days, today, probe, fallback_ok, float(c.get('est_factor') or 1.0))
    else:
        verdict, na, summary, detail = judge_claude(credit, days, today, end, probe, fallback_ok)
    ids = claude_llm.list_models()   # round 46 #2: every configured Claude model must still be callable
    missing = [m for m in dict.fromkeys(S(c.get(k)) for k in ('writer', 'narrator', 'learner', 'scout', 'light', 'analyst', 'reviewer'))
               if m and ids is not None and m not in ids]
    if missing and verdict == 'CLAUDE-OK':
        verdict, na = 'CLAUDE-MODEL-MISSING', 'yes'
        summary = 'موديل Claude مضبوط في الإعدادات وما عاد موجود (%s) — نداءاته ماشية على Gemini احتياطاً. %s' % ('، '.join(missing), summary)
    detail['claude_models_missing'] = missing
    detail.update({'days': days[-14:], 'summary': summary, 'estimate': True, 'window_start': start.isoformat(),
                   'gemini': v, 'models': dict((k, c.get(k)) for k in ('writer', 'narrator', 'learner', 'scout', 'light', 'analyst', 'reviewer')),
                   'prices_per_m': claude_llm.PRICES})
    log('claude credit: %s — %s' % (verdict, summary))
    put_state('t2-claude', verdict, detail, needs_action=na, writer='gh:spend')
    return verdict
