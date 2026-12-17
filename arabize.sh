#!/usr/bin/env bash
# محرك بناء التعريب — Tokyo 503
# يُستدعى من خط الأنابيب المشترك؛ النشر والتسليم في publish_arabize.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SAFE_DOWNLOADER="${REPO_ROOT}/safe_download.py"
[ -r "${SAFE_DOWNLOADER}" ] || { echo "::error::safe_download.py غير موجود"; exit 1; }

MODEL="${MODEL:-gemini-3-flash-preview}"
FALLBACK_MODEL="${FALLBACK_MODEL:-gemini-3.5-flash}"
SLOT_ID="${SLOT_ID:-manual}"
PILLAR="${PILLAR:-}"

# الأسرار تُمرَّر كلٌّ على حدة من GitHub Actions؛ لا تجمع جميع أسرار
# المستودع في متغير JSON واحد لأن ذلك يوسّع أثر أي تسريب أو سطر تشخيص.
GEMINI_API_KEY="${GEMINI_API_KEY:-}"
GOOGLE_TTS_KEY="${GOOGLE_TTS_KEY:-}"
VOICE="${VOICE:-ar-XA-Wavenet-B}"
BG_VOLUME="${BG_VOLUME:-0}"
MAX_RATE="${MAX_RATE:-1.9}"

safe_log_value() {
  printf '%s' "$1" \
    | tr '\r\n' '  ' \
    | LC_ALL=C tr -d '\000-\010\013\014\016-\037\177' \
    | sed 's/::/: :/g' \
    | cut -c1-160
}

SAFE_SLOT_ID=$(printf '%s' "${SLOT_ID}" \
  | sed -E 's/[^A-Za-z0-9._-]+/-/g; s/^-+|-+$//g' \
  | cut -c1-80)
[ -n "${SAFE_SLOT_ID}" ] || SAFE_SLOT_ID="manual"
SLOT_LOG=$(safe_log_value "${SLOT_ID}")
PILLAR_LOG=$(safe_log_value "${PILLAR:-غير مُمرَّر}")

echo "::group::تحقق من المتطلبات"
if [ -z "${GEMINI_API_KEY:-}" ]; then
  echo "::error::سر GEMINI_API_KEY غير موجود"
  exit 1
fi
if [ -z "${VIDEO_URL:-}" ]; then
  echo "::error::لم يصل video_url"
  exit 1
fi
echo "الفتحة: ${SLOT_LOG}"
echo "المحور الوارد من بوابة الهوية: ${PILLAR_LOG}"
if [ -n "${GOOGLE_TTS_KEY}" ]; then
  echo "الدبلجة: مفعّلة (الصوت ${VOICE})"
else
  echo "::warning::GOOGLE_TTS_KEY غير موجود — سيبقى الصوت الإنجليزي الأصلي"
fi
echo "::endgroup::"

echo "::group::فحص اعتماد Gemini (بلا كشف أي سر)"
echo "مفتاح Gemini موجود في البيئة: نعم"
if printf '%s' "${GEMINI_API_KEY}" | grep -qE '^AIza[0-9A-Za-z_-]{35}$'; then
  echo "الصيغة: مطابقة لمفتاح AI Studio"
else
  echo "::warning::الصيغة غير مطابقة لمفتاح AI Studio المتوقع (AIza + 35 محرفًا). القيمة المخزّنة على الأرجح ليست مفتاح API."
fi
PROBE_CODE=$(curl -sS -o gemini_probe.json -w '%{http_code}' \
  -H "X-Goog-Api-Key: ${GEMINI_API_KEY}" \
  "https://generativelanguage.googleapis.com/v1beta/models" || echo "000")
echo "فحص ListModels (يتحقق من صلاحية المفتاح نفسه): HTTP ${PROBE_CODE}"
if [ "${PROBE_CODE}" != "200" ]; then
  echo "::warning::المفتاح مرفوض حتى لأبسط استدعاء قراءة — العطل في المفتاح نفسه لا في واجهة الملفات."
else
  echo "المفتاح صالح لاستدعاء النماذج. إذن الرفض مقصور على Files API — راجع قيود المفتاح أو تفعيل الخدمة."
