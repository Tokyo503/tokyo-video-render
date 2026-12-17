#!/usr/bin/env python3
"""Generate three original vertical stills for a short from its narration.

Usage: gen_visuals.py "narration text" "style hint" out_dir

Why: for anime and game topics the channel never shows the work's own footage.
Instead of generic stock clips, each render gets three AI-generated scenes that
follow the script — original, stylised, inspired-by (never a copy of a
trademarked character or a frame from the work), with no text or logos.

Two Gemini calls: the text model turns the narration into three English scene
prompts (JSON), then an image model renders each one. The image model name is
discovered from ListModels unless VISUALS_MODEL is set, so a renamed or retired
model degrades to the next candidate instead of breaking the render.
Round 35 (2026-10-06, cost): the stills are drawn first by FLUX [schnell] on fal (~0.006$ each at 864x1536 against
~0.039$ for a Gemini image, FAL_KEY); Gemini's image model is the automatic fallback. VISUALS_ENGINE=gemini skips FLUX.

2026-11-27 (the owner: everything free): FREE_VISUALS (on unless "0") draws the stills first on free engines: the newest
Gemini image model on the no-billing key (GEMINI_FREE_API_KEY; addons-test freeimg drew 9 of 9 stills, look on par with
fal), then - only if CF_ACCOUNT_ID + CF_AI_TOKEN exist - FLUX.2 [klein] 4B on Cloudflare Workers AI's free tier
(Apache-2.0 weights; 10,000 neurons/day, ~156 per 864x1536 still). The fallback is per scene: a still the free engines
refuse (quota 429, error) is drawn by the old paid chain (fal FLUX, then Gemini on the paid key), so a render never loses
its stills. The scene-prompt text call also tries the free key first. FREE_VISUALS=0 is exactly as before. VISUALS_ONLY=cf|fal|gemini and
VISUALS_PROMPTS=<json file> are for addons_test.py freeimg (same prompts through one engine).

Any failure exits non-zero and writes nothing usable, so render.sh falls back to
stock footage; this script must never block a render.
"""
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.error, urllib.request

narration, hint, out_dir = sys.argv[1], sys.argv[2], sys.argv[3]
API = "https://generativelanguage.googleapis.com/v1beta"
KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()
TEXT_MODEL = os.environ.get("VISUALS_TEXT_MODEL") or "gemini-3-flash-preview"
TEXT_FALLBACK = "gemini-3.5-flash"   # round 37 #1: the second attempt moves here if the preview model answers 404
# 2026-12-17: with no paid key (the act fallback runner), a refused free key moves the scene prompts to the free
# Flash-Lite model (~500 requests/day; Flash gives ~20) on the same key instead of an empty paid key.
FREE_TEXT_MODEL = (os.environ.get("GEMINI_FREE_MODEL") or "gemini-3.5-flash-lite").strip()
IMAGE_MODEL = (os.environ.get("VISUALS_MODEL") or "").strip()
FAL_KEY = (os.environ.get("FAL_KEY") or "").strip()
FLUX = "fal:flux-schnell" if FAL_KEY and (os.environ.get("VISUALS_ENGINE") or "flux").strip().lower() != "gemini" else ""
COUNT = 3
CF_ACCOUNT = (os.environ.get("CF_ACCOUNT_ID") or "").strip()
CF_TOKEN = (os.environ.get("CF_AI_TOKEN") or "").strip()
CF_MODEL = (os.environ.get("CF_IMAGE_MODEL") or "@cf/black-forest-labs/flux-2-klein-4b").strip()
FREE_VISUALS = (os.environ.get("FREE_VISUALS") or "1").strip() != "0"
CF = "cf:" + CF_MODEL if FREE_VISUALS and CF_ACCOUNT and CF_TOKEN and re.fullmatch(r"[0-9a-f]{32}", CF_ACCOUNT) \
    and re.fullmatch(r"@cf/[a-z0-9-]+/[a-z0-9.-]+", CF_MODEL) else ""
