#!/usr/bin/env bash
set -euo pipefail

# Tokyo 503 render engine v4.3 — generated stills for anime/games, stock footage otherwise, word-timed karaoke captions
# Required env: HOOK NARRATION SLOT_ID
# Voice (either, tried in this order):
#   GEMINI_API_KEY   -> Gemini TTS (preferred, provider-independent of Cloud TTS)
#   GOOGLE_TTS_KEY   -> Google Cloud Text-to-Speech (fallback)
# Clip source (either):
#   QUERY + PIXABAY_KEY   -> the engine picks three vertical clips
#   VID1 VID2 VID3        -> explicit clip URLs
# Optional: MUSIC, TTS_VOICE, GEMINI_TTS_MODEL, GEMINI_TTS_VOICE, IMG1..IMG3
# Captions: CALLOUT (mid-video line), CAPTION_STYLE=fill|current, CAPTION_ALIGN=off, ALIGN_MODEL
# Visuals: VISUALS=ai (three original stills from gen_visuals.py; stock footage if that fails), VISUALS_MODEL
# Motion: MOTION=hook animates generated scene 1 via animate_hook.py (FAL_KEY, MOTION_RESOLUTION, MOTION_MODEL); failure keeps the still

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SAFE_DOWNLOADER="${REPO_ROOT}/safe_download.py"
[ -r "${SAFE_DOWNLOADER}" ] || { echo "safe_download.py is missing"; exit 1; }
export SAFE_DOWNLOADER

WORK="${REPO_ROOT}/work"
rm -rf "$WORK"; mkdir -p "$WORK"
cd "$WORK"

# 2026-11-04 (the owner: «كل انمي ولا لعبه لازم تحط صوره الغلاف حقها»): the dispatcher appends |cover:<url> to VISUALS
# (agents/cover.py; the payload is at GitHub's 10-key limit). Split it off before anything else reads VISUALS.
# 2026-12-05: Gaming renders carry |promo (dispatcher, GAME_PROMO=0 rolls back) -> Oasis Falcon end card in make_subs.py.
GAME_PROMO_CARD=""
case "${VISUALS:-}" in
  *"|promo"*) GAME_PROMO_CARD=1; VISUALS="${VISUALS/|promo/}" ;;
esac
export GAME_PROMO_CARD
COVER_URL=""
case "${VISUALS:-}" in
  *"|cover:"*) COVER_URL="${VISUALS#*|cover:}"; VISUALS="${VISUALS%%|cover:*}" ;;
esac
AI_OK=0
STEAM_OK=0
case "${VISUALS:-}" in
  steam:*)
    # round 57 #1: Gaming test - three official Steam screenshots of the game instead of generated stills;
    # any failure makes generated stills as usual (VISUALS=ai below)
    echo "::group::Steam screenshots"
    if python3 "$GITHUB_WORKSPACE/steam_shots.py" "${VISUALS#steam:}" . \
         && [ -s bg1.jpg ] && [ -s bg2.jpg ] && [ -s bg3.jpg ]; then
      STEAM_OK=1; AI_OK=1
    else
      rm -f bg1.jpg bg2.jpg bg3.jpg
      echo "steam screenshots unavailable; generated stills instead"
      VISUALS=ai
    fi
    echo "::endgroup::"
    ;;
esac
if [ "${VISUALS:-}" = "ai" ]; then
  echo "::group::Generate AI visuals"
  # Anime and game topics never show the work's own footage: three original
  # stills that follow the script replace generic stock. Any failure here just
  # means the stock path below runs as usual.
  if python3 "$GITHUB_WORKSPACE/gen_visuals.py" "$NARRATION" "${QUERY:-}" . \
       && [ -s bg1.jpg ] && [ -s bg2.jpg ] && [ -s bg3.jpg ]; then
    AI_OK=1
  else
    rm -f bg1.jpg bg2.jpg bg3.jpg
    echo "ai visuals unavailable; falling back to stock footage"
  fi
  echo "::endgroup::"
fi

# Observability: ai (generated stills), stock-fallback (ai requested but failed), stock (not requested).
VISUALS_MODE="stock"
if [ "${VISUALS:-}" = "ai" ]; then VISUALS_MODE="stock-fallback"; [ "$AI_OK" = "1" ] && VISUALS_MODE="ai"; fi
if [ "$STEAM_OK" = "1" ]; then VISUALS_MODE="steam"; fi   # round 57 #1
echo "visuals_mode=${VISUALS_MODE}"
[ -n "${GITHUB_OUTPUT:-}" ] && echo "visuals_mode=${VISUALS_MODE}" >> "$GITHUB_OUTPUT"

# 2026-11-04: the cover card (cover_card.py) - any failure renders the video without it, exactly as before
COVER_OK=0
if [ -n "$COVER_URL" ]; then
  echo "::group::Cover card"
  if python3 "$GITHUB_WORKSPACE/cover_card.py" "$COVER_URL" cover.png && [ -s cover.png ]; then
    COVER_OK=1
  else
    rm -f cover.png
    echo "cover card unavailable; rendering without it"
  fi
  echo "::endgroup::"
fi
echo "cover=${COVER_OK}"

# Hook-motion experiment (MOTION=hook from the dispatcher): generated scene 1 is animated on fal.ai in the
# background while the voice and captions are made; the edit below waits for it and keeps the still on any failure.
MOTION_MODE="off"; MOTION_PID=""; MORE_PIDS=""
if [ "${MOTION:-}" = "hook" ] || [ "${MOTION:-}" = "all" ]; then
  if [ "$AI_OK" = "1" ]; then
    # round 99 #2: DepthFlow A/B on scene 1 until 2026-11-16 (animate_hook.py picks the arm from the slot id)
    MOTION_DEPTH=ab SLOT_ID="${SLOT_ID:-}" python3 "$GITHUB_WORKSPACE/animate_hook.py" bg1.jpg scenes.json hook.mp4 > motion.log 2>&1 &
    MOTION_PID=$!
    echo "hook motion requested; animating scene 1 in the background"
    if [ "${MOTION:-}" = "all" ]; then
      # round 52 #1b: Gaming scenes test - the same free camera move (ffmpeg, never fal) on scenes 2 and 3
      for i in 2 3; do
        if [ -s "bg$i.jpg" ]; then
          MOTION_ENGINE=camera python3 "$GITHUB_WORKSPACE/animate_hook.py" "bg$i.jpg" scenes.json "m$i.mp4" > "motion$i.log" 2>&1 &
          MORE_PIDS="$MORE_PIDS $!"
        fi
      done
    fi
  else
    MOTION_MODE="hook-no-stills"
  fi
