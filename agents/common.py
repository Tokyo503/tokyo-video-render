# -*- coding: utf-8 -*-
"""Tokyo 503 — stage-2 agents shared layer.

Runs inside GitHub Actions. Store = Supabase `slots`. Text provider chain:
Groq (free tier, only if GROQ_API_KEY is set) -> Gemini (prepaid, GEMINI_API_KEY).
GitHub Models is NOT in the chain: GitHub retired it on 2026-07-30 and
models.github.ai now answers every path with a 200 text/plain "OK" stub
(proved by models-probe v3, run 36060698519). Every provider's answer is
validated non-empty, so a stub 200 can never pass as a completion.
"""
import atexit, json, os, re, sys, time, urllib.request, urllib.parse, urllib.error
import free_llm   # 2026-11-26: free text mode switch (repository variable FREE_TEXT)

SUPABASE_URL = "https://ghornzlhvqnzbijagvwy.supabase.co"

# 2026-12-18: the public site moved off GitHub Pages (the repo went private, so Pages stopped) - repository variable
# SITE_BASE holds its new address (e.g. https://tokyo503.pages.dev). Empty or not a bare https host = the old address.
SITE_DEFAULT = "https://tokyo503.github.io"


def site_base(env=None):
    v = ((os.environ if env is None else env).get("SITE_BASE") or "").strip().rstrip("/")
    return v if re.fullmatch(r"https://[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", v) else SITE_DEFAULT
SB_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
sys.stdout.reconfigure(line_buffering=True)  # log lines carry their real time

# 2026-12-17: on the free cloud runner (ops/act-runner, env ACT_QUEUE=1) GitHub Actions is not available, so a
# repository_dispatch / workflow_dispatch call is written to the Supabase act_queue instead and the runner runs it.
# Unset (every GitHub-hosted run) = the call goes to GitHub exactly as before.
_GH_DISPATCH = re.compile(r"^https://api\.github\.com/repos/[^/]+/[^/]+/(?:actions/workflows/([^/]+)/)?dispatches$")

def _act_queue(url, body):
    wf = _GH_DISPATCH.match(url).group(1)
    body = body or {}
    if wf:
        row = {"source": "agent", "event": "workflow_dispatch", "workflow": wf,
               "payload": {"inputs": body.get("inputs") or {}}}
    else:
        row = {"source": "agent", "event": "repository_dispatch", "workflow": None,
               "payload": {"action": body.get("event_type"), "client_payload": body.get("client_payload") or {}}}
    sb("POST", "act_queue", row, prefer="return=minimal")
    return 204, ""

def _req(url, method="GET", headers=None, body=None, timeout=60):
    if method == "POST" and os.environ.get("ACT_QUEUE") == "1" and _GH_DISPATCH.match(url):
        return _act_queue(url, body)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    for attempt in range(3 if method == 'GET' else 1):
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                return resp.getcode(), resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except OSError as e:
            # 2026-09-30: one read timeout on Supabase storage killed the 09-28 weekly digest.
            # Only GETs are repeated (safe); writes are never retried here, so nothing can land twice.
            if method != 'GET' or attempt == 2:
                raise
            print('  [net] GET %s: %s - retry %d' % (url.split('?')[0][-60:], e, attempt + 1))
            time.sleep(5 * (attempt + 1))

def sb(method, path, body=None, prefer=None):
    if not SB_KEY:
        raise RuntimeError("SUPABASE_SERVICE_KEY missing")
    h = {"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY,
         "Content-Type": "application/json"}
    if prefer: h["Prefer"] = prefer
    code, txt = _req(SUPABASE_URL + "/rest/v1/" + path, method, h, body)
    if code >= 300:
        raise RuntimeError("Supabase %s %s -> HTTP %d: %s" % (method, path.split("?")[0], code, txt[:300]))
    return json.loads(txt) if txt.strip() else None

def get_slots():
    rows = sb("GET", "slots?select=*&limit=5000") or []
    return [r for r in rows if str(r.get("slot_id") or "").strip()
            and not str(r["slot_id"]).startswith("probe-")]

def slot_cols(rows):
    cols = set()
    for r in rows[:3]: cols.update(r.keys())
    return cols

