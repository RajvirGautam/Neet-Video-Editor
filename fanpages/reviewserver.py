"""Step 10 · review — the team's one job: watch each video and decide whether it goes out.

`fp review` serves a page at http://127.0.0.1:8765 (stdlib only, works on Windows and Mac):
every rendered slot as a card with the vertical video, where the moment sits in the source,
why it was picked, the checks, an editable hook, and Approve / Changes / Reject.
Keys: A C R decide, J K move between cards. Decisions save the moment they are made into the
slot's file in DATA/queue, so with a shared data folder every machine sees the same queue.

`--host 0.0.0.0` lets others on the same network open it (no login: only on a trusted network).
"""
from __future__ import annotations

import json
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config, queue
from .util import log, read_json, ts

RENDERS = config.DATA / "renders"


def _card(it: dict) -> dict:
    rec = read_json(RENDERS / str(it.get("render_id")) / "record.json") or {}
    m = next((m for m in queue.moments() if m["id"] == it["moment_id"]), {})
    return {**it, "reason": m.get("reason", ""), "quote": m.get("quote", ""), "caption": m.get("caption", ""),
            "source_name": m.get("source_name", ""), "at": ts(it.get("s", 0), ms=False),
            "duration": rec.get("duration"), "track": rec.get("track") or it.get("track"),
            "gates": (rec.get("checks") or {}).get("gates", {}),
            "video": f"/media/{it['render_id']}/video.mp4" if rec.get("file") else None,
            "thumb": f"/media/{it['render_id']}/thumb.jpg" if rec.get("file") else None}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/items":
            scope = parse_qs(u.query).get("scope", ["review"])[0]
            want = {"review": ("review",), "held": ("held", "waiting"), "approved": ("approved",),
                    "all": None}.get(scope, ("review",))
            self._json([_card(i) for i in queue.items(status=want) if i.get("render_id") or scope == "all"])
        elif u.path.startswith("/media/"):
            m = re.match(r"^/media/([^/]+)/(video\.mp4|thumb\.jpg)$", u.path)
            f = RENDERS / m.group(1) / m.group(2) if m else None
            if not f or not f.exists() or ".." in u.path:
                return self._json({"error": "not found"}, 404)
            self._file(f)
        else:
            self._json({"error": "not found"}, 404)

    def _file(self, f: Path):
        size = f.stat().st_size
        rng = self.headers.get("Range")
        a, b = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                a = int(m.group(1) or 0)
                b = int(m.group(2)) if m.group(2) else size - 1
        b = min(b, size - 1)
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", mimetypes.guess_type(str(f))[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(b - a + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.end_headers()
        with f.open("rb") as fh:
            fh.seek(a)
            left = b - a + 1
            while left > 0:
                buf = fh.read(min(1 << 20, left))
                if not buf:
                    break
                try:
                    self.wfile.write(buf)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(buf)

    def do_POST(self):
        if urlparse(self.path).path != "/api/decide":
            return self._json({"error": "not found"}, 404)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
            it = queue.decide(d["slot_id"], d["decision"], d.get("note", ""), d.get("hook"), d.get("who", ""))
            log(f"review: {d.get('who') or 'someone'} → {d['decision']} {d['slot_id']}")
            self._json({"ok": True, "status": it["status"]})
        except Exception as e:
            self._json({"ok": False, "error": str(e)}, 400)


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    srv = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"
    log(f"review page: {url}  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Review · Fan-Page Factory</title><style>
:root{--bg:#0B0D11;--s:#14171D;--r:#1B1F27;--l:#262B35;--fg:#E9ECF2;--m:#969EAD;--f:#626A79;--a:#7C6CFF;--ok:#3FBF74;--w:#E6A33C;--bad:#E5484D;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 Inter,-apple-system,system-ui,sans-serif}
header{position:sticky;top:0;z-index:2;background:var(--bg);border-bottom:1px solid var(--l);padding:12px 18px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
h1{font-size:18px;margin:0 12px 0 0}button,select,input,textarea{font:inherit;color:var(--fg);background:var(--s);border:1px solid var(--l);border-radius:8px;padding:6px 11px}
button{cursor:pointer}button.on{background:var(--a);border-color:var(--a)}.who{margin-left:auto;width:150px}
main{max-width:1180px;margin:0 auto;padding:18px;display:flex;flex-direction:column;gap:18px}
.card{display:grid;grid-template-columns:minmax(0,340px) minmax(0,1fr);gap:20px;background:var(--s);border:1px solid var(--l);border-radius:14px;padding:16px}
.card.cur{border-color:var(--a);box-shadow:0 0 0 1px var(--a)}video{width:100%;aspect-ratio:9/16;background:#000;border-radius:10px}
.info{display:flex;flex-direction:column;gap:10px;min-width:0}.top{display:flex;gap:8px;align-items:center;flex-wrap:wrap;color:var(--m)}
.pill{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.05em;padding:2px 8px;border-radius:5px;background:var(--r)}
.kind{background:var(--a);color:#fff}textarea{width:100%;resize:vertical}.hook{font-size:17px;font-weight:600}
.reason{color:var(--m);margin:0}blockquote{margin:0;padding-left:10px;border-left:2px solid var(--l)}
.gates{display:flex;flex-wrap:wrap;gap:5px}.g{font-size:12px;padding:2px 7px;border-radius:5px;background:var(--r)}
.g.pass{color:var(--ok)}.g.fail{color:var(--bad)}.g.wait{color:var(--w)}.acts{display:flex;gap:8px;flex-wrap:wrap}
.acts .ap{background:var(--ok);border-color:var(--ok);color:#06210f}.acts .rj{border-color:var(--bad);color:var(--bad)}
kbd{font-family:ui-monospace,Menlo,monospace;font-size:11px;border:1px solid var(--l);border-radius:4px;padding:0 4px;margin-left:4px;color:var(--m)}
.done{opacity:.45}.msg{color:var(--m)}.prob{color:var(--w);font-size:13px}@media(max-width:760px){.card{grid-template-columns:1fr}}
</style></head><body>
<header><h1>Review</h1><button data-s="review" class="on">To review</button><button data-s="held">Held</button><button data-s="approved">Approved</button>
<span class="msg" id="msg"></span><input class="who" id="who" placeholder="your name"></header><main id="list"></main>
<script>
let scope="review",items=[],cur=0;const who=document.getElementById("who");who.value=localStorage.who||"";who.oninput=()=>localStorage.who=who.value;
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
async function load(){items=await (await fetch("/api/items?scope="+scope)).json();cur=0;draw();}
function draw(){const L=document.getElementById("list");document.getElementById("msg").textContent=items.length+" item(s)";
L.innerHTML=items.map((it,i)=>`<section class="card ${i===cur?"cur":""}" id="c${i}">
${it.video?`<video controls preload="metadata" poster="${it.thumb}" src="${it.video}"></video>`:"<div>no render yet</div>"}
<div class="info"><div class="top"><span class="pill kind">${esc(it.kind)}</span><b>${esc(it.page)}</b><span>${esc((it.when||"").replace("T"," ").slice(0,16))}</span>
<span>score ${esc(it.score)}/10</span><span>${esc(it.template)}</span><span>♪ ${esc(it.track||"no music")}</span></div>
<label class="msg">Hook (edit to fix; an edited hook is re-rendered)</label><textarea class="hook" rows="2" id="h${i}">${esc(it.hook)}</textarea>
<p class="reason">${esc(it.reason)}</p><blockquote>${esc(it.quote)}</blockquote>
<div class="msg">${esc(it.source_name)} @ ${esc(it.at)} · ${esc(it.duration)} s · ${esc(it.slot_id)}</div>
<div class="gates">${Object.entries(it.gates||{}).map(([k,v])=>`<span class="g ${v.result}" title="${esc(v.why)}">${k}</span>`).join("")}</div>
${Object.keys(it.problems||{}).length?`<div class="prob">${Object.entries(it.problems).map(([k,v])=>esc(k+": "+v)).join("<br>")}</div>`:""}
<textarea rows="2" id="n${i}" placeholder="Note for Changes (travels with the video back to the edit)"></textarea>
<div class="acts"><button class="ap" onclick="decide(${i},'approve')">Approve<kbd>A</kbd></button>
<button onclick="decide(${i},'changes')">Changes<kbd>C</kbd></button><button class="rj" onclick="decide(${i},'reject')">Reject<kbd>R</kbd></button></div></div></section>`).join("")||"<p class='msg'>Nothing here.</p>";}
async function decide(i,d){const it=items[i];if(d==="changes"&&!document.getElementById("n"+i).value.trim()){document.getElementById("n"+i).focus();return;}
const r=await (await fetch("/api/decide",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({slot_id:it.slot_id,decision:d,
note:document.getElementById("n"+i).value,hook:document.getElementById("h"+i).value,who:who.value})})).json();
if(!r.ok){alert(r.error);return;}document.getElementById("c"+i).classList.add("done");document.getElementById("msg").textContent=it.slot_id+" → "+r.status;move(1);}
function move(k){cur=Math.max(0,Math.min(items.length-1,cur+k));document.querySelectorAll(".card").forEach((c,i)=>c.classList.toggle("cur",i===cur));
const c=document.getElementById("c"+cur);if(c)c.scrollIntoView({behavior:"smooth",block:"center"});}
document.addEventListener("keydown",e=>{if(["TEXTAREA","INPUT"].includes(document.activeElement.tagName))return;
const k=e.key.toLowerCase();if(k==="j")move(1);else if(k==="k")move(-1);else if(k==="a")decide(cur,"approve");else if(k==="c")decide(cur,"changes");else if(k==="r")decide(cur,"reject");});
document.querySelectorAll("header button[data-s]").forEach(b=>b.onclick=()=>{scope=b.dataset.s;document.querySelectorAll("header button[data-s]").forEach(x=>x.classList.toggle("on",x===b));load();});
load();</script></body></html>"""
