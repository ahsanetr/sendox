#!/usr/bin/env bash
# Start a public HTTPS tunnel to the local API and propagate its URL everywhere
# that needs it.
#
# Shopify will not redirect OAuth to localhost, so development needs a public
# origin. There are two ways to get one, and this script prefers the good one.
#
# NAMED TUNNEL (preferred). Set TUNNEL_HOSTNAME in .env, e.g.
# api.sendox.online, having run once:
#
#     cloudflared tunnel login
#     cloudflared tunnel create sendox
#     cloudflared tunnel route dns sendox api.sendox.online
#
# The hostname is then permanent. It survives restarts and reboots, which means
# `shopify app deploy` is run once and never again — the single biggest source
# of lost time on this project so far.
#
# QUICK TUNNEL (fallback). No account needed, but the hostname is random, the
# tunnel is revoked after a while, and every restart invalidates the last
# Shopify deploy. Fine for a first try, painful as a habit.
#
# NGROK (second fallback). Used when cloudflared cannot get a quick tunnel at
# all, which happens: the free endpoint is shared and has been measured at 20s
# from here, longer than cloudflared's own client timeout. Needs a free account
# and a one-time `ngrok config add-authtoken <token>`. Same random-hostname
# caveat as a quick tunnel.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="$REPO_ROOT/.native-logs"
LOG="$LOG_DIR/tunnel.log"
mkdir -p "$LOG_DIR"

say() { printf '\033[36m==>\033[0m %s\n' "$1"; }

say "Stopping any previous tunnel"
pkill -f "cloudflared tunnel" 2>/dev/null || true
sleep 1

# The API reads PUBLIC_BASE_URL once, at startup. An API still running from
# before this script rewrites .env therefore keeps sending the previous
# tunnel's callback URL, and Shopify answers "the redirect_uri is not
# whitelisted" — which reads like a Shopify configuration problem and is not
# one. Worse, the stale process holds port 8000, so `make dev-api` fails to
# bind and the stale one survives. Stop it here so that cannot happen.
if pkill -f "uvicorn sendox_api" 2>/dev/null; then
  say "Stopped the running API — it was holding the previous URL"
  sleep 1
fi

# A named tunnel is configured when TUNNEL_HOSTNAME is set and cloudflared has
# a tunnel of that name. Both must hold: the hostname alone would start a
# tunnel that routes nowhere.
TUNNEL_NAME="${TUNNEL_NAME:-sendox}"
HOSTNAME_FROM_ENV=$(grep -E "^TUNNEL_HOSTNAME=" "$REPO_ROOT/.env" 2>/dev/null | cut -d= -f2- | tr -d '"' || true)

NAMED=0
if [ -n "$HOSTNAME_FROM_ENV" ] && cloudflared tunnel info "$TUNNEL_NAME" >/dev/null 2>&1; then
  NAMED=1
fi

if [ "$NAMED" = "1" ]; then
  URL="https://$HOSTNAME_FROM_ENV"
  say "Named tunnel '$TUNNEL_NAME' -> $URL"
  # --protocol http2, not the default QUIC. cloudflared reaches Cloudflare's
  # edge over UDP/7844 by default, and on this network that connection dies
  # repeatedly: 1504 errors in one log, "datagram manager error: write udp4"
  # and "failed to accept QUIC stream", with the process still alive and the
  # hostname serving 530. The failure is invisible from here — the API answers
  # fine on localhost — so it reads as a browser or DNS problem for hours.
  # HTTP/2 puts the edge connection on TCP, which this network carries
  # reliably: 0 errors and 30/30 probes since the switch.
  nohup cloudflared tunnel run --protocol http2 --url http://localhost:8000 "$TUNNEL_NAME" > "$LOG" 2>&1 &
  # Nothing to parse: the hostname is known in advance, which is the point.
  sleep 3
