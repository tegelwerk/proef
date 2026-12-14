#!/usr/bin/env bash
# Start the proef stack: Tiled, the stem voice server (tegelwerk/stem), the proef
# editor API and its Finch dashboard. Ctrl-C stops everything.
#
#   ./start_all.sh                 start with the settings below
#   ./start_all.sh --check         only check that everything needed is installed
#   SOME_SETTING=x ./start_all.sh  any setting below can be overridden this way
#
# Logs go to $LOG_DIR, one file per service.

# ============================== settings =====================================

# Python environment holding stemwerk, proefwerk and tiled ("" = the active one,
# else this repo's .venv if it exists)
VENV="${VENV:-}"

# --- Tiled (stem sessions, audio, transcripts, links; proef's edit trail) ---
TILED_ENABLED="${TILED_ENABLED:-1}"                    # 0 = stem keeps everything in memory instead
TILED_HOST="${TILED_HOST:-127.0.0.1}"
TILED_PORT="${TILED_PORT:-8000}"
TILED_DATA="${TILED_DATA:-$HOME/stem-data/tiled}"    # catalog.db and array data live here
TILED_API_KEY="${TILED_API_KEY:-}"                     # "" = generate once, kept in $TILED_DATA/.api_key

# --- stem voice server ---
STEM_HOST="${STEM_HOST:-127.0.0.1}"
STEM_PORT="${STEM_PORT:-8443}"
STEM_TRANSCRIBER="${STEM_TRANSCRIBER:-mlx-whisper}"   # mlx-whisper (Mac), faster-whisper (Linux/CUDA), mock
STEM_MODEL="${STEM_MODEL:-}"                          # Whisper model ("" = the backend's default)
STEM_MOCK="${STEM_MOCK:-0}"                           # 1 = mock speech (type it under Settings > Mock speech)
STEM_TOKENS="${STEM_TOKENS:-dev:dev-user}"            # bearer tokens, "token:user" comma-separated

# --- Editor (proef) ---
EDITOR_HOST="${EDITOR_HOST:-127.0.0.1}"
EDITOR_PORT="${EDITOR_PORT:-8020}"
EDITOR_PROJECTS="${EDITOR_PROJECTS:-$HOME/proef-projects}"
EDITOR_ROUTER="${EDITOR_ROUTER:-router.cborg.yaml}"   # LiteLLM router YAML, or "mock"
                                                  # router.cborg-free.yaml: CBorg's lab-hosted models only
EDITOR_TOKEN="${EDITOR_TOKEN:-}"                             # "" = no token (fine on localhost)

# --- Dashboard (Finch app, Vite) ---
DASH_HOST="${DASH_HOST:-127.0.0.1}"
DASH_PORT="${DASH_PORT:-5180}"
OPEN_BROWSER="${OPEN_BROWSER:-1}"

# --- Model keys (read from the environment or from a file; never stored by this script) ---
CBORG_KEY_FILE="${CBORG_KEY_FILE:-$HOME/.cborg_api_key}"   # used if CBORG_API_KEY is not set

# --- Logs ---
LOG_DIR="${LOG_DIR:-$HOME/stem-data/logs}"

# =============================================================================

set -u
REPO="$(cd "$(dirname "$0")" && pwd)"
cd "$REPO"
PIDS=""
CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

