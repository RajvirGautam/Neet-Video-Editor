#!/bin/zsh
# Hosts the reels studio from this Mac, for free (no accounts, no paid services):
#   1. the studio (./fp studio) on 127.0.0.1:8770, behind the password in config/settings.local.json
#      ("studio_password"; made here if missing);
#   2. a Cloudflare quick tunnel to it: an https://<random>.trycloudflare.com link anyone can open
#      (with the password);
#   3. caffeinate, so the Mac doesn't sleep while it's hosted (keep it plugged in, lid open).
# Renders run on this Mac, so the link works only while the Mac is on.
# The link changes every time the tunnel starts: `scripts/host_studio.sh url` prints the current one.
#
#   scripts/host_studio.sh start | stop | restart | url | status | password
set -u
cd "$(dirname "$0")/.."
RUN=data/host
PORT=8770
mkdir -p $RUN

alive() { [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

password() {
  .venv/bin/python - <<'PY'
import json, secrets
from pathlib import Path
f = Path("config/settings.local.json")
d = json.loads(f.read_text()) if f.exists() else {}
if not d.get("studio_password"):
    words = ["kota", "mahol", "neet", "aura", "drop", "beat", "stage", "crowd", "lights", "reel"]
    d["studio_password"] = "-".join(secrets.choice(words) for _ in range(3)) + "-" + str(secrets.randbelow(900) + 100)
    f.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
print(d["studio_password"])
PY
}

start() {
  [ -x .venv/bin/python ] || { echo "No .venv: run python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"; exit 1; }
  command -v cloudflared >/dev/null || { echo "Install cloudflared first: brew install cloudflared"; exit 1; }
  pw=$(password)
  if ! alive studio; then
    nohup ./fp studio --no-browser >> $RUN/studio.log 2>&1 &
    echo $! > $RUN/studio.pid
  fi
  for i in {1..20}; do curl -s -o /dev/null http://127.0.0.1:$PORT/ && break; sleep 1; done
  if ! alive tunnel; then
    : > $RUN/tunnel.log
    nohup cloudflared tunnel --no-autoupdate --url http://127.0.0.1:$PORT >> $RUN/tunnel.log 2>&1 &
    echo $! > $RUN/tunnel.pid
  fi
  if ! alive awake; then
    nohup caffeinate -i -s -w "$(cat $RUN/studio.pid)" >/dev/null 2>&1 &
    echo $! > $RUN/awake.pid
  fi
  url=""
  for i in {1..40}; do
    url=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' $RUN/tunnel.log | head -1)
    [ -n "$url" ] && break; sleep 1
  done
  [ -n "$url" ] || { echo "The tunnel didn't give a link; see $RUN/tunnel.log"; exit 1; }
  echo "$url" > $RUN/url.txt
  echo "Studio: $url"
  echo "Password: $pw  (any user name)"
  echo "On this Mac: http://127.0.0.1:$PORT/"
}

stop() {
  for p in tunnel awake studio; do
    if alive $p; then
      pid=$(cat $RUN/$p.pid)
      [ $p = studio ] && pkill -TERM -P "$pid" 2>/dev/null     # its renders (ffmpeg)
      kill "$pid" 2>/dev/null
    fi
    rm -f $RUN/$p.pid
  done
  rm -f $RUN/url.txt
  echo "Stopped."
}

case "${1:-status}" in
  start) start ;;
  stop) stop ;;
  restart) stop; sleep 1; start ;;
  url) cat $RUN/url.txt 2>/dev/null || echo "Not hosted (scripts/host_studio.sh start)" ;;
  password) password ;;
  status)
    for p in studio tunnel awake; do alive $p && echo "$p: running" || echo "$p: stopped"; done
    [ -f $RUN/url.txt ] && echo "link: $(cat $RUN/url.txt)" ;;
  *) echo "usage: $0 start|stop|restart|url|status|password"; exit 1 ;;
esac