fi

echo "::group::Source video clips"
if [ "$AI_OK" = "1" ]; then
  : > clips.txt
  echo "generated stills in use; stock search skipped"
else
python3 - <<'PY'
import json, os, sys, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.environ["SAFE_DOWNLOADER"]))
from safe_download import download, safe_origin

need = 3
key = os.environ.get("PIXABAY_KEY", "")
query = os.environ.get("QUERY", "").strip()
explicit = [os.environ.get(f"VID{i}", "").strip() for i in (1, 2, 3)]
explicit = [u for u in explicit if u]

print(
    "pixabay key present: "
    f"{bool(key)}; query_chars={len(query)}; explicit clips={len(explicit)}"
)


def search(term):
    params = urllib.parse.urlencode({
        "key": key, "q": term, "per_page": 60,
        "safesearch": "true", "order": "popular",
    })
    req = urllib.request.Request(
        f"https://pixabay.com/api/videos/?{params}",
        headers={"User-Agent": "tokyo-render/3"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp).get("hits", [])


def score(hit):
    """Prefer portrait clips, then taller ones, then longer ones."""
    best = None
    for name in ("large", "medium", "small"):
        v = (hit.get("videos") or {}).get(name) or {}
        if v.get("url") and v.get("height"):
            best = v
            break
    if not best:
        return None
    w = best.get("width") or 1
    h = best.get("height") or 1
    portrait = 1 if h >= w else 0
    return (portrait, h, min(hit.get("duration", 0), 30)), best["url"]


candidates = []
if explicit:
    candidates = explicit
    print(f"using {len(candidates)} explicit clip urls")
elif key and query:
    words = query.split()
    terms = [query]
    if words:
        terms.append(words[0])
    terms.append("abstract motion")
    seen = set()
    ranked = []
    for term_index, term in enumerate(terms, start=1):
        try:
            hits = search(term)
        except urllib.error.HTTPError as exc:
            print(f"pixabay search {term_index} -> HTTP {exc.code}")
            continue
        except Exception as exc:
            print(f"pixabay search {term_index} failed ({type(exc).__name__})")
            continue
        print(f"pixabay search {term_index} -> {len(hits)} hits")
        for hit in hits:
            result = score(hit)
            if not result:
                continue
            rank, url = result
            if url in seen:
                continue
            seen.add(url)
            ranked.append((rank, url))
        if len([r for r in ranked if r[0][0] == 1]) >= need:
            break
    ranked.sort(key=lambda item: item[0], reverse=True)
    candidates = [url for _, url in ranked]
    print(f"{len(candidates)} candidate clips ranked")

saved = []
for url in candidates:
    if len(saved) >= need:
        break
    dest = f"clip{len(saved) + 1}.mp4"
    origin = safe_origin(url)
    try:
        size = download(
            url,
            dest,
            max_bytes=200 * 1024 * 1024,
            min_bytes=40000,
            timeout=180,
        )
        saved.append(dest)
        print(f"{dest} <- {origin} ({size} bytes)")
    except Exception as exc:
        print(f"download from {origin} failed ({type(exc).__name__})")

# Cycle whatever arrived so the timeline always has three slots.
if saved:
    i = 0
    while len(saved) < need:
        src = saved[i % len(saved)]
        dest = f"clip{len(saved) + 1}.mp4"
        with open(src, "rb") as a, open(dest, "wb") as b:
            b.write(a.read())
        saved.append(dest)
        i += 1

with open("clips.txt", "w") as fh:
    fh.write("\n".join(saved))
print(f"clips ready: {saved}")
PY
fi

if [ ! -s clips.txt ]; then
  [ "$AI_OK" = "1" ] || echo "no video clips available; falling back to still images"
  for i in 1 2 3; do
    var="IMG$i"; url="${!var:-}"
    if [ -n "$url" ]; then
      python3 "$SAFE_DOWNLOADER" "$url" "bg$i.jpg" \
        --max-bytes 26214400 --min-bytes 1024 --timeout 60 || true
    fi
  done
  if [ ! -s bg1.jpg ]; then
    echo "no footage and no images supplied; generating Tokyo 503 brand backgrounds"
    gen_bg() {
      ffmpeg -y -hide_banner -loglevel error -f lavfi \
        -i "gradients=s=1350x2400:c0=$2:c1=$3:type=linear:nb_colors=2:d=1" \
        -frames:v 1 "$1" 2>/dev/null \
      || ffmpeg -y -hide_banner -loglevel error -f lavfi \
        -i "color=c=$2:s=1350x2400" -frames:v 1 "$1"
    }
    gen_bg bg1.jpg 0x0E1428 0x1E3A6B
    gen_bg bg2.jpg 0x141B33 0x2A2350
    gen_bg bg3.jpg 0x0E1428 0x123A52
  fi
  [ -s bg1.jpg ] || { echo "footage, images and background generation all failed"; exit 1; }
  USE_STILLS=1
else
  USE_STILLS=0
fi
echo "::endgroup::"

echo "::group::Optional background music"
HAVE_MUSIC=0
case "${MUSIC:-}" in
  asset:*)
    # Beds pinned in the repo (assets/music, Mixkit free license): no network, no origin check.
    BED="${MUSIC#asset:}"
    if [[ "$BED" =~ ^[a-z]+$ ]] && [ -s "$GITHUB_WORKSPACE/assets/music/$BED.mp3" ]; then
      cp "$GITHUB_WORKSPACE/assets/music/$BED.mp3" music.mp3; HAVE_MUSIC=1; echo "music bed: $BED (repo asset)"
    else
      echo "unknown music bed '$BED'; no music"
    fi ;;
  "")
    echo "no music" ;;
  *)
    if python3 "$SAFE_DOWNLOADER" "$MUSIC" music.mp3 \
         --max-bytes 52428800 --min-bytes 1024 --timeout 60 \
       && [ -s music.mp3 ]; then
      HAVE_MUSIC=1; echo "music downloaded"
    else
      echo "music download failed; no music"
    fi ;;
