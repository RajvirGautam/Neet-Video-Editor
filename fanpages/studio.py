"""The studio: the manager's page for reels (`fp studio`, http://127.0.0.1:8770).

- **To review:** watch each reel; fix the on-screen text, title, caption and hashtags; choose the
  page; swap the music (the drop moves with it); ask for other shots; then **Pass for upload**,
  **Ask for changes** (with a note) or **Reject**.
- **Ready to upload:** everything passed. Copy the title and caption, download the video, and
  mark it posted with its link. `fp publish` posts these too, once the page is set up in
  config/pages.json and connected (`fp auth`); it's a dry run unless `--live`.
- **New reel:** a teacher's fan edit or a mahol montage, planned on the music, words by Claude.
- **Add music:** upload an audio file; its beat and drops are found and it joins the track list.

Renders run one at a time in the background. Everything is saved in data/reels/<id>/reel.json the
moment it changes.

**Sharing it.** `--host 0.0.0.0` lets others on the same network open it (or a tunnel puts it on
the internet). Then a password is required: set `studio_password` in config/settings.local.json
(not in git) or FP_STUDIO_PASSWORD. The browser asks for it once (any user name).
`"studio_open": true` (or FP_STUDIO_OPEN=1) turns the password off: anyone with the link can use it.
"""
from __future__ import annotations

import json
import mimetypes
import queue as _queue
import re
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import config, music, reels
from .util import StepError, log, read_json

MONTAGE = config.DATA / "montage"
MAX_UPLOAD = 60 * 1024 * 1024
MIN_FREE_GB = 0.8                 # below this, no new renders (a full disk can take the Mac down)


def _disk_ok() -> None:
    import shutil
    free = shutil.disk_usage(config.DATA).free / 1e9
    if free < MIN_FREE_GB:
        raise StepError(f"The Mac's disk is nearly full ({free:.1f} GB free). Free some space on it before making or "
                        f"re-rendering reels; everything else here still works.")


# ── the background worker (renders, plans, words) ────────────────────────────
class Worker:
    def __init__(self):
        self.q: _queue.Queue = _queue.Queue()
        self.current = ""
        self.waiting: list[str] = []
        self.last_error = ""
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, label: str, fn) -> None:
        self.waiting.append(label)
        self.q.put((label, fn))

    def _run(self):
        while True:
            label, fn = self.q.get()
            self.waiting.remove(label)
            self.current = label
            try:
                fn()
            except Exception as e:                      # a failed job must not stop the worker
                self.last_error = f"{label}: {e}"
                log(f"studio: {label} failed: {e}\n{traceback.format_exc()[-800:]}")
            self.current = ""

    def state(self) -> dict:
        return {"busy": self.current, "waiting": list(self.waiting), "error": self.last_error}


WORK: Worker | None = None


def _render_job(rid: str, who: str):
    return lambda: reels.render(rid, who)


def _new_job(kind: str, person: str | None, track: str | None, who: str):
    def go():
        r = reels.create(kind, person, track, who)
        try:
            reels.write_text([r["id"]])
        except StepError as e:
            log(f"studio: words for {r['id']}: {e}")
        reels.render(r["id"], who)
    return go


# ── what the page shows ──────────────────────────────────────────────────────
def _summary(r: dict) -> dict:
    v = MONTAGE / r["id"] / "video.mp4"
    return {k: r.get(k) for k in ("id", "kind", "subject", "status", "title", "on_screen_text", "duration", "updated",
                                  "created", "page", "needs_render", "note")} | {
        "thumb": f"/media/{r['id']}/thumb.jpg" if (MONTAGE / r["id"] / "thumb.jpg").exists() else None,
        "has_video": v.exists(), "track": (r.get("track") or {}).get("name")}


def _detail(r: dict) -> dict:
    p = read_json(reels.REELS / r["id"] / "plan.json", {}) or {}
    v = MONTAGE / r["id"] / "video.mp4"
    out = dict(r)
    out.update({"video": f"/media/{r['id']}/video.mp4?v={int(v.stat().st_mtime)}" if v.exists() else None,
                "thumb": f"/media/{r['id']}/thumb.jpg" if (MONTAGE / r["id"] / "thumb.jpg").exists() else None,
                "download": f"/download/{r['id']}" if v.exists() else None,
                "plan_clips": [{k: c.get(k) for k in ("role", "who", "beats", "path", "start", "note")} for c in p.get("clips", [])],
                "period": (p.get("music") or {}).get("period")})
    return out


def _pages() -> list[dict]:
    pf = config.CONFIG / "pages.json"
    data = read_json(pf, {}) or {}
    return [{"id": p["id"], "name": p.get("name", p["id"]), "handle": p.get("handle", "")} for p in data.get("pages", [])]


_TRACKS: list[dict] = []


