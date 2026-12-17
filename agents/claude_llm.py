# -*- coding: utf-8 -*-
"""Tokyo 503 - round 45 (2026-10-11): Claude text on the Max plan's monthly API credit.

Repo secret ANTHROPIC_API_KEY = a key of Console org "Tokyo" (workspace Default). The org is funded only by the
monthly API credit that comes with the owner's Max plan ($100) and has NO card, so when the credit is spent the API
answers HTTP 400 "credit balance is too low" and nothing is ever billed. Every caller then falls back to Gemini on
its own (common.llm), and the rest of the run skips Claude.

Switch and models: config/experiments.json "claude_text" (switch OFF = everything back on Gemini).
Usage of every process -> ops-state usage/claude/<Riyadh day>/<workflow>-<agent>-<run>.json, read by
spend.run_claude (ops_state t2-claude, daily) and the Monday digest. Stdlib only and no import of common, so it can
never break an agent at import time.
"""
import atexit, json, os, sys, time, urllib.error, urllib.request

API = "https://api.anthropic.com/v1/messages"
SB_URL = "https://ghornzlhvqnzbijagvwy.supabase.co"
# USD per 1M tokens, list prices of 2026-10-07 (input, output). Thinking tokens are billed as output.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}
SEARCH_USD = 0.01   # per web search request
PROBE_MODEL = "claude-haiku-5-5"
USAGE = {"calls": 0, "fails": 0, "in": 0, "out": 0, "cache_w": 0, "cache_r": 0, "searches": 0, "usd": 0.0,
         "secs": 0.0, "by_model": {}, "errors": [], "off": ""}
OFF = [""]   # why Claude is skipped for the rest of this process ("credit spent" / "key refused")
_CFG = []


def cfg():
    if not _CFG:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "experiments.json"),
                      encoding="utf-8") as fh:
                _CFG.append(json.load(fh).get("claude_text") or {})
        except Exception:  # noqa: BLE001 - no config = Claude off
            _CFG.append({})
    return _CFG[0]


def switch_on():
    return str(cfg().get("switch") or "OFF").strip().upper() == "ON"


def claude_model(role):
    """The model id configured for this role, or None (switch off, role not configured, or no key)."""
    if not switch_on() or not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return None
    if os.environ.get("FREE_TEXT", "").strip() == "1":   # 2026-11-26 (approved by the owner): free text mode never calls Claude
        return None
    return str(cfg().get(role) or "").strip() or None


def price(model):
    for k, v in PRICES.items():
        if str(model).startswith(k):
            return v
    return PRICES["claude-sonnet-5-5"]


