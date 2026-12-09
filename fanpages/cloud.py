"""The studio in the cloud: the manager's page runs on Cloudflare Pages + Supabase (free), so it is
always up; this Mac only makes the videos.

- **Supabase** holds the reels (words, status, history), the job queue and the media (bucket
  `reels`: the upload-quality video, a 720p preview for watching, the thumbnail, music previews).
- **The page** (`cloud/web/`) edits the words and decisions straight in Supabase and queues jobs:
  new reel, re-render, other shots, other music, rewrite the words, add music.
- **This Mac** (`fp cloud run`) polls the queue, runs each job with `fanpages.reels`, uploads the
  result, and pulls the page's edits into data/reels/ (so `fp publish` and the CLI see them). When
  the Mac sleeps, the page still works; jobs wait and start when it's back.

Settings (config/settings.local.json, never in git): `cloud_url`, `cloud_secret_key` (the worker),
`cloud_publishable_key` (the page; public by design), `cloud_page_url`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, music, reels
from .util import StepError, log, low_priority, now_iso, read_json, write_json

MONTAGE = config.DATA / "montage"
STATE = config.DATA / "cloud" / "state.json"
PREVIEWS = config.DATA / "cloud" / "previews"
RELOAD = config.DATA / "cloud" / "reload"
BUCKET = "reels"
MIN_FREE_GB = 0.8
PAGE_FIELDS = ("status", "on_screen_text", "title", "caption", "hashtags", "page", "post_at", "note", "needs_render")
TEXT_FIELDS = ("on_screen_text", "title", "caption", "hashtags")
MAC_STATUSES = ("planned", "rendering", "failed")
PRUNE_AFTER = {"rejected": timedelta(days=1), "posted": timedelta(days=3)}    # cloud copies only; the Mac keeps its own
# THE FREE PLAN (the user's rule, 9 Dec 2026: stay inside Supabase's free plan until that is impossible).
# Storage is the tight limit (1 GB of files; the database is ~15 MB of its 500 MB). The worker keeps the
# files under this budget, well inside both, and says so on the dashboard when it can't (see prune()).
STORAGE_BUDGET_MB = 450
# The studio PC keeps every video and the cloud's latest 10 (docs/STORAGE.md). While its heartbeat (meta
# storage_worker) is this fresh, prune() stands down; when the PC is off, it takes over again.
PC_FRESH = timedelta(minutes=15)


# ── talking to Supabase ──────────────────────────────────────────────────────
def configured() -> bool:
    s = config.settings()
    return bool(s.get("cloud_url") and s.get("cloud_secret_key"))


def _cfg() -> tuple[str, str]:
    s = config.settings()
    url = (os.environ.get("FP_CLOUD_URL") or s.get("cloud_url") or "").rstrip("/")
    key = os.environ.get("FP_CLOUD_SECRET") or s.get("cloud_secret_key") or ""
    if not url or not key:
        raise StepError("the cloud isn't set up: cloud_url and cloud_secret_key go in config/settings.local.json "
                        "(scripts/cloud.sh setup)")
    return url, key


def _req(method: str, path: str, body=None, headers: dict | None = None, raw: bytes | None = None,
         timeout: int = 60, tries: int = 4):
    url, key = _cfg()
    h = {"apikey": key, "Authorization": f"Bearer {key}"}
    data = raw
    if raw is None and body is not None:
        data = json.dumps(body, ensure_ascii=False).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    for attempt in range(tries):
        req = urllib.request.Request(url + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = r.read()
                if not out:
                    return None
                return json.loads(out) if "json" in (r.headers.get("Content-Type") or "") else out
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:500]
            if e.code >= 500 and attempt < tries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise StepError(f"cloud: {method} {path.split('?')[0]} → {e.code} {msg}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt < tries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            raise StepError(f"cloud unreachable ({e})")


def _q(v) -> str:
    return urllib.parse.quote(str(v), safe="")


def rest(method: str, q: str, body=None, prefer: str | None = None):
    return _req(method, "/rest/v1/" + q, body, {"Prefer": prefer} if prefer else None)


def upload(path: str, f: Path, ctype: str, bucket: str = BUCKET) -> None:
    _req("POST", f"/storage/v1/object/{bucket}/{urllib.parse.quote(path)}", raw=f.read_bytes(), timeout=600, tries=3,
         headers={"Content-Type": ctype, "x-upsert": "true", "cache-control": "max-age=31536000"})


def listing(prefix: str, bucket: str = BUCKET) -> list[str]:
    out = _req("POST", f"/storage/v1/object/list/{bucket}", {"prefix": prefix, "limit": 1000}) or []
    return [prefix.rstrip("/") + "/" + o["name"] for o in out if o.get("id")]


def listing_all(prefix: str, bucket: str = BUCKET) -> list[str]:
    """Every file under prefix, folders included (the storage API lists one level at a time)."""
    out = []
    for o in _req("POST", f"/storage/v1/object/list/{bucket}", {"prefix": prefix, "limit": 1000}) or []:
        if o.get("id"):
            out.append(prefix.rstrip("/") + "/" + o["name"])
        else:
            out += listing_all(prefix.rstrip("/") + "/" + o["name"] + "/", bucket)
    return out


def remove(paths: list[str], bucket: str = BUCKET) -> None:
    if paths:
        _req("DELETE", f"/storage/v1/object/{bucket}", {"prefixes": paths})


def _iso(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z").isoformat()
    except ValueError:
        return s


def _tid(file: str | None) -> str:
    return hashlib.sha1(str(file or "").encode()).hexdigest()[:10]


def _track_file(tid: str | None) -> str | None:
    if not tid:
        return None
    for t in music.tracks():
        if _tid(t["file"]) == tid:
            return t["file"]
    raise StepError("that track isn't on the Mac any more")


# ── a reel as a row ──────────────────────────────────────────────────────────
def _row(r: dict, text: bool = False, owned: bool = False) -> dict:
    """The Mac's part of a reel; plus the words when `text`, and the status when the Mac set it
    (`owned`), so a decision made on the page while the Mac slept is never overwritten."""
    p = read_json(reels.REELS / r["id"] / "plan.json", {}) or {}
    tr = r.get("track") or {}
    row = {"id": r["id"], "kind": r["kind"], "subject": r.get("subject"), "error": (r.get("error") or "")[-600:],
           "track": {"id": _tid(tr.get("file")), "name": tr.get("name"), "bpm": tr.get("bpm"),
                     "source": tr.get("source", ""), "drop_in_track": tr.get("drop_in_track")} if tr else {},
           "drop_at": r.get("drop_at"), "duration": r.get("duration"), "loudness": r.get("loudness"),
           "timeline": [{k: c.get(k) for k in ("role", "who", "at", "dur", "note")} for c in r.get("timeline") or []],
           "shots": [{"role": c.get("role"), "who": c.get("who"), "beats": c.get("beats"),
                      "clip": c.get("path") or c.get("clip_id"), "start": c.get("start"), "note": c.get("note")}
                     for c in p.get("clips", [])]}
    if isinstance(r.get("gates"), dict):            # the marketing gates' report (docs/GATES.md), Mac kinds only
        row["extra"] = {"gates": r["gates"]}
    if text:
        row.update({k: r.get(k) or ([] if k == "hashtags" else "") for k in TEXT_FIELDS})
    if owned or r["status"] in MAC_STATUSES:
        row.update({"status": r["status"], "needs_render": bool(r.get("needs_render"))})
    return row


def _remote(rid: str) -> dict | None:
    got = rest("GET", f"reels?id=eq.{_q(rid)}&select=*")
    return got[0] if got else None


def _push_history(r: dict) -> None:
    """The reel's own history (written by fanpages.reels) goes up as events; entries that came from
    the page (src: page) are already there."""
    n = int(r.get("cloud_hist") or 0)
    hist = r.get("history") or []
    new = [{"reel_id": r["id"], "at": _iso(h.get("at")), "who": (h.get("who") or "Mac")[:40], "event": h["event"][:200],
            "note": (h.get("note") or "")[:2000], "source": "mac"}
           for h in hist[n:] if h.get("event") and h.get("src") != "page"]
    if new:
        rest("POST", "events", new, "return=minimal")
    if len(hist) != n:
        write_json(reels.REELS / r["id"] / "reel.json", r | {"cloud_hist": len(hist)})


def push(rid: str, text: bool = False, media: bool = True, owned: bool = False) -> dict:
    """Send this reel's state up (inserting it the first time, with its words and history)."""
    r = reels.get(rid)
    cur = _remote(rid)
    if cur is None:
        row = _row(r, text=True, owned=True) | {"page": r.get("page") or "", "post_at": r.get("post_at") or "",
                                                "note": r.get("note") or "", "created_at": _iso(r.get("created")),
                                                "posted_url": ((r.get("posted") or {}).get("manual") or {}).get("url", "")}
        rest("POST", "reels", row, "return=minimal")
        cur = {}
    else:
        rest("PATCH", f"reels?id=eq.{_q(rid)}", _row(r, text, owned), "return=minimal")
    _push_history(r)
    if media:
        push_media(rid, cur)
    return r