def _tracks(refresh: bool = False) -> list[dict]:
    global _TRACKS
    if refresh or not _TRACKS:
        _TRACKS = [{k: t[k] for k in ("name", "file", "bpm", "hype", "source", "duration")} |
                   {"drop": (t["drops"][0]["t"] if t["drops"] else None)} for t in music.tracks()]
    return _TRACKS


def _state() -> dict:
    rs = reels.all_reels()
    counts = {}
    for r in rs:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"reels": [_summary(r) for r in rs], "counts": counts, "worker": WORK.state() if WORK else {},
            "pages": _pages()}


def _safe_name(s: str) -> str:
    s = re.sub(r"#\w+", "", s or "").strip()
    s = re.sub(r"[\\/:*?\"<>|\n\r\t]+", " ", s).strip()
    return (s[:80] or "reel")


# ── HTTP ─────────────────────────────────────────────────────────────────────
PASSWORD = ""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _allowed(self) -> bool:
        """Basic auth when a password is set (any user name)."""
        if not PASSWORD:
            return True
        import base64
        import hmac
        h = self.headers.get("Authorization") or ""
        if h.startswith("Basic "):
            try:
                given = base64.b64decode(h[6:]).decode("utf-8", "replace").split(":", 1)[1]
            except Exception:
                given = ""
            if hmac.compare_digest(given.encode(), PASSWORD.encode()):
                return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Reels Studio", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _file(self, f: Path, download_name: str | None = None):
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
        if download_name:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(download_name)}")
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

    def do_GET(self):
        if not self._allowed():
            return
        u = urlparse(self.path)
        path = u.path
        try:
            if path == "/":
                body = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/state":
                self._json(_state())
            elif path == "/api/options":
                self._json({"people": reels.people_with_clips(), "tracks": _tracks(), "kinds": reels.KINDS,
                            "pages": _pages()})
            elif m := re.match(r"^/api/reel/([\w-]+)$", path):
                self._json(_detail(reels.get(m.group(1))))
            elif m := re.match(r"^/media/([\w-]+)/(video\.mp4|thumb\.jpg)$", path):
                f = MONTAGE / m.group(1) / m.group(2)
                if not f.exists():
                    return self._json({"error": "not found"}, 404)
                self._file(f)
            elif m := re.match(r"^/download/([\w-]+)$", path):
                r = reels.get(m.group(1))
                f = MONTAGE / r["id"] / "video.mp4"
                if not f.exists():
                    return self._json({"error": "not rendered"}, 404)
                self._file(f, _safe_name(r.get("title") or r["id"]) + ".mp4")
            elif path == "/media/track":
                want = parse_qs(u.query).get("f", [""])[0]
                if want not in {t["file"] for t in _tracks()}:        # only tracks from the list
                    return self._json({"error": "not found"}, 404)
                self._file(Path(want))
            else:
                self._json({"error": "not found"}, 404)
        except StepError as e:
            self._json({"ok": False, "error": str(e)}, 400)

    def do_POST(self):
        if not self._allowed():
            return
        u = urlparse(self.path)
        path = u.path
        try:
            if path == "/api/music/upload":
                _disk_ok()
                n = int(self.headers.get("Content-Length") or 0)
                if not n or n > MAX_UPLOAD:
                    raise StepError("the file is empty or over 60 MB")
                name = Path(parse_qs(u.query).get("name", ["track.mp3"])[0]).name
                stem, ext = Path(name).stem, Path(name).suffix.lower()
                if ext not in music.AUDIO_EXT:
                    raise StepError(f"not an audio file ({ext}); use mp3, wav, m4a, aac, flac or ogg")
                stem = re.sub(r"[^\w .()&'-]+", "", stem).strip()[:80] or "track"
                music.UPLOADS.mkdir(parents=True, exist_ok=True)
                dest = music.UPLOADS / f"{stem}{ext}"
                dest.write_bytes(self.rfile.read(n))
                try:
                    a = music.analyse(dest)
                except StepError:
                    dest.unlink(missing_ok=True)
                    raise
                if a["duration"] < music.MIN_TRACK_S:
                    dest.unlink(missing_ok=True)
                    raise StepError(f"that's {a['duration']:.0f} s; a track needs at least {music.MIN_TRACK_S} s")
                _tracks(refresh=True)
                log(f"studio: added track {dest.name} ({a['bpm']} BPM, {len(a['drops'])} drops)")
                return self._json({"ok": True, "track": {"name": a["name"], "file": str(dest), "bpm": a["bpm"],
                                                         "drops": len(a["drops"]), "hype": a["hype"]}})
            d = self._body()
            who = (d.get("who") or "").strip()[:40]
            if path == "/api/new":
                _disk_ok()
                kind = d.get("kind")
                if kind not in reels.KINDS:
                    raise StepError("choose what kind of reel")
                person = d.get("person") or None
                if kind == "fan_edit" and not person:
                    raise StepError("choose a teacher")
                WORK.add(f"new {reels.KINDS[kind].lower()}{' · ' + person if person else ''}",
                         _new_job(kind, person, d.get("track") or None, who))
                return self._json({"ok": True})
            m = re.match(r"^/api/reel/([\w-]+)/(edit|decide|render|music|replan|words)$", path)
            if not m:
                return self._json({"error": "not found"}, 404)
            rid, act = m.groups()
            if act in ("render", "music", "replan"):
                _disk_ok()
            r = reels.get(rid)
            if (r.get("status") == "rendering" or reels.rendering_elsewhere(rid)) and act in ("render", "music", "replan"):
                raise StepError("it's rendering; wait for it to finish")
            if act == "edit":
                r = reels.edit(rid, d.get("fields") or {}, who)
            elif act == "decide":
                if d.get("decision") == "approve" and r.get("needs_render"):
                    raise StepError("the on-screen text changed: re-render first, then pass it")
                r = reels.decide(rid, d.get("decision", ""), who, d.get("note", ""), d.get("url", ""))
            elif act == "render":
                r.pop("needs_render", None)
                r["status"] = "planned"
                reels.save(r, "re-render asked", who)
                WORK.add(f"render {rid}", _render_job(rid, who))
            elif act == "music":
                r = reels.set_music(rid, d["track"], who)
                r.pop("needs_render", None)
                reels.save(r)
                WORK.add(f"render {rid} (new music)", _render_job(rid, who))
            elif act == "replan":
                WORK.add(f"new shots for {rid}", lambda: (reels.replan(rid, who), reels.render(rid, who)))
            elif act == "words":
                WORK.add(f"words for {rid}", lambda: reels.write_text([rid], only_empty=False))
            return self._json({"ok": True, "reel": _detail(reels.get(rid))})
        except StepError as e:
            self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:
            log(f"studio: {path}: {e}")
            self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)


