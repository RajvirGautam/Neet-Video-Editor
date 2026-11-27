"""The editors' kit: music, sound effects, overlays, fonts, colour presets, backgrounds, templates.

Drop files into assets/ by kind and category — the folder IS the tag:

  assets/music/<mood>/<track>.mp3|wav|m4a|flac|ogg      e.g. music/emotional/piano_rise.mp3
  assets/sfx/<type>/<sound>.wav|mp3                     e.g. sfx/whoosh/fast_01.wav
  assets/overlays/<category>/<file>.png|webp|gif|mov|webm   (mov/webm may carry alpha)
  assets/backgrounds/<file>.png|jpg|mp4                 behind the video in "card" layouts
  assets/fonts/<file>.ttf|otf
  assets/luts/<file>.cube                               colour presets
  assets/templates/<name>.json                          the looks (see fanpages/templates.py)

Optional metadata, either per file (a sidecar `<file>.json` next to it) or for many files at
once in assets/licenses.json (`{"music/epidemic/**": {...}}`, glob → fields):
  {"license": "Epidemic Sound", "cleared": ["instagram", "youtube"], "accounts": ["business", "creator"],
   "kinds": ["motivation"], "start_at": 12.5, "bpm": 120, "gain_db": 0, "notes": "..."}

`fp assets scan` probes everything (duration, size, alpha, loudness) into assets/catalog.json
(tracked, so every machine sees the same inventory), re-probing only files that changed.
Templates name a category ("music/emotional") or one asset ("music/emotional/piano_rise");
pick() chooses from a category, least-recently-used first, so tracks and stickers rotate.
"""
from __future__ import annotations

import fnmatch
import json
import re
import subprocess
from pathlib import Path

from . import config, tools
from .util import StepError, log, now_iso, read_json, write_json

