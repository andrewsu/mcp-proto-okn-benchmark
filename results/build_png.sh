#!/usr/bin/env bash
# Render each cross-model figure to PNG at 2x, for venues that will not take SVG
# (manuscript submission, Word, PowerPoint). The SVGs remain the source of truth;
# these are derived and can always be rebuilt.
#
# Headless Chrome is used because it is the one SVG renderer present on this
# machine, and it is the same engine the figures were designed against — so what
# lands in the PNG is what a reader sees in the browser.
#
#   ./results/build_png.sh
set -euo pipefail
cd "$(dirname "$0")"

CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
[ -x "$CHROME" ] || { echo "Chrome not found at: $CHROME" >&2; exit 1; }
SCALE=${SCALE:-2}

for svg in *-by-model.svg; do
  png="${svg%.svg}.png"
  h=$(sed -n 's/.*viewBox="0 0 1000 \([0-9]*\)".*/\1/p' "$svg" | head -1)
  [ -n "$h" ] || { echo "no viewBox height in $svg" >&2; exit 1; }
  "$CHROME" --headless --disable-gpu --no-sandbox --hide-scrollbars \
    --force-device-scale-factor="$SCALE" --default-background-color=FFFFFFFF \
    --window-size="1000,$h" --screenshot="$png" "file://$PWD/$svg" >/dev/null 2>&1
  echo "  wrote results/$png  ($(sed -n 's/.*pixelWidth: //p' <(sips -g pixelWidth "$png" 2>/dev/null) | tr -d ' ')px wide)"
done
