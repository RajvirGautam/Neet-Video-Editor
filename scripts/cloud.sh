#!/bin/zsh
# The studio in the cloud, free: Supabase holds the reels and videos, Cloudflare Pages serves the
# page, and this Mac runs the worker that makes the videos (`fp cloud run`). The page stays up
# when the Mac sleeps; jobs wait for it.
#
#   scripts/cloud.sh setup ORG_ID   first time: create the Supabase project (Mumbai), keys → config/settings.local.json, schema
#   scripts/cloud.sh keys           fetch the project's keys again into config/settings.local.json
#   scripts/cloud.sh schema         apply cloud/schema.sql (safe to repeat)
#   scripts/cloud.sh deploy         put cloud/web on Cloudflare Pages and print the link
#   scripts/cloud.sh keepalive      the Cloudflare Worker that pings Supabase twice a day (so the free project never pauses)
#   scripts/cloud.sh functions      the upload service (supabase/functions/uploads) and its Google secrets,
#                                   the avatar kit's delivery (supabase/functions/avatar) with its token,
#                                   the PYQ PC's gates service (supabase/functions/pyq) with its own token,
#                                   and the studio PC's storage service (supabase/functions/storage) with its own token
#   scripts/cloud.sh kit-settings   what a teammate puts in avatar/settings.local.json (holds the token)
#   scripts/cloud.sh pc-settings    what the studio PC puts in studio_pc/settings.local.json (holds its two tokens;
#                                   pyq-settings is the same)
#   scripts/cloud.sh release        update everything the team uses from here: the schema, the functions, the
#                                   page (with its version) and the Mac worker; the avatar and PYQ PCs pull pushed code
#   scripts/cloud.sh start|stop     the Mac's worker (restarted if it crashes; survives sleep)
#   scripts/cloud.sh reload         load new code after the current job (restart cuts a job off)
#   scripts/cloud.sh status|log|url
#
# Needs `supabase login` and `wrangler login` once on this Mac (each opens the browser).
set -e
SELF="${0:A}"
REPO="${SELF:h:h}"
cd "$REPO"
RUN="$REPO/data/cloud"
mkdir -p "$RUN"
PROJECT="arivihan-reels-studio"
PY="$REPO/.venv/bin/python"
# without a global install, run the CLIs through npx
command -v supabase >/dev/null 2>&1 || supabase() { npx --yes supabase "$@"; }
command -v wrangler >/dev/null 2>&1 || wrangler() { npx --yes wrangler "$@"; }

setting() {
  "$PY" -c 'import json,sys;from pathlib import Path;f=Path("config/settings.local.json");d=json.loads(f.read_text()) if f.exists() else {};print(d.get(sys.argv[1],""))' "$1"
}

set_settings() {    # key=value ...
  "$PY" - "$@" <<'PY'
import json, sys
from pathlib import Path
f = Path("config/settings.local.json")
d = json.loads(f.read_text()) if f.exists() else {}
for kv in sys.argv[1:]:
    k, v = kv.split("=", 1)
    d[k] = v
f.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n")
PY
}

need_supabase() {
  supabase projects list >/dev/null 2>&1 || { echo "Supabase isn't logged in on this Mac: run 'supabase login' first."; exit 1; }
}

need_wrangler() {
  wrangler whoami 2>&1 | grep -qi "not authenticated" && { echo "Cloudflare isn't logged in on this Mac: run 'wrangler login' first."; exit 1; }
  return 0
}

