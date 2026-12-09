"""The archive on the studio PC: every video of every reel, never deleted by any automatic step.

    <root>\\reels\\<reel id>\\reel.json            the row's latest snapshot + "versions" + "cloud"
    <root>\\reels\\<reel id>\\<version>\\video.mp4  version = the row's media.v
    <root>\\reels\\<reel id>\\<version>\\thumb.jpg
    <root>\\reels\\<reel id>\\<version>\\gates.json the gates report (this PC's, or extra.gates from the row)
    <root>\\reels\\<reel id>\\attempts\\<stamp>\\    PYQ uploads that failed their gates (video, gates, request)
    <root>\\_state.json                           the mirror's cursor
"""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path

from .common import PcError, now_iso, read_json, root, write_json

RID = re.compile(r"^[a-z0-9-]{3,80}$")
VER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$")
STAMP = re.compile(r"^\d{8}-\d{6}(-\d+)?$")
ROW_KEYS = ("id", "kind", "subject", "status", "title", "caption", "hashtags", "media", "extra", "duration",
            "loudness", "posted_url", "created_at", "updated_at")
_STATS: dict = {"at": 0.0, "value": None}


def reels_dir() -> Path:
    d = root() / "reels"
    d.mkdir(parents=True, exist_ok=True)
    return d


def check_id(rid) -> str:
    rid = str(rid or "")
    if not RID.match(rid):
        raise PcError(f"not a reel id: {rid!r}")
    return rid


def check_ver(v) -> str:
    v = str(v if v is not None else "")
    if not VER.match(v):
        raise PcError(f"not a version: {v!r}")
    return v


def reel_dir(rid: str) -> Path:
    return reels_dir() / check_id(rid)


def version_dir(rid: str, v) -> Path:
    return reel_dir(rid) / check_ver(v)


def load(rid: str) -> dict | None:
    return read_json(reel_dir(rid) / "reel.json")


def save(rec: dict) -> None:
    write_json(reel_dir(rec["id"]) / "reel.json", rec)
    _STATS["at"] = 0.0


def save_row(row: dict) -> dict:
    """Keep the cloud row's latest snapshot; the archive's own fields (versions, attempts) stay."""
    rid = check_id(row.get("id"))
    rec = load(rid) or {"id": rid, "versions": [], "attempts": []}
    rec.update({k: row.get(k) for k in ROW_KEYS if k in row})
    m = rec.get("media") or {}
    rec["cloud"] = bool(m.get("video")) and not m.get("removed")
    rec["seen_at"] = now_iso()
    save(rec)
    return rec


def versions(rec: dict) -> list[dict]:
    return [x for x in rec.get("versions") or [] if isinstance(x, dict)]


def find_version(rec: dict, v) -> dict | None:
    return next((x for x in versions(rec) if str(x.get("v")) == str(v)), None)


def has_copy(rid: str, v) -> dict | None:
    """The archived version if its video is on disk at the size it was verified at; else None."""
    rec = load(rid)
    x = find_version(rec or {}, v)
    if not x or not x.get("verified"):
        return None
    f = version_dir(rid, v) / "video.mp4"
    if not f.exists() or f.stat().st_size != x.get("bytes"):
        return None
    return x


def video_ok(f: Path) -> str:
    """'' when the file is a whole, playable MP4 (a stream, a length, and its last seconds decode)."""
    try:
        from gates import media
        info = media.probe(f)
    except Exception as e:                             # noqa: BLE001
        return f"it can't be read ({e})"
    if not info.get("n_video") or not (info.get("duration") or 0) > 0:
        return "it has no picture or no length"
    ff, _ = media._tools()
    r = subprocess.run([ff, "-v", "error", "-sseof", "-3", "-i", str(f), "-map", "0:v:0", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if r.returncode or "error" in (r.stderr or "").lower():
        return "its end doesn't decode (cut off?)"
    return ""


def add_version(rid: str, v, video: Path, *, thumb: Path | None = None, gates: dict | Path | None = None,
                source: str, move: bool = False) -> dict:
    """Put a verified video version into the archive. `move` takes the files (same drive) instead of copying."""
    why = video_ok(video)
    if why:
        raise PcError(f"{rid} version {v}: not kept: {why}")
    d = version_dir(rid, v)
    d.mkdir(parents=True, exist_ok=True)
    take = shutil.move if move else shutil.copy2
    if video.resolve() != (d / "video.mp4").resolve():
        take(str(video), str(d / "video.mp4"))
    if thumb and thumb.exists() and thumb.resolve() != (d / "thumb.jpg").resolve():
        take(str(thumb), str(d / "thumb.jpg"))
    if isinstance(gates, Path):
        if gates.exists() and gates.resolve() != (d / "gates.json").resolve():
            take(str(gates), str(d / "gates.json"))
    elif isinstance(gates, dict) and gates and not (d / "gates.json").exists():
        write_json(d / "gates.json", gates)
    rec = load(rid) or {"id": rid, "versions": [], "attempts": []}
    entry = {"v": v, "bytes": (d / "video.mp4").stat().st_size, "thumb": (d / "thumb.jpg").exists(),
             "gates": (d / "gates.json").exists(), "source": source, "at": now_iso(), "verified": True}
    rec["versions"] = [x for x in versions(rec) if str(x.get("v")) != str(v)] + [entry]
    save(rec)
    return entry


def add_attempt(rid: str, files: dict[str, Path], request: dict) -> str:
    """Keep a PYQ upload that failed its gates, with its report and the request it came with."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    d = reel_dir(rid) / "attempts" / stamp
    n = 1
    while d.exists():
        n += 1
        d = reel_dir(rid) / "attempts" / f"{stamp}-{n}"
    d.mkdir(parents=True)
    for name, f in files.items():
        if f and Path(f).exists():
            shutil.move(str(f), str(d / name))
    write_json(d / "request.json", request)
    rec = load(rid) or {"id": rid, "versions": [], "attempts": []}
    rec.setdefault("attempts", []).append({"stamp": d.name, "at": now_iso(), "ok": False,
                                           "summary": (read_json(d / "gates.json", {}) or {}).get("summary", "")})
    save(rec)
    return d.name


def records() -> list[dict]:
    out = []
    for f in reels_dir().glob("*/reel.json"):
        rec = read_json(f)
        if isinstance(rec, dict) and rec.get("id"):
            out.append(rec)
    out.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    return out


def stats(max_age: float = 300) -> dict:
    """{reels, videos, gb} for the heartbeat and the page's storage line (cached for 5 minutes)."""
    if _STATS["value"] is not None and time.time() - _STATS["at"] < max_age:
        return _STATS["value"]
    recs = records()
    n, size = 0, 0
    for rec in recs:
        for x in versions(rec):
            n += 1
            size += int(x.get("bytes") or 0)
    _STATS.update(at=time.time(), value={"reels": len(recs), "videos": n, "gb": round(size / 1e9, 2)})
    return _STATS["value"]
