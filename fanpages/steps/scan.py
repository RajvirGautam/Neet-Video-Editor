"""Step 1 · scan — find every video under this machine's footage roots.

Videos are read where they sit, never copied. Each gets a fingerprint id from its size
plus three 1 MB samples (start, middle, end): fast on multi-GB files and on network
drives, and the same video found twice (a copy, a rename, another machine's drive) is
counted once.

Teacher = the first folder under the footage root (footage/<Teacher>/...). Loose files
get "unknown".

A small local index (<HOME>/scan_index.json: path → size, mtime, id) means a re-scan of a
big archive only fingerprints files that are new or changed.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .. import catalog, config, tools
from ..util import log, now_iso, read_json, run, write_json

SAMPLE = 1 << 20
INDEX = config.HOME / "scan_index.json"


def fingerprint(path: Path) -> str:
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with path.open("rb") as f:
        for pos in (0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE)):
            f.seek(pos)
            h.update(f.read(SAMPLE))
    return h.hexdigest()[:12]


def probe(path: Path) -> dict:
    r = run([tools.find("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
             path], f"ffprobe on {path.name}")
    info = json.loads(r.stdout)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    fps = None
    if v and v.get("avg_frame_rate", "0/0") != "0/0":
        n, d = v["avg_frame_rate"].split("/")
        fps = round(int(n) / int(d), 3) if int(d) else None
    rot = 0
    for sd in (v or {}).get("side_data_list", []):
        rot = int(sd.get("rotation", 0) or 0)
    w, h = (v or {}).get("width"), (v or {}).get("height")
    if abs(rot) in (90, 270):
        w, h = h, w
    return {
        "duration": round(float(info.get("format", {}).get("duration", 0) or 0), 3),
        "width": w, "height": h, "fps": fps,
        "video_codec": (v or {}).get("codec_name"),
        "has_video": v is not None,
        "has_audio": a is not None,
        "audio_codec": (a or {}).get("codec_name"),
        "audio_channels": (a or {}).get("channels"),
    }


def teacher_for(path: Path, root: Path) -> str:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return "unknown"
    folders = [p for p in rel.parts[:-1] if not p.startswith("_")]     # _inbox, _test… are not teachers
    return folders[0] if folders else "unknown"


def list_files(roots: list[Path]) -> list[tuple[Path, Path]]:
    exts = {e.lower() for e in config.get("video_extensions")}
    files = []
    for root in roots:
        if root.is_file():
            if root.suffix.lower() in exts:
                files.append((root, root.parent))
            continue
        if not root.is_dir():
            log(f"scan: {root} not found, skipping")
            continue
        for p in sorted(root.rglob("*")):
            if p.suffix.lower() in exts and not p.name.startswith(("._", ".")) and p.is_file():
                files.append((p, root))
    return files


def run_scan(extra_paths: list[str] | None = None) -> dict:
    roots = config.footage_roots() + [Path(p).expanduser().resolve() for p in (extra_paths or [])]
    files = list_files(roots)
    index = read_json(INDEX, {}) or {}
    new = known = copies = bad = 0
    first_seen: dict[str, str] = {}
    for path, root in files:
        key = str(path.resolve())
        try:
            st = path.stat()
            hit = index.get(key)
            if hit and hit[0] == st.st_size and abs(hit[1] - st.st_mtime) < 2 and catalog.exists(hit[2]):
                sid = hit[2]
                known += 1
            else:
                sid = fingerprint(path)
                if not catalog.exists(sid):
                    meta = probe(path)
                    if not meta["has_video"]:
                        log(f"scan: {path.name} has no video stream, skipping")
                        bad += 1
                        continue
                    catalog.create(sid, {"id": sid, "name": path.name, "teacher": teacher_for(path, root),
                                         "size": st.st_size, **meta, "added": now_iso(),
                                         "added_by": config.machine()})
                    new += 1
                    log(f"new  {sid}  {path.name}  {meta['duration'] / 60:.1f} min  {meta['width']}x{meta['height']}"
                        f"  audio={'yes' if meta['has_audio'] else 'NO'}")
                else:
                    known += 1
                index[key] = [st.st_size, st.st_mtime, sid]
            if sid in first_seen and first_seen[sid] != key:
                copies += 1
                log(f"scan: {path.name} is a copy of {Path(first_seen[sid]).name} ({sid}); counted once")
                continue
            first_seen[sid] = key
            mine = config.SOURCES / sid / "seen" / f"{config.machine()}.json"
            if not (hit and mine.exists() and (read_json(mine) or {}).get("path") == key):
                catalog.see(sid, key, teacher_for(path, root), st.st_size)   # only when new or moved
        except Exception as e:                    # one unreadable file must not stop the scan
            bad += 1
            log(f"scan: could not read {path}: {e}")
    write_json(INDEX, index)
    summary = {"files": len(files), "new": new, "known": known, "copies": copies, "unreadable": bad}
    log("scan: " + ", ".join(f"{k} {v}" for k, v in summary.items()))
    return summary
