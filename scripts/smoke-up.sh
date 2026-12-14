#!/usr/bin/env bash
# Start `proef up` from an installed proefwerk (mock speech, mock models, throwaway
# data) and check what a browser needs: the dashboard, the API, stem behind /stem,
# and the edit trail reaching Tiled. Used by CI and by the publish workflow.
set -euo pipefail
W="$(mktemp -d)"
PORT=5199
proef up --mock-speech --no-browser --router mock --data "$W/data" --projects "$W/projects" \
  --port $PORT --tiled-port 8099 --stem-port 8499 >"$W/up.log" 2>&1 &
UP=$!
trap 'kill -INT $UP 2>/dev/null; wait $UP 2>/dev/null; rm -rf "$W"' EXIT
for _ in $(seq 1 120); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/api/health" && break; sleep 1; done
fail() { echo "smoke: $*"; echo "--- proef up:"; cat "$W/up.log"; tail -n 30 "$W"/data/logs/*.log; exit 1; }
curl -sf "http://127.0.0.1:$PORT/" | grep -q "<title>proef</title>" || fail "dashboard not served"
curl -sf -o /dev/null "http://127.0.0.1:$PORT/write" || fail "dashboard route not served"
curl -sf "http://127.0.0.1:$PORT/stem/health" | grep -q '"status":"ok"' || fail "stem not reachable through /stem"
curl -sf -X POST -H 'Content-Type: application/json' -d '{"name":"smoke","template":"article"}' \
  "http://127.0.0.1:$PORT/api/projects" >/dev/null || fail "could not create a project"
# the trail connects to Tiled in the background: give it a moment
ok=""
for _ in $(seq 1 30); do
  if curl -sf "http://127.0.0.1:$PORT/api/config" | python -c \
    "import json,sys; t=json.load(sys.stdin)['trail']; sys.exit(0 if t and t['connected'] else 1)"; then ok=1; break; fi
  sleep 1
done
[ -n "$ok" ] || fail "trail not connected to Tiled after 30 s"
echo "smoke: proef up serves the dashboard, the API and stem, and the trail reaches Tiled"