say()  { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*"; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# ---- environment ---------------------------------------------------------------
if [ -n "$VENV" ]; then
  [ -f "$VENV/bin/activate" ] || die "VENV=$VENV has no bin/activate"
  # shellcheck disable=SC1091
  . "$VENV/bin/activate"
elif [ -z "${VIRTUAL_ENV:-}" ] && [ -z "${CONDA_PREFIX:-}" ] && [ -f "$REPO/.venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  . "$REPO/.venv/bin/activate"
fi

missing=""
for cmd in stem proef npm curl; do command -v "$cmd" >/dev/null 2>&1 || missing="$missing $cmd"; done
[ "$TILED_ENABLED" = "1" ] && { command -v tiled >/dev/null 2>&1 || missing="$missing tiled"; }
[ -n "$missing" ] && die "not found:$missing. Activate the environment proef is installed in (pip install -e \".[mac]\", or \".[linux]\"; stem comes with it) or set VENV."
[ -d "$REPO/dashboard/node_modules" ] || die "dashboard packages missing: (cd dashboard && npm install)"
# stem's browser clients: STEM_CLIENTS, else a stem checkout next to this repo, else the installed package
if [ -z "${STEM_CLIENTS:-}" ]; then
  STEM_CLIENTS="$REPO/../stem/clients/js"
  [ -f "$STEM_CLIENTS/recorder.js" ] || STEM_CLIENTS="$(python -c 'import pathlib, tegel_stem; print(pathlib.Path(tegel_stem.__file__).parent / "static/clients/js")' 2>/dev/null)"
fi
[ -f "$STEM_CLIENTS/recorder.js" ] || die "stem's browser clients not found (${STEM_CLIENTS:-none}): pip install -e \".[mac]\" (or clone tegelwerk/stem next to this repo), or set STEM_CLIENTS"

if [ "$EDITOR_ROUTER" != "mock" ]; then
  [ -f "$EDITOR_ROUTER" ] || die "router file not found: $EDITOR_ROUTER (set EDITOR_ROUTER, or EDITOR_ROUTER=mock)"
  if grep -q "CBORG_API_KEY" "$EDITOR_ROUTER" && [ -z "${CBORG_API_KEY:-}" ]; then
    if [ -f "$CBORG_KEY_FILE" ]; then
      CBORG_API_KEY="$(tr -d '[:space:]' < "$CBORG_KEY_FILE")"
      export CBORG_API_KEY
    else
      die "the router uses CBORG_API_KEY: export it, or put the key in $CBORG_KEY_FILE (chmod 600)"
    fi
  fi
  python -c "import litellm" 2>/dev/null || die "litellm is not installed: pip install \"litellm>=1.40,<1.96\""
fi

say "Checking tools"
proef check ${EDITOR_ROUTER:+--router "$EDITOR_ROUTER"} | sed 's/^/  /' || warn "  (proef check reported a problem; see above)"
if [ "$STEM_MOCK" != "1" ]; then  # the speech backend, before anything starts
  case "$STEM_TRANSCRIBER" in
    mlx-whisper) mod=mlx_whisper extra=mac ;;
    faster-whisper) mod=faster_whisper extra=linux ;;
    *) mod="" ;;
  esac
  if [ -n "$mod" ]; then
    if python -c "import $mod" 2>/dev/null; then
      echo "    speech    $STEM_TRANSCRIBER"
    else
      die "speech backend $STEM_TRANSCRIBER is not installed in this environment: pip install -e \".[$extra]\" (or STEM_MOCK=1 ./start_all.sh to type remarks instead)"
    fi
  fi
fi
[ "$CHECK_ONLY" = "1" ] && { say "Check done."; exit 0; }

# ---- helpers ----------------------------------------------------------------------
port_busy() { (exec 3<>"/dev/tcp/$1/$2") 2>/dev/null; }

kill_tree() {  # signal, pid: the process and all its descendants, children first
  local child
  for child in $(pgrep -P "$2" 2>/dev/null); do kill_tree "$1" "$child"; done
  kill "-$1" "$2" 2>/dev/null
}

stop_all() {
  trap - INT TERM EXIT
  [ -z "$PIDS" ] && exit 0
  echo
  say "Stopping"
  for pid in $PIDS; do kill_tree TERM "$pid"; done
  sleep 2
  for pid in $PIDS; do kill_tree KILL "$pid"; done
  exit 0
}
trap stop_all INT TERM EXIT

start() {  # name, log file, command...
  local name="$1" log="$2"
  shift 2
  "$@" >"$log" 2>&1 &
  PIDS="$PIDS $!"
  echo "  $name: pid $! (log: $log)"
}

wait_for() {  # name, url, seconds, log: until the url answers; fail fast if the service exits
  local i pid
  pid="${PIDS##* }"   # the service started last
  printf '  waiting for %s ' "$1"
  for i in $(seq 1 "$3"); do
    if curl -s -o /dev/null --max-time 2 "$2"; then echo " up (${i}s)"; return 0; fi
    if ! kill -0 "$pid" 2>/dev/null; then
      echo
      warn "$1 exited during start-up; last lines of $4:"
      tail -25 "$4" >&2
      exit 1
    fi
    [ $((i % 10)) -eq 0 ] && printf '%ss ' "$i" || printf '.'
    sleep 1
  done
  echo
  warn "$1 did not answer at $2 within $3 s; last lines of $4:"
  tail -25 "$4" >&2
  exit 1
}

for p in "$TILED_ENABLED:$TILED_HOST:$TILED_PORT:Tiled" "1:$STEM_HOST:$STEM_PORT:stem" \
         "1:$EDITOR_HOST:$EDITOR_PORT:editor" "1:$DASH_HOST:$DASH_PORT:dashboard"; do
  IFS=: read -r on host port name <<EOF
$p
EOF
  [ "$on" = "1" ] && port_busy "$host" "$port" && die "port $port ($name) is already in use; stop that process or change the port at the top of $0"
done

mkdir -p "$LOG_DIR"

# ---- Tiled --------------------------------------------------------------------------
say "Starting services"
STEM_STORE_ARGS="--memory"
if [ "$TILED_ENABLED" = "1" ]; then
  mkdir -p "$TILED_DATA/data"
  if [ -z "$TILED_API_KEY" ]; then
    if [ -f "$TILED_DATA/.api_key" ]; then
      TILED_API_KEY="$(cat "$TILED_DATA/.api_key")"
    else
      TILED_API_KEY="$(LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 32)"
      (umask 077 && printf '%s' "$TILED_API_KEY" > "$TILED_DATA/.api_key")
    fi
  fi
  python - <<'PY' || die "Tiled is too old for the installed FastAPI: pip install -U \"tiled[server]>=0.2.23\""
