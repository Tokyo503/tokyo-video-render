#!/usr/bin/env bash
# ناشر مخرجات التعريب — لا يُشغّل أي نموذج ولا يتلقى مفاتيح المزوّدين.
set -euo pipefail

ARTIFACT_DIR="${1:-arabize-output}"
SLOT_ID="${SLOT_ID:-manual}"
RECORD_ID="${RECORD_ID:-}"
PILLAR="${PILLAR:-}"
AIRTABLE_BASE="${AIRTABLE_BASE:-apph9fDzXbIki9FPk}"
AIRTABLE_TABLE="${AIRTABLE_TABLE:-tblXgWRSxkVYrdMHb}"
AIRTABLE_TOKEN="${AIRTABLE_TOKEN:-}"
ENABLE_MAKE_CALLBACK="${ENABLE_MAKE_CALLBACK:-false}"
DELIVER_HOOK="${DELIVER_HOOK:-}"

sanitize_id() {
  printf '%s' "$1" \
    | sed -E 's/[^A-Za-z0-9_-]+/-/g; s/^-+|-+$//g' \
    | cut -c1-80
}

sanitize_record() {
  printf '%s' "$1" | LC_ALL=C tr -cd 'A-Za-z0-9_-' | cut -c1-120
}

sanitize_text() {
  python3 - "$1" <<'PY'
import sys

value = sys.argv[1]
value = " ".join(value.replace("::", ": :").splitlines())
value = "".join(ch for ch in value if ch.isprintable())
print(value[:160], end="")
PY
}

read_text_file() {
  python3 - "$1" "$2" <<'PY'
import sys
from pathlib import Path

path, limit = Path(sys.argv[1]), int(sys.argv[2])
value = path.read_text(encoding="utf-8", errors="replace")[:limit]
value = "".join(ch for ch in value if ch in "\n\t" or ch.isprintable())
print(value, end="")
PY
}

validate_make_hook() {
  DELIVER_HOOK="${DELIVER_HOOK}" python3 - <<'PY'
import os
import re
from urllib.parse import urlsplit

value = os.environ.get("DELIVER_HOOK", "")
try:
    parsed = urlsplit(value)
    valid = (
        not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
        and parsed.scheme == "https"
        and parsed.username is None
        and parsed.password is None
        and parsed.port in (None, 443)
        and re.fullmatch(r"hook\.[A-Za-z0-9-]+\.make\.com", parsed.hostname or "")
        and bool(parsed.path and parsed.path != "/")
        and not parsed.fragment
    )
except ValueError:
    valid = False
raise SystemExit(0 if valid else 1)
PY
}

if [ ! -d "${ARTIFACT_DIR}" ] || [ -L "${ARTIFACT_DIR}" ]; then
  echo "::error::مجلد مخرجات التعريب غير صالح"
  exit 1
fi

for artifact_file in output.mp4 subtitles.srt title.txt description.txt hashtags.txt; do
  artifact_path="${ARTIFACT_DIR}/${artifact_file}"
  if [ ! -f "${artifact_path}" ] || [ -L "${artifact_path}" ]; then
    echo "::error::مرفق تعريب غير صالح: ${artifact_file}"
    exit 1
  fi
done
for required_artifact in output.mp4 subtitles.srt; do
  if [ ! -s "${ARTIFACT_DIR}/${required_artifact}" ]; then
    echo "::error::مرفق تعريب فارغ: ${required_artifact}"
    exit 1
  fi
done

command -v gh >/dev/null || { echo "::error::GitHub CLI غير متاح"; exit 1; }
command -v jq >/dev/null || { echo "::error::jq غير متاح"; exit 1; }
command -v sha256sum >/dev/null || { echo "::error::أداة SHA-256 غير متاحة"; exit 1; }
[ -n "${GH_TOKEN:-}" ] || { echo "::error::رمز النشر غير متاح"; exit 1; }
[ -n "${GITHUB_REPOSITORY:-}" ] || { echo "::error::اسم المستودع غير متاح"; exit 1; }

SAFE_SLOT_ID=$(sanitize_id "${SLOT_ID}")
[ -n "${SAFE_SLOT_ID}" ] || SAFE_SLOT_ID="manual"
SAFE_RECORD_ID=$(sanitize_record "${RECORD_ID}")
SAFE_PILLAR=$(sanitize_text "${PILLAR}")
RUN_NUMBER=$(printf '%s' "${GITHUB_RUN_NUMBER:-manual}" | LC_ALL=C tr -cd '0-9' | cut -c1-20)
[ -n "${RUN_NUMBER}" ] || RUN_NUMBER="manual"
TAG="ar-${SAFE_SLOT_ID}-${RUN_NUMBER}"