def _preview(src: Path, out: Path) -> None:
    # small on purpose: it is what the team watches (storage and egress are the free plan's limits)
    enc = ["-c:v", "h264_videotoolbox", "-b:v", "1500k", "-maxrate", "2200k"] if config.IS_MAC else \
          ["-c:v", "libx264", "-crf", "29", "-preset", "veryfast", "-maxrate", "2200k", "-bufsize", "4400k"]
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", "scale=720:-2", *enc,
                        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(out)],
                       capture_output=True, text=True, **low_priority())
    if r.returncode:
        raise StepError(f"preview encode failed: {r.stderr[-300:]}")


def push_media(rid: str, cur: dict | None = None) -> bool:
    """Upload the rendered video (if it's new): full quality, a 720p preview and the thumbnail."""
    v, t = MONTAGE / rid / "video.mp4", MONTAGE / rid / "thumb.jpg"
    if not v.exists():
        return False
    try:                                            # a render that failed its gates never goes up (docs/GATES.md)
        g = reels.get(rid).get("gates")
    except StepError:
        g = None
    if isinstance(g, dict) and g.get("ok") is False:
        log(f"cloud: {rid}: not uploading its video: it failed its gates ({g.get('summary', '')})")
        return False
    cur = cur if cur is not None else (_remote(rid) or {})
    m = cur.get("media") or {}
    if m.get("removed") and not m.get("on_pc"):
        return False                                # pruned on purpose (posted / rejected long ago)
    ver = int(v.stat().st_mtime)                    # kept on the studio PC: the same version stays there (v below);
                                                    # a new render goes up as usual (docs/STORAGE.md)
    if (cur.get("media") or {}).get("v") == ver:
        return False
    base = f"{rid}/{ver}"
    with tempfile.TemporaryDirectory() as td:
        pv = Path(td) / "p.mp4"
        _preview(v, pv)
        upload(base + ".mp4", v, "video/mp4")
        upload(base + "-720.mp4", pv, "video/mp4")
        size = v.stat().st_size + pv.stat().st_size
    if t.exists():
        upload(base + ".jpg", t, "image/jpeg")
        size += t.stat().st_size
    media = {"v": ver, "video": base + ".mp4", "preview": base + "-720.mp4",
             "thumb": base + ".jpg" if t.exists() else None, "bytes": size}
    rest("PATCH", f"reels?id=eq.{_q(rid)}", {"media": media}, "return=minimal")
    old = [p for p in listing_all(rid + "/") if not p.startswith(base)]   # with a copy the PC brought back (back-<n>/)
    remove(old)
    log(f"cloud: {rid}: video up ({size / 1e6:.0f} MB){f', {len(old)} old file(s) removed' if old else ''}")
    return True