def _avoid_sync_window():
    # n8n two-way sync runs at :50 every 2h: it reads Supabase, then upserts n8n rows ~3s later.
    # A GitHub write landing inside that gap would be overwritten — so never write between :48 and :53.
    import datetime as _dt
    while 48 <= _dt.datetime.now(_dt.timezone.utc).minute <= 53:
        time.sleep(15)

DRY_RUN = os.environ.get("DRY_RUN", "1") != "0"   # الافتراضي: تجربة بلا كتابة

def update_slot(slot_id, fields):
    if DRY_RUN:
        print("  [dry-run] would PATCH %s: %s" % (slot_id, json.dumps(fields, ensure_ascii=False)[:1500])); return
    _avoid_sync_window()
    sb("PATCH", "slots?slot_id=eq." + urllib.parse.quote(str(slot_id), safe=""),
       body=fields, prefer="return=minimal")

def add_history(entries):
    if DRY_RUN:
        return
    if entries:
        sb("POST", "slot_history", body=entries, prefer="return=minimal")

S = lambda v: str(v if v is not None else "").strip()
def sig(s):
    x = S(s)
    return "%d:%s" % (len(x), x[:40])

# ---------------- text provider chain ----------------
GROQ_LAST = [0]   # 2026-11-26: last Groq HTTP code (free_llm.judge waits out a 429 of the 8K tokens/minute cap)
def _groq(prompt, temperature, max_tokens):
    key = os.environ.get("GROQ_API_KEY", "")
    if not key: return None
    code, txt = _req("https://api.groq.com/openai/v1/chat/completions", "POST",
        # 2026-11-26: Groq's Cloudflare answers 403 "error code: 1010" to urllib's default User-Agent
        {"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "tokyo-fleet/1.0"},
        # 2026-11-26 (free text mode, approved by the owner): Llama 3.3 70B left Groq's free tier on 2026-08-16, so the free
        # gpt-oss-120b is the default (GROQ_TEXT_MODEL overrides); its reasoning counts against max_tokens, kept low
        dict({"model": os.environ.get("GROQ_TEXT_MODEL", "").strip() or free_llm.GROQ_FREE_MODEL,
              "messages": [{"role": "user", "content": prompt}],
              "temperature": temperature, "max_tokens": max(int(max_tokens), 4096)},
             **({"reasoning_effort": "low"} if "gpt-oss" in (os.environ.get("GROQ_TEXT_MODEL", "") or free_llm.GROQ_FREE_MODEL) else {})))
    GROQ_LAST[0] = code
    if code != 200 or not txt.strip():
        print("  [llm] groq HTTP %s: %s" % (code, S(txt)[:200]))   # 2026-11-26: the free tier's limits show up here
        return None
    try:
        return S(json.loads(txt)["choices"][0]["message"]["content"]) or None
    except Exception:
        return None

# Round 21 #1: Gemini tokens used by this run, written once at exit to ops-state usage/gemini/<Riyadh day>/<workflow>-<run>.json
# for the balance guard (agents/spend.py). Self-contained on purpose: any failure here is swallowed and never touches the agent.
GEMINI_USAGE = {'calls': 0, 'in': 0, 'out': 0, 'secs': 0.0, 'max_s': 0.0, 'timeouts': 0}  # round 25 #5: + latency
# Round 37 #1: the text model is a preview; if Google shuts it down (HTTP 404) the run moves to the stable fallback
# and the geminiquota guard reports GEMINI-MODEL-RETIRED in the brief, so the fleet keeps writing instead of stopping.
GEMINI_MODEL = [os.environ.get("GEMINI_TEXT_MODEL") or "gemini-3-flash-preview"]
GEMINI_FALLBACK = "gemini-3.5-flash"
# 2026-11-26 (approved by the owner): FREE_TEXT=1 + secret GEMINI_FREE_API_KEY = text on a no-billing AI Studio project and
# its free model (agents/free_llm.py); without them this line changes nothing
GEMINI_MODEL[0] = free_llm.gemini_model(GEMINI_MODEL[0])


def _count_gemini(u):
    try:
        GEMINI_USAGE['calls'] += 1
        GEMINI_USAGE['in'] += int(u.get('promptTokenCount') or 0)
        GEMINI_USAGE['out'] += int(u.get('candidatesTokenCount') or 0) + int(u.get('thoughtsTokenCount') or 0)
    except Exception:
        pass


def _flush_gemini_usage():
    if not (GEMINI_USAGE['calls'] or GEMINI_USAGE['timeouts']) or DRY_RUN or not SB_KEY:
        return
    try:
        day = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 3 * 3600))
        run = os.environ.get('GITHUB_RUN_ID') or str(int(time.time()))
        wf = ''.join(c if c.isalnum() or c in '-_' else '-' for c in os.environ.get('GITHUB_WORKFLOW', 'local'))
        # 2026-11-26: calls made with the no-billing key (FREE_TEXT=1) cost nothing - spend.py must not price them
        free = 1 if free_llm.gemini_key() != os.environ.get('GEMINI_API_KEY', '') else 0
        body = json.dumps(dict(GEMINI_USAGE, workflow=wf, run=run, day=day, free=free)).encode('utf-8')
        # round 45: + the agent's script name. writer, narrator and approver are steps of ONE workflow run, and with one file
        # per run each step overwrote the one before it - only the approver's Gemini tokens were ever counted.
        agent = ''.join(c if c.isalnum() or c in '-_' else '-' for c in os.path.splitext(os.path.basename(sys.argv[0] or 'agent'))[0]) or 'agent'
        req = urllib.request.Request(SUPABASE_URL + '/storage/v1/object/ops-state/usage/gemini/%s/%s-%s-%s.json' % (day, wf, agent, run),
                                     data=body, method='POST',
                                     headers={'Authorization': 'Bearer ' + SB_KEY, 'apikey': SB_KEY,
                                              'Content-Type': 'application/json', 'x-upsert': 'true'})
        urllib.request.urlopen(req, timeout=20).read()
    except Exception:
        pass


