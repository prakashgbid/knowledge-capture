#!/usr/bin/env bash
# Launches a Chromium debug browser instance that Knowledge Capture attaches to
# over the DevTools Protocol. Copy to bin/launch-browser.sh and adjust to match
# the profile in config/chrome_profiles.yaml (port + user-data-dir + app URL).
#
# The debug instance is ISOLATED from your normal browser (its own user-data-dir),
# so signing in here does not affect your day-to-day profile.

set -euo pipefail

PORT="${PORT:-9222}"
USER_DATA_DIR="${USER_DATA_DIR:-$HOME/.knowledge-capture/browser/work-debug}"
START_URL="${START_URL:-https://teams.microsoft.com/v2/}"

# Adjust the browser binary for your OS/browser:
#   macOS Chrome:  /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
#   Linux Chrome:  google-chrome
#   Edge (macOS):  /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge
BROWSER="${BROWSER:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"

# If it's already listening on the port, just bring it forward.
if lsof -i ":$PORT" 2>/dev/null | grep -q LISTEN; then
  echo "Debug browser already running on port $PORT"
  exit 0
fi

mkdir -p "$USER_DATA_DIR"
"$BROWSER" \
  --user-data-dir="$USER_DATA_DIR" \
  --remote-debugging-port="$PORT" \
  --no-first-run \
  --no-default-browser-check \
  --disable-background-timer-throttling \
  --disable-backgrounding-occluded-windows \
  --disable-renderer-backgrounding \
  "$START_URL" >/dev/null 2>&1 &

echo "Launched debug browser on port $PORT (profile dir: $USER_DATA_DIR)"
echo "Sign in to your web apps in this window once."
