#!/bin/zsh
# Hosts the reels studio from this Mac, for free (no accounts, no paid services):
#   1. the studio (./fp studio) on 127.0.0.1:8770, behind the password in config/settings.local.json
#      ("studio_password"; made here if missing);
#   2. a Cloudflare quick tunnel to it: an https://<random>.trycloudflare.com link anyone can open
#      (with the password);
#   3. caffeinate, so the Mac doesn't sleep while it's hosted (keep it plugged in, lid open).
# Renders run on this Mac, so the link works only while the Mac is on.
# The link changes every time the tunnel starts: `scripts/host_studio.sh url` prints the current one
# (every link so far is in data/host/links.log). A watchdog replaces a dead tunnel by itself and
# shows the new link in a notification (and copies it); `newlink` forces a new one.
#
# `open` turns the password off (anyone with the link can use the studio); `lock` turns it back on.
# Both restart only the studio, so the link stays the same.
#
#   scripts/host_studio.sh start | stop | restart | url | status | password | open | lock
set -u
SELF="${0:A}"                     # this script's full path ($0 inside a zsh function is the function's name)
cd "$(dirname "$SELF")/.."
RUN=data/host
PORT=8770
mkdir -p $RUN

alive() { [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

password() {
  .venv/bin/python - "${1:-}" <<'PY'
import json, secrets, sys
from pathlib import Path
f = Path("config/settings.local.json")
d = json.loads(f.read_text()) if f.exists() else {}
mode = sys.argv[1]
if mode in ("open", "lock"):
    d["studio_open"] = mode == "open"
    f.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
if d.get("studio_open"):
    print("none (open to anyone with the link)")
    raise SystemExit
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
  alive tunnel || start_tunnel
  if ! alive awake; then
    nohup caffeinate -i -s -w "$(cat $RUN/studio.pid)" >/dev/null 2>&1 &
    echo $! > $RUN/awake.pid
  fi
  url=$(wait_url) || { echo "The tunnel didn't give a link; see $RUN/tunnel.log"; exit 1; }
  alive watch || { nohup "$SELF" watch >> $RUN/watch.log 2>&1 & echo $! > $RUN/watch.pid; }
  echo "Studio: $url"
  case "$pw" in none*) echo "Password: $pw" ;; *) echo "Password: $pw  (any user name)" ;; esac
  echo "On this Mac: http://127.0.0.1:$PORT/"
}

start_tunnel() {
  : > $RUN/tunnel.log
  nohup cloudflared tunnel --no-autoupdate --url http://127.0.0.1:$PORT >> $RUN/tunnel.log 2>&1 &
  echo $! > $RUN/tunnel.pid
}

wait_url() {            # the tunnel's link, once it has one (also saved to url.txt and links.log)
  local url=""
  for i in {1..60}; do
    url=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' $RUN/tunnel.log | head -1)
    [ -n "$url" ] && break; sleep 1
  done
  [ -n "$url" ] || return 1
  echo "$url" > $RUN/url.txt
  echo "$(date '+%Y-%m-%d %H:%M') $url" >> $RUN/links.log
  echo "$url"
}

# The watchdog: every minute, is the public link answering? Quick tunnels can die for good
# (Cloudflare says "Tunnel not found" after a network drop or a sleep). After 3 failed checks in
# a row it starts a new tunnel, saves the new link and shows a notification on this Mac.
watch() {
  local fails=0
  while alive studio; do
    url=$(cat $RUN/url.txt 2>/dev/null)
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$url/" 2>/dev/null)
    if [ "$code" = "200" ] || [ "$code" = "401" ]; then fails=0; else fails=$((fails + 1)); fi
    if [ $fails -ge 3 ]; then
      echo "$(date '+%H:%M') link down ($code), new tunnel"
      alive tunnel && kill "$(cat $RUN/tunnel.pid)" 2>/dev/null
      start_tunnel
      if new=$(wait_url); then
        echo "$(date '+%H:%M') new link: $new"
        osascript -e "display notification \"$new\" with title \"Reels Studio has a new link\"" 2>/dev/null
        print -n "$new" | pbcopy 2>/dev/null
      fi
      fails=0
    fi
    sleep 60
  done
}

restart_studio() {
  if alive studio; then
    pid=$(cat $RUN/studio.pid); pkill -TERM -P "$pid" 2>/dev/null; kill "$pid" 2>/dev/null
    for i in {1..10}; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
  fi
  rm -f $RUN/studio.pid $RUN/awake.pid
  start
}

stop() {
  for p in watch tunnel awake studio; do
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
  watch) watch ;;
  newlink) alive tunnel && kill "$(cat $RUN/tunnel.pid)" 2>/dev/null; start_tunnel; wait_url ;;
  open) password open >/dev/null; restart_studio ;;
  lock) password lock >/dev/null; restart_studio ;;
  url) cat $RUN/url.txt 2>/dev/null || echo "Not hosted (scripts/host_studio.sh start)" ;;
  password) password ;;
  status)
    for p in studio tunnel awake watch; do alive $p && echo "$p: running" || echo "$p: stopped"; done
    [ -f $RUN/url.txt ] && echo "link: $(cat $RUN/url.txt)" ;;
  *) echo "usage: $0 start|stop|restart|url|status|password|open|lock|newlink"; exit 1 ;;
esac