esac
echo "::endgroup::"

echo "::group::Synthesize Arabic voice"
synth_voice() {   # round 119: a function so the voice check below can ask for one more take
python3 - "$NARRATION" <<'PY'
import json, os, sys, base64, time, subprocess, urllib.request, urllib.error

text = sys.argv[1]
gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
# 2026-11-26 (the owner: free render voice): FREE_TTS=1 reads the voice with the same model on the no-billing key
# (GEMINI_FREE_API_KEY); a refusal of that key (quota 429 or 403) moves this take to the paid key once, so a render never stops.
# addons-test freetts: 6 of 6 takes answered on the free key. Unset FREE_TTS = exactly as before.
paid_key = gemini_key
FREE_KEY = [""]
if os.environ.get("FREE_TTS", "").strip() == "1" and os.environ.get("GEMINI_FREE_API_KEY", "").strip():
    gemini_key = FREE_KEY[0] = os.environ["GEMINI_FREE_API_KEY"].strip()
    print("gemini tts: free key (FREE_TTS=1)")
google_key = os.environ.get("GOOGLE_TTS_KEY", "").strip()
TTS_USED = [""]   # round 86 #3: the Gemini TTS model that actually spoke (the 3.8 fallback is visible here)


def gemini_tts():
    """Gemini returns raw PCM (L16) base64; convert to mp3 with ffmpeg."""
    # round 83: TTS_MODEL (one render, from the dispatch input tts_model) wins over the repo variable GEMINI_TTS_MODEL;
    # an empty value falls through to the default instead of becoming the model name
    model = os.environ.get("TTS_MODEL") or os.environ.get("GEMINI_TTS_MODEL") or "gemini-3.1-flash-tts-preview"
    # VOICE arrives per dispatch (pillar voice from n8n); the repo variable is the fallback.
    voice = os.environ.get("VOICE") or os.environ.get("GEMINI_TTS_VOICE") or "Charon"
    if not (voice.isalpha() and 2 <= len(voice) <= 24):
        voice = "Charon"
    prompt = (
        # 2026-10-17 (round 72): the casual Saudi delivery the owner picked in the voice listening test (was: a clear,
        # lively male voice in a neutral Arabic for the Gulf)
        "اقرأ النص التالي بلهجة سعودية عفوية (نجدية بيضاء) كأنك شاب سعودي يسولف مع ربعه، بحماس وإيقاع سريع "
        "مناسب لفيديو قصير، بدون أي تعليق إضافي:\n"
        + text
    )
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}
            },
        },
    }
    def _tts_call(m):
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.load(resp)

    # Round 78 (2026-10-18): Google shuts gemini-3.1-flash-tts-preview and gemini-2.5-flash-preview-tts down around
    # 22 Oct 2026. The replacement, Gemini 3.8 TTS, reads its text word for word (the Saudi direction above would be
    # spoken aloud), so it gets the bare narration plus a short delivery style in speech_metadata (Interactions API), and
    # its reply is reshaped into the generateContent form so everything below is unchanged. GEMINI_TTS_MODEL=gemini-3.8-*
    # switches to it outright; otherwise it takes over by itself the moment the preview model is gone.
    def _tts38_call(m):
        content = {"type": "text", "text": text}
        # round 83: TTS_STYLE (one render, from the dispatch input tts_style) wins, then the repo-wide GEMINI_TTS_STYLE, then
        # the voice's own style. Live probes on 3.8 Flash: with "speaking rapidly" Kore read ~30% faster than on 3.1 (the pea
        # script 11.7 s against 14.8 s); without it 15.4 s and 20.8 s against 14.8 s and 19.8 s on 3.1 (a "relaxed pace"
        # style overshot to 16.0 s and 24.4 s). Puck keeps the 3.1 pace with it (2.41 against 2.35 words a second).
        _voice_style = {"Kore": "casual and energetic, like chatting with friends"}
        style = (os.environ.get("TTS_STYLE") or os.environ.get("GEMINI_TTS_STYLE", _voice_style.get(
            voice, "casual and energetic, like chatting with friends, speaking rapidly"))).strip()
        if style:
            content["annotations"] = [{"type": "speech_metadata", "style": style}]
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            data=json.dumps({"model": m, "input": [{"type": "user_input", "content": [content]}],
                             "response_format": {"type": "audio", "mime_type": "audio/l16", "sample_rate": 24000},
                             "generation_config": {"speech_config": [{"voice": voice}]}}).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            reply = json.load(resp)
        found = []

        def _walk(n):
            if isinstance(n, dict):
                if n.get("type") == "audio" and isinstance(n.get("data"), str):
                    found.append(n)
                for v in n.values():
                    _walk(v)
            elif isinstance(n, list):
                for v in n:
                    _walk(v)
        _walk(reply)
        if not found:
            raise RuntimeError("gemini 3.8 tts: no audio in the reply")
        raw, r = base64.b64decode(found[-1]["data"]), 24000
        if raw[:4] == b"RIFF":   # a WAV despite asking for l16: keep only the frames
            import io, wave
            with wave.open(io.BytesIO(raw)) as w:
                r, raw = w.getframerate(), w.readframes(w.getnframes())
        u = reply.get("usage") or reply.get("usageMetadata") or {}

        def _num(*keys):
            for k, v in (u.items() if isinstance(u, dict) else []):
                if isinstance(v, (int, float)) and any(s in k.lower() for s in keys):
                    return int(v)
            return 0
        return {"candidates": [{"content": {"parts": [{"inlineData": {
                    "mimeType": f"audio/L16;codec=pcm;rate={r}", "data": base64.b64encode(raw).decode("ascii")}}]}}],
                "usageMetadata": {"promptTokenCount": _num("input", "prompt"),
                                  "candidatesTokenCount": _num("output", "candidate")}}

    # round 78: was gemini-2.5-flash-preview-tts (round 37 #1), which is being shut down with the 3.1 preview
    # round 81 (2026-10-19): Flash, not Lite - in the scored listening test Lite misread the Anime take (word error 0.93,
    # judged unintelligible) and ranked last; Flash 0.29 against 0.25 for the current 3.1 and second in the blind ranking
    tts_fallback = os.environ.get("GEMINI_TTS_FALLBACK") or "gemini-3.8-flash-tts"
    if model.startswith("gemini-3.8"):
        data = _tts38_call(model)
    else:
        try:
            data = _tts_call(model)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            gone = exc.code == 404 or (exc.code == 400 and any(
                w in detail.lower() for w in ("not found", "deprecat", "no longer", "not supported", "discontinu", "shut down")))
            if not gone or model == tts_fallback:
                print(f"gemini tts: {model} HTTP {exc.code} {detail[:160]}")
                raise
            print(f"gemini tts: {model} answered {exc.code} (shut down?) - reading with {tts_fallback}")
            model = tts_fallback
            data = _tts38_call(model) if model.startswith("gemini-3.8") else _tts_call(model)

    try:   # round 47 #2: what Google bills for this take; render.yml sends the sum to the ops-state bucket
        _u = data.get("usageMetadata") or {}
        with open(os.path.join(os.environ.get("GITHUB_WORKSPACE") or ".", "gemini_usage.jsonl"), "a", encoding="utf-8") as _fh:
            _fh.write(json.dumps({"kind": "tts", "model": model, "in": int(_u.get("promptTokenCount") or 0),
                                  "out": int(_u.get("candidatesTokenCount") or 0),
                                  "free": bool(FREE_KEY[0] and gemini_key == FREE_KEY[0])}) + "\n")
    except Exception:
        pass
    inline = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    pcm = base64.b64decode(inline["data"])
    rate = 24000
    for token in (inline.get("mimeType") or "").split(";"):
        token = token.strip()
        if token.startswith("rate="):
            try:
                rate = int(token.split("=", 1)[1])
            except ValueError:
                pass
    with open("voice.pcm", "wb") as fh:
        fh.write(pcm)
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "voice.pcm",
         "-c:a", "libmp3lame", "-b:a", "192k", "voice.mp3"],
        check=True,
    )
    TTS_USED[0] = model   # round 86 #3
    print(f"gemini tts ok: model={model} rate={rate} pcm={len(pcm)} bytes")
    return os.path.getsize("voice.mp3")


