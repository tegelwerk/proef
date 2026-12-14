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
# The trail connects to Tiled in the background (it creates its containers first): wait for it.
trail_up() { curl -sf "http://127.0.0.1:$PORT/api/config" | python -c \
  "import json,sys; t=json.load(sys.stdin)['trail']; sys.exit(0 if t and t['connected'] else 1)"; }
for _ in $(seq 1 30); do trail_up && break; sleep 1; done
trail_up || fail "trail not connected to Tiled"
# One spoken remark through /stem, the way the dashboard sends it (voice.ts and stem's
# Uploader): clock sync, an upload with a selection on a text span, and the links
# that come back on the result stream's REST twin. Needs stem's mock transcriber,
# which reads the words from the upload (no speech model installed, as in CI).
python - "http://127.0.0.1:$PORT/stem" <<'PY' || fail "voice round trip through /stem"
import json, sys, time
import httpx

base, auth = sys.argv[1], {"Authorization": "Bearer dev"}
health = httpx.get(f"{base}/health").json()
if health["transcriber"]["backend"] != "mock":
    print(f"smoke: voice round trip skipped (transcriber {health['transcriber']['backend']})")
    sys.exit(0)
sid = httpx.post(f"{base}/sessions", headers=auth,
                 json={"name": "proef: smoke", "metadata": {"app": "proef", "project": "smoke"}}).json()["session_id"]
now = lambda: time.time() * 1000
t0 = now(); c = httpx.get(f"{base}/sessions/{sid}/clock", params={"t0": t0}, headers=auth).json(); t3 = now()
offset = ((c["t1"] - t0) + (c["t2"] - t3)) / 2
press = now()
words = [{"word": w, "start_ms": 300 + 400 * k, "end_ms": 640 + 400 * k}
         for k, w in enumerate("this sentence is too long".split())]
script = {"text": "this sentence is too long", "words": words, "mock": True}
select = {"event_id": "smoke-select", "type": "select", "t_local_ms": press + 340, "client_id": "pointer",
          "payload": {"item": "p1/t:0-23", "text": "A sentence to shorten.", "page": 1}}
meta = {"client_id": "microphone", "mime": "audio/webm", "press_start_local_ms": press,
        "press_end_local_ms": press + 2500, "audio_start_local_ms": press, "clock_offset_ms": offset,
        "context": {"mock_script": json.dumps(script)},
        "events": {"client_id": "pointer", "clock_offset_ms": offset, "events": [select]},
        "trace": {"client_id": "pointer", "clock_offset_ms": offset, "samples": []}}
r = httpx.put(f"{base}/sessions/{sid}/utterances/smoke1", headers=auth,
              files={"audio": ("smoke1.webm", b"not audio", "audio/webm")}, data={"meta": json.dumps(meta)})
r.raise_for_status()
for _ in range(100):
    links = httpx.get(f"{base}/sessions/{sid}/utterances/smoke1", headers=auth).json()["links"]
    if links:
        break
    time.sleep(0.2)
got = [(x["word"], x["item"], x.get("event_type")) for x in (links[-1]["links"] if links else [])]
assert got == [("this", "p1/t:0-23", "select")], got
print("smoke: a spoken remark on a selection comes back linked to it")
PY

echo "smoke: proef up serves the dashboard, the API and stem, the trail reaches Tiled, and stem links speech to the page"