def cost(model, u):
    """USD of one response's usage block at list prices. Pure."""
    i, o = int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
    cw, cr = int(u.get("cache_creation_input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0)
    s = int((u.get("server_tool_use") or {}).get("web_search_requests") or 0)
    pi, po = price(model)
    # round 106 #1: a cache read is 5% of the input price on Sonnet / Opus 5.5 and 10% on the others (Claude docs,
    # prompt caching, 2026-11-04); a 5-minute cache write is 1.25x
    rd = 0.05 if str(model).startswith(("claude-sonnet-5-5", "claude-opus-5-5")) else 0.1
    return (i * pi + cw * pi * 1.25 + cr * pi * rd + o * po) / 1e6 + s * SEARCH_USD


def _count(model, u, secs):
    try:
        usd = cost(model, u)
        USAGE["calls"] += 1
        USAGE["in"] += int(u.get("input_tokens") or 0)
        USAGE["out"] += int(u.get("output_tokens") or 0)
        USAGE["cache_w"] += int(u.get("cache_creation_input_tokens") or 0)
        USAGE["cache_r"] += int(u.get("cache_read_input_tokens") or 0)
        USAGE["searches"] += int((u.get("server_tool_use") or {}).get("web_search_requests") or 0)
        USAGE["usd"] = round(USAGE["usd"] + usd, 6)
        USAGE["secs"] = round(USAGE["secs"] + secs, 1)
        b = USAGE["by_model"].setdefault(model, {"calls": 0, "usd": 0.0})
        b["calls"] += 1
        b["usd"] = round(b["usd"] + usd, 6)
    except Exception:  # noqa: BLE001 - accounting never breaks a call
        pass


def _fail(msg):
    USAGE["fails"] += 1
    if len(USAGE["errors"]) < 5:
        USAGE["errors"].append(str(msg)[:200])


def call(prompt, model, max_tokens=8192, timeout=240, tools=None, cache=None):
    """One Messages API call. Returns (text or None, response dict or None, error string).
    Only a complete answer passes: stop_reason end_turn/stop_sequence and non-empty text."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None, None, "no ANTHROPIC_API_KEY"
    if OFF[0]:
        return None, None, "Claude off for this run (%s)" % OFF[0]
    # round 106 #1 (2026-11-04, approved by the owner): cache = fixed text that goes in front of prompt, each part one text
    # block marked for the 5-minute prompt cache (the last 4 parts - the API takes 4 breakpoints). Within a run the
    # second call on reads that prefix at 5% of the input price instead of 100%. Same words, same order.
    content = prompt
    if cache:
        blocks = [{"type": "text", "text": c} for c in cache if c]
        for b in blocks[-4:]:
            b["cache_control"] = {"type": "ephemeral"}
        content = blocks + ([{"type": "text", "text": prompt}] if prompt else [])
    body = {"model": model, "max_tokens": int(max_tokens), "messages": [{"role": "user", "content": content}]}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(API, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code, txt = r.getcode(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code, txt = e.code, e.read().decode("utf-8", "replace")
    except OSError as e:
        _fail("network/timeout: %s" % e)
        return None, None, "network/timeout: %s" % e
    secs = time.time() - t0
    try:
        resp = json.loads(txt)
    except ValueError:
        resp = {}
    if not isinstance(resp, dict):
        resp = {}
    if code != 200:
        err = resp.get("error") if isinstance(resp.get("error"), dict) else {}
        msg = "HTTP %s %s: %s" % (code, err.get("type", ""), str(err.get("message") or txt)[:200])
        _fail(msg)
        low = msg.lower()
        if "credit balance" in low or "billing" in low:
            OFF[0] = "credit spent"
        elif code in (401, 403):
            OFF[0] = "key refused"
        if OFF[0]:
            USAGE["off"] = OFF[0]
            print("  [claude] %s - the rest of this run stays on Gemini" % OFF[0])
        return None, resp or None, msg
    _count(model, resp.get("usage") or {}, secs)
    if cache:   # round 106 #1: the run log shows whether the prefix was written or read
        u = resp.get("usage") or {}
        print("  [claude] cache write %s · read %s · plain in %s" % (u.get("cache_creation_input_tokens") or 0,
              u.get("cache_read_input_tokens") or 0, u.get("input_tokens") or 0))
    stop = resp.get("stop_reason")
    text = "".join(b.get("text", "") for b in (resp.get("content") or [])
                   if isinstance(b, dict) and b.get("type") == "text").strip()
    if stop not in ("end_turn", "stop_sequence"):
        _fail("stop_reason=%s" % stop)
        return None, resp, "stop_reason=%s (cut off or refused - not accepted)" % stop
    if not text:
        _fail("empty text")
        return None, resp, "empty text"
    return text, resp, ""


def sources_of(resp):
    """Web pages the search tool returned or the answer cited: [{"title", "uri"}]. Pure."""
    out, seen = [], set()
    for b in (resp or {}).get("content") or []:
        if not isinstance(b, dict):
            continue
        found = []
        if b.get("type") == "web_search_tool_result" and isinstance(b.get("content"), list):
            found = b["content"]
        elif b.get("type") == "text":
            found = b.get("citations") or []
        for c in found:
            u = str((c or {}).get("url") or "") if isinstance(c, dict) else ""
            if u and u not in seen:
                seen.add(u)
                out.append({"title": str(c.get("title") or ""), "uri": u})
    return out


def search(prompt, model, max_uses=5, timeout=300):
    """Round 45 #5: Claude with its own web search tool. Returns (text or None, sources, error)."""
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": int(max_uses)}]
    text, resp, err = call(prompt, model, 16000, timeout, tools)
    return text, sources_of(resp), err


def list_models():
    """Round 46 #2: the model ids this key can call now, or None when the list cannot be read."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    req = urllib.request.Request("https://api.anthropic.com/v1/models?limit=100",
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return {str(m.get("id")) for m in (json.loads(r.read().decode("utf-8")).get("data") or [])}
    except Exception:  # noqa: BLE001
        return None


def probe():
    """One tiny Haiku call: 'ok' | 'credit' (spent) | 'key' (refused) | 'error: ...'."""
    text, _, err = call("Reply with the single word: ok", PROBE_MODEL, 256, 60)
    if text:
        return "ok"
    if OFF[0] == "credit spent":
        return "credit"
    if OFF[0] == "key refused":
        return "key"
    return "error: " + str(err)[:160]


def _flush():
    if not (USAGE["calls"] or USAGE["fails"]):
        return
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")
    if not key:
        return
    try:   # dry runs are logged too: their tokens are real spend of the credit
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 3 * 3600))
        run = os.environ.get("GITHUB_RUN_ID") or str(int(time.time()))
        clean = lambda s: "".join(c if c.isalnum() or c in "-_" else "-" for c in s)
        wf = clean(os.environ.get("GITHUB_WORKFLOW", "local"))
        agent = clean(os.path.splitext(os.path.basename(sys.argv[0] or "agent"))[0] or "agent")
        body = json.dumps(dict(USAGE, workflow=wf, agent=agent, run=run, day=day,
                               dry=os.environ.get("DRY_RUN", "1") != "0"), ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(SB_URL + "/storage/v1/object/ops-state/usage/claude/%s/%s-%s-%s.json"
                                     % (day, wf, agent, run), data=body, method="POST",
                                     headers={"Authorization": "Bearer " + key, "apikey": key,
                                              "Content-Type": "application/json", "x-upsert": "true"})
        urllib.request.urlopen(req, timeout=20).read()
    except Exception:  # noqa: BLE001
        pass


atexit.register(_flush)
