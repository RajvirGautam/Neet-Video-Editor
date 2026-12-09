"""The local server: http://<studio PC>:8770 on the office network. Every video the studio ever made, from the
archive: browse, search, watch (seekable), download with its gates report, and bring one back to the dashboard.

    /                         the library (search ?q=, kind ?kind=, where ?where=cloud|pc)
    /reel/<id>                one reel: the player, every version, the gates report, failed PYQ attempts
    /file/<id>/<v>/<name>     video.mp4 | thumb.jpg | gates.json (Range requests; ?dl=1 downloads)
    /attempt/<id>/<stamp>/<name>
    /api/reels?q=             the library as JSON
    /api/status               what the service is doing
    POST /api/restore/<id>    bring it back to the dashboard (queued; the service uploads it)
Read-only apart from "bring it back". Nothing on the page is ever deleted from here.
"""
from __future__ import annotations

import html
import json
import mimetypes
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import archive as A
from . import sync as S
from .common import NOW, STUDIO_PAGE, PcError, lan_url, log, settings, version

FILES = {"video.mp4": "video/mp4", "thumb.jpg": "image/jpeg", "gates.json": "application/json",
         "request.json": "application/json"}
KINDS = {"fan_edit": "Fan edit", "mahol": "Mahol", "moment": "Moment", "avatar": "Avatar", "pyq": "PYQ",
         "montage": "Montage"}
STATUS = {"planned": "Being made", "rendering": "Being made", "review": "To review", "changes": "Changes asked",
          "approved": "Ready to upload", "posted": "Posted", "rejected": "Rejected", "failed": "Failed"}
e = html.escape


def _size(n) -> str:
    n = float(n or 0)
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


def _latest(rec: dict) -> dict | None:
    vs = A.versions(rec)
    cur = (rec.get("media") or {}).get("v")
    return next((x for x in vs if str(x.get("v")) == str(cur)), vs[-1] if vs else None)