fi
echo "::endgroup::"

echo "::group::تثبيت الأدوات والخطوط العربية"
sudo apt-get update -qq || echo "::warning::apt-get update فشل جزئياً"
for pkg in ffmpeg jq fonts-noto-core fonts-kacst fonts-freefont-ttf; do
  sudo apt-get install -y -qq "$pkg" || echo "::warning::تعذّر تثبيت ${pkg}"
done
fc-cache -f >/dev/null 2>&1 || true
command -v ffmpeg >/dev/null || { echo "::error::ffmpeg غير متاح"; exit 1; }
command -v jq      >/dev/null || { echo "::error::jq غير متاح"; exit 1; }
echo "الخطوط العربية المتاحة:"
fc-list :lang=ar family | sort -u | head -10
echo "::endgroup::"

echo "::group::تنزيل الفيديو"
python3 "${SAFE_DOWNLOADER}" "${VIDEO_URL}" source.mp4 \
  --max-bytes 536870912 --min-bytes 40000 --timeout 900
if [ ! -s source.mp4 ]; then
  echo "::error::الملف المنزَّل فارغ"
  exit 1
fi
MIME=$(file -b --mime-type source.mp4)
echo "النوع: ${MIME} | الحجم: $(wc -c < source.mp4) بايت"
case "${MIME}" in
  video/*|application/octet-stream) : ;;
  *)
    echo "::error::المُنزَّل ليس فيديو (${MIME}). الرابط ليس تنزيلاً مباشراً أو الملف غير عام."
    exit 1
    ;;
esac
ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1 source.mp4
echo "::endgroup::"

echo "::group::رفع الفيديو إلى Gemini والاستطلاع حتى يجهز"
NUM_BYTES=$(wc -c < source.mp4)

curl -sS "https://generativelanguage.googleapis.com/upload/v1beta/files" \
  -D upload_headers.txt \
  -H "X-Goog-Api-Key: ${GEMINI_API_KEY}" \
  -H "X-Goog-Upload-Protocol: resumable" \
  -H "X-Goog-Upload-Command: start" \
  -H "X-Goog-Upload-Header-Content-Length: ${NUM_BYTES}" \
  -H "X-Goog-Upload-Header-Content-Type: video/mp4" \
  -H "Content-Type: application/json" \
  -d '{"file":{"display_name":"tokyo-source"}}' \
  -w '%{http_code}' -o upload_start.json > upload_start_code.txt || true

UPLOAD_CODE=$(cat upload_start_code.txt 2>/dev/null || echo "000")
UPLOAD_URL=$(grep -i "^x-goog-upload-url:" upload_headers.txt 2>/dev/null | tr -d '\r' | sed 's/^[^:]*: *//' || true)
if [ -z "${UPLOAD_URL}" ]; then
  echo "::error::تعذّر الحصول على رابط الرفع من Gemini — HTTP ${UPLOAD_CODE}"
  exit 1
fi

curl -sS "${UPLOAD_URL}" \
  -H "Content-Length: ${NUM_BYTES}" \
  -H "X-Goog-Upload-Offset: 0" \
  -H "X-Goog-Upload-Command: upload, finalize" \
  --data-binary "@source.mp4" > file_info.json || true

FILE_URI=$(jq -r '.file.uri // empty' file_info.json)
FILE_NAME=$(jq -r '.file.name // empty' file_info.json)
STATE=$(jq -r '.file.state // empty' file_info.json)

if [ -z "${FILE_URI}" ]; then
  FILE_ERROR_CODE=$(jq -r '.error.code // "unknown"' file_info.json 2>/dev/null || echo "unknown")
  echo "::error::فشل رفع الملف إلى Gemini — الرمز ${FILE_ERROR_CODE}"
  exit 1
fi
echo "رُفع الملف إلى Gemini | الحالة: ${STATE}"

