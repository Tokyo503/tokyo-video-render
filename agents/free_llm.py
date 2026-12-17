# -*- coding: utf-8 -*-
"""Tokyo 503 - free text mode (2026-11-26, approved by the owner: "all projects free", options a + b).

Repository variable FREE_TEXT=1 (off by default) moves every text call to free tiers:
  - Claude is skipped (claude_llm.claude_model returns None), so no paid Anthropic call is made.
  - common._gemini uses the secret GEMINI_FREE_API_KEY (a Google AI Studio project with NO billing) and the model
    GEMINI_FREE_MODEL (default below); Groq's free tier (GROQ_API_KEY, gpt-oss-120b) is the second provider.
  - The two Claude-only judges (factcheck.py, reviewer.py) ask Groq first (a different model from the Gemini writer),
    then Gemini.
Unset FREE_TEXT = everything exactly as before. Stdlib only; imports common lazily.
"""
import os

GEMINI_FREE_MODEL = "gemini-3.5-flash-lite"   # free tier ~500 requests/day; the Flash models give only ~20
GROQ_FREE_MODEL = "openai/gpt-oss-120b"   # free tier 1,000 requests/day, 200K tokens/day (Llama left the free tier 2026-08-16)
# 2026-11-27 (scout round, approved by the owner): the same gpt-oss-120b on Cloudflare Workers AI's free plan is the second
# judge, before Gemini (free Flash-Lite approves everything, so it is a poor judge). Same secrets as the free stills
# (CF_ACCOUNT_ID + CF_AI_TOKEN); shares the 10,000 neurons/day with them (~165 per judge call, ~156 per still).
# Repository variable CF_JUDGE=0 rolls back to groq -> gemini.
CF_JUDGE_MODEL = "@cf/openai/gpt-oss-120b"


def on():
    """True when the repository variable FREE_TEXT is 1."""
    return os.environ.get("FREE_TEXT", "").strip() == "1"


def gemini_key():
    """The Gemini key text calls use: the free project's key in free mode (if set), else the normal one."""
    if on() and os.environ.get("GEMINI_FREE_API_KEY", "").strip():
        return os.environ["GEMINI_FREE_API_KEY"].strip()
    return os.environ.get("GEMINI_API_KEY", "")


def gemini_model(default):
    """The Gemini text model: GEMINI_FREE_MODEL (or the free default) in free mode, else the caller's default."""
    if on() and os.environ.get("GEMINI_FREE_API_KEY", "").strip():
        return os.environ.get("GEMINI_FREE_MODEL", "").strip() or GEMINI_FREE_MODEL
    return default


def cf_judge_on():
    """True when the Cloudflare judge can run: both secrets set and CF_JUDGE is not 0."""
    return (os.environ.get("CF_JUDGE", "").strip() != "0" and bool(os.environ.get("CF_ACCOUNT_ID", "").strip())
            and bool(os.environ.get("CF_AI_TOKEN", "").strip()))


def _cloudflare(prompt, max_tokens):
    """gpt-oss-120b on Cloudflare Workers AI (OpenAI-compatible endpoint). Returns the text or None."""
    import common, json
    acct = os.environ["CF_ACCOUNT_ID"].strip()
    code, txt = common._req("https://api.cloudflare.com/client/v4/accounts/%s/ai/v1/chat/completions" % acct, "POST",
                            {"Authorization": "Bearer " + os.environ["CF_AI_TOKEN"].strip(),
                             "Content-Type": "application/json", "User-Agent": "tokyo-fleet/1.0"},
                            {"model": os.environ.get("CF_JUDGE_MODEL", "").strip() or CF_JUDGE_MODEL,
                             "messages": [{"role": "user", "content": prompt}], "temperature": 0.2,
                             "max_tokens": max(int(max_tokens), 4096), "reasoning_effort": "low"}, timeout=120)
    if code != 200 or not txt.strip():
        print("  [llm] cloudflare HTTP %s: %s" % (code, (txt or "")[:200]))   # 429 = the day's free neurons are spent
        return None
    try:
        msg = json.loads(txt)["choices"][0]["message"]
        return (msg.get("content") or "").strip() or None
    except Exception:  # noqa: BLE001
        return None


def judge(prompt, max_tokens=4096, timeout=180):
    """Free path for the Claude-only judges (factcheck, reviewer). Groq's gpt-oss-120b goes first so the judge is a
    different model from the Gemini writer (an independent check), then the same model on Cloudflare (when its
    secrets are set), then Gemini. Returns (text or None, provider, error).
    GitHub Models was the first plan but it was retired on 2026-08-09 (github.blog changelog) - it answers "OK"."""
    import common, time

    def groq():
        text = common._groq(prompt, 0.2, max_tokens)
        if not text and getattr(common, "GROQ_LAST", [0])[0] == 429:   # free cap: 8K tokens a minute - wait it out once
            print("  [llm] groq free tier busy (429) - waiting 62 s")
            time.sleep(62)
            text = common._groq(prompt, 0.2, max_tokens)
        return text

    chain = [("groq", groq)]
    if cf_judge_on():
        chain.append(("cloudflare", lambda: _cloudflare(prompt, max_tokens)))
    chain.append(("gemini", lambda: common._gemini(prompt, 0.2, max_tokens, None, min(timeout, 120))))
    for name, fn in chain:
        try:
            text = fn()
        except Exception as e:  # noqa: BLE001 - a judge never stops the run
            text = None
            print("  [llm] %s judge failed: %s" % (name, str(e)[:160]))
        if text:
            print("  [llm] provider=%s len=%d" % (name, len(text)))
            return text, name, ""
    return None, "", "free judges gave no answer (%s)" % ", ".join(n for n, _ in chain)
