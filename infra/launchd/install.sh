#!/usr/bin/env bash
# Install the stack as launchd user agents: start at login, restart on crash.
#
#     ./infra/launchd/install.sh          # install and start
#     ./infra/launchd/install.sh --remove # stop and uninstall
#
# User agents (~/Library/LaunchAgents) rather than system daemons on purpose.
# A daemon runs as root before anybody logs in, which would mean running this
# stack as root and keeping a copy of the secrets somewhere root can read.
# An agent runs as you, with your environment, which is what the development
# stack already assumes.
#
# Postgres and Redis are not here. Homebrew already supervises them through
# launchd (`brew services start postgresql@15 redis`), and a second manager
# for the same process is how you get two of them.

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$REPO/.native-logs"
PREFIX="online.sendox"

# launchd gives a job almost no PATH. Everything called by name below has to
# be reachable through this one, which is why it is spelled out rather than
# inherited.
BREW="$(brew --prefix 2>/dev/null || echo /opt/homebrew)"
PATH_LINE="$HOME/.local/bin:$BREW/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# Resolved, not assumed. launchd needs absolute paths, and a plist pointing
# at a binary that moved fails by silently not starting — which looks
# exactly like the service having crashed.
need() {
  local found; found="$(command -v "$1" 2>/dev/null || true)"
  if [[ -z "$found" ]]; then
    printf 'cannot find %s on PATH; install it or fix PATH and re-run\n' "$1" >&2
    exit 1
  fi
  printf '%s' "$found"
}

UV="$(need uv)"
NODE="$(need node)"
CLOUDFLARED="$(need cloudflared)"

mkdir -p "$AGENTS" "$LOGS"

services=(api worker beat mjml chroma tunnel caffeinate reload)

if [[ "${1:-}" == "--remove" ]]; then
  for svc in "${services[@]}"; do
    label="$PREFIX.$svc"
    launchctl bootout "gui/$UID/$label" 2>/dev/null || true
    rm -f "$AGENTS/$label.plist"
    printf '  removed %s\n' "$label"
  done
  exit 0
fi

# ------------------------------------------------- taking over from hand
# Anything already started by hand is holding the ports these agents need,
# and launchd reports that as a bare EX_CONFIG with nothing in the log —
# which reads as a broken plist rather than as a busy port. Stop them first.
#
# Postgres and Redis are deliberately not in this list: Homebrew supervises
# them and killing them here would fight it.
stop_handstarted() {
  local patterns=(
    "uvicorn sendox_api"
    "celery -A sendox_api.worker.celery_app"
    "chroma run --path"
    "cloudflared tunnel run"
  )
  for pattern in "${patterns[@]}"; do
    pkill -f "$pattern" 2>/dev/null || true
  done
  # The MJML sidecar, matched by its directory so this cannot reach some
  # other `node server.js` on the machine.
  pgrep -f "node server.js" 2>/dev/null | while read -r pid; do
    if ps -o command= -p "$pid" 2>/dev/null | grep -q "server.js" \
      && lsof -p "$pid" 2>/dev/null | grep -q "services/mjml"; then
      kill "$pid" 2>/dev/null || true
    fi
  done
  sleep 2
}

printf '  stopping anything started by hand\n'
stop_handstarted

# ---------------------------------------------------------------- writing

plist() {
  local svc="$1" workdir="$2" keepalive="$3"; shift 3
  local label="$PREFIX.$svc" file="$AGENTS/$PREFIX.$svc.plist"
  {
    printf '<?xml version="1.0" encoding="UTF-8"?>\n'
    printf '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
    printf '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
    printf '<plist version="1.0"><dict>\n'
    printf '  <key>Label</key><string>%s</string>\n' "$label"
    printf '  <key>ProgramArguments</key><array>\n'
    for arg in "$@"; do printf '    <string>%s</string>\n' "$arg"; done
    printf '  </array>\n'
    printf '  <key>WorkingDirectory</key><string>%s</string>\n' "$workdir"
    printf '  <key>RunAtLoad</key><true/>\n'
    printf '  <key>%s</key><true/>\n' "$keepalive"
    printf '  <key>StandardOutPath</key><string>%s/%s.log</string>\n' "$LOGS" "$svc"
    printf '  <key>StandardErrorPath</key><string>%s/%s.log</string>\n' "$LOGS" "$svc"
    printf '  <key>EnvironmentVariables</key><dict>\n'
    printf '    <key>PATH</key><string>%s</string>\n' "$PATH_LINE"
    printf '    <key>HOME</key><string>%s</string>\n' "$HOME"
    printf '  </dict>\n'
    printf '  <key>ProcessType</key><string>Interactive</string>\n'
    printf '</dict></plist>\n'
  } > "$file"
  printf '  wrote %s\n' "$label"
}