atexit.register(_flush_gemini_usage)


def _gpost(url, body, timeout):
    """Round 25 #5: every Gemini call is timed; a network timeout is counted, then re-raised unchanged."""
    t0 = time.time()
    try:
        return _req(url, "POST", {"Content-Type": "application/json"}, body, timeout)
    except OSError:
        GEMINI_USAGE['timeouts'] += 1
        raise
    finally:
        try:
            d = time.time() - t0
            GEMINI_USAGE['secs'] = round(GEMINI_USAGE['secs'] + d, 1)
            GEMINI_USAGE['max_s'] = max(GEMINI_USAGE['max_s'], round(d, 1))
        except Exception:
            pass

GEMINI_DEAD = [False]   # 2026-11-29: set on a 402, so a run stops paying the round trip on every call

def _gemini(prompt, temperature, max_tokens, thinking=None, timeout=60):
    key = free_llm.gemini_key()   # 2026-11-26: the free project's key in free text mode
    if not key or GEMINI_DEAD[0]: return None
    url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=" % GEMINI_MODEL[0] + key
    # Gemini 3 thinking tokens count against maxOutputTokens
    gen = {"temperature": temperature, "maxOutputTokens": max(max_tokens, 8192)}
    if thinking:
        gen["thinkingConfig"] = {"thinkingLevel": thinking}
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen}
    code, txt = _gpost(url, body, timeout)
    if code == 404 and GEMINI_MODEL[0] != GEMINI_FALLBACK:
        print("  [llm] %s answered 404 (shut down?) - this run moves to %s" % (GEMINI_MODEL[0], GEMINI_FALLBACK))
        GEMINI_MODEL[0] = GEMINI_FALLBACK
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=" % GEMINI_MODEL[0] + key
        code, txt = _gpost(url, body, timeout)
    if code == 400 and thinking:
        # thinkingLevel not accepted → retry once without it
        gen.pop("thinkingConfig", None)
        code, txt = _gpost(url, body, timeout)
    if code != 200 or not txt.strip():
        print("  [llm] gemini HTTP %s: %s" % (code, S(txt)[:160]))   # 2026-11-29: a quota 429 was silent, only groq showed
        if code == 402:   # 2026-11-29: "prepayment credits are depleted" - no later call in this run can pass
            GEMINI_DEAD[0] = True
            print("  [llm] gemini key has no credit (402) - the rest of this run skips Gemini")
        return None
    try:
        resp = json.loads(txt)
        _count_gemini(resp.get("usageMetadata") or {})
        cand = resp["candidates"][0]
        if cand.get("finishReason") not in (None, "STOP"):
            # a cut-off reply can carry the model's scratch work (seen 2026-09-25: word counts, English notes) — never accept it
            print("  [llm] gemini finishReason=%s — rejected" % cand.get("finishReason"))
            return None
        parts = cand["content"]["parts"]
        return S("".join(p.get("text", "") for p in parts if not p.get("thought"))) or None
    except Exception:
        return None