TRIES=0
while [ "${STATE}" = "PROCESSING" ] && [ ${TRIES} -lt 60 ]; do
  sleep 5
  TRIES=$((TRIES+1))
  STATE=$(curl -sS "https://generativelanguage.googleapis.com/v1beta/${FILE_NAME}" \
    -H "X-Goog-Api-Key: ${GEMINI_API_KEY}" \
    | jq -r '.state // "UNKNOWN"' || echo "UNKNOWN")
  echo "  محاولة ${TRIES}: ${STATE}"
done

if [ "${STATE}" != "ACTIVE" ]; then
  echo "::error::الملف لم يجهز (الحالة النهائية: ${STATE})"
  exit 1
fi
echo "جاهز للتحليل"
echo "::endgroup::"

echo "::group::التفريغ والترجمة الخليجية"
PROMPT='استمع لهذا الفيديو الإنجليزي وفرّغه ثم ترجمه إلى عربية خليجية طبيعية (لهجة سعودية/خليجية محكية، وليست فصحى جامدة). اكتب ملف SRT كاملاً بالتوقيت الدقيق المطابق للصوت: رقم تسلسلي، ثم سطر التوقيت بصيغة HH:MM:SS,mmm --> HH:MM:SS,mmm، ثم النص العربي، ثم سطر فارغ. اجعل كل سطر ترجمة قصيراً (٤٠ حرفاً كحد أقصى) ليظهر مريحاً على شاشة الجوال العمودية. ثم أعطني عنواناً جذاباً لليوتيوب/تيكتوك بالعربية، ووصفاً قصيراً، وخمس هاشتاقات عربية مفصولة بمسافات. إن كان الفيديو عربياً أصلاً فأرجع srt فارغاً.'

jq -n --arg uri "${FILE_URI}" --arg prompt "${PROMPT}" '{
  contents: [{ role: "user", parts: [
    { file_data: { mime_type: "video/mp4", file_uri: $uri } },
    { text: $prompt } ] }],
  generationConfig: {
    responseMimeType: "application/json",
    responseSchema: {
      type: "OBJECT",
      properties: {
        srt:         { type: "STRING" },
        title:       { type: "STRING" },
        description: { type: "STRING" },
        hashtags:    { type: "STRING" } },
      required: ["srt","title","description","hashtags"] } } }' > request.json

call_model () {
  curl -sS "https://generativelanguage.googleapis.com/v1beta/models/$1:generateContent" \
    -H "X-Goog-Api-Key: ${GEMINI_API_KEY}" \
    -H 'Content-Type: application/json' -X POST -d @request.json
}

echo "استدعاء ${MODEL}"
call_model "${MODEL}" > response.json

if [ -n "$(jq -r '.error.code // empty' response.json)" ]; then
  echo "::warning::${MODEL} فشل؛ الانتقال إلى النموذج الاحتياطي"
  echo "التحويل إلى ${FALLBACK_MODEL}"
  call_model "${FALLBACK_MODEL}" > response.json
fi

if [ -n "$(jq -r '.error.code // empty' response.json)" ]; then
  MODEL_ERROR_CODE=$(jq -r '.error.code // "unknown"' response.json 2>/dev/null || echo "unknown")
  echo "::error::فشل النموذجان — الرمز ${MODEL_ERROR_CODE}"
  exit 1
fi

jq -r '[.candidates[0].content.parts[]?.text // empty] | join("")' response.json > payload.txt
if [ ! -s payload.txt ]; then
  echo "::error::رد Gemini فارغ"
  exit 1
fi

jq -r '.srt // ""'         payload.txt > subtitles.srt
jq -r '.title // ""'       payload.txt > title.txt
jq -r '.description // ""' payload.txt > description.txt
jq -r '.hashtags // ""'    payload.txt > hashtags.txt

if [ ! -s subtitles.srt ] || [ "$(wc -c < subtitles.srt)" -lt 20 ]; then
  echo "::error::الترجمة فارغة — قد يكون الفيديو عربياً أصلاً أو بلا كلام"
  exit 1
fi

echo "تم استخراج مخرجات التعريب: title_chars=$(wc -m < title.txt) srt_chars=$(wc -m < subtitles.srt)"
echo "::endgroup::"