API="$REPO/apps/api"

# The API reloads itself on a source change, so a pull is picked up without
# a restart. The Celery processes cannot, which is what the reload watcher
# below is for.
plist api "$API" KeepAlive \
  "$UV" run uvicorn sendox_api.main:app --reload --port 8000

plist worker "$API" KeepAlive \
  "$UV" run celery -A sendox_api.worker.celery_app worker \
  --loglevel=INFO --pool=threads --concurrency=4

plist beat "$API" KeepAlive \
  "$UV" run celery -A sendox_api.worker.celery_app beat --loglevel=INFO

plist mjml "$REPO/services/mjml" KeepAlive "$NODE" server.js

plist chroma "$API" KeepAlive \
  "$UV" run chroma run --path "$REPO/.chroma-data" --port 8001

# http2, not QUIC. The default protocol dies on this network and takes the
# tunnel with it, which was days of "cannot reach the API".
plist tunnel "$REPO" KeepAlive \
  "$CLOUDFLARED" tunnel run --protocol http2 --url http://localhost:8000 sendox

# Keeps the Mac awake while the stack is loaded. `-s` covers system sleep on
# mains power only; see README for what this does not cover.
plist caffeinate "$REPO" KeepAlive /usr/bin/caffeinate -s -i -m

# ------------------------------------------------- restart on a code pull
# uvicorn watches its own files; Celery does not. This agent watches the
# source tree and kicks the two that cannot watch themselves, so a `git
# pull` is never again followed by a worker running last week's code.
cat > "$REPO/infra/launchd/reload.sh" <<'RELOAD'
#!/usr/bin/env bash
# Restart the processes that cannot reload themselves.
set -euo pipefail
for svc in worker beat; do
  launchctl kickstart -k "gui/$UID/online.sendox.$svc" 2>/dev/null || true
done
printf '%s restarted worker and beat after a source change\n' "$(date '+%F %T')"
RELOAD
chmod +x "$REPO/infra/launchd/reload.sh"

{
  printf '<?xml version="1.0" encoding="UTF-8"?>\n'
  printf '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
  printf '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
  printf '<plist version="1.0"><dict>\n'
  printf '  <key>Label</key><string>%s.reload</string>\n' "$PREFIX"
  printf '  <key>ProgramArguments</key><array><string>%s/infra/launchd/reload.sh</string></array>\n' "$REPO"
  printf '  <key>WatchPaths</key><array><string>%s/apps/api/src/sendox_api</string></array>\n' "$REPO"
  printf '  <key>StandardOutPath</key><string>%s/reload.log</string>\n' "$LOGS"
  printf '  <key>StandardErrorPath</key><string>%s/reload.log</string>\n' "$LOGS"
  printf '  <key>EnvironmentVariables</key><dict><key>PATH</key><string>%s</string></dict>\n' "$PATH_LINE"
  printf '</dict></plist>\n'
} > "$AGENTS/$PREFIX.reload.plist"
printf '  wrote %s.reload\n' "$PREFIX"

# ---------------------------------------------------------------- loading

# Two passes, not one. Booting out and bootstrapping the same label in
# immediate succession races launchd's own teardown, and the second call
# fails with a bare "Input/output error" that says nothing about why.
for svc in "${services[@]}"; do
  launchctl bootout "gui/$UID/$PREFIX.$svc" 2>/dev/null || true
done
sleep 2

for svc in "${services[@]}"; do
  label="$PREFIX.$svc"
  if ! launchctl bootstrap "gui/$UID" "$AGENTS/$label.plist" 2>/dev/null; then
    printf '  could not load %s — run: launchctl bootstrap gui/%s %s\n' \
      "$label" "$UID" "$AGENTS/$label.plist"
  fi
done
sleep 3

printf '\nLoaded. Status:\n'
launchctl list | grep "$PREFIX" || true
printf '\nLogs: %s\n' "$LOGS"