# ── the page's edits → data/reels ────────────────────────────────────────────
def pull() -> int:
    st = read_json(STATE, {}) or {}
    since = st.get("pulled") or "1970-01-01T00:00:00+00:00"
    rows = rest("GET", "reels?select=id,edited_at,posted_url," + ",".join(PAGE_FIELDS) +
                f"&edited_at=gt.{_q(since)}&order=edited_at.asc") or []
    last_ev = int(st.get("event_id") or 0)
    evs = rest("GET", f"events?source=eq.page&id=gt.{last_ev}&order=id.asc&limit=500") or []
    n = 0
    by_reel: dict[str, list] = {}
    for e in evs:
        by_reel.setdefault(e["reel_id"], []).append(e)
    for rid in {x["id"] for x in rows} | set(by_reel):
        try:
            r = reels.get(rid)
        except StepError:
            continue
        row = next((x for x in rows if x["id"] == rid), None)
        if row:
            for k in PAGE_FIELDS:
                if k == "status" and (r.get("status") in ("planned", "rendering") or row[k] in ("planned", "rendering", "failed")):
                    continue                        # the Mac owns the status while it's making the reel
                if k == "needs_render" and not row[k]:
                    r.pop("needs_render", None)
                    continue
                r[k] = row[k]
            if row.get("posted_url") and row.get("status") == "posted":
                r.setdefault("posted", {})["manual"] = {"url": row["posted_url"], "at": row["edited_at"], "by": "page"}
        for e in by_reel.get(rid, []):
            r.setdefault("history", []).append({"at": e["at"], "who": e.get("who") or "", "event": e["event"], "src": "page",
                                                **({"note": e["note"]} if e.get("note") else {})})
        write_json(reels.REELS / rid / "reel.json", r | {"updated": now_iso()})
        n += 1
    if rows:
        st["pulled"] = rows[-1]["edited_at"]
    if evs:
        st["event_id"] = evs[-1]["id"]
    if rows or evs:
        write_json(STATE, st)
    return n


