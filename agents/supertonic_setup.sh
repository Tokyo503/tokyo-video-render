#!/usr/bin/env bash
# 2026-12-05 (the owner: «كلها» / «استمر»): install the free, offline Supertonic 3 voice (code MIT, model OpenRAIL-M) into
# /tmp/st with its model in /tmp/st-assets. Used by render.sh (last-resort voice, SUPERTONIC_FALLBACK) and by
# addons-test supertonic, so the test proves the exact install the render uses. Idempotent; ~1-2 min, ~400 MB.
# Both pins are the archived upstream's own (the repository is archived, so they never move).
set -euo pipefail
ST=${SUPERTONIC_VENV:-/tmp/st}
ASSETS=${SUPERTONIC_DIR:-/tmp/st-assets}
if [ ! -x "$ST/bin/python" ] || ! "$ST/bin/python" -c "import supertonic" 2>/dev/null; then
  python3 -m venv "$ST"
  "$ST/bin/pip" install --quiet --disable-pip-version-check huggingface_hub \
    "git+https://github.com/supertone-oss-archive/supertonic-py.git@df0f9686dac7fbbde391b759e2ee5286a3737622"
fi
if [ ! -d "$ASSETS/onnx" ] && [ -z "$(ls -A "$ASSETS" 2>/dev/null)" ]; then
  "$ST/bin/hf" download supertone-oss-archive/supertonic-3 --revision aafc6e32416a594460b32413efc49d7fe4ce6d46 \
    --local-dir "$ASSETS" >/dev/null
fi
echo "supertonic ready: $ST, model in $ASSETS"