echo "::group::حرق الترجمة العربية"
FONT=$(fc-match -f "%{family}" ":lang=ar" 2>/dev/null || echo "DejaVu Sans")
[ -z "${FONT}" ] && FONT="DejaVu Sans"
echo "الخط: ${FONT}"
ffmpeg -v warning -y -i source.mp4 \
  -vf "subtitles=subtitles.srt:force_style='FontName=${FONT},FontSize=15,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=3,Outline=1,Shadow=0,Alignment=2,MarginV=60'" \
  -c:v libx264 -preset medium -crf 21 -c:a copy burned.mp4
ls -lh burned.mp4
echo "::endgroup::"

cp burned.mp4 output.mp4

if [ -n "${GOOGLE_TTS_KEY}" ]; then
echo "::group::توليد الصوت العربي"

python3 - <<'PY' > segments.tsv
import re
txt = open('subtitles.srt', encoding='utf-8').read()
def ts(s):
    h, m, rest = s.strip().split(':')
    sec, ms = rest.split(',')
    return int(h)*3600 + int(m)*60 + int(sec) + int(ms)/1000
for block in re.split(r'\n\s*\n', txt.strip()):
    lines = [l for l in block.strip().split('\n') if l.strip()]
    tl = [l for l in lines if '-->' in l]
    if not tl:
        continue
    i = lines.index(tl[0])
    start, end = tl[0].split('-->')
    text = ' '.join(lines[i+1:]).replace('\t', ' ').strip()
    if not text:
        continue
    print("%.3f\t%.3f\t%s" % (ts(start), ts(end), text))
PY

echo "عدد المقاطع: $(wc -l < segments.tsv)"

synth () {
  jq -n --arg t "$1" --arg v "${VOICE}" --argjson r "$2" \
    '{input:{text:$t},
      voice:{languageCode:"ar-XA",name:$v},
      audioConfig:{audioEncoding:"MP3",speakingRate:$r,pitch:0}}' > tts_req.json
  curl -sS "https://texttospeech.googleapis.com/v1/text:synthesize" \
    -H "X-Goog-Api-Key: ${GOOGLE_TTS_KEY}" \
    -H 'Content-Type: application/json' -d @tts_req.json > tts_res.json
  AUDIO=$(jq -r '.audioContent // empty' tts_res.json)
  if [ -z "${AUDIO}" ]; then
    TTS_ERROR_CODE=$(jq -r '.error.code // "unknown"' tts_res.json 2>/dev/null || echo "unknown")
    echo "::warning::فشل توليد الصوت — الرمز ${TTS_ERROR_CODE}"
    return 1
  fi
  printf '%s' "${AUDIO}" | base64 -d > "$3"
}