TITLE=$(read_text_file "${ARTIFACT_DIR}/title.txt" 200)
TITLE=$(sanitize_text "${TITLE}")
[ -n "${TITLE}" ] || TITLE="تعريب ${SAFE_SLOT_ID}"

DESCRIPTION=$(read_text_file "${ARTIFACT_DIR}/description.txt" 10000)
HASHTAGS=$(read_text_file "${ARTIFACT_DIR}/hashtags.txt" 2000)
{
  printf '%s\n\n' "${DESCRIPTION}"
  printf '%s\n\n' "${HASHTAGS}"
  echo "---"
  echo "المصدر: ${SAFE_SLOT_ID}"
  echo "الترجمة العربية محروقة؛ مسار الصوت تحدده إعدادات البناء."
} > release-notes.md

VIDEO_BYTES=$(stat -c '%s' "${ARTIFACT_DIR}/output.mp4")
SRT_BYTES=$(stat -c '%s' "${ARTIFACT_DIR}/subtitles.srt")
VIDEO_DIGEST="sha256:$(sha256sum "${ARTIFACT_DIR}/output.mp4" | awk '{print $1}')"
SRT_DIGEST="sha256:$(sha256sum "${ARTIFACT_DIR}/subtitles.srt" | awk '{print $1}')"

echo "::group::نشر النتيجة"
published=0
for attempt in 1 2 3; do
  if gh release view "${TAG}" >/dev/null 2>&1; then
    gh release upload "${TAG}" \
      "${ARTIFACT_DIR}/output.mp4" \
      "${ARTIFACT_DIR}/subtitles.srt" \
      --clobber 2> gh-publish-error.txt || true
    gh release edit "${TAG}" --title "${TITLE}" --notes-file release-notes.md \
      2> gh-edit-error.txt || true
  else
    gh release create "${TAG}" \
      "${ARTIFACT_DIR}/output.mp4" \
      "${ARTIFACT_DIR}/subtitles.srt" \
      --title "${TITLE}" \
      --notes-file release-notes.md \
      2> gh-publish-error.txt || true
  fi

  verified=false
  if gh api \
    -H 'Accept: application/vnd.github+json' \
    -H 'X-GitHub-Api-Version: 2026-03-10' \
    "repos/${GITHUB_REPOSITORY}/releases/tags/${TAG}" \
    > release-check.json 2>/dev/null; then
    verified=$(jq -r \
      --arg video 'output.mp4' \
      --arg srt 'subtitles.srt' \
      --arg video_digest "${VIDEO_DIGEST}" \
      --arg srt_digest "${SRT_DIGEST}" \
      --argjson video_size "${VIDEO_BYTES}" \
      --argjson srt_size "${SRT_BYTES}" \
      '(.assets | type == "array") and
       (.assets | length == 2) and
       any(.assets[];
         .name == $video and .state == "uploaded" and .size == $video_size and
         .digest == $video_digest) and
       any(.assets[];
         .name == $srt and .state == "uploaded" and .size == $srt_size and
         .digest == $srt_digest)' \
      release-check.json 2>/dev/null || echo false)
  fi
  if [ "${verified}" = "true" ]; then
    echo "تم التحقق من مرفقات الإصدار بالاسم والحالة والحجم وبصمة SHA-256"
    published=1
    break
  fi
  echo "محاولة النشر ${attempt} لم تطابق المرفقات المتوقعة"
  sleep $((attempt * 5))
done

if [ "${published}" != "1" ]; then
  echo "::error::فشل النشر بعد ثلاث محاولات"
  exit 1
fi

URL=$(gh release view "${TAG}" --json url --jq '.url' 2>/dev/null || true)
if [ -z "${URL}" ]; then
  echo "::error::تعذّر التحقق من رابط الإصدار"
  exit 1
fi
echo "تم إنشاء إصدار التعريب"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "### تم التعريب"
    echo ""
    echo "[فتح إصدار الفيديو المعرّب](${URL})"
  } >> "${GITHUB_STEP_SUMMARY}"
fi
echo "::endgroup::"