def _match(rec: dict, q: str, kind: str, where: str) -> bool:
    if kind and rec.get("kind") != kind:
        return False
    if where == "cloud" and not rec.get("cloud"):
        return False
    if where == "pc" and rec.get("cloud"):
        return False
    if not q:
        return True
    hay = " ".join(str(rec.get(k) or "") for k in ("id", "title", "subject", "caption", "kind", "status"))
    hay += " " + " ".join(rec.get("hashtags") or [])
    return all(w in hay.lower() for w in q.lower().split())


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#0f1115;--mute:#5f6673;--line:#e3e6eb;--acc:#065fd4;--ok:#0a7d38;--bad:#c5221f;--warn:#9a6700}
@media (prefers-color-scheme:dark){:root{--bg:#0f0f10;--card:#1c1d20;--ink:#f1f1f1;--mute:#a3a8b3;--line:#2d2f34;--acc:#3ea6ff;--ok:#3fb871;--bad:#ff6b63;--warn:#e3b341}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans Devanagari",sans-serif;background:var(--bg);color:var(--ink)}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
header{display:flex;gap:16px;align-items:center;padding:12px 20px;background:var(--card);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:2}
header h1{font-size:18px;margin:0;white-space:nowrap}header form{flex:1;display:flex;gap:8px;max-width:720px}
input,select,button{font:inherit;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}
input[type=search]{flex:1}button{cursor:pointer}button.pri{background:var(--acc);color:#fff;border-color:var(--acc)}
main{padding:20px;max-width:1280px;margin:0 auto}.mute{color:var(--mute)}.small{font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:16px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden;display:block;color:inherit}
.tile:hover{text-decoration:none;border-color:var(--acc)}.tile .th{aspect-ratio:9/16;background:#000 center/cover no-repeat;display:flex;align-items:center;justify-content:center;color:#888}
.tile .t{padding:8px 10px}.tile .t b{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-weight:600}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;border:1px solid var(--line);color:var(--mute);margin-right:4px}
.pill.cloud{color:var(--acc);border-color:var(--acc)}.pill.ok{color:var(--ok);border-color:var(--ok)}.pill.bad{color:var(--bad);border-color:var(--bad)}
.row{display:flex;gap:24px;flex-wrap:wrap}.player{flex:0 0 360px}.player video{width:360px;max-width:100%;aspect-ratio:9/16;background:#000;border-radius:12px}
.info{flex:1;min-width:300px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:14px}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top;font-size:14px}
.pass{color:var(--ok)}.fail{color:var(--bad);font-weight:600}.skip{color:var(--mute)}pre{white-space:pre-wrap;margin:0;font:inherit}
"""


def page(title: str, body: str, q: str = "") -> bytes:
    st = S.LAST.get("mirror") or {}
    s = A.stats()
    foot = (f"The studio PC keeps {s['reels']} reels · {s['videos']} videos · {s['gb']} GB"
            + (f" · last mirror {e(str(st.get('at', ''))[:16].replace('T', ' '))} UTC" if st else ""))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · Studio PC</title><style>{CSS}</style></head><body>
<header><h1><a href="/" style="color:inherit">🎬 Studio PC library</a></h1>
<form action="/" method="get"><input type="search" name="q" value="{e(q)}" placeholder="Search titles, question IDs, teachers, hashtags">
<button class="pri">Search</button></form><a href="{STUDIO_PAGE}" target="_blank" rel="noopener">Dashboard ↗</a></header>
<main>{body}<p class="mute small" style="margin-top:28px">{foot}</p></main></body></html>""".encode()


def library(qs: dict) -> bytes:
    q, kind, where = (qs.get(k, [""])[0].strip() for k in ("q", "kind", "where"))
    recs = [r for r in A.records() if _match(r, q, kind, where)]
    opts = "".join(f'<option value="{k}"{" selected" if k == kind else ""}>{v}</option>' for k, v in KINDS.items())
    wopts = "".join(f'<option value="{k}"{" selected" if k == where else ""}>{v}</option>'
                    for k, v in (("", "Everywhere"), ("cloud", "Also on the dashboard"), ("pc", "Only on this PC")))
    tiles = []
    for r in recs[:600]:
        x = _latest(r)
        th = (f'style="background-image:url(/file/{e(r["id"])}/{e(str(x["v"]))}/thumb.jpg)"' if x and x.get("thumb")
              else "")
        where_pill = '<span class="pill cloud">dashboard</span>' if r.get("cloud") else '<span class="pill">PC only</span>'
        tiles.append(f"""<a class="tile" href="/reel/{e(r['id'])}"><div class="th" {th}>{'' if th else 'no video kept'}</div>
<div class="t"><b>{e(r.get('title') or r['id'])}</b><div class="small mute">{e(KINDS.get(r.get('kind'), r.get('kind') or ''))}
 · {e(STATUS.get(r.get('status'), r.get('status') or ''))}</div><div>{where_pill}<span class="pill">{len(A.versions(r))} video{'s' if len(A.versions(r)) != 1 else ''}</span></div></div></a>""")
    body = f"""<form action="/" method="get" style="display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap">
<input type="hidden" name="q" value="{e(q)}"><select name="kind" onchange="this.form.submit()"><option value="">All kinds</option>{opts}</select>
<select name="where" onchange="this.form.submit()">{wopts}</select><span class="mute" style="align-self:center">{len(recs)} reel{'s' if len(recs) != 1 else ''}</span></form>
<div class="grid">{''.join(tiles) or '<p class="mute">Nothing here yet.</p>'}</div>"""
    return page("Library", body, q)


def gates_table(rep: dict) -> str:
    if not rep:
        return '<p class="mute">No gates report.</p>'
    rows = []
    for g in rep.get("gates", []):
        res = g.get("result", "")
        detail = e(str(g.get("value") or ""))
        if g.get("need") and detail:
            detail += f" <span class='mute'>(needs {e(str(g['need']))})</span>"
        extra = "".join(f"<div class='small'>{e(lbl)}{e(str(g[k]))}</div>" for k, lbl in
                        (("why", ""), ("fix", "Fix: "), ("waived", "Waived: ")) if g.get(k))
        rows.append(f"<tr><td class='{e(res)}'>{e(res)}</td><td>{e(g.get('label') or g.get('name', ''))}</td>"
                    f"<td>{detail}{extra}</td></tr>")
    ok = rep.get("ok")
    head = (f"<p><span class='pill {'ok' if ok else 'bad'}'>{'passed' if ok else 'not passed'}</span> "
            f"{e(rep.get('summary', ''))} <span class='mute small'>· {e(str(rep.get('at', '')))} · "
            f"{e(str(rep.get('machine', '')))}</span></p>")
    return head + "<table>" + "".join(rows) + "</table>"


def reel_page(rid: str) -> bytes | None:
    rec = A.load(rid)
    if not rec:
        return None
    x = _latest(rec)
    vdir = A.version_dir(rid, x["v"]) if x else None
    player = (f'<video controls preload="metadata" src="/file/{e(rid)}/{e(str(x["v"]))}/video.mp4"'
              + (f' poster="/file/{e(rid)}/{e(str(x["v"]))}/thumb.jpg"' if x.get("thumb") else "") + "></video>"
              if x else '<div class="card mute">This video was removed from the cloud before the studio PC kept videos.</div>')
    m = rec.get("media") or {}
    if rec.get("cloud"):
        where = f'<p><span class="pill cloud">on the dashboard</span> <a href="{STUDIO_PAGE}/#/reel/{e(rid)}" target="_blank" rel="noopener">Open on the dashboard ↗</a></p>'
    else:
        where = ('<p><span class="pill">only on this PC</span> <span class="mute small">'
                 + (f"moved here {e(str(m.get('removed_at', ''))[:10])}" if m.get("removed_at") else "")
                 + "</span></p>")
        if x:
            where += (f'<form method="post" action="/api/restore/{e(rid)}" onsubmit="return go(this)">'
                      '<button class="pri">Bring it back to the dashboard</button> <span id="rs" class="mute small"></span></form>'
                      '<script>function go(f){fetch(f.action,{method:"POST"}).then(r=>r.json()).then(j=>{'
                      'document.getElementById("rs").textContent=j.message||j.error})'
                      '.catch(()=>{document.getElementById("rs").textContent="The studio PC didn\'t answer."});return false}</script>')
    vers = []
    for v in reversed(A.versions(rec)):
        base = f"/file/{e(rid)}/{e(str(v['v']))}"
        vers.append(f"<tr><td>{e(str(v['v']))}{' <span class=pill>current</span>' if str(v['v']) == str(m.get('v')) else ''}</td>"
                    f"<td>{_size(v.get('bytes'))}</td><td>{e(str(v.get('at', ''))[:16].replace('T', ' '))}</td>"
                    f"<td><a href='{base}/video.mp4?dl=1'>video</a>"
                    + (f" · <a href='{base}/thumb.jpg?dl=1'>thumbnail</a>" if v.get("thumb") else "")
                    + (f" · <a href='{base}/gates.json?dl=1'>gates report</a>" if v.get("gates") else "") + "</td></tr>")
    rep = A.read_json(vdir / "gates.json", {}) if vdir else {}
    if not rep:
        rep = (rec.get("extra") or {}).get("gates") or {}
    atts = []
    for at in reversed(rec.get("attempts") or []):
        d = A.reel_dir(rid) / "attempts" / str(at.get("stamp"))
        r = A.read_json(d / "gates.json", {}) or {}
        atts.append(f"<details class='card'><summary>{e(str(at.get('at', ''))[:16].replace('T', ' '))} · "
                    f"<span class='fail'>failed</span> · {e(r.get('summary', ''))} · "
                    f"<a href='/attempt/{e(rid)}/{e(str(at.get('stamp')))}/video.mp4?dl=1'>video</a></summary>"
                    f"{gates_table(r)}</details>")
    tags = " ".join("#" + t for t in rec.get("hashtags") or [])
    body = f"""<p><a href="/">← Library</a></p><div class="row"><div class="player">{player}</div><div class="info">
<div class="card"><h2 style="margin:0 0 6px">{e(rec.get('title') or rid)}</h2>
<div class="mute">{e(KINDS.get(rec.get('kind'), rec.get('kind') or ''))} · {e(rec.get('subject') or '')} ·
{e(STATUS.get(rec.get('status'), rec.get('status') or ''))}{(' · <a href="' + e(rec['posted_url']) + '" target="_blank" rel="noopener">posted ↗</a>') if str(rec.get('posted_url') or '').startswith('http') else ''}</div>
{where}<pre class="small">{e(rec.get('caption') or '')}</pre><p class="small mute">{e(tags)}</p>
<p class="small mute">id {e(rid)} · made {e(str(rec.get('created_at') or '')[:10])}</p></div>
<div class="card"><h3 style="margin-top:0">Gates</h3>{gates_table(rep)}</div>
<div class="card"><h3 style="margin-top:0">Every version kept here</h3>
<table><tr><th>Version</th><th>Size</th><th>Kept</th><th>Download</th></tr>{''.join(vers) or '<tr><td colspan=4 class=mute>none</td></tr>'}</table></div>
{('<h3>Uploads that failed their gates</h3>' + ''.join(atts)) if atts else ''}</div></div>"""
    return page(rec.get("title") or rid, body)


class Handler(BaseHTTPRequestHandler):
    server_version = "StudioPC/1"

    def log_message(self, fmt, *args):            # quiet: the service log has what matters
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8", extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, data) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _file(self, f: Path, download: bool, name: str) -> None:
        if not f.is_file():
            return self._send(404, b"not here")
        size = f.stat().st_size
        ctype = FILES.get(f.name) or mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:                                   # the last N bytes
                start = max(0, size - int(m.group(2)))
            if start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            q = urllib.parse.quote(name)
            self.send_header("Content-Disposition", f"attachment; filename=\"{name.encode('ascii', 'replace').decode()}\"; filename*=UTF-8''{q}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with f.open("rb") as fh:
            fh.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (ConnectionError, OSError):      # the browser seeked away: normal for video
                pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(u.query)
        p = [urllib.parse.unquote(x) for x in u.path.split("/") if x]
        try:
            if not p:
                return self._send(200, library(qs))
            if p[0] == "reel" and len(p) == 2:
                body = reel_page(A.check_id(p[1]))
                return self._send(200, body) if body else self._send(404, page("Not here", "<p>No such reel on this PC.</p>"))
            if p[0] in ("file", "attempt") and len(p) == 4 and p[3] in FILES:
                rid = A.check_id(p[1])
                if p[0] == "file":
                    d = A.version_dir(rid, p[2])
                else:
                    if not A.STAMP.match(p[2]):
                        return self._send(404, b"not here")
                    d = A.reel_dir(rid) / "attempts" / p[2]
                ext = Path(p[3]).suffix
                nice = f"{rid}-v{p[2]}{'-gates' if p[3] == 'gates.json' else ''}{ext}"
                return self._file(d / p[3], bool(qs.get("dl")), nice)
            if p == ["api", "reels"]:
                q = qs.get("q", [""])[0]
                return self._json(200, [{k: r.get(k) for k in ("id", "kind", "subject", "status", "title", "cloud",
                                                                 "updated_at")} | {"versions": len(A.versions(r))}
                                         for r in A.records() if _match(r, q, "", "")])
            if p == ["api", "status"]:
                return self._json(200, {"busy": NOW.get("busy"), "note": NOW.get("note"), "version": version(),
                                        "archive": A.stats(), "mirror": S.LAST.get("mirror"),
                                        "retention": S.LAST.get("retention"), "url": lan_url()})
            if p == ["healthz"]:
                return self._send(200, b"ok", "text/plain")
            return self._send(404, page("Not here", "<p>Nothing at this address.</p>"))
        except PcError as ex:
            return self._send(400, page("Not here", f"<p>{e(str(ex))}</p>"))

    def do_POST(self):
        p = [urllib.parse.unquote(x) for x in urllib.parse.urlsplit(self.path).path.split("/") if x]
        if len(p) == 3 and p[:2] == ["api", "restore"]:
            try:
                rid = A.check_id(p[2])
            except PcError as ex:
                return self._json(400, {"error": str(ex)})
            rec = A.load(rid)
            if not rec:
                return self._json(404, {"error": "No such reel on this PC."})
            if rec.get("cloud"):
                return self._json(200, {"message": "It's already on the dashboard."})
            if not any(A.has_copy(rid, x.get("v")) for x in A.versions(rec)):
                return self._json(409, {"error": "This PC doesn't have its video."})
            S.LOCAL_RESTORES.put((rid, f"{self.client_address[0]} (studio PC library)"))
            log(f"server: {self.client_address[0]} asked to bring {rid} back")
            return self._json(202, {"message": "Asked: it'll be back on the dashboard within a minute or two."})
        return self._json(404, {"error": "Nothing at this address."})


def serve(host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    s = settings()
    srv = ThreadingHTTPServer((host or s["server_host"], int(port if port is not None else s["server_port"])), Handler)
    srv.daemon_threads = True
    NOW["port"] = srv.server_address[1]              # the port it really got (0 in the settings = any free one)
    threading.Thread(target=srv.serve_forever, daemon=True, name="studio-pc-server").start()
    return srv