keys() {
  need_supabase
  local ref=$(setting cloud_ref)
  [[ -n $ref ]] || { echo "No project yet: scripts/cloud.sh setup ORG_ID"; exit 1; }
  local js=$(supabase projects api-keys --remote="$ref" --reveal --output-format json 2>/dev/null || supabase projects api-keys --remote="$ref" --reveal -o json)
  local pk sk
  pk=$(print -r -- "$js" | "$PY" -c '
import json,sys
d=json.load(sys.stdin); d=d.get("keys",d) if isinstance(d,dict) else d
pick=[k for k in d if (k.get("type")=="publishable") and not k.get("disabled")] or [k for k in d if k.get("name")=="anon"]
print(pick[0]["api_key"])')
  sk=$(print -r -- "$js" | "$PY" -c '
import json,sys
d=json.load(sys.stdin); d=d.get("keys",d) if isinstance(d,dict) else d
pick=[k for k in d if (k.get("type")=="secret") and not k.get("disabled")] or [k for k in d if k.get("name")=="service_role"]
print(pick[0]["api_key"])')
  set_settings cloud_url="https://$ref.supabase.co" cloud_publishable_key="$pk" cloud_secret_key="$sk"
  echo "keys saved in config/settings.local.json (not in git)"
}

schema() {
  need_supabase
  local ref=$(setting cloud_ref)
  supabase db query --remote="$ref" --file cloud/schema.sql --yes >/dev/null
  echo "schema applied to $ref"
}

setup() {
  need_supabase
  local ref=$(setting cloud_ref)
  if [[ -z $ref ]]; then
    local org=${1:-$(setting cloud_org)}
    [[ -n $org ]] || { echo "Give your Supabase organization id: scripts/cloud.sh setup ORG_ID"; exit 1; }
    local pw=$(openssl rand -base64 30 | tr -d '/+=' | cut -c1-30)
    local out=$(supabase projects create "$PROJECT" --org-id "$org" --db-password "$pw" --region ap-south-1 --output-format json --yes)
    ref=$(print -r -- "$out" | "$PY" -c 'import json,sys;d=json.load(sys.stdin);d=d.get("project",d);print(d.get("ref") or d.get("id"))')
    set_settings cloud_org="$org" cloud_ref="$ref" cloud_db_password="$pw"
    echo "created $PROJECT ($ref); waiting for it to come up…"
  fi
  for i in {1..60}; do
    supabase projects list --output-format json 2>/dev/null | "$PY" -c "
import json,sys
d=json.load(sys.stdin); d=d.get('projects',d) if isinstance(d,dict) else d
s=[p.get('status') for p in d if (p.get('ref') or p.get('id'))=='$ref']
sys.exit(0 if s and s[0]=='ACTIVE_HEALTHY' else 1)" && break
    sleep 10
  done
  keys
  schema
}

deploy() {
  local url=$(setting cloud_url) key=$(setting cloud_publishable_key)
  [[ -n $url && -n $key ]] || { echo "No cloud keys yet: scripts/cloud.sh setup ORG_ID"; exit 1; }
  need_wrangler
  # never put an older page over a teammate's newer one (FORCE=1 scripts/cloud.sh deploy to do it anyway)
  local branch=$(git rev-parse --abbrev-ref HEAD) behind=0
  git fetch -q origin "$branch" 2>/dev/null && behind=$(git rev-list --count "HEAD..origin/$branch" 2>/dev/null || echo 0)
  if [[ $behind -gt 0 && -z $FORCE ]]; then
    echo "This copy is $behind commit(s) behind origin/$branch: run git pull first, so a newer page isn't overwritten."; exit 1
  fi
  printf 'window.CFG={url:"%s",key:"%s"};\n' "$url" "$key" > cloud/web/config.js
  # the version the page shows (its name menu): the commit, + when cloud/web has changes not committed yet
  local dirty=false; [[ -n $(git status --porcelain -- cloud/web | grep -v -E 'config.js|version.js') ]] && dirty=true
  printf 'window.STUDIO_VERSION={commit:"%s",dirty:%s,at:"%s"};\n' "$(git rev-parse --short HEAD)" "$dirty" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > cloud/web/version.js
  # first deploy only: --force makes a classic Pages project (newer Wrangler otherwise tries to
  # turn it into a Workers project, which fails for a plain folder)
  wrangler pages project list 2>/dev/null | grep -q "$PROJECT" || \
    wrangler pages project create "$PROJECT" --production-branch main --force >/dev/null 2>&1 || true
  wrangler pages deploy cloud/web --project-name "$PROJECT" --branch main --commit-dirty=true 2>&1 | grep -v "^$" | tail -4
  local page=$(wrangler pages project list 2>/dev/null | grep " $PROJECT " | grep -oE "[a-z0-9-]+\.pages\.dev" | head -1)
  page="https://${page:-$PROJECT.pages.dev}"
  set_settings cloud_page_url="$page"
  echo "the page: $page"
}

keepalive() {
  need_wrangler
  (cd cloud/keepalive && wrangler deploy >/dev/null && setting cloud_publishable_key | tr -d '\n' | wrangler secret put SUPABASE_KEY >/dev/null)
  echo "keep-alive deployed: pings Supabase at 08:47 and 20:47 IST"
}

deploy_functions() {    # the upload service + its secrets (the Google OAuth client from the credentials folder)
  need_supabase
  local ref=$(setting cloud_ref 2>/dev/null) page=$(setting cloud_page_url 2>/dev/null)
  ref=${ref:-qdubmzmkrlfgmkfumjji}; page=${page:-https://arivihan-reels-studio-cn9.pages.dev}
  local cs="$HOME/Library/Application Support/FanPageFactory/credentials/youtube_client_secret.json"
  if [[ -f $cs ]]; then
    local env=$(mktemp); chmod 600 "$env"
    python3 -I - "$cs" "$page/connect.html" > "$env" <<'PYX'
import json, sys
d = json.load(open(sys.argv[1])); c = d.get("web") or d.get("installed") or d
print(f"YT_CLIENT_ID={c['client_id']}\nYT_CLIENT_SECRET={c['client_secret']}\nOAUTH_REDIRECTS={sys.argv[2]}")
PYX
    supabase secrets set --remote="$ref" --env-file "$env" --yes >/dev/null; rm -f "$env"
    echo "secrets set (YouTube client, redirect $page/connect.html)"
  else
    echo "no YouTube client at $cs; secrets left as they are"
  fi
  supabase functions deploy uploads --remote="$ref" --use-api --no-verify-jwt --yes 2>&1 | grep -v "^$" | tail -3
  # the avatar kit's delivery (supabase/functions/avatar). Its token is made once and kept in
  # config/settings.local.json as avatar_token; `scripts/cloud.sh kit-settings` prints what a teammate needs.
  local env2=$(mktemp); chmod 600 "$env2"
  python3 -I - config/settings.local.json > "$env2" <<'PYX'
import json, secrets, sys
p = sys.argv[1]; s = json.load(open(p))
if not s.get("avatar_token"):
    s["avatar_token"] = secrets.token_urlsafe(32)
    json.dump(s, open(p, "w"), indent=2)
print(f"AVATAR_TOKEN={s['avatar_token']}\nSTORAGE_KEY={s['cloud_secret_key']}")
PYX
  supabase secrets set --remote="$ref" --env-file "$env2" --yes >/dev/null; rm -f "$env2"
  echo "secrets set (avatar delivery token, storage key)"
  supabase functions deploy avatar --remote="$ref" --use-api --no-verify-jwt --yes 2>&1 | grep -v "^$" | tail -3
  # the PYQ PC's gates service (supabase/functions/pyq; docs/GATES.md). Its own token, made once and kept in
  # config/settings.local.json as pyq_token, so it can touch PYQ videos only; `scripts/cloud.sh pyq-settings`
  # prints what the PYQ PC needs.
  local env3=$(mktemp); chmod 600 "$env3"
  python3 -I - config/settings.local.json > "$env3" <<'PYX'
import json, secrets, sys
p = sys.argv[1]; s = json.load(open(p))
if not s.get("pyq_token"):
    s["pyq_token"] = secrets.token_urlsafe(32)
    json.dump(s, open(p, "w"), indent=2)
print(f"PYQ_TOKEN={s['pyq_token']}\nSTORAGE_KEY={s['cloud_secret_key']}")
PYX
  supabase secrets set --remote="$ref" --env-file "$env3" --yes >/dev/null; rm -f "$env3"
  echo "secrets set (PYQ token)"
  supabase functions deploy pyq --remote="$ref" --use-api --no-verify-jwt --yes 2>&1 | grep -v "^$" | tail -3
  # the studio PC's storage service (supabase/functions/storage; docs/STORAGE.md): it keeps every video and the
  # cloud's latest 10. Its own token, made once and kept in config/settings.local.json as storage_token, so it
  # can move reels' files between the cloud and the PC and nothing else; `scripts/cloud.sh pc-settings` prints
  # what the studio PC needs.
  local env4=$(mktemp); chmod 600 "$env4"
  python3 -I - config/settings.local.json > "$env4" <<'PYX'
import json, secrets, sys
p = sys.argv[1]; s = json.load(open(p))
if not s.get("storage_token"):
    s["storage_token"] = secrets.token_urlsafe(32)
    json.dump(s, open(p, "w"), indent=2)
print(f"STORAGE_TOKEN={s['storage_token']}\nSTORAGE_KEY={s['cloud_secret_key']}")
PYX
  supabase secrets set --remote="$ref" --env-file "$env4" --yes >/dev/null; rm -f "$env4"
  echo "secrets set (storage token)"
  supabase functions deploy storage --remote="$ref" --use-api --no-verify-jwt --yes 2>&1 | grep -v "^$" | tail -3
}

release() {   # everything the team uses, updated from this Mac in one go
  local branch=$(git rev-parse --abbrev-ref HEAD) ahead=0
  git fetch -q origin "$branch" 2>/dev/null && ahead=$(git rev-list --count "origin/$branch..HEAD" 2>/dev/null || echo 0)
  [[ $ahead -gt 0 ]] && echo "note: $ahead commit(s) here aren't pushed: push them, or the avatar and PYQ PCs won't get them"
  [[ -n $(git status --porcelain -- cloud supabase avatar fanpages gates pyq studio_pc config/gates scripts | grep -v -E 'config.js|version.js') ]] && \
    echo "note: changes not committed yet go out with this release (the page is marked +)"
  schema
  deploy_functions
  deploy
  touch "$RUN/reload"; echo "Mac worker: reloads with the new code after its current job"
  echo "avatar PC: takes pushed code by itself within 10 minutes of being idle"
  echo "studio PC (PYQ checks + storage): takes pushed code by itself when idle"
}

kit_settings() {   # what a teammate puts in avatar/settings.local.json to deliver avatar reels (holds the token: send it privately)
  local ref=$(setting cloud_ref 2>/dev/null); ref=${ref:-qdubmzmkrlfgmkfumjji}
  python3 -I - config/settings.local.json "$ref" <<'PYX'
import json, sys
s = json.load(open(sys.argv[1]))
if not s.get("avatar_token"):
    sys.exit("no avatar_token yet: run scripts/cloud.sh functions first")
print(json.dumps({"studio_url": f"https://{sys.argv[2]}.supabase.co/functions/v1/avatar",
                  "delivery_token": s["avatar_token"], "your_name": "<their name>",
                  "brand_dir": "<where their NEET Assets folder is>"}, indent=1))
PYX
}

pc_settings() {   # what the studio PC puts in studio_pc/settings.local.json: PYQ checks and storage (holds its tokens: send them privately)
  local ref=$(setting cloud_ref 2>/dev/null); ref=${ref:-qdubmzmkrlfgmkfumjji}
  python3 -I - config/settings.local.json "$ref" <<'PYX'
import json, sys
s = json.load(open(sys.argv[1]))
missing = [k for k in ("pyq_token", "storage_token") if not s.get(k)]
if missing:
    sys.exit(f"no {' or '.join(missing)} yet: run scripts/cloud.sh functions first")
print(json.dumps({"cloud_url": (s.get("cloud_url") or f"https://{sys.argv[2]}.supabase.co").rstrip("/"),
                  "pyq_token": s["pyq_token"], "storage_token": s["storage_token"], "your_name": "Studio PC",
                  "storage_root": "D:/ReelsStudio", "cloud_keep_videos": 10, "cloud_budget_mb": 450,
                  "server_port": 8770, "auto_update": True}, indent=1))
PYX
}

worker_pid() {
  local p=$(cat "$RUN/worker.pid" 2>/dev/null)
  [[ -n $p ]] && kill -0 "$p" 2>/dev/null && echo "$p"
}

start() {
  [[ -n $(setting cloud_secret_key) ]] || { echo "No cloud keys yet: scripts/cloud.sh setup ORG_ID"; exit 1; }
  if [[ -n $(worker_pid) ]]; then echo "worker: already running"; return; fi
  nohup zsh -c "cd '$REPO'; while true; do ./fp cloud run; echo \"[\$(date +%H:%M:%S)] worker stopped (exit \$?); starting again in 15 s\"; sleep 15; done" \
    >> "$RUN/worker.log" 2>&1 &
  echo $! > "$RUN/worker.pid"
  echo "worker: started (log: data/cloud/worker.log)"
}

stop() {
  local p=$(worker_pid)
  if [[ -n $p ]]; then
    pkill -P "$p" 2>/dev/null || true
    kill "$p" 2>/dev/null || true
    echo "worker: stopped"
  else
    echo "worker: not running"
  fi
  rm -f "$RUN/worker.pid"
}

case "${1:-status}" in
  setup)  shift; setup "$@" ;;
  keys)   keys ;;
  schema) schema ;;
  deploy) deploy ;;
  keepalive) keepalive ;;
  functions) deploy_functions ;;
  kit-settings) kit_settings ;;
  pc-settings|pyq-settings) pc_settings ;;
  release) release ;;
  start)  start ;;
  stop)   stop ;;
  restart) stop; start ;;
  reload) touch "$RUN/reload"; echo "worker: reloads with the new code after its current job" ;;
  log)    tail -n 40 "$RUN/worker.log" ;;
  url)    setting cloud_page_url ;;
  status)
    echo "page:   $(setting cloud_page_url)"
    echo "worker: $([[ -n $(worker_pid) ]] && echo running || echo stopped)"
    [[ -n $(setting cloud_secret_key) ]] && ./fp cloud status 2>/dev/null | head -30 || true ;;
  *) sed -n 2,20p "$SELF" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