ONLY = (os.environ.get("VISUALS_ONLY") or "").strip().lower()
SCHNELL_URL = "https://fal.run/fal-ai/flux/schnell"
# round 93 #2 (2026-10-25, approved by the owner): FLUX.3 Klein on fal (about 0.011$ at this size against ~0.006$ for schnell)
# draws the FIRST still - the scene the opening seconds sit on - for half the renders (md5 of the slot id + ':klein',
# first hex digit even) rendered KLEIN_AB[0]..KLEIN_AB[1] (Riyadh dates); the other two stills and the other half stay
# on schnell. Compare tiktok_hold3 by arm after the window. A Klein failure draws that still with schnell.
KLEIN_URL = "https://fal.run/blackforestlabs/flux-3/klein/text-to-image"
KLEIN_AB = ("2026-10-25", "2026-11-08")


def klein_arm():
    import datetime as _dt
    import hashlib
    sid = (os.environ.get("SLOT_ID") or os.environ.get("SAFE_SLOT") or "").strip()
    if not sid or not FLUX or (os.environ.get("KLEIN_AB") or "").strip().lower() == "off":
        return False
    today = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=3)).date().isoformat()
    if not KLEIN_AB[0] <= today <= KLEIN_AB[1]:
        return False
    return int(hashlib.md5((sid + ":klein").encode("utf-8")).hexdigest()[0], 16) % 2 == 0

if not narration.strip():
    raise SystemExit("empty narration")