def google_tts(voice):
    body = {
        "input": {"text": text},
        "voice": {"languageCode": "ar-XA", "name": voice},
        "audioConfig": {
            "audioEncoding": "MP3", "speakingRate": 1.02, "pitch": -1.0,
            "effectsProfileId": ["headphone-class-device"],
        },
    }
    req = urllib.request.Request(
        "https://texttospeech.googleapis.com/v1/text:synthesize",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": google_key,
        },
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        audio = base64.b64decode(json.load(resp)["audioContent"])
    with open("voice.mp3", "wb") as fh:
        fh.write(audio)
    print("google cloud tts synthesis succeeded")
    return len(audio)


size = 0
used = ""

# Optional Edge voice for A/B tests: VOICE=edge-ar-SA-HamedNeural (Saudi accent).
# Off unless the dispatcher sends an edge- voice. Any failure falls through to Gemini unchanged.
edge_voice = os.environ.get("VOICE", "").strip()
if edge_voice.startswith("edge-"):
    import re
    edge_name = edge_voice[5:]
    if re.fullmatch(r"ar-[A-Z]{2}-[A-Za-z]{2,30}Neural", edge_name):
        try:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                 "--break-system-packages", "edge-tts==7.3.1"],
                check=True, timeout=240, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                [sys.executable, "-m", "edge_tts", "--voice", edge_name, "--text", text,
                 "--write-media", "voice.mp3"],
                check=True, timeout=240, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if os.path.exists("voice.mp3") and os.path.getsize("voice.mp3") > 1000:
                size = os.path.getsize("voice.mp3")
                print(f"edge tts ok: voice={edge_name}")
                used = "edge:" + edge_name
        except Exception as exc:
            print(f"edge tts failed ({type(exc).__name__}); falling back to gemini")
    else:
        print("edge voice name rejected; falling back to gemini")

if gemini_key and not size:
    for attempt in range(3):
        try:
            size = gemini_tts()
            _gv = os.environ.get("VOICE") or os.environ.get("GEMINI_TTS_VOICE") or "Charon"
            used = "gemini:" + (_gv if (_gv.isalpha() and 2 <= len(_gv) <= 24) else "Charon")
            break
        except urllib.error.HTTPError as exc:
            print(f"gemini attempt {attempt+1}: HTTP {exc.code}")
            if FREE_KEY[0] and gemini_key == FREE_KEY[0] and exc.code in (402, 403, 429) and paid_key:   # 2026-11-29: 402 = the free project prepay credit is spent
                print("gemini tts: free key refused - this take moves to the paid key")
                gemini_key = paid_key
                continue
            if exc.code < 500 and exc.code != 429:
                break
            time.sleep(2 * (attempt + 1))
        except Exception as exc:
            print(f"gemini attempt {attempt+1}: {type(exc).__name__}")
            time.sleep(2 * (attempt + 1))
else:
    print("GEMINI_API_KEY not present in env; skipping gemini tts")

if not size and google_key:
    print("falling back to google cloud tts")
    voices = [os.environ.get("TTS_VOICE", "ar-XA-Wavenet-B"), "ar-XA-Wavenet-C", "ar-XA-Standard-B"]
    for voice in voices:
        for attempt in range(3):
            try:
                size = google_tts(voice)
                used = "google:" + voice
                break
            except urllib.error.HTTPError as exc:
                print(f"{voice} attempt {attempt+1}: HTTP {exc.code}")
                if exc.code < 500:
                    break
                time.sleep(2 * (attempt + 1))
            except Exception as exc:
                print(f"{voice} attempt {attempt+1}: {type(exc).__name__}")
                time.sleep(2 * (attempt + 1))
        if size:
            break
elif not size:
    print("GOOGLE_TTS_KEY not present in env; no fallback available")

# Round 39 #4: the same ~50 words come out anywhere from 23 to 28.6 s on the Gemini voices (the pauses change from take
# to take), so a long voice cannot be caught from the text before the render. A take too long for the 6% speed-up
# further down to bring back to 24 s gets one more take, and the shorter of the two is kept. Gemini only - Edge reads
# the same text the same way every time. VOICE_RETAKE_OVER is measured before the silence trim.
def _secs(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=noprint_wrappers=1:nokey=1", path],
                             capture_output=True, text=True, timeout=30).stdout
        return float(out.strip() or 0)
    except Exception:
        return 0.0