FREE_WAIT = [0]   # 62 s Groq waits used in this run (at most 3)

def _chain():
    """Text providers in order. Free mode: Gemini (best Arabic), Groq, then gpt-oss-120b on Cloudflare's free plan
    when its secrets are set (2026-11-29: CF_TEXT=0 keeps it out). Paid mode: Groq, Gemini."""
    if not free_llm.on():
        return (("groq", _groq), ("gemini", _gemini))
    chain = [("gemini", _gemini), ("groq", _groq)]
    if os.environ.get("CF_TEXT", "").strip() != "0" and free_llm.cf_judge_on():
        chain.append(("cloudflare", free_llm._cloudflare))
    return tuple(chain)

def llm(prompt, temperature=1.0, max_tokens=2048, retries=2, thinking=None, timeout=60, claude=None, cache=None):
    """Try each provider; validate non-empty; return (text, provider).
    timeout = seconds per Gemini call. 2026-10-02: the approver screen (80 recent titles + up to 10 scripts,
    default thinking) ran past 60 s three times in a row and the whole 00:15 chain failed - long judges pass more."""
    # round 45 #1: claude = a Claude model id (config/experiments.json claude_text, agents/claude_llm.py). Tried once, first;
    # anything short of a complete answer (credit spent, key refused, timeout, cut off) falls through to the normal chain
    # below, so a run never stops because of Claude. The approver never passes it (round 45 #3: the judge stays Gemini).
    if claude:
        try:
            import claude_llm
            out, _, err = claude_llm.call(prompt, claude, max(8192, int(max_tokens) * 4), max(timeout, 240), cache=cache)
        except Exception as e:  # noqa: BLE001
            out, err = None, str(e)
        if out:
            print("  [llm] provider=%s len=%d" % (claude, len(out)))
            return out, claude
        print("  [llm] %s gave no answer (%s) - normal chain" % (claude, str(err)[:160]))
    # round 106 #1: cache = fixed text in front of prompt - Claude got it as cached blocks above, every other provider
    # gets the same text joined in front, so each model reads the same words in the same order
    if cache:
        prompt = "".join(c for c in cache if c) + prompt
    last = None
    for attempt in range(retries + 1):
        # 2026-11-26: in free text mode Gemini (better Arabic) goes first and Groq's free tier backs it up
        for name, fn in _chain():
            try:
                if name == "gemini":
                    out = fn(prompt, temperature, max_tokens, thinking, timeout)
                elif name == "cloudflare":
                    out = fn(prompt, max_tokens)
                else:
                    out = fn(prompt, temperature, max_tokens)
                    if not out and name == "groq" and GROQ_LAST[0] == 429 and free_llm.on() and FREE_WAIT[0] < 3:
                        # 2026-11-29: free Groq is 8K tokens a minute; with Gemini out the approver failed on 429s alone
                        FREE_WAIT[0] += 1
                        print("  [llm] groq free tier busy (429) - waiting 62 s")
                        time.sleep(62)
                        out = fn(prompt, temperature, max_tokens)
            except Exception as e:
                out = None; last = "%s: %s" % (name, e)
            if out:
                print("  [llm] provider=%s len=%d" % (name, len(out)))
                return out, name
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("all text providers failed (last: %s)" % last)

def log(msg): print(msg); sys.stdout.flush()