if [ -n "${SAFE_RECORD_ID}" ]; then
  if [ -z "${AIRTABLE_TOKEN}" ]; then
    echo "::error::تحديث Airtable مطلوب لكن الرمز غير مضبوط"
    exit 1
  fi
  if [[ ! "${AIRTABLE_BASE}" =~ ^app[A-Za-z0-9]+$ ]] \
    || [[ ! "${AIRTABLE_TABLE}" =~ ^tbl[A-Za-z0-9]+$ ]]; then
    echo "::error::معرّفات Airtable غير صالحة"
    exit 1
  fi
  echo "::group::تحديث Airtable"
  jq -n \
    --arg title "$(read_text_file "${ARTIFACT_DIR}/title.txt" 1000)" \
    --arg srt "$(read_text_file "${ARTIFACT_DIR}/subtitles.srt" 200000)" \
    --arg tags "$(read_text_file "${ARTIFACT_DIR}/hashtags.txt" 5000)" \
    --arg url "${URL}" \
    '{fields:{
       fld9VxX6p2MbKRobW: $title,
       fldMbpLbJ6xIpGXvc: $srt,
       fldbjNYXiEU8ZPb3i: $tags,
       fldihyHnUZqZfuepF: $url,
       fldgTIStDeq1rxYVO: "Produced" }}' > airtable-payload.json

  if AIRTABLE_CODE=$(curl -sS --proto '=https' --tlsv1.2 \
    --connect-timeout 10 --max-time 45 \
    --retry 2 --retry-delay 2 --retry-max-time 90 \
    -o /dev/null -w '%{http_code}' -X PATCH \
    "https://api.airtable.com/v0/${AIRTABLE_BASE}/${AIRTABLE_TABLE}/${SAFE_RECORD_ID}" \
    -H "Authorization: Bearer ${AIRTABLE_TOKEN}" \
    -H "Content-Type: application/json" \
    -d @airtable-payload.json 2>/dev/null); then
    if [[ "${AIRTABLE_CODE}" =~ ^2[0-9][0-9]$ ]]; then
      echo "تم تحديث Airtable — HTTP ${AIRTABLE_CODE}"
    else
      echo "::error::رفض Airtable التحديث — HTTP ${AIRTABLE_CODE}"
      exit 1
    fi
  else
    echo "::error::تعذّر تسليم تحديث Airtable"
    exit 1
  fi
  echo "::endgroup::"
fi

echo "::group::إبلاغ Make للتسليم"
if [ "${ENABLE_MAKE_CALLBACK}" != "true" ]; then
  echo "::notice::إبلاغ Make معطل افتراضيًا"
elif [ -z "${DELIVER_HOOK}" ]; then
  echo "::error::إبلاغ Make مفعّل لكن السر غير مضبوط"
  exit 1
elif ! validate_make_hook; then
  echo "::error::رابط Make لا يطابق نطاق HTTPS الرسمي"
  exit 1
else
  EVENT_ID="arabize:${GITHUB_RUN_ID:-manual}:${GITHUB_RUN_ATTEMPT:-1}:success"
  jq -n \
    --arg event_id "${EVENT_ID}" \
    --arg tag "${TAG}" \
    --arg slot "${SAFE_SLOT_ID}" \
    --arg pillar "${SAFE_PILLAR}" \
    --arg release_url "${URL}" \
    '{ok:true,event_id:$event_id,tag:$tag,slot:$slot,pillar:$pillar,release_url:$release_url}' \
    > make-payload.json
  if MAKE_CODE=$(curl -sS --proto '=https' --tlsv1.2 \
    --connect-timeout 10 --max-time 45 \
    --retry 2 --retry-delay 2 --retry-max-time 90 \
    -o /dev/null -w '%{http_code}' \
    -X POST "${DELIVER_HOOK}" \
    -H "Content-Type: application/json" \
    -d @make-payload.json 2>/dev/null); then
    if [[ "${MAKE_CODE}" =~ ^2[0-9][0-9]$ ]]; then
      echo "تم إبلاغ Make — HTTP ${MAKE_CODE}"
    else
      echo "::error::رفض Make الإبلاغ — HTTP ${MAKE_CODE}"
      exit 1
    fi
  else
    echo "::error::تعذّر تسليم إبلاغ Make"
    exit 1
  fi
fi
echo "::endgroup::"

echo "اكتمل نشر التعريب بنجاح"