RETAKE_OVER = float(os.environ.get("VOICE_RETAKE_OVER") or 25.3)   # round 42 #4: follows VOICE_TARGET 23.5 (x1.06 = 24.9 s + trimmed silence)
if size and used.startswith("gemini:"):
    first = _secs("voice.mp3")
    if first > RETAKE_OVER:
        os.replace("voice.mp3", "voice_take1.mp3")
        _m1 = TTS_USED[0]   # round 86 #3: the model of the take that may be kept
        try:
            gemini_tts()
            second = _secs("voice.mp3")
        except Exception as exc:
            print(f"voice retake failed ({type(exc).__name__})")
            second = 0.0
        if 0 < second < first:
            os.remove("voice_take1.mp3")
            print(f"voice retake: {first:.1f}s -> {second:.1f}s (kept the shorter take)")
        else:
            os.replace("voice_take1.mp3", "voice.mp3")
            TTS_USED[0] = _m1
            print(f"voice retake: {first:.1f}s -> {second:.1f}s (kept the first take)")
        size = os.path.getsize("voice.mp3")

# 2026-12-05 (the owner: «كلها», then «استمر»): free offline voice before SILMA. Only when every voice above gave nothing,
# Supertonic 3 (code MIT, model OpenRAIL-M, ONNX on the CPU, ~10 s a take after a ~1-2 min install) reads the narration.
# addons-test supertonic 2026-12-05: Whisper heard 84.7 / 72.5 / 88.9 % of the words (published voice 79.1 / 60.5 / 83.3).
# voice_mode records "supertonic:<voice>". Repository variable SUPERTONIC_FALLBACK=0 rolls back (SILMA comes next as before).
if not size and os.environ.get("SUPERTONIC_FALLBACK", "1") == "1":
    print("falling back to Supertonic 3 (free offline voice, CPU)")
    try:
        _ws = os.environ.get("GITHUB_WORKSPACE") or "."
        _stv = os.environ.get("SUPERTONIC_VOICE") or "M1"
        _stv = _stv if (_stv[:1] in "MF" and _stv[1:].isdigit() and len(_stv) == 2) else "M1"
        subprocess.run(["bash", os.path.join(_ws, "agents", "supertonic_setup.sh")], check=True, timeout=600)
        subprocess.run(["/tmp/st/bin/python", os.path.join(_ws, "agents", "addons_workers.py"), "supertonic", text,
                        "voice_st.wav", _stv], check=True, timeout=300)
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", "voice_st.wav",
                        "-c:a", "libmp3lame", "-b:a", "192k", "voice.mp3"], check=True, timeout=120)
        if os.path.exists("voice.mp3") and os.path.getsize("voice.mp3") > 1000:
            size = os.path.getsize("voice.mp3")
            used = "supertonic:" + _stv
            print("supertonic tts ok (fallback voice)")
    except Exception as exc:
        print(f"supertonic tts failed ({type(exc).__name__})")

# Round 101 #1 (2026-11-02, «كلها»): last-resort voice. Only when Gemini AND Google Cloud TTS both gave nothing, the
# open SILMA voice (Apache-2.0, Fusha, CPU - tested in round 99: about 8 min a take) reads the narration, so a TTS
# outage does not stop the day's videos. voice_mode records "silma:fusha" so such a video is easy to spot.
if not size and os.environ.get("SILMA_FALLBACK", "1") == "1":
    print("falling back to SILMA TTS (open Fusha voice, CPU)")
    try:
        _v, _idx = "/tmp/silma", "https://download.pytorch.org/whl/cpu"
        _q = dict(check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not os.path.exists(_v + "/bin/python"):
            subprocess.run([sys.executable, "-m", "venv", _v], timeout=60, **_q)
            subprocess.run([_v + "/bin/pip", "install", "-q", "--disable-pip-version-check", "torch==2.11.*",
                            "torchaudio==2.11.*", "--index-url", _idx], timeout=420, **_q)
            subprocess.run([_v + "/bin/pip", "install", "-q", "--no-cache-dir", "--disable-pip-version-check", "silma-tts",
                            "torch==2.11.*", "torchaudio==2.11.*", "--extra-index-url", _idx], timeout=420, **_q)
        _ws = os.environ.get("GITHUB_WORKSPACE") or "."
        subprocess.run([_v + "/bin/python", os.path.join(_ws, "agents", "addons_workers.py"), "silma", text,
                        "voice_silma.wav"], check=True, timeout=900)
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", "voice_silma.wav",
                        "-c:a", "libmp3lame", "-b:a", "192k", "voice.mp3"], timeout=120, **_q)
        if os.path.exists("voice.mp3") and os.path.getsize("voice.mp3") > 1000:
            size = os.path.getsize("voice.mp3")
            used = "silma:fusha"
            print("silma tts ok (fallback voice)")
    except Exception as exc:
        print(f"silma tts failed ({type(exc).__name__})")

if not size:
    raise SystemExit("voice synthesis failed")
print(f"voice.mp3: {size} bytes")
# Observability: the voice that actually spoke (edge fallback to gemini is visible here).
# round 86 #3: the TTS model that spoke - gemini-3.1-flash-tts-preview, or the 3.8 fallback once Google shuts it
tts_model = TTS_USED[0] if used.startswith("gemini:") else used.split(":", 1)[0]
print(f"tts_model={tts_model}")
print(f"voice_mode={used}")
if os.environ.get("GITHUB_OUTPUT"):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
        fh.write(f"voice_mode={used}\n")
        fh.write(f"tts_model={tts_model}\n")
PY
}
synth_voice

