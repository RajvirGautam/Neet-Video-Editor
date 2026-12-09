"""PYQ videos: the team uploads a finished PYQ video on the dashboard; this checks it and delivers it.

For each request (pyq_jobs, through supabase/functions/pyq with the PYQ token):
    1. download the upload (bucket "uploads", pyq/<uuid>.mp4) into the archive drive's work folder;
    2. the reel appears on the dashboard as "being checked" (status planned, stage gating);
    3. move the MP4's index to the front (-c copy -movflags +faststart: no picture or sound changes);
    4. run the pyq gates (docs/GATES.md) on that exact file;
    5. passed → thumbnail, upload, finish → To review; the version is kept in the archive;
       failed → the reel shows failed with every gate's result; the attempt is kept in the archive.
A video over 3 minutes is split into parts in the PYQ kit; each part is its own request and its own reel.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from . import archive as A
from .common import NOW, PcError, call, download, log, put, root, settings

QID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{1,39}$")


def reel_id(a: dict) -> str:
    qid = str(a.get("question_id") or "").strip()
    if not QID.match(qid):
        raise PcError(f"the question ID {qid!r} isn't right (letters, digits and dashes)")
    parts = int(a.get("parts") or 1)
    rid = f"pyq-{qid.lower()}" + (f"-p{int(a.get('part') or 1)}" if parts > 1 else "")
    return A.check_id(rid)


def words(a: dict) -> dict:
    """subject, title, caption, hashtags for the reel (the team finishes them on the page)."""
    qid = str(a.get("question_id") or "").strip().upper()
    part, parts = int(a.get("part") or 1), int(a.get("parts") or 1)
    subject = f"{str(a.get('subject') or '').strip()} · {qid}".strip(" ·")[:60]
    title = str(a.get("yt_title") or "").strip()
    if not title:
        title = f"{qid} — {str(a.get('title') or '').strip()}".strip(" —")
        if parts > 1:
            suffix = f" (भाग {part}/{parts})"
            title = title[:100 - len(suffix)] + suffix
    tags = a.get("hashtags") if isinstance(a.get("hashtags"), list) else []
    return {"subject": subject, "title": title[:100], "caption": str(a.get("caption") or "")[:2200], "hashtags": tags}


def faststart(src: Path, out: Path) -> Path:
    """The index to the front, losslessly. A file ffmpeg can't remux is gated as it came (integrity fails it)."""
    from gates import media
    ff, _ = media._tools()
    r = subprocess.run([ff, "-v", "error", "-y", "-i", str(src), "-map", "0", "-c", "copy", "-movflags", "+faststart",
                        str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if r.returncode or not out.exists() or out.stat().st_size == 0:
        log(f"pyq: the index couldn't be moved ({(r.stderr or '').strip()[-200:]}); checking the file as uploaded")
        out.unlink(missing_ok=True)
        return src
    return out


def thumbnail(video: Path, out: Path, at: float) -> Path | None:
    from gates import media
    ff, _ = media._tools()
    r = subprocess.run([ff, "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=720:-2", "-q:v", "3", str(out)], capture_output=True, timeout=120)
    return out if r.returncode == 0 and out.exists() else None


def _loudness(rep: dict) -> float | None:
    g = next((g for g in rep.get("gates", []) if g.get("name") == "loudness"), {})
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", str(g.get("value") or ""))
    return float(m.group(1)) if m else None


def _reel(rid: str, event: str | None = None, who: str = "", **fields) -> None:
    call("pyq", {"action": "reel", "id": rid, "fields": fields, **({"event": event, "who": who} if event else {})})


def handle(job: dict, file_url: str | None) -> tuple[str, str, bool]:
    """Runs one request. Returns (reel id, what happened, passed)."""
    import gates
    from gates.core import report_path
    a = dict(job.get("args") or {})
    who = str(job.get("who") or "")[:40]
    if job.get("action") == "replace":
        rid = A.check_id(job.get("reel_id"))
        cur = next(iter(call("pyq", {"action": "status", "id": rid}).get("reels") or []), {}) or {}
        a = {**(cur.get("pyq") or {}), **{k: v for k, v in a.items() if v not in (None, "")}}
    else:
        rid = reel_id(a)
    if not file_url:
        raise PcError("the request has no uploaded video")
    presenter = str(a.get("presenter") or "ritesh").strip().lower()
    part, parts = int(a.get("part") or 1), int(a.get("parts") or 1)
    w = words(a)
    info = {k: a.get(k) for k in ("question_id", "title", "subject") if a.get(k)}
    info.update(presenter=presenter, part=part, parts=parts, uploaded_by=who)

    work = root() / "_work" / f"pyq-{job['id']}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        NOW["busy"] = f"PYQ {rid}: downloading"
        up = work / "upload.mp4"
        download(file_url, up, max_bytes=60_000_000)
        _reel(rid, "uploaded; the studio PC is checking it" if job.get("action") == "new"
              else "a fixed video was uploaded; the studio PC is checking it", who,
              status="planned", error="", subject=w["subject"], title=w["title"], caption=w["caption"],
              hashtags=w["hashtags"], pyq={**info, "stage": "gating", "message": "The studio PC is checking it."})
        NOW["busy"] = f"PYQ {rid}: checking"
        video = faststart(up, work / "video.mp4")
        rep = gates.run_flow("pyq", video, kind="pyq", presenter=presenter, part=part, parts=parts,
                             drawn_here=False)
        report = gates.compact(rep)
        if not rep["ok"]:
            msg = gates.failures_text(rep)
            _reel(rid, f"failed its gates ({rep['summary']})", who, status="failed", error=msg[:600], gates=report,
                  pyq={"stage": "failed", "message": msg[:600]})
            try:                                        # kept for the team to look at; never changes the verdict
                A.add_attempt(rid, {"video.mp4": video, "gates.json": report_path(video)},
                              {"job": job.get("id"), "action": job.get("action"), "args": a, "who": who})
            except Exception as e:                      # noqa: BLE001
                log(f"pyq: {rid}: the failed upload wasn't kept ({type(e).__name__}: {e})")
            return rid, msg, False
        dur = float((rep.get("file") or {}).get("duration") or 0)
        thumb = thumbnail(video, work / "thumb.jpg", min(1.5, dur / 3) if dur else 1.0)
        if not thumb:
            raise PcError("couldn't make the thumbnail")
        NOW["busy"] = f"PYQ {rid}: uploading"
        s = call("pyq", {"action": "start", "id": rid,
                         "sizes": {"video": video.stat().st_size, "thumb": thumb.stat().st_size}})
        put(s["uploads"]["video"], video, "video/mp4")
        put(s["uploads"]["thumb"], thumb, "image/jpeg")
        call("pyq", {"action": "finish", "id": rid, "v": s["v"], **w, "duration": dur or None,
                     "loudness": _loudness(rep), "who": who, "extra": {"pyq": info, "gates": report}})
        # Delivered. Nothing after this line may fail the request or the reel: the archive keeps this exact file
        # with its report, and if it can't, the mirror fetches it from the cloud instead.
        try:
            A.add_version(rid, s["v"], video, thumb=thumb, gates=report_path(video), source="pyq", move=True)
        except Exception as e:                          # noqa: BLE001
            log(f"pyq: {rid}: delivered, but not archived here yet ({type(e).__name__}: {e}); the mirror will fetch it")
        return rid, f"passed its gates ({rep['summary']}); in To review as version {s['v']}", True
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_once() -> int:
    """Takes the queued PYQ requests one at a time. Returns how many ran."""
    n = 0
    while True:
        c = call("pyq", {"action": "claim"})
        job = c.get("job")
        if not job:
            return n
        n += 1
        log(f"pyq: request {job['id']}: {job.get('action')}" + (f" · by {job['who']}" if job.get("who") else ""))
        rid = job.get("reel_id")
        try:
            rid, msg, passed = handle(job, c.get("file_url"))
            call("pyq", {"action": "job", "id": job["id"], "status": "done" if passed else "failed",
                         "result": msg[:600] if passed else "", "error": "" if passed else msg[:1500], "reel_id": rid})
            log(f"pyq: request {job['id']}: {rid}: {msg}")
        except Exception as e:                          # noqa: BLE001  the request never stays running
            msg = str(e) if isinstance(e, PcError) else f"{type(e).__name__}: {e}"
            log(f"pyq: request {job['id']}: failed · {msg}")
            try:
                call("pyq", {"action": "job", "id": job["id"], "status": "failed", "error": msg[:1500],
                             **({"reel_id": rid} if rid else {})})
                if rid:
                    _reel(rid, "the studio PC couldn't check it", "", status="failed", error=msg[:600],
                          pyq={"stage": "failed", "message": msg[:600]})
            except PcError:
                pass
        finally:
            NOW["busy"] = ""


def heartbeat() -> None:
    from gates.checks import face_python
    from .common import disk_free_gb, version
    call("pyq", {"action": "heartbeat", "busy": NOW["busy"] if NOW["busy"].startswith("PYQ") else "",
                 "note": NOW.get("pyq_note", ""), "disk_gb": disk_free_gb(), "version": version(),
                 "face": bool(face_python())}, timeout=30)


def ready() -> str:
    """'' when this PC can check PYQ videos; else why not."""
    if not settings().get("pyq_token"):
        return "no pyq_token in the settings"
    from gates.checks import face_python
    if not face_python():
        return "no face checker (run setup-face.bat)"
    return ""