def _log_usage(path, data):
    """Round 47 #2: every Gemini call of the render (model + usageMetadata) is appended to $GITHUB_WORKSPACE/gemini_usage.jsonl;
    render.yml sends the sum to the ops-state bucket so the balance guard counts what Google bills. Never raises."""
    try:
        u = data.get("usageMetadata") or {}
        model = path.split("/", 1)[1].split(":", 1)[0] if "/" in path else path
        rec = {"kind": "visuals", "model": model, "in": int(u.get("promptTokenCount") or 0),
               "out": int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0)}
        with open(os.path.join(os.environ.get("GITHUB_WORKSPACE") or ".", "gemini_usage.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except Exception:  # noqa: BLE001
        pass


FREE_KEY = (os.environ.get("GEMINI_FREE_API_KEY") or "").strip() if FREE_VISUALS else ""
_free_text = [bool(FREE_KEY)]
if not KEY and not FREE_KEY:   # 2026-12-17: the free key alone is enough (act fallback runner has no paid key)
    raise SystemExit("GEMINI_API_KEY and GEMINI_FREE_API_KEY missing")


def call(path, body, timeout=120, free=False, key_only=None):
    """free=True (the scene-prompt text call, 2026-11-27): the no-billing key first; any refusal of it moves this and
    later calls to the paid key, so the prompts never stop on a free quota."""
    keys = [key_only] if key_only else ([FREE_KEY] if free and _free_text[0] else []) + ([KEY] if KEY else [])
    if not keys:   # no paid key and the free one is off: never send an empty key
        raise urllib.error.HTTPError(f"{API}/{path}", 401, "no usable Gemini key", None, None)
    for key in keys:
        req = urllib.request.Request(
            f"{API}/{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": key},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as exc:
            if not key_only and key == FREE_KEY and not KEY:
                raise   # no paid key: the free key stays on; the prompt loop moves to FREE_TEXT_MODEL
            if not key_only and key == FREE_KEY and key != KEY and exc.code in (400, 402, 403, 404, 429, 500, 503):   # 2026-11-29: 402 = credit spent
                print(f"scene prompts: free key refused (HTTP {exc.code}) - paid key")
                _free_text[0] = False
                continue
            raise
        if key != FREE_KEY or key == KEY:
            _log_usage(path, data)   # the balance guard counts only what Google bills
        elif not key_only:
            print("scene prompts: free key")
        return data


def list_image_models():
    """Newest gemini image models first (VISUALS_MODEL wins when set)."""
    if IMAGE_MODEL:
        return [IMAGE_MODEL]
    req = urllib.request.Request(f"{API}/models?pageSize=200", headers={"x-goog-api-key": KEY or FREE_KEY})
    with urllib.request.urlopen(req, timeout=60) as resp:
        models = json.load(resp).get("models", [])
    found = []
    for m in models:
        name = str(m.get("name", "")).replace("models/", "")
        # round 102 #4: Nano Banana 2.1 (gemini-nano-banana-2.1, GA 2026-10-06) has no "image" in its name and goes first
        if ("image" not in name and "nano-banana" not in name) or "embedding" in name or "gemini" not in name:
            continue
        if "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        ver = re.search(r"(\d+(?:\.\d+)?)", name)
        # newest version first; flash over pro (speed); full over lite (quality); stable over preview
        rank = (99.0 if "nano-banana" in name else float(ver.group(1)) if ver else 0.0, 1 if "flash" in name else 0, 0 if "lite" in name else 1, 0 if "preview" in name else 1)
        found.append((rank, name))
    found.sort(reverse=True)
    return [n for _, n in found][:3]


# --- 1. scene prompts from the narration ---------------------------------
style = "stylised anime-inspired digital painting" if "anime" in hint.lower() else \
        "cinematic video-game concept art" if "gaming" in hint.lower() else "cinematic photographic still"
ask = (
    "You write image prompts for an automated Arabic short-form video channel. "
    f"Read the narration below and write exactly {COUNT} prompts, one per key beat, in order, "
    "for vertical 9:16 images that ILLUSTRATE the narration's mood and subject.\n"
    "Hard rules for every prompt: original artwork only — never name or depict a trademarked character, "
    "logo, franchise title, real person or a specific frame from any anime, game or film; describe an "
    "original character or scene INSPIRED by the theme instead (e.g. 'a lone swordsman in a ruined city at dusk'). "
    "No text, letters, captions, watermarks or UI in the image. "
    f"Style for all three: {style}, dramatic lighting, high detail, portrait orientation, the main subject centred "
    "and away from the top and bottom fifths of the frame (text is overlaid there). "
    "Output ONLY a JSON array of strings, no markdown.\n\n"
    f"Narration (Arabic):\n{narration.strip()}"
)
def parse_prompts(text):
    """The model is asked for a bare JSON array but sometimes wraps it (fences, a short lead-in, an object holding the
    list, objects with a "prompt" field). 2026-09-27: one gaming re-render fell back to stock on a JSONDecodeError.
    Round 39 #2: on 2026-10-07 a Gaming render went to stock after three unreadable replies (2 of 51 renders in three
    weeks). A broken array still gives every complete string in it, and a reply of plain lines is read line by line."""
    t = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text or "")
    try:
        v = json.loads(t)
    except ValueError:
        v = None
        m = re.search(r"\[.*\]", t, re.S)
        if m:
            try:
                v = json.loads(m.group(0))
            except ValueError:
                v = None
        if v is None:
            v = []
            for s in re.findall(r'"((?:[^"\\]|\\.){40,})"', t):
                try:
                    v.append(json.loads('"' + s + '"'))
                except ValueError:
                    pass
        if not v:   # plain lines - the third attempt asks for them
            v = [re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", x).strip().strip('",') for x in t.splitlines()]
            v = [x for x in v if len(x) >= 40]
        if not v:
            raise ValueError("no scene prompts in the reply")
    if isinstance(v, dict):
        v = next((x for x in v.values() if isinstance(x, list)), [])
    return [str(p.get("prompt") or p.get("text") or "" if isinstance(p, dict) else p).strip() for p in v]


t0 = time.time()
prompts, best, last_err = [], [], ""
_given = (os.environ.get("VISUALS_PROMPTS") or "").strip()
if _given:   # addons_test.py freeimg: the same scene prompts through each engine
    with open(_given, encoding="utf-8") as fh:
        best = [str(x) for x in json.load(fh) if str(x).strip()][:COUNT]
model = TEXT_MODEL
# round 39 #2: the third attempt asks for plain lines instead of JSON before the render gives up on generated stills
plain_ask = ask.replace("Output ONLY a JSON array of strings, no markdown.",
                        f"Output exactly {COUNT} lines, one prompt per line, with no numbering, quotes or markdown.")
for attempt in range(0 if _given else 3):
    text, finish = "", "?"
    try:
        plain = attempt == 2
        cfg = {"temperature": 0.6} if plain else {"temperature": 0.8, "responseMimeType": "application/json"}
        data = call(f"models/{model}:generateContent", {
            "contents": [{"role": "user", "parts": [{"text": plain_ask if plain else ask}]}],
            "generationConfig": cfg,
        }, timeout=90, free=True)
        c0 = (data.get("candidates") or [{}])[0]
        finish = str(c0.get("finishReason") or "?")
        text = "".join(p.get("text", "") for p in (c0.get("content") or {}).get("parts", []) if not p.get("thought"))
        got = [p for p in parse_prompts(text) if p]
        if len(got) > len(best):
            best = got
        if len(best) >= COUNT:
            break
        last_err = f"only {len(got)} scene prompts (finish {finish})"
    except urllib.error.HTTPError as exc:
        last_err = f"HTTP {exc.code} from {model}"
        if FREE_KEY and not KEY and model != FREE_TEXT_MODEL:
            model = FREE_TEXT_MODEL
        elif exc.code == 404 and model != TEXT_FALLBACK:
            model = TEXT_FALLBACK
    except Exception as exc:  # noqa: BLE001
        last_err = f"{type(exc).__name__} (finish {finish}, {len(text)} chars): {text[:160]!r}"
    print(f"scene prompts attempt {attempt + 1} unusable ({last_err})")
prompts = best
if 0 < len(prompts) < COUNT:
    print(f"scene prompts: {len(prompts)} usable - repeated to fill {COUNT} scenes (each still is drawn afresh)")
    prompts = (prompts * COUNT)[:COUNT]
if len(prompts) < COUNT:
    raise SystemExit(f"scene prompts unreadable ({last_err})")
if len(prompts) < COUNT:
    raise SystemExit(f"only {len(prompts)} scene prompts")
prompts = prompts[:COUNT]
try:  # the hook-motion step (animate_hook.py) reuses scene 1 as its motion description
    with open(os.path.join(out_dir, "scenes.json"), "w", encoding="utf-8") as fh:
        json.dump(prompts, fh, ensure_ascii=False)
except OSError:
    pass
print(f"scene prompts ready via {model} in {time.time() - t0:.1f}s")
for i, p in enumerate(prompts, 1):
    print(f"  scene {i}: {p[:140]}")


# --- 2. render each prompt with an image model ---------------------------
def extract_image(resp):
    for cand in resp.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"]), str(inline.get("mimeType") or inline.get("mime_type") or "")
    return None, ""


def fal_generate(prompt, url=SCHNELL_URL):
    """Round 35: one 864x1536 still from FLUX [schnell] on fal (synchronous endpoint, 4 steps, safety checker on)."""
    guard = "Original artwork, no text, no logos, no trademarked characters. " + prompt
    body = {"prompt": guard[:2000], "image_size": {"width": 864, "height": 1536}, "num_inference_steps": 4,
            "num_images": 1, "enable_safety_checker": True, "output_format": "jpeg"}
    if url == KLEIN_URL:   # round 93 #2: Klein takes no step count; the prompt goes in as written (no expansion)
        body.pop("num_inference_steps", None)
        body["enable_prompt_expansion"] = False
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Key " + FAL_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        res = json.load(resp)
    if any(res.get("has_nsfw_concepts") or []):
        raise RuntimeError("flagged by the safety checker")
    url = str(((res.get("images") or [{}])[0] or {}).get("url") or "")
    if not url.startswith("https://"):
        raise RuntimeError("no image url")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tokyo-render/4"}), timeout=60) as resp:
        raw = resp.read(20 * 1024 * 1024)
    if len(raw) < 20000:
        raise RuntimeError("image too small")
    return raw, "image/jpeg"


def cf_generate(prompt):
    """2026-11-27: one 864x1536 still from FLUX.2 [klein] 4B on Cloudflare Workers AI (free tier). The model takes
    multipart/form-data even for a bare prompt (4 fixed steps) and answers {"result": {"image": base64}}."""
    guard = "Original artwork, no text, no logos, no trademarked characters. " + prompt
    fields = {"prompt": guard[:2000], "width": "864", "height": "1536"}
    seed = os.environ.get("VISUALS_SEED", "").strip()
    if seed.isdigit():
        fields["seed"] = seed
    bnd = "----tokyo" + str(int(time.time() * 1000))
    body = b"".join(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (bnd, k, v)).encode("utf-8")
                    for k, v in fields.items()) + ("--%s--\r\n" % bnd).encode("utf-8")
    url = "https://api.cloudflare.com/client/v4/accounts/%s/ai/run/%s" % (CF_ACCOUNT, CF_MODEL)
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Authorization": "Bearer " + CF_TOKEN, "User-Agent": "tokyo-render/4",
                                          "Content-Type": "multipart/form-data; boundary=" + bnd})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            res = json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:200].decode("utf-8", "replace")
        raise RuntimeError("cloudflare HTTP %d %s" % (exc.code, detail)) from None
    img = str(((res.get("result") or {}) if isinstance(res, dict) else {}).get("image") or "")
    if not img:
        raise RuntimeError("no image (%s)" % json.dumps(res.get("errors") if isinstance(res, dict) else res)[:160])
    raw = base64.b64decode(img)
    if len(raw) < 20000:
        raise RuntimeError("image too small")
    return raw, "image/jpeg" if raw[:2] == b"\xff\xd8" else "image/png"