# ── options for the page: tracks (with drop previews), teachers, kinds, pages ─
def _track_preview(t: dict) -> dict:
    drop = t["drops"][0]["t"] if t.get("drops") else None
    start = max(0.0, (drop if drop is not None else 30.0) - 8.0)
    tid = _tid(t["file"])
    f = PREVIEWS / f"{tid}.mp3"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", "18", "-i", t["file"],
                            "-af", "afade=t=out:st=16.5:d=1.5", "-ac", "2", "-b:a", "112k", str(f)],
                           capture_output=True, text=True)
        if r.returncode:
            raise StepError(f"preview of {t['name']}: {r.stderr[-200:]}")
        upload(f"music/{tid}.mp3", f, "audio/mpeg")
    return {"id": tid, "name": t["name"], "bpm": round(t["bpm"], 1), "hype": t["hype"], "source": t.get("source", ""),
            "duration": t["duration"], "drop": drop, "preview": f"music/{tid}.mp3",
            "preview_drop": (drop - start) if drop is not None else None}


def _avatars() -> list[dict]:
    """The teachers with an avatar profile (avatar/characters/*.json), for the page's Avatar studio."""
    out = []
    for f in sorted((config.REPO / "avatar" / "characters").glob("*.json")):
        try:
            ch = json.loads(f.read_text(encoding="utf-8"))
            photo = ""
            ref = f.with_name(ch.get("face_reference", ""))
            if ref.is_file():
                from PIL import Image
                im = Image.open(ref).convert("RGB")
                side = min(im.size)
                im = im.crop(((im.width - side) // 2, 0, (im.width + side) // 2, side)).resize((240, 240))
                tmp = config.DATA / "cloud" / f"avatar_{f.stem}.jpg"
                tmp.parent.mkdir(parents=True, exist_ok=True)
                im.save(tmp, quality=88)
                photo = f"_avatars/{f.stem}.jpg"
                upload(photo, tmp, "image/jpeg")
            out.append({"id": f.stem, "name": ch.get("display", f.stem), "subject": ch.get("subject", ""),
                        "face_min": ch.get("face_min", 0.9), "photo": photo})
        except Exception as e:                          # an avatar card is a nicety; never stop the options for it
            log(f"cloud: avatar {f.stem}: {e}")
    return out


def _pyq_presenters() -> list[dict]:
    """The PYQ presenters the pyq gates know (config/gates/presenters/*.json), for the page's PYQ form.
    Kept apart from avatar/characters/ (docs/GATES.md), so they never show in the Avatar studio."""
    out = []
    for f in sorted((config.REPO / "config" / "gates" / "presenters").glob("*.json")):
        try:
            pr = json.loads(f.read_text(encoding="utf-8"))
            pid = pr.get("id") or f.stem
            photo = ""
            ref = f.with_name(pr.get("face_reference", ""))
            if pr.get("face_reference") and ref.is_file():
                from PIL import Image
                im = Image.open(ref).convert("RGB")
                side = min(im.size)
                im = im.crop(((im.width - side) // 2, 0, (im.width + side) // 2, side)).resize((240, 240))
                tmp = config.DATA / "cloud" / f"pyq_{pid}.jpg"
                tmp.parent.mkdir(parents=True, exist_ok=True)
                im.save(tmp, quality=88)
                photo = f"_pyq/{pid}.jpg"
                upload(photo, tmp, "image/jpeg")
            out.append({"id": pid, "name": pr.get("display", pid), "face_min": pr.get("face_min", 0.9), "photo": photo})
        except Exception as e:                          # a presenter card is a nicety; never stop the options for it
            log(f"cloud: PYQ presenter {f.stem}: {e}")
    return out


def publish_options() -> None:
    tracks = []
    for t in music.tracks():
        try:
            tracks.append(_track_preview(t))
        except StepError as e:
            log(f"cloud: {e}")
    from .studio import _pages
    people = [p for p in reels.people_with_clips() if p.get("role") != "topper"]
    rows = [{"key": "tracks", "value": tracks}, {"key": "people", "value": people},
            {"key": "kinds", "value": reels.KINDS}, {"key": "pages", "value": _pages()},
            {"key": "avatars", "value": _avatars()}, {"key": "pyq_presenters", "value": _pyq_presenters()}]
    rest("POST", "meta?on_conflict=key", [x | {"updated_at": now_iso()} for x in rows],
         "resolution=merge-duplicates,return=minimal")
    log(f"cloud: options up ({len(tracks)} tracks, {len(people)} teachers)")


# ── jobs ─────────────────────────────────────────────────────────────────────
STATUS = {"busy": "", "note": ""}


def _disk_free() -> float:
    return shutil.disk_usage(config.DATA).free / 1e9


def _render(rid: str, who: str) -> None:
    r = reels.get(rid)
    r["status"] = "rendering"
    r.pop("error", None)
    r.pop("drive_wait", None)       # set again if Drive still refuses; a stale one would hide a real failure
    reels.save(r)
    push(rid, media=False, owned=True)
    r = reels.render(rid, who)
    if r["status"] == "failed" and not r.get("drive_wait") and re.search(r"can't read|moov atom|Invalid data|timed out|Connection", r.get("error") or ""):
        log(f"cloud: {rid}: a read from Drive failed ({(r.get('error') or '')[:80]}…); trying again in 30 s")
        time.sleep(30)
        r = reels.render(rid, who)
    push(rid, owned=True)
    try:
        queued = {j.get("reel_id") for j in rest("GET", "jobs?status=in.(queued,running)&select=reel_id") or []}
        gb = reels.prune_segments(queued)
        if gb > 0.01:
            log(f"cloud: freed {gb:.2f} GB of cached segments")
    except (OSError, StepError) as e:
        log(f"cloud: pruning segments: {e}")
    if r["status"] == "failed" and r.get("drive_wait"):
        return                                          # not an error: it waits for Drive (see recover)
    if r["status"] == "failed":
        raise StepError(r.get("error") or "the render failed")


def _add_track(path: str, name: str) -> str:
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    if ext not in music.AUDIO_EXT:
        raise StepError(f"not an audio file ({ext}); use mp3, wav, m4a, aac, flac or ogg")
    stem = re.sub(r"[^\w .()&'-]+", "", stem).strip()[:80] or "track"
    music.UPLOADS.mkdir(parents=True, exist_ok=True)
    dest = music.UPLOADS / f"{stem}{ext}"
    k = 2
    while dest.exists():
        dest = music.UPLOADS / f"{stem} ({k}){ext}"
        k += 1
    data = _req("GET", f"/storage/v1/object/uploads/{urllib.parse.quote(path)}", timeout=300)
    if not isinstance(data, (bytes, bytearray)) or len(data) < 50_000:
        raise StepError("the upload is empty or too small")
    dest.write_bytes(data)
    try:
        a = music.analyse(dest)
        if a["duration"] < music.MIN_TRACK_S:
            raise StepError(f"that's {a['duration']:.0f} s; a track needs at least {music.MIN_TRACK_S} s")
    except StepError:
        dest.unlink(missing_ok=True)
        raise
    finally:
        remove([path], "uploads")
    publish_options()
    return f"{a['name']}: {a['bpm']:.0f} BPM, {len(a['drops'])} drop(s)"


def do(job: dict) -> str:
    a, rid, args, who = job["action"], job.get("reel_id"), job.get("args") or {}, (job.get("who") or "page")[:40]
    if a == "new":
        kind, person = args.get("kind"), args.get("person") or None
        if kind not in reels.KINDS:
            raise StepError("choose what kind of reel")
        if kind == "fan_edit" and not person:
            raise StepError("choose a teacher")
        r = reels.create(kind, person, _track_file(args.get("track")), who)
        rid = r["id"]
        push(rid, text=True, media=False, owned=True)
        rest("PATCH", f"jobs?id=eq.{job['id']}", {"reel_id": rid}, "return=minimal")
        try:
            reels.write_text([rid])
            push(rid, text=True, media=False)
        except StepError as e:
            log(f"cloud: words for {rid}: {e}")
        _render(rid, who)
        return rid
    if a == "track":
        return _add_track(args["path"], args.get("name") or "track.mp3")
    if not rid:
        raise StepError("which reel?")
    if reels.rendering_elsewhere(rid):
        raise StepError("it's rendering in another process on the Mac")
    pull()
    if a == "render":
        r = reels.get(rid)
        r.pop("needs_render", None)
        reels.save(r, "re-render asked", who)
        _render(rid, who)
    elif a == "replan":
        reels.replan(rid, who)
        push(rid, media=False, owned=True)
        _render(rid, who)
    elif a == "music":
        r = reels.set_music(rid, _track_file(args.get("track")), who)
        r.pop("needs_render", None)
        reels.save(r)
        push(rid, media=False, owned=True)
        _render(rid, who)
    elif a == "words":
        before = reels.get(rid).get("on_screen_text")
        reels.write_text([rid], only_empty=False)
        r = reels.get(rid)
        if r.get("video") and r.get("on_screen_text") != before:
            r["needs_render"] = True
            reels.save(r)
        push(rid, text=True, media=False, owned=True)
    return rid or ""


def claim() -> dict | None:
    rows = rest("GET", "jobs?status=eq.queued&order=id.asc&limit=1") or []
    if not rows:
        return None
    got = rest("PATCH", f"jobs?id=eq.{rows[0]['id']}&status=eq.queued",
               {"status": "running", "started_at": now_iso()}, "return=representation")
    return got[0] if got else None


def run_one(job: dict) -> None:
    label = f"{job['action']}{' · ' + job['reel_id'] if job.get('reel_id') else ''}"
    STATUS["busy"] = label
    heartbeat()
    awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())]) if config.IS_MAC else None
    try:
        out = do(job)
        rest("PATCH", f"jobs?id=eq.{job['id']}", {"status": "done", "finished_at": now_iso(), "error": str(out)[:500]},
             "return=minimal")
        try:
            r = reels.get(out or job.get("reel_id") or "")
            waiting = r.get("status") == "failed" and r.get("drive_wait")
        except Exception:
            waiting = False
        log(f"cloud: {label}: still waiting for Google Drive (its clips are blocked again)" if waiting
            else f"cloud: done {label}")
    except Exception as e:
        msg = str(e)[-600:] if isinstance(e, StepError) else f"{type(e).__name__}: {e}"[-600:]
        log(f"cloud: {label} failed: {msg}\n{traceback.format_exc()[-800:]}")
        try:
            rest("PATCH", f"jobs?id=eq.{job['id']}", {"status": "failed", "finished_at": now_iso(), "error": msg},
                 "return=minimal")
            if job.get("reel_id"):
                push(job["reel_id"], media=False)
        except StepError as e2:
            log(f"cloud: {e2}")
    finally:
        if awake:
            awake.terminate()
        STATUS["busy"] = ""
        heartbeat()


# ── housekeeping ─────────────────────────────────────────────────────────────
def heartbeat() -> None:
    free = _disk_free()
    STATUS["note"] = " ".join(x for x in (
        "" if free >= MIN_FREE_GB else f"The Mac's disk is nearly full ({free:.1f} GB free): new videos wait until there's space.",
        STATUS.get("storage_note", "")) if x)
    try:
        rest("POST", "meta?on_conflict=key", {"key": "worker", "updated_at": now_iso(), "value": {
            "seen_at": now_iso(), "busy": STATUS["busy"], "note": STATUS["note"], "disk_gb": round(free, 1),
            **({"storage": STATUS["storage"]} if STATUS.get("storage") else {})}},
             "resolution=merge-duplicates,return=minimal")
    except StepError as e:
        log(f"cloud: heartbeat: {e}")


def storage_usage() -> dict:
    """Bytes in each bucket and the database (rpc storage_usage in cloud/schema.sql)."""
    u = rest("POST", "rpc/storage_usage", {}) or {}
    files = sum(int(v or 0) for v in (u.get("buckets") or {}).values())
    return {"files_mb": round(files / 1e6, 1), "db_mb": round(int(u.get("db_bytes") or 0) / 1e6, 1)}


def _drop(row: dict, why: str, keep_preview: bool = False, mark_removed: bool = True) -> int:
    """Take a reel's files out of the cloud. Returns the bytes freed (as far as the row knows)."""
    m = row.get("media") or {}
    if keep_preview:                               # only the 720p copy: the page plays the full video instead
        if not m.get("preview") or not m.get("video"):
            return 0
        remove([m["preview"]])
        rest("PATCH", f"reels?id=eq.{_q(row['id'])}", {"media": {**m, "preview": None}}, "return=minimal")
        log(f"cloud: {row['id']}: removed its 720p preview ({why})")
        return 4_000_000
    remove(listing_all(row["id"] + "/"))            # avatar and PYQ reels keep versions (and frames) in folders
    # a reel that will be rendered again gets an empty media (its next render uploads); a finished one is marked
    rest("PATCH", f"reels?id=eq.{_q(row['id'])}", {"media": {"removed": True, "was": m} if mark_removed else {}},
         "return=minimal")
    keeps = {"avatar": "whoever made it keeps it", "pyq": "whoever uploaded it keeps the original"}.get(
        row.get("kind"), "the Mac keeps it")
    log(f"cloud: {row['id']}: removed its cloud video ({why}; {keeps})")
    return int(m.get("bytes") or 25_000_000)


def _pc_keeps_storage() -> bool | None:
    """Is the studio PC keeping the cloud's storage (its heartbeat fresh)? None when the cloud can't say."""
    try:
        got = rest("GET", "meta?key=eq.storage_worker&select=value") or []
    except StepError:
        return None
    seen = ((got[0] if got else {}).get("value") or {}).get("seen_at")
    try:
        return bool(seen) and datetime.now(timezone.utc) - datetime.fromisoformat(seen.replace("Z", "+00:00")) < PC_FRESH
    except ValueError:
        return False


def prune() -> None:
    """Keep the cloud's files inside the free plan.

    While the studio PC is on, it does this (it keeps every video and the cloud's latest 10, docs/STORAGE.md),
    so prune only reports the storage use. When the PC is off, as follows.

    Always: the videos of reels rejected a day ago or posted 3 days ago (once their uploads are done).
    Over the budget (STORAGE_BUDGET_MB, or cloud_storage_budget_mb in the settings), in this order until
    it fits:
      1. the 720p previews of reels that are ready to upload or posted (the page plays the full video);
      2. old videos of reels waiting to be made again (failed / being made; the next render uploads anew);
      3. posted reels, oldest first; 4. rejected reels.
    Still over: the dashboard's Mac bar says so and asks the team to upload or reject ready reels. The
    reels waiting for review or upload are never touched: the team needs them."""
    pc = _pc_keeps_storage()
    if pc is None:                                  # can't tell: drop nothing this time (the PC may be on)
        return
    if pc != STATUS.get("pc_storage", False):
        log("cloud: storage is kept by the studio PC; prune stands down" if pc else
            "cloud: the studio PC is off; prune keeps the cloud's storage again")
        STATUS["pc_storage"] = pc
    if pc:
        budget = float(config.settings().get("cloud_storage_budget_mb") or STORAGE_BUDGET_MB)
        try:
            use = storage_usage()
        except StepError as e:
            log(f"cloud: storage use unknown ({e})")
            return
        STATUS["storage"] = {"files_mb": use["files_mb"], "budget_mb": budget, "db_mb": use["db_mb"], "by": "studio PC"}
        STATUS["storage_note"] = "" if use["files_mb"] <= budget else (
            f"Cloud storage is nearly full ({use['files_mb']:.0f} of {budget:.0f} MB): the studio PC moves older videos "
            f"off; if it stays full, upload or reject some reels in Ready to upload.")
        return
    now = datetime.now(timezone.utc)
    try:                                            # uploads still waiting read the cloud copy: keep it
        busy = {u["reel_id"] for u in rest("GET", "uploads?select=reel_id&status=in.(queued,uploading)") or []}
    except StepError:
        busy = set()
    rows = rest("GET", "reels?select=id,kind,status,updated_at,media&order=updated_at.asc") or []
    live = [r for r in rows if (r.get("media") or {}).get("v") and not (r.get("media") or {}).get("removed")
            and r["id"] not in busy]
    age = lambda r: now - datetime.fromisoformat(r["updated_at"])  # noqa: E731
    for r in [r for r in live if r["status"] in PRUNE_AFTER and age(r) > PRUNE_AFTER[r["status"]]]:
        _drop(r, f"{r['status']} {age(r).days} days ago")
        live.remove(r)
    budget = float(config.settings().get("cloud_storage_budget_mb") or STORAGE_BUDGET_MB)
    try:
        use = storage_usage()
    except StepError as e:
        log(f"cloud: storage use unknown ({e})")
        return
    over = use["files_mb"] * 1e6 - budget * 1e6
    steps = [(r, "storage over budget", True, True) for r in live if r["status"] in ("approved", "posted")
             and (r.get("media") or {}).get("preview")]
    steps += [(r, "being made again; storage over budget", False, False) for r in live if r["status"] in ("failed", "planned", "rendering")]
    steps += [(r, "posted; storage over budget", False, True) for r in live if r["status"] == "posted"]
    steps += [(r, "rejected; storage over budget", False, True) for r in live if r["status"] == "rejected"]
    for r, why, prev_only, mark in steps:
        if over <= 0:
            break
        over -= _drop(r, why, keep_preview=prev_only, mark_removed=mark)
    if over > 0:
        try:
            use = storage_usage()
        except StepError:
            pass
    ready = sum(1 for r in rows if r["status"] == "approved")
    STATUS["storage"] = {"files_mb": use["files_mb"], "budget_mb": budget, "db_mb": use["db_mb"]}
    STATUS["storage_note"] = "" if use["files_mb"] <= budget else (
        f"Cloud storage is nearly full ({use['files_mb']:.0f} of {budget:.0f} MB): upload or reject some of the "
        f"{ready} reels in Ready to upload, so new videos have room.")


def recover(also_failed: bool = False) -> None:
    """Jobs left "running" when the Mac slept, lost the network or restarted go back in the queue.
    A cut-off "new" job that had already made its reel becomes a render of that reel (no
    duplicate). Reels left half-made get a render queued."""
    if STATUS["busy"]:
        return
    for j in rest("GET", "jobs?status=eq.running") or []:
        if j["action"] == "new" and j.get("reel_id"):
            rest("PATCH", f"jobs?id=eq.{j['id']}", {"status": "failed", "finished_at": now_iso(),
                                                     "error": "cut off; the reel was made, so it's rendered again"}, "return=minimal")
        else:
            rest("PATCH", f"jobs?id=eq.{j['id']}", {"status": "queued", "started_at": None}, "return=minimal")
        log(f"cloud: job {j['id']} ({j['action']}{' · ' + j['reel_id'] if j.get('reel_id') else ''}) was cut off; picked up again")
    open_jobs = {j.get("reel_id") for j in rest("GET", "jobs?status=in.(queued,running)&select=reel_id") or []}
    stuck = ("planned", "rendering", "failed") if also_failed else ("planned", "rendering")
    for r in reels.all_reels():                      # fan edits waiting for Drive's limit to lift
        if r.get("status") == "failed" and r.get("drive_wait") and r["id"] not in open_jobs and reels.drive_ready(r["id"]):
            rest("POST", "jobs", {"reel_id": r["id"], "action": "render", "args": {}, "who": "Mac"}, "return=minimal")
            open_jobs.add(r["id"])
            log(f"cloud: {r['id']}: Drive's limit has lifted for its clips; render queued")
    for r in reels.all_reels():
        if r.get("status") == "failed" and (r.get("gates") or {}).get("ok") is False:
            continue                                  # it failed its gates: the team changes it, a re-render won't fix it
        if r.get("status") in stuck and not r.get("hold") and not reels.rendering_elsewhere(r["id"]) and r["id"] not in open_jobs:
            try:
                rest("POST", "jobs", {"reel_id": r["id"], "action": "render", "args": {}, "who": "Mac"}, "return=minimal")
                log(f"cloud: {r['id']} was left {r['status']}; render queued")
            except StepError as e:
                log(f"cloud: {r['id']}: {e}")


def push_all() -> None:
    for r in reels.all_reels():
        try:
            push(r["id"])
        except StepError as e:
            log(f"cloud: {r['id']}: {e}")


def status() -> dict:
    jobs = rest("GET", "jobs?select=id,action,reel_id,status,error,created_at&order=id.desc&limit=10") or []
    w = (rest("GET", "meta?key=eq.worker") or [{}])[0].get("value")
    used = sum(((x.get("media") or {}).get("bytes") or 0) for x in rest("GET", "reels?select=media") or [])
    return {"worker": w, "jobs": jobs, "storage_mb": round(used / 1e6), "page": config.settings().get("cloud_page_url")}


def run(poll: float = 5.0) -> None:
    """The worker: keep the cloud in step with this Mac and make what the page asks for."""
    log(f"cloud: worker up ({_cfg()[0]})")
    pull()                                           # decisions made while the Mac was away come first
    push_all()
    recover(also_failed=True)
    publish_options()

    def beat():
        while True:
            heartbeat()
            time.sleep(30)
    threading.Thread(target=beat, daemon=True).start()

    last_prune, last_recover = 0.0, time.time()    # prune at start, then every 10 minutes (the free plan's storage)
    while True:
        if RELOAD.exists():                          # scripts/cloud.sh reload: new code, between jobs
            RELOAD.unlink()
            log("cloud: reloading (new code)")
            return
        try:
            pull()
            if _disk_free() >= MIN_FREE_GB:
                job = claim()
                if job:
                    run_one(job)
                    continue
            if time.time() - last_prune > 600:
                prune()
                last_prune = time.time()
            if time.time() - last_recover > 600:     # after a sleep or a network drop
                recover()
                last_recover = time.time()
        except StepError as e:
            log(f"cloud: {e}")
            time.sleep(20)
        except Exception as e:                       # never let one bad turn stop the worker
            log(f"cloud: {type(e).__name__}: {e}\n{traceback.format_exc()[-800:]}")
            time.sleep(20)
        time.sleep(poll)