# Round 119 #1 (repository variable VOICE_RECHECK=1, off by default; needs HEARD_MIN): hear the voice back BEFORE the
# pictures are made. On 2026-11-08 slot 2026-10-31-0700-TT-G4 came out of Gemini at 14.4 s for 38 words (part of the
# text skipped), was rendered in full and only then rejected at heard_pct 35.3, losing the day's slot. Now a voice below
# HEARD_MIN gets one more take in another voice (Charon, or Puck when Charon already spoke) and the better take is kept;
# the final check on out.mp4 still decides. heard_text shows what Whisper heard, to find the cause of a bad take.
heard_of() { echo "$1" | grep -o 'heard_pct=[0-9.]*' | head -1 | cut -d= -f2; }
if [ "${VOICE_RECHECK:-}" = "1" ] && [ -n "${HEARD_MIN:-}" ] && [ "${HEARD_MIN}" != "0" ]; then
  V1=$(HEARD_MIN= HEARD_SHOW=1 python3 "$GITHUB_WORKSPACE/qa_heard.py" voice.mp3 "$NARRATION" 2>/dev/null || true)
  P1=$(heard_of "$V1")
  echo "voice check (take 1, ${VOICE:-default}): ${V1:-heard_pct=na}"
  if [ -n "$P1" ] && python3 -c "import sys; sys.exit(0 if float('$P1') < float('$HEARD_MIN') else 1)"; then
    ALT=Charon; [ "${VOICE:-}" = "Charon" ] && ALT=Puck
    cp voice.mp3 voice_take1.mp3
    if VOICE="$ALT" synth_voice; then
      V2=$(HEARD_MIN= HEARD_SHOW=1 python3 "$GITHUB_WORKSPACE/qa_heard.py" voice.mp3 "$NARRATION" 2>/dev/null || true)
      P2=$(heard_of "$V2")
      echo "voice check (take 2, $ALT): ${V2:-heard_pct=na}"
      if [ -n "$P2" ] && python3 -c "import sys; sys.exit(0 if float('$P2') > float('$P1') else 1)"; then
        echo "voice recheck: kept take 2 ($ALT) ${P1} -> ${P2}"
        [ -n "${GITHUB_OUTPUT:-}" ] && echo "voice_mode=gemini:${ALT}" >> "$GITHUB_OUTPUT"
      else
        mv voice_take1.mp3 voice.mp3; echo "voice recheck: kept take 1 (${P1} vs ${P2:-na})"
      fi
    else
      mv voice_take1.mp3 voice.mp3; echo "voice recheck: second take failed, kept take 1"
    fi
    rm -f voice_take1.mp3
  fi
fi
echo "::endgroup::"

echo "::group::Trim silence around the voice"
# Dead air before the first word costs the most valuable seconds of a short.
# Leading silence is cut to 50 ms, trailing to 250 ms; a failed trim keeps the original.
RAW_VOICE_DUR=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 voice.mp3)
if ffmpeg -y -hide_banner -loglevel error -i voice.mp3 \
     -af "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.25,areverse" \
     -c:a libmp3lame -b:a 192k voice_trim.mp3 && [ -s voice_trim.mp3 ]; then
  mv voice_trim.mp3 voice.mp3
  echo "silence trimmed: ${RAW_VOICE_DUR}s -> $(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 voice.mp3)s"
else
  echo "silence trim skipped; keeping the original voice track"
fi
echo "::endgroup::"

echo "::group::Keep the voice near 23.5 s"
# Round 37: renders past ~25 s hold worst on TikTok, and it is not the voice's fault - Charon, Fenrir and Kore all read
# ~2.2 words/s; names and pauses stretch some narrations (49 words came out at 26.7 s). Past VOICE_TARGET seconds the
# voice is sped up just enough to land on it, never more than VOICE_MAX_TEMPO (6%, about where a listener starts to
# notice; atempo keeps the pitch). Runs before the word alignment, so the captions follow the faster voice. Any failure
# keeps the original track.
VOICE_TARGET="${VOICE_TARGET:-23.5}"   # round 42 #4: was 24.0 - Anime/Gardening renders averaged 24.9/25.5 s
VOICE_MAX_TEMPO="${VOICE_MAX_TEMPO:-1.06}"
PRE_DUR=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 voice.mp3 || echo 0)
TEMPO=$(python3 -c "d=float('${PRE_DUR:-0}' or 0); t=float('$VOICE_TARGET'); m=float('$VOICE_MAX_TEMPO'); print(round(min(m, d / t), 3) if d > t else 1.0)" 2>/dev/null || echo 1.0)
if [ "$TEMPO" != "1.0" ] && ffmpeg -y -hide_banner -loglevel error -i voice.mp3 -af "atempo=${TEMPO}" -c:a libmp3lame -b:a 192k voice_fast.mp3 && [ -s voice_fast.mp3 ]; then
  mv voice_fast.mp3 voice.mp3
  echo "voice sped up x${TEMPO}: ${PRE_DUR}s -> $(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 voice.mp3)s"
else
  echo "voice tempo unchanged (${PRE_DUR}s, target ${VOICE_TARGET}s)"
fi
echo "::endgroup::"

VOICE_DUR=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 voice.mp3)
DUR=$(python3 -c "print(round(float('$VOICE_DUR') + 0.9, 2))")
XF=0.7
D=$(python3 -c "print(round(($DUR + 2*$XF)/3, 3))")
OFF1=$(python3 -c "print(round($D - $XF, 3))")
OFF2=$(python3 -c "print(round(2*$D - 2*$XF, 3))")
AFO=$(python3 -c "print(round($DUR - 0.6, 3))")
VFO=$(python3 -c "print(round($DUR - 0.5, 3))")
FRAMES=$(python3 -c "print(int(round($D*30)))")
echo "voice=${VOICE_DUR}s total=${DUR}s per-clip=${D}s stills=${USE_STILLS}"

echo "::group::Align words to voice"
# Word-level timings for karaoke captions. Any failure falls back to the
# weighted timing inside make_subs.py, so this step can never block a render.
WORDS_FILE=""
if [ "${CAPTION_ALIGN:-}" = "off" ]; then
  echo "caption alignment disabled by CAPTION_ALIGN=off"
elif python3 "$GITHUB_WORKSPACE/align_words.py" voice.mp3 "$NARRATION" words.json \
     && [ -s words.json ]; then
  WORDS_FILE="words.json"
else
  echo "alignment unavailable; captions fall back to weighted timing"
fi
echo "::endgroup::"

