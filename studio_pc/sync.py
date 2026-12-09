"""The archive mirror, the cloud's retention (the latest 10 videos, under 450 MB) and bringing videos back.

    mirror()     the rows changed since last time → reel.json snapshots; then every cloud video the archive
                 doesn't hold yet is downloaded, checked (size, picture, its end decodes) and kept
    retention()  keeps at most `cloud_keep_videos` reels with a video in the cloud and the files under
                 `cloud_budget_mb`; removes the oldest others, ONLY when the archive holds a verified copy of
                 the exact version the cloud has (the storage function checks the size again)
    restore()    a 'restore' request (the dashboard's "Bring it back", or the local server's button) puts the
                 archived video back into the cloud

What the cloud always keeps (never removed here): reels with an upload queued, uploading or scheduled; reels
in review, changes, approved, planned or rendering; reels brought back in the last 24 hours.
"""
from __future__ import annotations

import datetime as dt
import queue
import tempfile
import urllib.parse
from pathlib import Path

from . import archive as A
from .common import (NOW, PcError, call, can, download, head_size, log, now_iso, parse_time, put, public_url,
                     read_json, rest_get, root, settings, write_json)

MUST_KEEP = {"review", "changes", "approved", "planned", "rendering"}
RESTORED_KEEP = dt.timedelta(hours=24)
LOCAL_RESTORES: "queue.Queue[tuple[str, str]]" = queue.Queue()   # (reel id, who) from the local server
LAST: dict = {"mirror": None, "retention": None, "usage": None, "error": ""}


def _state_file() -> Path:
    return root() / "_state.json"


# ── the mirror ───────────────────────────────────────────────────────────────
COLS = "id,kind,subject,status,title,caption,hashtags,media,extra,duration,loudness,posted_url,created_at,updated_at"


def _changes(since: str) -> list[dict]:
    """The rows changed after `since`, oldest first: through the storage function, or (before it is deployed)
    read-only through the REST API with the page's public key."""
    if can("storage"):
        return call("storage", {"action": "changes", "since": since}).get("reels") or []
    q = f"reels?select={COLS}&order=updated_at.asc,id.asc&limit=200"
    rows = rest_get(q + (f"&updated_at=gt.{urllib.parse.quote(since)}" if since else "")) or []
    if len(rows) == 200:                            # a full page: the rest of the last moment too, never skipped
        last = rows[-1]
        rows += rest_get(f"reels?select={COLS}&order=id.asc&updated_at=eq.{urllib.parse.quote(last['updated_at'])}"
                         f"&id=gt.{urllib.parse.quote(last['id'])}") or []
    return rows


def pull_changes() -> int:
    """Rows changed since the cursor → snapshots. Returns how many rows came."""
    st = read_json(_state_file(), {}) or {}
    since, n = st.get("since") or "", 0
    while True:
        rows = _changes(since)
        for row in rows:
            try:
                A.save_row(row)
            except PcError as e:
                log(f"mirror: skipped a row: {e}")
            since = max(since, str(row.get("updated_at") or ""))
        n += len(rows)
        st["since"] = since
        write_json(_state_file(), st)
        if len(rows) < 200:
            return n


def fetch_version(rec: dict) -> bool:
    """Download the cloud's current video of this reel into the archive. True when a new copy was kept."""
    m = rec.get("media") or {}
    rid, v = rec["id"], m.get("v")
    if not m.get("video") or m.get("removed") or v in (None, ""):
        return False
    if A.has_copy(rid, v):
        return False
    scratch = root() / "_work"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as td:
        tv, tt = Path(td) / "video.mp4", Path(td) / "thumb.jpg"
        download(public_url(m["video"]), tv)
        thumb = None
        if m.get("thumb"):
            try:
                download(public_url(m["thumb"]), tt, max_bytes=20_000_000)
                thumb = tt
            except PcError as e:
                log(f"mirror: {rid}: no thumbnail ({e})")
        gates = (rec.get("extra") or {}).get("gates")
        x = A.add_version(rid, v, tv, thumb=thumb, gates=gates if isinstance(gates, dict) else None,
                          source="cloud", move=True)
    log(f"mirror: {rid}: kept version {v} ({x['bytes'] / 1e6:.1f} MB)")
    return True