def serve(host: str = "127.0.0.1", port: int = 8770, open_browser: bool = True) -> None:
    global WORK, PASSWORD
    import os
    is_open = bool(os.environ.get("FP_STUDIO_OPEN") or config.settings().get("studio_open"))
    PASSWORD = "" if is_open else (os.environ.get("FP_STUDIO_PASSWORD") or config.settings().get("studio_password") or "")
    if config.settings().get("cloud_url"):
        log(f"studio: the studio is in the cloud now ({config.settings().get('cloud_page_url') or 'scripts/cloud.sh url'}); "
            "edits made on this local page don't reach it")
    if is_open:
        log("studio: open to anyone with the link (studio_open is on; no password)")
    if host not in ("127.0.0.1", "localhost", "::1") and not PASSWORD and not is_open:
        raise StepError("the studio would be open to other machines with no password: set studio_password in "
                        "config/settings.local.json (or FP_STUDIO_PASSWORD) first")
    WORK = Worker()
    for r in reels.all_reels():                          # renders cut off by a restart: do them again
        if r.get("status") == "rendering" and not reels.rendering_elsewhere(r["id"]):
            WORK.add(f"render {r['id']} (resumed)", _render_job(r["id"], "studio"))
    srv = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"
    log(f"studio: {url}  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Reels Studio · Arivihan fan pages</title><style>
:root{--bg:#0B0D11;--s:#14171D;--r:#1B1F27;--l:#262B35;--fg:#E9ECF2;--m:#969EAD;--f:#626A79;--a:#7C6CFF;--ok:#3FBF74;--w:#E6A33C;--bad:#E5484D;--drop:#FF4D6D;color-scheme:dark}
*{box-sizing:border-box;min-width:0}html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 Inter,-apple-system,system-ui,sans-serif;display:flex;flex-direction:column;overflow:hidden}
button,select,input,textarea{font:inherit;color:var(--fg);background:var(--s);border:1px solid var(--l);border-radius:8px;padding:7px 11px;max-width:100%}
button,.btn{cursor:pointer;white-space:nowrap}button:hover,.btn:hover{border-color:#3a4150}button:disabled{opacity:.45;cursor:default}
.btn{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--l);border-radius:8px;padding:7px 11px;background:var(--s);color:var(--fg);text-decoration:none;font-size:14px}
button.pri{background:var(--ok);border-color:var(--ok);color:#06210f;font-weight:600}button.acc{background:var(--a);border-color:var(--a);color:#fff}
button.bad{color:var(--bad);border-color:#5a2a2c}textarea{width:100%;resize:vertical}input:not([type]),input[type=text]{width:100%}
select{text-overflow:ellipsis}
/* header: brand · tabs (scroll sideways when narrow) · actions; on small screens the tabs get their own row */
header{display:flex;align-items:center;gap:8px 14px;padding:10px 16px;border-bottom:1px solid var(--l)}
h1{font-size:17px;margin:0;letter-spacing:-.01em;white-space:nowrap;flex:none}
.tabs{flex:1 1 auto;display:flex;gap:4px;overflow-x:auto;scrollbar-width:none;padding:2px 0}.tabs::-webkit-scrollbar{display:none}
.tabs button{border-color:transparent;background:none;color:var(--m);flex:none}.tabs button.on{background:var(--r);color:var(--fg);border-color:var(--l)}
.n{display:inline-block;min-width:18px;padding:0 5px;margin-left:5px;border-radius:9px;background:var(--l);font-size:11px;text-align:center;color:var(--fg)}
.hacts{flex:none;display:flex;gap:8px;align-items:center}.who{width:130px!important}
.work{padding:6px 16px;border-bottom:1px solid var(--l);color:var(--m);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.work:empty{display:none}.work b{color:var(--w);font-weight:500}
.app{flex:1;display:grid;grid-template-columns:320px minmax(0,1fr);min-height:0}
/* the reel list */
.list{border-right:1px solid var(--l);overflow-y:auto;overflow-x:hidden;padding:10px;display:flex;flex-direction:column;gap:8px}
.item{display:grid;grid-template-columns:54px minmax(0,1fr);gap:10px;padding:8px;border:1px solid var(--l);border-radius:10px;background:var(--s);cursor:pointer;text-align:left;white-space:normal;width:100%;flex:none}
.item.cur{border-color:var(--a);box-shadow:0 0 0 1px var(--a)}.item img,.item .ph{width:54px;height:96px;object-fit:cover;border-radius:6px;background:#000;display:block}
.item .t{font-weight:600;font-size:13px;line-height:1.3;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.item .s{color:var(--m);font-size:12px;margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pill{display:inline-block;font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;padding:2px 7px;border-radius:5px;background:var(--r);color:var(--m);white-space:nowrap}
.pill.review{background:#2a2550;color:#B9B0FF}.pill.approved{background:#123322;color:var(--ok)}.pill.changes{background:#3a2a10;color:var(--w)}
.pill.rejected{background:#3a1416;color:var(--bad)}.pill.posted{background:#10283a;color:#6CC4FF}.pill.rendering,.pill.planned{background:#33290f;color:var(--w)}.pill.failed{background:#3a1416;color:var(--bad)}
/* the open reel */
.detail{overflow-y:auto;overflow-x:hidden;padding:16px 20px 60px}.empty{color:var(--m);padding:40px 10px;text-align:center}
.grid{display:grid;grid-template-columns:minmax(240px,360px) minmax(0,1fr);gap:24px;align-items:start;max-width:1200px}
.vid{position:sticky;top:0}video{width:100%;max-height:78vh;aspect-ratio:9/16;background:#000;border-radius:12px;display:block;object-fit:contain}
.noimg{width:100%;aspect-ratio:9/16;max-height:78vh;border-radius:12px;background:var(--s);border:1px dashed var(--l);display:flex;align-items:center;justify-content:center;color:var(--m);text-align:center;padding:20px}
.tl{position:relative;display:flex;height:30px;margin-top:10px;border-radius:6px;overflow:hidden;border:1px solid var(--l)}
.tl div{height:100%;border-right:1px solid var(--bg);cursor:pointer;font-size:9.5px;color:#0B0D11;overflow:hidden;white-space:nowrap;padding:2px 3px;font-weight:600;flex:none}
.tl .hero,.tl .peak_drop{background:var(--drop)}.tl .teacher,.tl .teacher_end,.tl .any_teacher,.tl .tease{background:#9C8CFF}.tl .crowd,.tl .peak{background:#E6A33C}
.tl .build{background:#5FA8D3}.tl .aura{background:#4DB38A}.tl .mark{position:absolute;top:-2px;bottom:-2px;width:2px;background:#fff;border:0;padding:0}
.legend{display:flex;gap:6px 12px;flex-wrap:wrap;color:var(--m);font-size:11.5px;margin-top:6px}.legend i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:4px;vertical-align:-1px}
.form{display:flex;flex-direction:column;gap:14px}.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.row>.grow{flex:1 1 220px}
.head{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.head b{overflow-wrap:anywhere}
label{display:flex;justify-content:space-between;gap:10px;color:var(--m);font-size:12px;margin-bottom:5px}label .c{color:var(--f);text-align:right}
.ost{font-size:16px;font-weight:700}.ttl{font-size:15px;font-weight:600}
.chips{display:flex;flex-wrap:wrap;gap:6px;padding:7px;border:1px solid var(--l);border-radius:8px;background:var(--s)}
.chip{background:var(--r);border:1px solid var(--l);border-radius:14px;padding:2px 4px 2px 9px;font-size:13px;display:inline-flex;align-items:center;gap:3px;max-width:100%;overflow-wrap:anywhere}
.chip button{border:0;background:none;padding:0 5px;color:var(--m);line-height:1}.chips input{border:0;background:none;flex:1 1 140px;padding:3px;width:auto}
.card{border:1px solid var(--l);border-radius:12px;padding:12px;background:var(--s);overflow-wrap:anywhere}.muted{color:var(--m);font-size:12.5px;overflow-wrap:anywhere}
.warn{color:var(--w);font-size:12.5px}.err{color:var(--bad);font-size:12.5px;overflow-wrap:anywhere}.acts{display:flex;gap:8px;flex-wrap:wrap}
.hist{font-size:12px;color:var(--m);max-height:150px;overflow:auto}.hist div{padding:2px 0;border-bottom:1px solid var(--r);overflow-wrap:anywhere}
.shots{font-size:12px;color:var(--m);max-height:170px;overflow:auto}.shots div{padding:2px 0;overflow-wrap:anywhere}
summary{cursor:pointer}
dialog{background:var(--s);color:var(--fg);border:1px solid var(--l);border-radius:14px;padding:18px;width:min(520px,92vw)}
dialog::backdrop{background:#000a}dialog select{width:100%}.toast{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);max-width:92vw;background:var(--r);border:1px solid var(--l);padding:9px 14px;border-radius:9px;display:none;z-index:9;overflow-wrap:anywhere}
/* below wide desktops the tabs get their own row */
@media(max-width:1280px){header{flex-wrap:wrap}h1{flex:1 1 auto}.tabs{order:3;flex:1 1 100%}}
/* laptops */
@media(max-width:1100px){.app{grid-template-columns:280px minmax(0,1fr)}.grid{grid-template-columns:minmax(220px,300px) minmax(0,1fr);gap:18px}}
/* tablets: list on top, reel below */
@media(max-width:860px){
 header{flex-wrap:wrap}h1{flex:1 1 auto}.tabs{order:3;flex:1 1 100%}
 body{overflow:auto;height:auto}.app{display:block}
 .list{border-right:0;border-bottom:1px solid var(--l);flex-direction:row;overflow-x:auto;overflow-y:hidden;padding:10px 12px}
 .item{width:260px;flex:none}
 .detail{overflow:visible;padding:14px 14px 60px}.grid{grid-template-columns:minmax(0,1fr)}.vid{position:static;max-width:420px;margin:0 auto;width:100%}
 video,.noimg{max-height:72vh}
}
/* phones */
@media(max-width:520px){label .hint{display:none}h1{font-size:16px}.who{width:96px!important}.hacts .btn span.lbl,.hacts button span.lbl{display:none}.item{width:230px}}
</style></head><body>
<header><h1>Reels Studio</h1><div class="tabs" id="tabs"></div>
<div class="hacts"><button class="acc" onclick="openNew()" title="New reel">+<span class="lbl"> New reel</span></button>
<label class="btn" style="margin:0" title="Add music">♪<span class="lbl"> Add music</span><input type="file" id="up" accept="audio/*" style="display:none" onchange="upload(this)"></label>
<input class="who" id="who" placeholder="your name"></div></header><div class="work" id="work"></div>
<div class="app"><div class="list" id="list"></div><div class="detail" id="detail"><div class="empty">Pick a reel on the left.</div></div></div>
<dialog id="dlg"><h3 style="margin-top:0">New reel</h3>
<div class="form"><div><label>Kind</label><select id="nk" onchange="nkChange()"></select></div>
<div id="npw"><label>Teacher</label><select id="np"></select></div>
<div><label>Music</label><select id="nt"><option value="">Pick the best one for me</option></select></div>
<p class="muted">It's planned on the music (the teacher's best close-up lands on the drop), Claude writes the words, then it renders. It takes a few minutes (longer when Drive is slow).</p>
<div class="acts"><button class="pri" onclick="makeNew()">Make it</button><button onclick="dlg.close()">Cancel</button></div></div></dialog>
<div class="toast" id="toast"></div>
<script>
const TABS=[["review","To review"],["changes","Changes asked"],["approved","Ready to upload"],["posted","Posted"],["making","Being made"],["rejected","Rejected"]];
const MAKING=["planned","rendering","failed"];
let st={reels:[],counts:{}},opts=null,tab="review",cur=null,reel=null,dirty=false,timer=null;
const $=id=>document.getElementById(id),who=$("who");
const store={get(k){try{return localStorage.getItem(k)||""}catch(e){return ""}},set(k,v){try{localStorage.setItem(k,v)}catch(e){}}};
who.value=store.get("who");who.oninput=()=>store.set("who",who.value);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const clean=t=>String(t||"").replace(/\s*#[\w]+/g,"").trim();
function toast(t,bad){const e=$("toast");e.textContent=t;e.style.display="block";e.style.color=bad?"var(--bad)":"";clearTimeout(e._t);e._t=setTimeout(()=>e.style.display="none",bad?6000:2500);}
async function api(path,body){const r=await fetch(path,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...body,who:who.value})});
const j=await r.json();if(j.ok===false||(!r.ok&&j.error)){toast(j.error||"failed",true);throw new Error(j.error);}return j;}
const inTab=(r,t)=>t==="making"?MAKING.includes(r.status):r.status===t;
async function refresh(){st=await api("/api/state");drawTabs();drawList();
 const w=st.worker||{};$("work").innerHTML=w.busy?`<b>working:</b> ${esc(w.busy)}${w.waiting.length?` · ${w.waiting.length} waiting`:""}`:(w.error?`<span class="err">last problem: ${esc(w.error)}</span>`:"");
 if(cur&&!dirty){const s=st.reels.find(r=>r.id===cur);if(s&&reel&&(s.status!==reel.status||s.updated!==reel.updated))load(cur,true);}
 clearTimeout(timer);timer=setTimeout(refresh,(w.busy||st.reels.some(r=>MAKING.includes(r.status)&&r.status!=="failed"))?3000:15000);}
function drawTabs(){$("tabs").innerHTML=TABS.map(([k,l])=>{const n=k==="making"?MAKING.reduce((a,s)=>a+(st.counts[s]||0),0):(st.counts[k]||0);
 return `<button class="${k===tab?"on":""}" onclick="setTab('${k}')">${l}<span class="n">${n}</span></button>`}).join("");}
function setTab(k){tab=k;drawTabs();drawList();}
function drawList(){const rs=st.reels.filter(r=>inTab(r,tab));
 $("list").innerHTML=rs.map(r=>`<button class="item ${r.id===cur?"cur":""}" onclick="load('${r.id}')">${r.thumb?`<img src="${r.thumb}?${esc(r.updated)}" loading="lazy">`:`<div class="ph"></div>`}
 <div><div class="t">${esc(clean(r.title)||r.on_screen_text||r.id)}</div><div class="s"><span class="pill ${r.status}">${esc(r.status)}</span> ${r.duration?r.duration.toFixed(0)+" s":""}</div>
 <div class="s">${esc(r.subject||"Mahol montage")}${r.track?" · ♪ "+esc(r.track):""}</div>${r.needs_render?`<div class="s warn">needs a re-render</div>`:""}</div></button>`).join("")||`<div class="empty">Nothing here.</div>`;}
async function load(id,quiet){cur=id;reel=await api("/api/reel/"+id);dirty=false;drawList();drawDetail(quiet);}
function chipsHTML(){return (reel.hashtags||[]).map((t,i)=>`<span class="chip">#${esc(t)}<button title="remove" onclick="rmTag(${i})">×</button></span>`).join("")+`<input id="tagin" placeholder="add a hashtag, Enter" onkeydown="tagKey(event)">`;}
function drawDetail(quiet){const r=reel,D=$("detail");if(!r){D.innerHTML="";return;}
 const total=(r.timeline||[]).reduce((a,c)=>Math.max(a,c.at+c.dur),0)||1;
 const tl=(r.timeline||[]).map((c,i)=>`<div class="${esc(c.role)}" style="width:${(c.dur/total*100).toFixed(2)}%" title="${esc(c.role)}${c.who?" · "+esc(c.who):""} · ${c.dur.toFixed(1)} s · ${esc(c.note)}" onclick="seek(${c.at})">${c.who?esc(c.who.split(" ")[0]):""}</div>`).join("");
 const dropx=r.drop_at&&r.timeline?(r.drop_at/total*100).toFixed(2):null;
 const tracks=(opts?.tracks||[]).map(t=>`<option value="${esc(t.file)}" ${r.track&&t.file===r.track.file?"selected":""}>${esc(t.name)} · ${t.bpm.toFixed(0)} BPM · hype ${t.hype}${t.drop===null?" · no drop":""}</option>`).join("");
 const lic=r.track&&/Epidemic/.test(r.track.source||"")?`<div class="warn">♪ ${esc(r.track.source)}</div>`:`<div class="muted">♪ ${esc(r.track?.source||"")}</div>`;
 const busy=["rendering","planned"].includes(r.status);
 const ready=r.status==="approved",done=["posted","rejected"].includes(r.status);
 D.innerHTML=`<div class="grid"><div class="vid">${r.video?`<video id="v" controls playsinline preload="metadata" poster="${r.thumb||""}" src="${r.video}"></video>`:`<div class="noimg">${busy?"Rendering… this takes a minute or two.":esc(r.error||"Not rendered yet.")}</div>`}
 ${tl?`<div class="tl">${tl}${dropx?`<span class="mark" style="left:${dropx}%" title="the drop"></span>`:""}</div>
 <div class="legend"><span><i style="background:var(--drop)"></i>drop shot</span><span><i style="background:#9C8CFF"></i>teacher</span><span><i style="background:#E6A33C"></i>crowd</span><span><i style="background:#5FA8D3"></i>build-up</span><span><i style="background:#4DB38A"></i>outro</span></div>`:""}
 <p class="muted">${esc(r.id)} · ${r.duration?r.duration.toFixed(1)+" s":""} ${r.loudness?"· "+r.loudness+" LUFS":""}</p></div>
 <div class="form">
 <div class="head"><span class="pill ${r.status}">${esc(r.status==="approved"?"ready to upload":r.status)}</span><b>${esc(r.subject||"Mahol montage")}</b><span class="muted">${esc(opts?.kinds?.[r.kind]||r.kind)}</span></div>
 ${r.status==="changes"&&r.note?`<div class="card warn">Changes asked: ${esc(r.note)}</div>`:""}${r.error?`<div class="card err">${esc(r.error)}</div>`:""}
 <div><label>On-screen text <span class="c hint">burned into the video · changing it needs a re-render</span></label><input class="ost" id="f_on_screen_text" value="${esc(r.on_screen_text)}" ${done?"disabled":""}></div>
 ${r.needs_render?`<div class="row warn">The on-screen text changed. <button class="acc" onclick="act('render')">Re-render now</button></div>`:""}
 <div><label>Title <span class="c" id="c_title">${(r.title||"").length}/100</span></label><input class="ttl" id="f_title" value="${esc(r.title)}" maxlength="100" ${done?"disabled":""}></div>
 <div><label>Caption (description)</label><textarea id="f_caption" rows="4" ${done?"disabled":""}>${esc(r.caption)}</textarea></div>
 <div><label>Hashtags <span class="c" id="c_tags">${(r.hashtags||[]).length}</span></label><div class="chips" id="chips">${chipsHTML()}</div></div>
 <div class="row"><div class="grow"><label>Page</label><input id="f_page" list="pagelist" value="${esc(r.page)}" placeholder="which fan page posts it" ${done?"disabled":""}>
 <datalist id="pagelist">${(st.pages||[]).map(p=>`<option value="${esc(p.id)}">${esc(p.name)} ${esc(p.handle)}</option>`).join("")}</datalist></div>
 <div class="grow"><label>Post at (optional)</label><input id="f_post_at" type="datetime-local" value="${esc(r.post_at)}" ${done?"disabled":""}></div></div>
 <div class="card"><label>Music <span class="c hint">the drop moves with the track</span></label><div class="row"><select id="trk" class="grow" ${busy||done?"disabled":""}>${tracks}</select>
 <button onclick="preview()" title="hear the drop">▶ drop</button><button onclick="setMusic()" ${busy||done?"disabled":""}>Use this track</button></div>${lic}<audio id="aud" style="display:none"></audio></div>
 <div class="acts">${!done&&!ready?`<button class="pri" onclick="decide('approve')" ${busy||!r.video?"disabled":""}>✓ Pass for upload</button>
 <button onclick="decide('changes')" ${busy?"disabled":""}>Ask for changes</button><button class="bad" onclick="decide('reject')" ${busy?"disabled":""}>Reject</button>`:""}
 ${ready?`<button class="pri" onclick="copy('title')">Copy title</button><button class="pri" onclick="copy('caption')">Copy caption + hashtags</button>
 ${r.download?`<a class="btn" href="${r.download}">⬇ Download video</a>`:""}<button onclick="decide('posted')">Mark as posted</button><button onclick="decide('reopen')">Back to review</button>`:""}
 ${done?`<button onclick="decide('reopen')">Back to review</button>`:""}</div>
 <textarea id="note" rows="2" placeholder="Note (for Ask for changes), or the post link (for Mark as posted)"></textarea>
 ${!done?`<div class="acts"><button onclick="act('replan')" ${busy?"disabled":""} title="same music, other clips">↻ Other shots</button><button onclick="act('words')" ${busy?"disabled":""}>✎ Rewrite the words (Claude)</button><button onclick="act('render')" ${busy?"disabled":""}>Re-render</button></div>`:""}
 <details class="card"><summary class="muted">Shots (${(r.plan_clips||[]).length}) and where they come from</summary><div class="shots">${(r.plan_clips||[]).map(c=>`<div><b>${esc(c.role)}</b> ${c.who?"· "+esc(c.who):""} · ${c.beats} beats · ${esc(c.path)} @ ${c.start}s</div>`).join("")}</div></details>
 <details class="card"><summary class="muted">History</summary><div class="hist">${(r.history||[]).slice().reverse().map(h=>`<div>${esc((h.at||"").replace("T"," ").slice(0,16))} · ${esc(h.who||"—")} · ${esc(h.event)}${h.note?" — "+esc(h.note):""}</div>`).join("")}</div></details>
 </div></div>`;
 ["on_screen_text","title","caption","page","post_at"].forEach(k=>{const e=$("f_"+k);if(!e)return;e.oninput=()=>{dirty=true;if(k==="title")$("c_title").textContent=e.value.length+"/100";};e.onchange=()=>save({[k]:e.value});});
}
async function save(fields){const j=await api(`/api/reel/${cur}/edit`,{fields});reel={...reel,...j.reel};dirty=false;
 if(fields.on_screen_text!==undefined)drawDetail();toast("Saved");refresh();}
function tagKey(e){if(e.key==="Enter"||e.key===","||e.key===" "){e.preventDefault();const v=e.target.value.trim();if(!v)return;
 const tags=[...(reel.hashtags||[]),...v.split(/[\s,]+/)];e.target.value="";reel.hashtags=tags;save({hashtags:tags}).then(()=>{$("chips").innerHTML=chipsHTML();$("c_tags").textContent=reel.hashtags.length;$("tagin").focus();});}
 else if(e.key==="Backspace"&&!e.target.value&&(reel.hashtags||[]).length){rmTag(reel.hashtags.length-1);}}
function rmTag(i){const tags=reel.hashtags.filter((_,k)=>k!==i);save({hashtags:tags}).then(()=>{$("chips").innerHTML=chipsHTML();$("c_tags").textContent=reel.hashtags.length;});}
async function flush(){for(const k of ["on_screen_text","title","caption","page","post_at"]){const e=$("f_"+k);if(e&&e.value!==(reel[k]||""))await save({[k]:e.value});}}
async function decide(d){await flush();const note=$("note")?.value||"";if(d==="changes"&&!note.trim()){$("note").focus();toast("Write what to change in the note box",true);return;}
 if(d==="reject"&&!confirm("Reject this reel?"))return;
 await api(`/api/reel/${cur}/decide`,{decision:d,note:d==="posted"?"":note,url:d==="posted"?note:""});
 toast({approve:"Passed for upload",changes:"Sent back with your note",reject:"Rejected",posted:"Marked as posted",reopen:"Back in review"}[d]);await refresh();load(cur);}
async function act(a){await flush();await api(`/api/reel/${cur}/${a}`,{});toast({render:"Re-rendering",replan:"Picking other shots, then rendering",words:"Claude is rewriting the words"}[a]);await refresh();load(cur);}
async function setMusic(){const f=$("trk").value;if(reel.track&&f===reel.track.file){toast("That's already the track");return;}await flush();
 await api(`/api/reel/${cur}/music`,{track:f});toast("New music: re-rendering with the drop on the drop shot");await refresh();load(cur);}
function preview(){const t=(opts?.tracks||[]).find(t=>t.file===$("trk").value);const a=$("aud");if(!t)return;
 if(!a.paused){a.pause();return;}a.src="/media/track?f="+encodeURIComponent(t.file);a.onloadedmetadata=()=>{a.currentTime=Math.max(0,(t.drop??30)-4);a.play();};
 setTimeout(()=>a.pause(),10000);}
function seek(t){const v=$("v");if(v){v.currentTime=t+0.01;v.play();}}
function copyText(t){if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t);}else{const x=document.createElement("textarea");x.value=t;document.body.appendChild(x);x.select();document.execCommand("copy");x.remove();}}
function copy(what){const r=reel;copyText(what==="title"?r.title:(r.caption+"\n\n"+(r.hashtags||[]).map(t=>"#"+t).join(" ")));toast("Copied");}
async function openNew(){opts=opts||await api("/api/options");$("nk").innerHTML=Object.entries(opts.kinds).map(([k,l])=>`<option value="${k}">${esc(l)}</option>`).join("");
 $("np").innerHTML=opts.people.filter(p=>p.role!=="topper").map(p=>`<option value="${esc(p.name)}">${esc(p.name)} · ${p.clips} clips${p.role&&p.role!=="faculty"?" · "+esc(p.role):""}</option>`).join("");
 $("nt").innerHTML=`<option value="">Pick the best one for me</option>`+opts.tracks.map(t=>`<option value="${esc(t.file)}">${esc(t.name)} · ${t.bpm.toFixed(0)} BPM · hype ${t.hype}</option>`).join("");nkChange();$("dlg").showModal();}
function nkChange(){$("npw").style.display=$("nk").value==="fan_edit"?"":"none";}
async function makeNew(){await api("/api/new",{kind:$("nk").value,person:$("nk").value==="fan_edit"?$("np").value:null,track:$("nt").value||null});
 $("dlg").close();toast("Making it. It shows under Being made, then To review.");tab="making";refresh();}
async function upload(inp){const f=inp.files[0];if(!f)return;toast("Adding "+f.name+"…");
 const r=await fetch("/api/music/upload?name="+encodeURIComponent(f.name),{method:"POST",body:f});const j=await r.json();inp.value="";
 if(!j.ok){toast(j.error||"upload failed",true);return;}opts=await api("/api/options");toast(`Added ${j.track.name}: ${j.track.bpm.toFixed(0)} BPM, ${j.track.drops} drop(s)`);if(reel)drawDetail();}
document.addEventListener("keydown",e=>{if(["TEXTAREA","INPUT","SELECT"].includes(document.activeElement.tagName))return;
 const rs=st.reels.filter(r=>inTab(r,tab)),i=rs.findIndex(r=>r.id===cur);if(e.key==="j"&&rs[i+1])load(rs[i+1].id);if(e.key==="k"&&i>0)load(rs[i-1].id);});
(async()=>{opts=await api("/api/options");await refresh();const first=st.reels.find(r=>inTab(r,tab));if(first)await load(first.id);})();
</script></body></html>"""