else
  if [ -n "$HOSTNAME_FROM_ENV" ]; then
    say "TUNNEL_HOSTNAME is set but no cloudflared tunnel named '$TUNNEL_NAME' exists."
    say "Falling back to a quick tunnel. See the header of this script to fix that."
  fi
  # Cloudflare's quick-tunnel endpoint is a free shared service and is
  # sometimes slow enough that cloudflared's own client timeout fires first
  # ("context deadline exceeded"). Measured at ~20s from here on a bad day.
  # That is transient, so retry the launch rather than treating one slow
  # request as a failure.
  say "Starting a quick tunnel to localhost:8000"
  ATTEMPT=1

  # `api.trycloudflare.com` is cloudflared's own control endpoint and appears
  # in the log both normally and inside the error raised when the quick-tunnel
  # request times out. Matching it produced a config pointing at an address
  # that was never a tunnel, which is worse than failing: everything downstream
  # looked configured. Exclude it by name.
  URL=""
  while [ "$ATTEMPT" -le 4 ] && [ -z "$URL" ]; do
    : > "$LOG"
    nohup cloudflared tunnel --url http://localhost:8000 > "$LOG" 2>&1 &

    for _ in $(seq 1 20); do
      URL=$(grep -oE "https://[a-z0-9-]+\.trycloudflare\.com" "$LOG" 2>/dev/null \
              | grep -v "^https://api\.trycloudflare\.com$" | head -1 || true)
      [ -n "$URL" ] && break
      grep -q "failed to request quick Tunnel" "$LOG" 2>/dev/null && break
      sleep 2
    done

    if [ -z "$URL" ]; then
      say "Attempt $ATTEMPT did not get a tunnel; Cloudflare was slow. Retrying."
      pkill -f "cloudflared tunnel --url" 2>/dev/null || true
      ATTEMPT=$((ATTEMPT + 1))
      sleep 3
    fi
  done

  if [ -z "$URL" ] && command -v ngrok >/dev/null 2>&1 && ngrok config check >/dev/null 2>&1; then
    say "Cloudflare would not issue a quick tunnel; falling back to ngrok"
    pkill -f "ngrok http" 2>/dev/null || true
    sleep 1
    nohup ngrok http 8000 --log=stdout > "$LOG_DIR/ngrok.log" 2>&1 &

    # ngrok publishes the assigned URL on its own local API, which is more
    # reliable to read than its log format.
    for _ in $(seq 1 20); do
      URL=$(curl -s --max-time 3 http://127.0.0.1:4040/api/tunnels 2>/dev/null \
              | grep -oE "https://[a-z0-9-]+\.ngrok[a-z.-]*\.app" | head -1 || true)
      [ -n "$URL" ] && break
      sleep 2
    done
    [ -n "$URL" ] && say "ngrok tunnel: $URL"
  fi

  if [ -z "$URL" ]; then
    echo >&2
    echo "Could not get a tunnel from Cloudflare, and ngrok is not set up." >&2
    grep "failed to request quick Tunnel" "$LOG" 2>/dev/null | tail -1 >&2
    echo >&2
    echo "Nothing has been changed. Either:" >&2
    echo "  - set TUNNEL_HOSTNAME and use a named tunnel (permanent, best), or" >&2
    echo "  - run: ngrok config add-authtoken <token>   (free, from ngrok.com)" >&2
    echo "See the header of this script." >&2
    exit 1
  fi
fi

# Prove the tunnel carries traffic to this machine before writing it anywhere.
# A URL that does not answer is not a configuration worth propagating, and the
# failure it causes later points at Shopify rather than at the tunnel.
# Check for this API specifically, not merely for a response. Cloudflare serves
# its own 502 page when a tunnel is up but nothing is listening behind it, and
# any "did we get a status code" test passes on that — reporting success for a
# tunnel that reaches nothing.
say "Checking the tunnel reaches the API"
REACHED=0
for _ in $(seq 1 10); do
  if curl -s --max-time 20 "$URL/" 2>/dev/null | grep -q "sendox-api"; then
    REACHED=1
    break
  fi
  sleep 3
done

if [ "$REACHED" != "1" ]; then
  echo >&2
  echo "The tunnel came up at $URL but the Sendox API does not answer" >&2
  echo "through it. Is it running on localhost:8000? Start it: make dev-api" >&2
  echo "Nothing has been changed." >&2
  exit 1
fi
say "Tunnel reaches the API"

# --- propagate -------------------------------------------------------------
python3 - "$URL" "$REPO_ROOT" <<'PY'
import pathlib, re, sys

url, root = sys.argv[1], pathlib.Path(sys.argv[2])

env = root / ".env"
if env.exists():
    text = env.read_text()
    if re.search(r"^PUBLIC_BASE_URL=", text, re.M):
        text = re.sub(r"^PUBLIC_BASE_URL=.*$", f"PUBLIC_BASE_URL={url}", text, flags=re.M)
    else:
        text += f"PUBLIC_BASE_URL={url}\n"
    env.write_text(text)
    print(f"    .env               PUBLIC_BASE_URL={url}")

toml = root / "shopify.app.toml"
if toml.exists():
    text = toml.read_text()
    text = re.sub(r'^application_url = ".*"$', f'application_url = "{url}"', text, flags=re.M)
    text = re.sub(
        r'^redirect_urls = \[ ".*" \]$',
        f'redirect_urls = [ "{url}/shopify/callback" ]',
        text,
        flags=re.M,
    )
    toml.write_text(text)
    print(f"    shopify.app.toml   {url}/shopify/callback")
PY

if [ "$NAMED" = "1" ]; then
cat <<NEXT

The old API has been stopped for you. One thing left:

  make dev-api             # start the API again

No redeploy: this hostname is permanent, so Shopify already allows it. If this
is the first time you have used it, run `shopify app deploy` once.

Then connect the store at http://localhost:3000/brand

NEXT
else
cat <<NEXT

The old API has been stopped for you, because it was still holding the
previous URL. Two things left, in this order:

  1. make dev-api          # start the API again, on the new URL
  2. shopify app deploy    # push the new redirect URL to Shopify

Both are required. Skipping either gives "Oauth error invalid_request:
The redirect_uri is not whitelisted" at the Shopify authorize screen.

This hostname is random and temporary, so the deploy above is invalidated the
next time this script runs. Set TUNNEL_HOSTNAME in .env to stop that happening
at all — see the header of this script.

Then connect the store at http://localhost:3000/brand
NEXT
fi