python3 "$GITHUB_WORKSPACE/make_subs.py" "$NARRATION" "$HOOK" "$DUR" subs.ass $WORDS_FILE
echo "subtitle track ready: $(wc -c < subs.ass) bytes"
CAPTION_MODE="weighted"
[ -n "$WORDS_FILE" ] && CAPTION_MODE="karaoke-${CAPTION_STYLE:-fill}"
echo "caption_mode=${CAPTION_MODE}"
[ -n "${GITHUB_OUTPUT:-}" ] && echo "caption_mode=${CAPTION_MODE}" >> "$GITHUB_OUTPUT"

FIT="scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1,format=yuv420p"

if [ -n "$MOTION_PID" ]; then
  echo "::group::Hook motion (fal.ai)"
  if wait "$MOTION_PID" && [ -s hook.mp4 ]; then
    MOTION_MODE="hook"
    if [ "${MOTION:-}" = "all" ]; then   # round 52 #1b
      ALL_OK=1
      for p in $MORE_PIDS; do wait "$p" || ALL_OK=0; done
      { [ -s m2.mp4 ] && [ -s m3.mp4 ]; } || ALL_OK=0
      if [ "$ALL_OK" = "1" ]; then MOTION_MODE="all"; else MOTION_MODE="all-partial"; echo "scenes 2-3 motion unavailable; they stay stills"; fi
      cat motion2.log motion3.log 2>/dev/null || true
    fi
  else
    rm -f hook.mp4
    MOTION_MODE="hook-fallback"
    echo "hook motion unavailable; scene 1 stays a still"
  fi
  cat motion.log 2>/dev/null || true
  echo "::endgroup::"
fi
# round 99 #2: scene 1 made by DepthFlow is marked in motion_mode (e.g. all+depth) so hold3 can be read by arm
if [ -s hook.mp4 ] && [ "$(cat hook.mp4.engine 2>/dev/null)" = "depthflow" ]; then MOTION_MODE="${MOTION_MODE}+depth"; fi
# weekly #18: the animated-hook arm (make_subs.py leaves subs.ass.hookpop) is marked in motion_mode the same way
if [ -f subs.ass.hookpop ]; then MOTION_MODE="${MOTION_MODE}+hookpop"; fi
echo "motion_mode=${MOTION_MODE}"
[ -n "${GITHUB_OUTPUT:-}" ] && echo "motion_mode=${MOTION_MODE}" >> "$GITHUB_OUTPUT"

if [ "$USE_STILLS" = "1" ]; then
  for i in 1 2 3; do [ -s "bg$i.jpg" ] || cp bg1.jpg "bg$i.jpg"; done
  INPUTS=(-loop 1 -t "$D" -i bg1.jpg -loop 1 -t "$D" -i bg2.jpg -loop 1 -t "$D" -i bg3.jpg)
  PAN="x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30"
  PREP="scale=1350:2400:force_original_aspect_ratio=increase,crop=1350:2400"
  SRC="[0:v]${PREP},zoompan=z='min(zoom+0.0009,1.18)':d=${FRAMES}:${PAN},setsar=1,format=yuv420p[v0];[1:v]${PREP},zoompan=z='if(lte(zoom,1.0),1.18,max(1.001,zoom-0.0009))':d=${FRAMES}:${PAN},setsar=1,format=yuv420p[v1];[2:v]${PREP},zoompan=z='min(zoom+0.0009,1.18)':d=${FRAMES}:${PAN},setsar=1,format=yuv420p[v2];"
  if [ "${PUNCH_CUTS:-0}" = "1" ]; then
    # Round 109 #3 (repository variable PUNCH_CUTS=1, off by default): a punch-in cut every 1.4 s inside each still,
    # the first at 0.9 s, so a 6-7 s scene reads as 4-5 shots (measured target for reels: shots 1.1-1.4 s, first cut
    # under 1 s). The slow push stays underneath; zoom is non-recursive here so the punch does not accumulate.
    PUNCH="+0.20*mod(floor((on+15)/42),2)"
    SRC="[0:v]${PREP},zoompan=z='min(1+0.0009*on,1.18)${PUNCH}':d=${FRAMES}:${PAN},setsar=1,format=yuv420p[v0];[1:v]${PREP},zoompan=z='max(1.18-0.0009*on,1.001)${PUNCH}':d=${FRAMES}:${PAN},setsar=1,format=yuv420p[v1];[2:v]${PREP},zoompan=z='min(1+0.0009*on,1.18)${PUNCH}':d=${FRAMES}:${PAN},setsar=1,format=yuv420p[v2];"
  fi
  if [ "$MOTION_MODE" = "hook" ] || [ "$MOTION_MODE" = "all-partial" ]; then
    # Motion arm: scene 1 is the animated loop from animate_hook.py; scenes 2-3 stay stills.
    INPUTS=(-stream_loop -1 -t "$D" -i hook.mp4 "${INPUTS[@]:6}")
    SRC="[0:v]fps=30,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,format=yuv420p[v0];${SRC#*\[v0\];}"
  fi
  if [ "$MOTION_MODE" = "all" ]; then
    # round 52 #1b: all three scenes are camera loops from animate_hook.py
    INPUTS=(-stream_loop -1 -t "$D" -i hook.mp4 -stream_loop -1 -t "$D" -i m2.mp4 -stream_loop -1 -t "$D" -i m3.mp4)
    MV="fps=30,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,format=yuv420p"
    SRC="[0:v]${MV}[v0];[1:v]${MV}[v1];[2:v]${MV}[v2];"
  fi
else
  INPUTS=(-ss 0.4 -stream_loop -1 -t "$D" -i clip1.mp4 \
          -ss 0.4 -stream_loop -1 -t "$D" -i clip2.mp4 \
          -ss 0.4 -stream_loop -1 -t "$D" -i clip3.mp4)
  SRC="[0:v]${FIT}[v0];[1:v]${FIT}[v1];[2:v]${FIT}[v2];"
fi

# round 113: libass's simple shaper (the 'subtitles' filter default here) draws a missing-glyph box inside every
# lam-alef ("بلا", "إلا", "ولا") with Ubuntu 24.04's Noto Sans Arabic; seen in production since at least 2026-11-04.
# HarfBuzz ("complex") shapes it correctly. Repository variable CAPTION_SHAPING=simple rolls it back.
CAPTION_SHAPING="${CAPTION_SHAPING:-complex}"
case "$CAPTION_SHAPING" in simple|complex) ;; *) echo "CAPTION_SHAPING=$CAPTION_SHAPING invalid, using complex"; CAPTION_SHAPING=complex ;; esac