def generate(model, prompt):
    key = None
    if model.startswith("gfree:"):   # 2026-11-27: a Gemini image model on the no-billing key
        model, key = model[6:], FREE_KEY
    elif model.startswith("cf:"):
        return cf_generate(prompt)
    elif model.startswith("fal:"):
        return fal_generate(prompt)
    guard = ("Original artwork, no text, no logos, no trademarked characters. " + prompt)
    bodies = [
        {"contents": [{"role": "user", "parts": [{"text": guard}]}],
         "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "9:16"}}},
        {"contents": [{"role": "user", "parts": [{"text": guard + " Portrait orientation 9:16."}]}],
         "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}},
    ]
    last = "no image in response"
    for body in bodies:
        try:
            raw, mime = extract_image(call(f"models/{model}:generateContent", body, timeout=150, key_only=key))
            if raw and len(raw) > 20000:
                return raw, mime
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code}"
            if exc.code not in (400, 404):
                break
        except Exception as exc:  # noqa: BLE001
            last = type(exc).__name__
    raise RuntimeError(last)


try:
    gemini_models = list_image_models()
except Exception as exc:  # noqa: BLE001 - FLUX can still draw the stills
    print(f"gemini image models unavailable ({exc})")
    gemini_models = []
# 2026-11-27: free engines first, per scene - Gemini image models on the no-billing key (addons-test freeimg: 9 of 9 stills
# drawn by gemini-nano-banana-2.1 on 3 narrations, look on par with fal), then Cloudflare when its secrets exist.
FREE_ENGINES = ([f"gfree:{gemini_models[0]}"] if FREE_VISUALS and FREE_KEY and gemini_models else []) + ([CF] if CF else [])
models = FREE_ENGINES + ([FLUX] if FLUX else []) + (gemini_models if KEY else [])   # paid image calls need the paid key
if ONLY:   # addons_test.py freeimg: one engine only
    models = [m for m in models if m.split(":", 1)[0] == ONLY or (ONLY == "gemini" and ":" not in m)]
    FREE_ENGINES = [m for m in FREE_ENGINES if m in models]
if not models:
    raise SystemExit("no gemini image model available")
print(f"image model candidates: {models}")
KLEIN = klein_arm()   # round 93 #2
print(f"klein-ab arm: {'klein' if KLEIN else 'schnell'}")

os.makedirs(out_dir, exist_ok=True)
used = None
paid = [m for m in models if m not in FREE_ENGINES]
if FREE_ENGINES and paid:
    # Free first, per scene. Each still a free engine draws is kept; a refused one (quota 429, error) goes to the next
    # free engine, then to the old paid chain with the same prompt, so the render keeps three stills whatever happens.
    dead, drawn, free_n = set(), 0, 0
    for i, prompt in enumerate(prompts, 1):
        t1 = time.time()
        raw = None
        for eng in [e for e in FREE_ENGINES if e not in dead]:
            try:
                raw, mime = generate(eng, prompt)
                free_n += 1
                print(f"  scene {i}: {len(raw)} bytes {mime} via {eng} (free) in {time.time() - t1:.1f}s")
                break
            except Exception as exc:  # noqa: BLE001
                print(f"  scene {i}: {eng} failed ({exc}) - next engine")
                if any(x in str(exc) for x in ("429", "4006", "403")):
                    dead.add(eng)   # quota spent or key refused: skip it for the other scenes
        for model in ([] if raw else paid):
            try:
                raw, mime = generate(model, prompt)
                print(f"  scene {i}: {len(raw)} bytes {mime} via {model} (paid fallback) in {time.time() - t1:.1f}s")
                break
            except Exception as exc:  # noqa: BLE001
                print(f"  {model}: scene {i} failed ({exc})")
        if not raw:
            break
        with open(os.path.join(out_dir, f"bg{i}.jpg"), "wb") as fh:
            fh.write(raw)
        drawn += 1
    if drawn == COUNT:
        used = f"free engines {free_n}/{COUNT} ({', '.join(FREE_ENGINES)}), the rest paid"
    models = [] if used else paid   # a scene no engine could draw: the old all-or-nothing loop gets one more go
for model in models:
    if used:
        break
    ok = True
    for i, prompt in enumerate(prompts, 1):
        t1 = time.time()
        try:
            raw = None
            if i == 1 and KLEIN and model == FLUX:   # round 93 #2
                try:
                    raw, mime = fal_generate(prompt, KLEIN_URL)
                    print("  scene 1: FLUX.3 Klein (round 93 #2 arm)")
                except Exception as kexc:  # noqa: BLE001 - schnell draws it instead
                    print(f"  scene 1: Klein failed ({kexc}) - schnell instead")
                    raw = None
            if raw is None:
                raw, mime = generate(model, prompt)
        except Exception as exc:  # noqa: BLE001
            print(f"  {model}: scene {i} failed ({exc})")
            ok = False
            break
        with open(os.path.join(out_dir, f"bg{i}.jpg"), "wb") as fh:  # ffmpeg sniffs the real format
            fh.write(raw)
        print(f"  scene {i}: {len(raw)} bytes {mime} in {time.time() - t1:.1f}s")
    if ok:
        used = model
        break

if not used:
    for i in range(1, COUNT + 1):
        try:
            os.remove(os.path.join(out_dir, f"bg{i}.jpg"))
        except OSError:
            pass
    raise SystemExit("image generation failed on every candidate model")

print(f"visuals ready: {COUNT} stills via {used} in {time.time() - t0:.1f}s total")