ROOT = config.REPO / "assets"
CATALOG = ROOT / "catalog.json"
KINDS = {
    "music": {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"},
    "sfx": {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"},
    "overlays": {".png", ".webp", ".gif", ".mov", ".webm", ".mp4", ".apng"},
    "backgrounds": {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov"},
    "fonts": {".ttf", ".otf"},
    "luts": {".cube"},
}
STILL = {".png", ".webp", ".jpg", ".jpeg"}


def _quick_hash(path: Path) -> str:
    """Content fingerprint (size + first and last 256 KB): the same on every machine, unlike mtime."""
    import hashlib
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with path.open("rb") as f:
        h.update(f.read(1 << 18))
        if size > 1 << 18:
            f.seek(max(0, size - (1 << 18)))
            h.update(f.read(1 << 18))
    return h.hexdigest()[:12]


def _id(path: Path) -> str:
    return path.relative_to(ROOT).with_suffix("").as_posix()


def _probe_media(path: Path) -> dict:
    r = subprocess.run([tools.find("ffprobe"), "-v", "error", "-print_format", "json", "-show_format",
                        "-show_streams", str(path)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    try:
        info = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        return {"ok": False, "problem": "ffprobe could not read it"}
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    pix = (v or {}).get("pix_fmt", "") or ""
    dur = float(info.get("format", {}).get("duration") or (v or {}).get("duration") or 0)
    alpha_pix = pix.startswith(("yuva", "rgba", "argb", "bgra", "abgr", "ya8", "ya16", "gbrap", "pal8"))
    out = {"ok": bool(v or a), "duration": round(dur, 3), "has_audio": a is not None, "has_video": v is not None,
           "width": (v or {}).get("width"), "height": (v or {}).get("height"),
           "codec": (v or a or {}).get("codec_name"), "pix_fmt": pix,
           "alpha": bool(v) and alpha_pix}
    tag = (v or {}).get("tags", {}) or {}
    if (v or {}).get("codec_name") == "vp9" and tag.get("alpha_mode") == "1":
        out["alpha"] = True                     # webm with alpha: decode with libvpx-vp9
        out["alpha_webm"] = True
    return out


def _loudness(path: Path) -> tuple[float | None, float | None]:
    """(integrated loudness in LUFS, true peak in dBFS) of an audio asset, to level it evenly.
    Integrated loudness needs ≥ 0.4 s of sound, so short SFX are levelled by their peak instead."""
    r = subprocess.run([tools.find("ffmpeg"), "-hide_banner", "-nostats", "-i", str(path), "-vn",
                        "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    pk = re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", r.stderr)
    lufs = float(i[-1]) if i else None
    peak = float(pk[-1]) if pk and pk[-1] != "-inf" else None
    return (lufs if lufs is not None and lufs > -60 else None), peak


def _meta(path: Path, rules: dict) -> dict:
    rel = path.relative_to(ROOT).as_posix()
    meta = {}
    for pattern, fields in rules.items():
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel, pattern.rstrip("/") + "/*"):
            meta.update(fields)
    side = path.with_name(path.name + ".json")
    if not side.exists():
        side = path.with_suffix(".json")
    if side.exists() and side != path:
        try:
            meta.update(json.loads(side.read_text(encoding="utf-8")))
        except json.JSONDecodeError as e:
            log(f"assets: bad JSON in {side.name}: {e}")
    return meta


def scan(force: bool = False) -> dict:
    """Probe the kit into assets/catalog.json. Only new or changed files are probed again."""
    old = (read_json(CATALOG, {}) or {}).get("assets", {})
    rules = read_json(ROOT / "licenses.json", {}) or {}
    rules = {k: v for k, v in rules.items() if not k.startswith("_")}
    assets, counts = {}, {}
    for kind, exts in KINDS.items():
        base = ROOT / kind
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in exts or p.name.startswith(".") or "_local" in p.parts:
                continue
            aid = _id(p)
            st = p.stat()
            rel = p.relative_to(ROOT)
            category = rel.parent.as_posix()                  # e.g. music/emotional
            prev = old.get(aid)
            qh = _quick_hash(p)
            if prev and not force and prev.get("size") == st.st_size and prev.get("hash") == qh:
                rec = dict(prev)
            else:
                rec = {"id": aid, "kind": kind, "category": category, "file": rel.as_posix(),
                       "size": st.st_size, "hash": qh, "scanned": now_iso()}
                if kind in ("music", "sfx", "overlays", "backgrounds"):
                    rec.update(_probe_media(p))
                    if kind in ("music", "sfx") and rec.get("has_audio"):
                        rec["lufs"], rec["peak_db"] = _loudness(p)
                    if kind == "overlays":
                        rec["animated"] = (rec.get("duration") or 0) > 0.2 and p.suffix.lower() not in STILL
                else:
                    rec["ok"] = True
                log(f"assets: {'probed' if not prev else 'updated'} {aid}")
            rec["meta"] = _meta(p, rules)                       # licences can change without the file changing
            rec["category"] = category
            assets[aid] = rec
            counts[kind] = counts.get(kind, 0) + 1
    data = {"_note": "Generated by `fp assets scan`. Edit metadata in sidecar .json files or assets/licenses.json, "
                     "not here.", "counts": counts, "assets": assets}
    if (read_json(CATALOG, {}) or {}).get("assets") != assets or force:    # unchanged kit → unchanged file (no git noise)
        write_json(CATALOG, {**data, "updated": now_iso()})
    log("assets: " + (", ".join(f"{k} {v}" for k, v in counts.items()) or "the kit is empty"))
    return data


def catalog() -> dict:
    data = read_json(CATALOG)
    if data is None:
        data = scan()
    return data.get("assets", {})


def get(aid: str) -> dict:
    a = catalog().get(aid)
    if not a:
        raise StepError(f"asset {aid!r} is not in the kit (run `fp assets scan`; ids look like music/emotional/track)")
    return a


def path(a: dict | str) -> Path:
    if isinstance(a, str):
        p = Path(a)
        if p.is_absolute():
            return p
        if (ROOT / a).exists():
            return ROOT / a
        a = get(a)
    return ROOT / a["file"]


def in_category(ref: str, kind: str | None = None) -> list[dict]:
    """Assets that `ref` names: one asset id, or every asset in a category folder (and below)."""
    cat = catalog()
    if ref in cat:
        return [cat[ref]]
    ref = ref.rstrip("/")
    out = [a for a in cat.values() if a["category"] == ref or a["category"].startswith(ref + "/")]
    if kind:
        out = [a for a in out if a["kind"] == kind]
    return [a for a in out if a.get("ok", True)]


def pick(ref: str, recent: list[str] | None = None, kind: str | None = None, want: dict | None = None,
         seed: str = "") -> dict | None:
    """Choose one asset for `ref`. Skips recently used ones while others exist, prefers assets whose
    metadata matches `want` (e.g. {"kinds": "motivation"}), and is deterministic for a given seed."""
    cands = in_category(ref, kind)
    if not cands:
        return None
    if want:
        def fit(a):
            m = a.get("meta", {})
            return sum(1 for k, v in want.items() if v in (m.get(k) or []) or m.get(k) == v)
        best = max(fit(a) for a in cands)
        if best > 0:
            cands = [a for a in cands if fit(a) == best]
    recent = recent or []
    fresh = [a for a in cands if a["id"] not in recent]
    pool = fresh or sorted(cands, key=lambda a: recent.index(a["id"]) if a["id"] in recent else -1)[:1]
    pool = sorted(pool, key=lambda a: a["id"])
    h = sum(ord(c) for c in seed) if seed else 0
    return pool[h % len(pool)]


def font(ref: str | None) -> Path:
    """A font file: an asset id/path, or the bundled default."""
    if ref:
        for cand in (Path(ref), ROOT / ref, ROOT / "fonts" / ref):
            if cand.exists() and cand.is_file():
                return cand
        hits = [a for a in catalog().values() if a["kind"] == "fonts" and (a["id"] == ref or a["id"].endswith("/" + ref))]
        if hits:
            return path(hits[0])
        log(f"font {ref!r} not found; using the default")
    return ROOT / "fonts" / "_default" / "Anton-Regular.ttf"


def summary() -> str:
    """What the kit holds, per category: the overview to read before writing templates."""
    cat = catalog()
    by = {}
    for a in cat.values():
        by.setdefault(a["category"], []).append(a)
    lines = []
    for c in sorted(by):
        items = by[c]
        dur = sum((a.get("duration") or 0) for a in items)
        lic = sorted({(a.get("meta") or {}).get("license", "?") for a in items})
        lines.append(f"{c:<34} {len(items):>3} files" + (f"  {dur / 60:.1f} min" if dur else "")
                     + (f"  licence: {', '.join(lic)}" if items[0]["kind"] in ("music", "sfx") else ""))
    return "\n".join(lines) or "The kit is empty. Drop files into assets/<kind>/<category>/ and run `fp assets scan`."


def check_sizes(limit_mb: int = 95) -> list[str]:
    """Files too big for GitHub (100 MB hard limit); they belong in assets/_local/."""
    out = []
    for p in ROOT.rglob("*"):
        if p.is_file() and "_local" not in p.parts and p.stat().st_size > limit_mb * 1024 * 1024:
            out.append(f"{p.relative_to(ROOT)} is {p.stat().st_size / 1048576:.0f} MB")
    return out