# 2026-11-04: the cover card over the hook's 4.6 s (make_subs.py HOOK_SECONDS), centred between the hook text and the
# captions and under both; its input goes after the audio so [3:a]/[4:a] keep their numbers.
COVER_IN=(); COVER_LINK="[vg]"
if [ "$COVER_OK" = "1" ]; then
  CI=4; [ "$HAVE_MUSIC" = "1" ] && CI=5
  COVER_IN=(-framerate 30 -loop 1 -t 4.6 -i cover.png)
  COVER_LINK="[${CI}:v]format=rgba,fade=t=in:st=0:d=0.3:alpha=1,fade=t=out:st=4.1:d=0.5:alpha=1[cv];[vg][cv]overlay=x=(W-w)/2:y=955-h/2:eof_action=pass[vc];[vc]"
fi
# 2026-12-17: inside drawbox, 't' is the box THICKNESS (t=fill), not time, and drawbox evaluates w only once - so
# w='iw*t/DUR' never grew: on ffmpeg 6.1 (GitHub runner) it clipped to a full-width line on every frame. ffmpeg 7.1 (the
# Hugging Face fallback Space) rejects the overflowing width ("Position, size or thickness out of range") and every render
# there failed. w=iw draws the same full-width line (frames byte-identical on 6.1) and works on both.
VIDEO_CHAIN="${SRC}[v0][v1]xfade=transition=fade:duration=${XF}:offset=${OFF1}[x1];[x1][v2]xfade=transition=fade:duration=${XF}:offset=${OFF2}[x2];[x2]eq=brightness=-0.04:saturation=1.10,unsharp=5:5:0.4[vg];${COVER_LINK}ass=subs.ass:fontsdir=/usr/share/fonts/truetype:shaping=${CAPTION_SHAPING}[vs];[vs]drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:text='Tokyo 503':fontsize=38:fontcolor=0xFFD400:borderw=3:bordercolor=black@0.85:x=(w-text_w)/2:y=h-118[vw];[vw]drawbox=x=0:y=ih-10:w=iw:h=10:color=0xFFD400@0.95:t=fill[vp];[vp]fade=t=in:d=0.35,fade=t=out:st=${VFO}:d=0.5[vout]"

# Round 109 #1: the delivered file is normalised to the platforms' -14 LUFS (YouTube/TikTok; it was -16 and only the voice
# was normalised, so the music mix drifted). Repository variable RENDER_LUFS rolls it back (-16) without a code change.
RENDER_LUFS="${RENDER_LUFS:--14}"
case "$RENDER_LUFS" in -1[0-9]|-2[0-4]) ;; *) echo "RENDER_LUFS=$RENDER_LUFS out of range, using -14"; RENDER_LUFS=-14 ;; esac
if [ "$HAVE_MUSIC" = "1" ]; then
  AUDIO_IN=(-i voice.mp3 -stream_loop -1 -i music.mp3)
  AUDIO_CHAIN=";[3:a]loudnorm=I=${RENDER_LUFS}:TP=-1.5:LRA=11,afade=t=in:d=0.25,afade=t=out:st=${AFO}:d=0.6[vo];[4:a]volume=0.09,afade=t=in:d=1.2,afade=t=out:st=${AFO}:d=0.8[mu];[vo][mu]amix=inputs=2:duration=first:dropout_transition=0,loudnorm=I=${RENDER_LUFS}:TP=-1.5:LRA=11,apad,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[aout]"
else
  AUDIO_IN=(-i voice.mp3)
  AUDIO_CHAIN=";[3:a]loudnorm=I=${RENDER_LUFS}:TP=-1.5:LRA=11,afade=t=in:d=0.25,afade=t=out:st=${AFO}:d=0.6,apad,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[aout]"
fi

echo "::group::FFmpeg render"
ffmpeg -y -hide_banner -loglevel warning \
  "${INPUTS[@]}" "${AUDIO_IN[@]}" "${COVER_IN[@]}" \
  -filter_complex "${VIDEO_CHAIN}${AUDIO_CHAIN}" \
  -map "[vout]" -map "[aout]" \
  -c:v libx264 -preset veryfast -crf 21 -pix_fmt yuv420p -r 30 \
  -profile:v high -level 4.1 \
  -c:a aac -profile:a aac_low -b:a 192k -ar 44100 -ac 2 \
  -movflags +faststart -t "$DUR" \
  "$GITHUB_WORKSPACE/out.mp4"
echo "::endgroup::"

ffmpeg -y -hide_banner -loglevel error -ss 1.4 -i "$GITHUB_WORKSPACE/out.mp4" \
  -frames:v 1 -q:v 3 "$GITHUB_WORKSPACE/thumb.jpg"

ls -la "$GITHUB_WORKSPACE/out.mp4" "$GITHUB_WORKSPACE/thumb.jpg"
ffprobe -v error -show_entries format=duration,size -of default=noprint_wrappers=1 "$GITHUB_WORKSPACE/out.mp4"
# Observability: final duration in seconds, so retention can be read against length.
OUT_DUR=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "$GITHUB_WORKSPACE/out.mp4" || echo 0)
echo "duration_sec=${OUT_DUR}"
if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "duration_sec=${OUT_DUR}" >> "$GITHUB_OUTPUT"; fi
# Round 109 #2: re-transcribe the delivered file against the narration (report only unless HEARD_MIN is set).
HEARD_OUT=$(HEARD_SHOW=1 python3 "$GITHUB_WORKSPACE/qa_heard.py" "$GITHUB_WORKSPACE/out.mp4" "$NARRATION" 2>/dev/null) || HEARD_RC=$?
echo "${HEARD_OUT:-heard_pct=na}"
if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "${HEARD_OUT:-heard_pct=na}" | grep -o 'heard_pct=[0-9.na]*' | head -1 >> "$GITHUB_OUTPUT" || true; fi
if [ "${HEARD_RC:-0}" = "3" ]; then echo "render rejected: narration not heard back (see qa_heard.py)"; exit 1; fi