N=0
INPUTS=""
FILTERS=""
MIXLIST=""
mapfile -t SEGLINES < segments.tsv
SEGCOUNT=${#SEGLINES[@]}
for ((SI=0; SI<SEGCOUNT; SI++)); do
  IFS=$'\t' read -r ST EN TX <<< "${SEGLINES[$SI]}"
  if [ -z "${TX:-}" ]; then continue; fi
  if [ $((SI+1)) -lt ${SEGCOUNT} ]; then
    IFS=$'\t' read -r NEXTST _NE _NT <<< "${SEGLINES[$((SI+1))]}"
  else
    NEXTST="${EN}"
  fi
  CAND=$((N+1))
  AVAIL=$(awk -v n="${NEXTST}" -v e="${EN}" -v s="${ST}" 'BEGIN{
    w=n-s-0.08; d=e-s;
    if(w<d) w=d;
    if(w<0.4) w=0.4;
    printf "%.3f", w}')

  synth "${TX}" 1.0 "seg_${CAND}.mp3" || continue
  DUR=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "seg_${CAND}.mp3" 2>/dev/null || echo 0)

  if [ "$(awk -v d="${DUR}" -v a="${AVAIL}" 'BEGIN{print (d>a)?1:0}')" = "1" ]; then
    RATE=$(awk -v d="${DUR}" -v a="${AVAIL}" -v m="${MAX_RATE}" 'BEGIN{r=d/a; if(r>m)r=m; if(r<1)r=1; printf "%.2f", r}')
    synth "${TX}" "${RATE}" "seg_${CAND}.mp3" || true
  fi

  if [ ! -s "seg_${CAND}.mp3" ]; then continue; fi
  N=${CAND}
  DUR2=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "seg_${N}.mp3" 2>/dev/null || echo 0)
  TEMPO=$(awk -v d="${DUR2}" -v a="${AVAIL}" 'BEGIN{
    if(a<=0||d<=0){printf "1.00"; exit}
    r=d/a; if(r<1.01)r=1; if(r>2.5)r=2.5; printf "%.2f", r}')
  DELAY=$(awk -v s="${ST}" 'BEGIN{printf "%d", s*1000}')
  INPUTS="${INPUTS} -i seg_${N}.mp3"
  if [ "$(awk -v t="${TEMPO}" 'BEGIN{print (t>1.01)?1:0}')" = "1" ]; then
    echo "  مقطع ${N}: ضبط زمني ${TEMPO}x ليطابق الحيّز"
    FILTERS="${FILTERS}[${N}:a]atempo=${TEMPO},atrim=0:${AVAIL},asetpts=PTS-STARTPTS,adelay=${DELAY}|${DELAY}[d${N}];"
  else
    FILTERS="${FILTERS}[${N}:a]atrim=0:${AVAIL},asetpts=PTS-STARTPTS,adelay=${DELAY}|${DELAY}[d${N}];"
  fi
  MIXLIST="${MIXLIST}[d${N}]"
done

if [ "${N}" -gt 0 ]; then
  echo "مقاطع صوتية مولّدة: ${N}"
  USE_BG=$(awk -v v="${BG_VOLUME}" 'BEGIN{print (v>0)?1:0}')

  if [ "${USE_BG}" = "1" ]; then
    echo "المزج: صوت عربي فوق خلفية إنجليزية بمستوى ${BG_VOLUME}"
    TOTAL=$((N+1))
    ffmpeg -v warning -y -i burned.mp4 ${INPUTS} \
      -filter_complex "[0:a]volume=${BG_VOLUME}[bg];${FILTERS}[bg]${MIXLIST}amix=inputs=${TOTAL}:normalize=0:dropout_transition=0[aout]" \
      -map 0:v -map "[aout]" \
      -c:v copy -c:a aac -b:a 160k -ar 44100 \
      dubbed.mp4
  else
    echo "المزج: صوت عربي فقط — الصوت الإنجليزي مُستبعَد تمامًا"
    if [ "${N}" -eq 1 ]; then
      MIXCHAIN="${FILTERS}${MIXLIST}anull[aout]"
    else
      MIXCHAIN="${FILTERS}${MIXLIST}amix=inputs=${N}:normalize=0:dropout_transition=0,alimiter=limit=0.95[aout]"
    fi
    ffmpeg -v warning -y -i burned.mp4 ${INPUTS} \
      -filter_complex "${MIXCHAIN}" \
      -map 0:v -map "[aout]" \
      -c:v copy -c:a aac -b:a 160k -ar 44100 -shortest \
      dubbed.mp4
  fi

  mv dubbed.mp4 output.mp4
  echo "تمت الدبلجة"
else
  echo "::warning::لم يُولَّد أي صوت — يبقى الصوت الإنجليزي"
fi
echo "::endgroup::"
fi

ls -lh output.mp4

echo "::group::التحقق من مخرجات البناء"
for output_file in output.mp4 subtitles.srt title.txt description.txt hashtags.txt; do
  if [ ! -f "${output_file}" ] || [ -L "${output_file}" ]; then
    echo "::error::مخرج بناء غير صالح: ${output_file}"
    exit 1
  fi
done
for required_output in output.mp4 subtitles.srt; do
  if [ ! -s "${required_output}" ]; then
    echo "::error::مخرج بناء فارغ: ${required_output}"
    exit 1
  fi
done
echo "مخرجات البناء الخمسة جاهزة للنقل الداخلي"
echo "::endgroup::"

echo "اكتمل بناء التعريب بنجاح"