import importlib.metadata as m
v = tuple(int(x) for x in m.version("tiled").split(".")[:3] if x.isdigit())
raise SystemExit(0 if v >= (0, 2, 23) else 1)
PY
  INIT=""
  [ -f "$TILED_DATA/catalog.db" ] || INIT="--init"
  start "Tiled    " "$LOG_DIR/tiled.log" tiled serve catalog "$TILED_DATA/catalog.db" $INIT \
    --write "$TILED_DATA/data" --api-key "$TILED_API_KEY" --host "$TILED_HOST" --port "$TILED_PORT"
  wait_for Tiled "http://$TILED_HOST:$TILED_PORT/api/v1/" 60 "$LOG_DIR/tiled.log"
  STEM_STORE_ARGS="--tiled-uri http://$TILED_HOST:$TILED_PORT --tiled-api-key $TILED_API_KEY"
fi

# ---- stem -----------------------------------------------------------------------
STEM_ARGS="--host $STEM_HOST --port $STEM_PORT $STEM_STORE_ARGS"
if [ "$STEM_MOCK" = "1" ]; then
  STEM_ARGS="$STEM_ARGS --mock"
else
  STEM_ARGS="$STEM_ARGS --transcriber $STEM_TRANSCRIBER"
  [ -n "$STEM_MODEL" ] && STEM_ARGS="$STEM_ARGS --model $STEM_MODEL"
fi
# shellcheck disable=SC2086
STEM_TOKENS="$STEM_TOKENS" start "stem   " "$LOG_DIR/stem.log" stem serve $STEM_ARGS
echo "  (stem loads the Whisper model before it answers; the first time this may include a download)"
wait_for stem "http://$STEM_HOST:$STEM_PORT/health" 600 "$LOG_DIR/stem.log"

# ---- editor API -------------------------------------------------------------------------
EDITOR_ARGS="--host $EDITOR_HOST --port $EDITOR_PORT --projects $EDITOR_PROJECTS --stem-url http://$STEM_HOST:$STEM_PORT"
[ "$EDITOR_ROUTER" != "mock" ] && EDITOR_ARGS="$EDITOR_ARGS --router $EDITOR_ROUTER"
[ -n "$EDITOR_TOKEN" ] && EDITOR_ARGS="$EDITOR_ARGS --token $EDITOR_TOKEN"
# the editor's trail (remarks, proposals, decisions, model calls) goes to the same Tiled as stem's
# transcripts; the paper itself stays in git. Passed in the environment, not on the command line.
if [ "$TILED_ENABLED" = "1" ]; then
  export PROEF_TILED_URI="http://$TILED_HOST:$TILED_PORT" PROEF_TILED_API_KEY="$TILED_API_KEY"
fi
# shellcheck disable=SC2086
start "editor   " "$LOG_DIR/editor.log" proef serve $EDITOR_ARGS
wait_for editor "http://$EDITOR_HOST:$EDITOR_PORT/health" 60 "$LOG_DIR/editor.log"

# ---- dashboard ----------------------------------------------------------------------------
(
  cd "$REPO/dashboard" && \
  PROEF_API="http://$EDITOR_HOST:$EDITOR_PORT" STEM_CLIENTS="$STEM_CLIENTS" STEM_URL="http://$STEM_HOST:$STEM_PORT" \
    exec ./node_modules/.bin/vite --host "$DASH_HOST" --port "$DASH_PORT" --strictPort
) >"$LOG_DIR/dashboard.log" 2>&1 &
PIDS="$PIDS $!"
echo "  dashboard: pid $! (log: $LOG_DIR/dashboard.log)"
wait_for dashboard "http://$DASH_HOST:$DASH_PORT/" 60 "$LOG_DIR/dashboard.log"

URL="http://$DASH_HOST:$DASH_PORT/"
echo
say "All running. Open $URL"
[ "$TILED_ENABLED" = "1" ] && echo "  Tiled     http://$TILED_HOST:$TILED_PORT  (API key in $TILED_DATA/.api_key)"
echo "  stem      http://$STEM_HOST:$STEM_PORT  ($( [ "$STEM_MOCK" = "1" ] && echo mock speech || echo "$STEM_TRANSCRIBER"))"
echo "  editor    http://$EDITOR_HOST:$EDITOR_PORT  (projects in $EDITOR_PROJECTS, models: $EDITOR_ROUTER)"
echo "  logs      $LOG_DIR"
echo "Ctrl-C stops everything."
if [ "$OPEN_BROWSER" = "1" ]; then
  if command -v open >/dev/null 2>&1; then open "$URL"; elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1; fi
fi

# Stay in the foreground; if any service dies, say which and stop the rest.
while true; do
  for pid in $PIDS; do
    if ! kill -0 "$pid" 2>/dev/null; then
      warn "a service (pid $pid) stopped; see the logs in $LOG_DIR"
      stop_all
    fi
  done
  sleep 2
done