def mirror() -> dict:
    """One pass: pull the changes, then fetch every cloud video the archive is missing."""
    got = pull_changes()
    kept, failed = 0, 0
    for rec in A.records():
        try:
            if fetch_version(rec):
                kept += 1
        except PcError as e:
            failed += 1
            log(f"mirror: {rec['id']}: {e}")
    LAST["mirror"] = {"at": now_iso(), "rows": got, "kept": kept, "failed": failed}
    return LAST["mirror"]


# ── retention ────────────────────────────────────────────────────────────────
def in_cloud(rec: dict) -> bool:
    m = rec.get("media") or {}
    return bool(m.get("video")) and not m.get("removed")


def must_keep(rec: dict, uploading: set[str], now: dt.datetime) -> str:
    """Why the cloud must keep this reel's video ('' when it needn't)."""
    if rec["id"] in uploading:
        return "an upload is waiting for it"
    if rec.get("status") in MUST_KEEP:
        return f"it's in {rec.get('status')}"
    back = parse_time((rec.get("media") or {}).get("restored_at"))
    if back and now - back < RESTORED_KEEP:
        return "it was brought back in the last 24 hours"
    return ""


def plan(recs: list[dict], uploading: set[str], keep_n: int, used: int | None, budget: int,
         now: dt.datetime | None = None) -> tuple[list[dict], list[dict], list[str]]:
    """(keep, drop, notes): the must-keeps, then the most recently updated others up to keep_n reels; then,
    while the files are over the budget, the oldest of those others go too. Never a must-keep."""
    now = now or dt.datetime.now(dt.timezone.utc)
    live = [r for r in recs if in_cloud(r)]
    must = [r for r in live if must_keep(r, uploading, now)]
    others = sorted((r for r in live if not must_keep(r, uploading, now)),
                    key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    room = max(0, keep_n - len(must))
    keep, drop = others[:room], others[room:]
    notes = []
    if used is not None:
        over = used - budget - sum(int((r.get("media") or {}).get("bytes") or 0) for r in drop)
        while over > 0 and keep:
            r = keep.pop()                             # the oldest of the others
            drop.append(r)
            over -= int((r.get("media") or {}).get("bytes") or 25_000_000)
        if over > 0:
            notes.append("The cloud is still over its budget with only the reels it must keep: upload or "
                         "reject some reels in Ready to upload / To review.")
    if len(must) > keep_n:
        notes.append(f"The cloud must keep {len(must)} reels (more than {keep_n}): they're in review, ready to "
                     "upload, or uploading.")
    return must + keep, drop, notes


def retention(dry_run: bool = False) -> dict:
    """Keep the cloud at the latest N videos and under the budget. Needs a fresh mirror first."""
    s = settings()
    keep_n, budget = int(s["cloud_keep_videos"]), int(float(s["cloud_budget_mb"]) * 1e6)
    uploading = set(call("storage", {"action": "keep"}).get("upload_reels") or [])
    try:
        u = call("storage", {"action": "usage"})
        used = int(u.get("bytes") or 0)
    except PcError as e:
        log(f"retention: storage use unknown ({e}); keeping to the count only")
        used = None
    recs = A.records()
    keep, drop, notes = plan(recs, uploading, keep_n, used, budget)
    freed, dropped, waiting = 0, [], []
    for rec in drop:
        rid, m = rec["id"], rec.get("media") or {}
        copy = A.has_copy(rid, m.get("v"))
        if not copy:
            waiting.append(rid)
            continue
        cloud_size = head_size(public_url(m["video"]))
        if cloud_size is None:
            log(f"retention: {rid}: its cloud video isn't there; the next mirror will catch up")
            continue
        if cloud_size != copy["bytes"]:
            log(f"retention: {rid}: the PC's copy ({copy['bytes']} B) isn't the cloud's ({cloud_size} B); fetching again")
            waiting.append(rid)
            continue
        if dry_run:
            dropped.append(rid)
            continue
        try:
            r = call("storage", {"action": "drop", "id": rid, "v": m.get("v"), "have": {"video": copy["bytes"]}})
        except PcError as e:
            log(f"retention: {rid}: the cloud kept it ({e})")
            continue
        freed += int(r.get("freed") or 0)
        dropped.append(rid)
        rec["media"] = {**m, "video": None, "preview": None, "thumb": None, "bytes": 0, "removed": True,
                        "removed_at": now_iso(), "on_pc": True, "was": {k: m.get(k) for k in ("video", "preview", "thumb", "bytes")}}
        rec["cloud"] = False
        A.save(rec)
        log(f"retention: {rid}: moved to the PC only (the cloud keeps the latest {keep_n})")
    if waiting:
        log(f"retention: waiting for the PC's copy before removing {len(waiting)} reel(s): {', '.join(waiting[:8])}")
    LAST["retention"] = {"at": now_iso(), "cloud_reels": len(keep) + len(drop) - len(dropped),
                         "dropped": dropped, "waiting": waiting, "freed": freed, "notes": notes, "dry_run": dry_run}
    LAST["usage"] = {"bytes": used, "budget": budget}
    NOW["note"] = " ".join(notes)
    return LAST["retention"]


# ── bringing a video back to the dashboard ───────────────────────────────────
def restore(rid: str, who: str = "") -> str:
    """Re-upload the archived video of a reel the cloud no longer holds."""
    rec = A.load(rid)
    if not rec:
        raise PcError("the studio PC has no record of this reel")
    m = rec.get("media") or {}
    if in_cloud(rec):
        return "it's already on the dashboard"
    cand = [x for x in A.versions(rec) if A.has_copy(rid, x.get("v"))]
    if not cand:
        raise PcError("the studio PC doesn't have this video (it was removed from the cloud before the PC kept videos)")
    x = next((c for c in cand if str(c.get("v")) == str(m.get("v"))), cand[-1])
    d = A.version_dir(rid, x["v"])
    video, thumb = d / "video.mp4", d / "thumb.jpg"
    sizes = {"video": video.stat().st_size, **({"thumb": thumb.stat().st_size} if thumb.exists() else {})}
    r = call("storage", {"action": "restore_start", "id": rid, "sizes": sizes})
    put(r["uploads"]["video"], video, "video/mp4")
    if "thumb" in sizes and (r.get("uploads") or {}).get("thumb"):
        put(r["uploads"]["thumb"], thumb, "image/jpeg")
    paths = {k: v for k, v in (r.get("paths") or {}).items() if k in sizes}
    call("storage", {"action": "restore_finish", "id": rid, "paths": paths, "who": who})
    rec["media"] = {**{k: v for k, v in m.items() if k != "was"}, **paths, "preview": None, "removed": False,
                    "restored_at": now_iso()}
    rec["cloud"] = True
    A.save(rec)
    log(f"restore: {rid}: version {x['v']} is back on the dashboard" + (f" (asked by {who})" if who else ""))
    return f"version {x['v']} is back on the dashboard"


def run_restores() -> int:
    """The dashboard's requests (storage_jobs) and the local server's, one at a time. Returns how many ran."""
    n = 0
    while not LOCAL_RESTORES.empty():
        rid, who = LOCAL_RESTORES.get_nowait()
        NOW["busy"] = f"bringing {rid} back to the dashboard"
        try:
            restore(rid, who)
        except PcError as e:
            log(f"restore: {rid}: {e}")
        n += 1
    while True:
        job = call("storage", {"action": "claim"}).get("job")
        if not job:
            break
        n += 1
        rid = job.get("reel_id") or ""
        NOW["busy"] = f"bringing {rid} back to the dashboard"
        try:
            res = restore(A.check_id(rid), job.get("who") or "")
            call("storage", {"action": "job", "id": job["id"], "status": "done", "result": res})
        except PcError as e:
            log(f"restore: request {job['id']} ({rid}): {e}")
            call("storage", {"action": "job", "id": job["id"], "status": "failed", "error": str(e)[:1500]})
        except Exception as e:                       # noqa: BLE001  never leave a request running
            call("storage", {"action": "job", "id": job["id"], "status": "failed",
                             "error": f"{type(e).__name__}: {e}"[:1500]})
            raise
    NOW["busy"] = ""
    return n
