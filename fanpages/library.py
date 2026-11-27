"""Sorting the footage: every clip analysed and filed, without keeping the raw files.

`fp sort` works through config/footage/kota_inventory.json (unique clips only), one clip at a
time. Each clip goes through five steps.

1. **fetch.** Download from Drive into data/library/_raw/ (resumable).
   - First check the disk: the clip's size plus `sort_reserve_gb` must be free.
   - If it isn't, clear only what is safe (make_space()).
   - If that's still not enough, read the clip straight from Drive in one pass instead (no raw
     file): ffmpeg writes the proxy and a 1 fps, 1080 copy for step 3 (`fp sort --from-drive`
     does this for every clip). Nothing of the user's is ever deleted.
2. **proxy.** A 540p copy in data/library/proxies/: H.264, about 1.2 Mbps, standard colour
   (iPhone HDR is converted), at most 30 fps.
3. **look.** One frame a second from the proxy:
   - a contact sheet (sheets/<id>.jpg);
   - face counts (YuNet);
   - who is on screen: SFace against the reference photos in config/people.json. Other faces
     are compared and discarded; nothing about them is stored.
4. **listen.** Loudness every half second, and the loud peaks (cheers, music drops).
5. **delete the raw file.** Drive keeps the original.

Other commands:
- `fp sort --labels` sends contact sheets to Claude, a few clips per call, through the claude
  CLI with only the Read tool. Claude returns the setting, shot types, actions, quality, the best
  moments, and filler and hero scores.
- `fp sort --page` rebuilds data/library/index.json, library.html, and the by_category/ and
  by_person/ folders (links to the proxies, so they browse in Finder).
- `fp sort --status` shows progress.

Everything is resumable: each clip's record is data/library/clips/<id>.json.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import numpy as np

from . import config, tools
from .util import StepError, log, low_priority, now_iso, read_json, write_json

LIB = config.DATA / "library"
INVENTORY = config.CONFIG / "footage" / "kota_inventory.json"
DRIVE_DL = "https://drive.usercontent.google.com/download?id={}&export=download&confirm=t"
SFACE = "face_recognition_sface_2021dec.onnx"
SFACE_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/"
             "face_recognition_sface_2021dec.onnx")
MATCH = 0.45                         # SFace cosine similarity for "same person" (OpenCV's own threshold is 0.363)
IN_USE: set[Path] = set()           # raw files being downloaded or analysed: never cleared
SHEET_FRAMES = 16
HDR_TRC = {"arib-std-b67", "smpte2084"}
SDR_FROM_HDR = ("colorspace=all=bt709:iall=bt2020:itrc=bt2020-10:fast=0:format=yuv420p,"
                "eq=contrast=1.06:saturation=1.12:gamma=0.97")


def _rec_path(cid: str) -> Path:
    return LIB / "clips" / f"{cid}.json"


def clips() -> list[dict]:
    inv = read_json(INVENTORY)
    if not inv:
        raise StepError(f"no footage inventory at {INVENTORY}")
    return [c for c in inv["clips"] if c["kind"] == "video" and "duplicate_of" not in c]


# ── disk ─────────────────────────────────────────────────────────────────────
def free_gb() -> float:
    LIB.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(LIB).free / 1e9


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink()) if p.exists() else 0


def make_space(keep: Path | None = None) -> float:
    """Clears only what is safe to clear and returns GB freed:
    - raw downloads that are finished with;
    - prepared montage intermediates, which can be rebuilt (the rendered reels are kept);
    - folders listed in `sort_safe_to_clear` (scratch space);
    - the pip and Homebrew download caches.
    Never the user's own files."""
    freed = 0
    targets = [p for p in (LIB / "_raw").glob("*") if p != keep and p not in IN_USE
               and p.with_name(p.name.replace(".part", "")) not in IN_USE]
    targets += sorted((config.DATA / "montage").glob("*/clip_*.mp4"))
    targets += [Path(os.path.expanduser(x)) for x in config.settings().get("sort_safe_to_clear", [])]
    targets += [Path.home() / "Library" / "Caches" / "pip", Path.home() / "Library" / "Caches" / "Homebrew" / "downloads"]
    for t in targets:
        if not t.exists():
            continue
        n = _size(t)
        if t.is_dir():
            shutil.rmtree(t, ignore_errors=True)
        else:
            t.unlink(missing_ok=True)
        if n:
            freed += n
            log(f"sort: cleared {t} ({n / 1e6:.0f} MB)")
    return freed / 1e9


def ensure_space(need_gb: float, keep: Path | None = None) -> None:
    reserve = float(config.settings().get("sort_reserve_gb", 1.5))
    if free_gb() >= need_gb + reserve:
        return
    make_space(keep)
    if free_gb() < need_gb + reserve:
        raise StepError(f"not enough disk: need {need_gb + reserve:.1f} GB free, have {free_gb():.1f} GB, even after "
                        f"clearing what is safe. Free some space on the Mac and run `fp sort` again; it carries on "
                        f"where it stopped.")


# ── 1. fetch ─────────────────────────────────────────────────────────────────
DRIVE_BUSY = ("Drive won't serve this file right now ({}). Drive lifts this by itself, usually within a day; "
              "run `fp sort --retry-failed --from-drive` later")


def drive_refusal(cid: str) -> str | None:
    """Why Drive is sending a web page instead of the file (e.g. 'Google Drive - Quota exceeded',
    when a shared file has been downloaded a lot recently), or None if it serves the file."""
    req = urllib.request.Request(DRIVE_DL.format(cid), headers={"User-Agent": "fanpages", "Range": "bytes=0-"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            if "text/html" not in (r.headers.get("Content-Type") or ""):
                return None
            page = r.read(20000).decode("utf-8", "replace")
    except Exception as e:
        return f"no answer: {type(e).__name__}"
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    return m.group(1).strip() if m else "a web page instead of the video"


def fetch(c: dict) -> Path:
    ext = Path(c["path"]).suffix.lower() or ".mov"
    dest = LIB / "_raw" / f"{c['id']}{ext}"
    if dest.exists() and dest.stat().st_size == c["size"]:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    IN_USE.add(dest)
    part = dest.with_name(dest.name + ".part")
    ensure_space(c["size"] / 1e9 - (part.stat().st_size / 1e9 if part.exists() else 0), keep=part)
    for attempt in range(4):
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(DRIVE_DL.format(c["id"]),
                                     headers={"User-Agent": "fanpages", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                if "text/html" in (r.headers.get("Content-Type") or ""):
                    raise StepError(DRIVE_BUSY.format(drive_refusal(c["id"]) or "it sent a web page"))
                if have and r.status != 206:
                    have = 0
                with part.open("ab" if have else "wb") as f:
                    while True:
                        buf = r.read(1 << 20)
                        if not buf:
                            break
                        f.write(buf)
            if part.stat().st_size == c["size"]:
                part.replace(dest)
                return dest
        except StepError:
            raise
        except Exception as e:
            log(f"sort: {c['path']}: download interrupted ({type(e).__name__}); retrying")
            time.sleep(5 * (attempt + 1))
    raise StepError(f"{c['path']}: download incomplete ({part.stat().st_size if part.exists() else 0} of {c['size']} bytes)")


HTTP_IN = ["-user_agent", "fanpages", "-rw_timeout", "60000000",       # reading a clip straight from Drive
           "-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "30"]


def probe(p: Path | str) -> dict:
    remote = str(p).startswith("http")
    r = subprocess.run([tools.find("ffprobe"), "-v", "error"] + (HTTP_IN[:4] if remote else []) +
                       ["-print_format", "json", "-show_format", "-show_streams", str(p)],
                       capture_output=True, text=True, timeout=300 if remote else 120)
    info = json.loads(r.stdout or "{}")
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise StepError(f"{'the Drive link' if remote else Path(p).name}: no video stream")
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        rot = int(sd.get("rotation", 0) or 0)
    w, h = v.get("width"), v.get("height")
    if abs(rot) in (90, 270):
        w, h = h, w
    fps = None
    if v.get("avg_frame_rate", "0/0") != "0/0":
        n, d = v["avg_frame_rate"].split("/")
        fps = round(int(n) / int(d), 2) if int(d) else None
    return {"duration": round(float(info.get("format", {}).get("duration") or 0), 2), "width": w, "height": h,
            "fps": fps, "codec": v.get("codec_name"), "hdr": v.get("color_transfer") in HDR_TRC, "audio": a is not None,
            "orientation": "vertical" if (h or 0) >= (w or 0) else "horizontal"}


# ── 2. proxy ─────────────────────────────────────────────────────────────────
def proxy(raw: Path, meta: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = (SDR_FROM_HDR + "," if meta["hdr"] else "") + \
        "scale='if(gt(iw,ih),-2,540)':'if(gt(iw,ih),540,-2)':flags=bicubic,fps=fps='min(source_fps,30)',format=yuv420p"
    tmp = out.with_suffix(".part.mp4")
    base = [tools.find("ffmpeg"), "-v", "error", "-y"]
    tail = ["-i", str(raw), "-vf", vf, "-c:v", "h264_videotoolbox" if config.IS_MAC else "libx264",
            "-b:v", "1200k", "-maxrate", "2000k", "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-movflags", "+faststart", str(tmp)]
    if not meta["audio"]:
        tail[tail.index("-c:a"):tail.index("-movflags")] = ["-an"]
    r = subprocess.run(base + (["-hwaccel", "videotoolbox"] if config.IS_MAC else []) + tail,
                       capture_output=True, text=True, **low_priority())
    if r.returncode:                                       # hardware decode can refuse some files: try software
        r = subprocess.run(base + tail, capture_output=True, text=True, **low_priority())
    if r.returncode:
        raise StepError(f"proxy failed: {r.stderr[-600:]}")
    got = probe(tmp)["duration"]
    if abs(got - meta["duration"]) > max(0.6, meta["duration"] * 0.02):
        raise StepError(f"proxy is {got:.1f} s but the clip is {meta['duration']:.1f} s")
    tmp.replace(out)


def from_drive(c: dict, meta: dict, out: Path, frames: Path) -> None:
    """For a clip bigger than the free disk: one pass straight from the Drive link, no raw file.
    Writes the proxy and `frames`, a copy at one frame a second with a 1080 short side that
    look() reads in place of the raw (so faculty are recognised as well as from the raw)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    pre = SDR_FROM_HDR + "," if meta["hdr"] else ""
    fc = (f"[0:v]{pre}split=2[a][b];"
          "[a]scale='if(gt(iw,ih),-2,540)':'if(gt(iw,ih),540,-2)':flags=bicubic,fps=fps='min(source_fps,30)',format=yuv420p[p];"
          "[b]fps=1,scale='if(gt(iw,ih),-2,1080)':'if(gt(iw,ih),1080,-2)':flags=bicubic,format=yuv420p[m]")
    tmp = out.with_suffix(".part.mp4")
    audio = ["-map", "0:a:0", "-c:a", "aac", "-b:a", "64k", "-ac", "1"] if meta["audio"] else ["-an"]
    tail = ["-i", DRIVE_DL.format(c["id"]), "-filter_complex", fc,
            "-map", "[p]", "-c:v", "h264_videotoolbox" if config.IS_MAC else "libx264", "-b:v", "1200k", "-maxrate", "2000k",
            *audio, "-movflags", "+faststart", str(tmp),
            "-map", "[m]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", str(frames)]
    err = ""
    for hw in ([True, False] if config.IS_MAC else [False]):     # hardware decode first; software if it refuses
        r = subprocess.run([tools.find("ffmpeg"), "-v", "error", "-y", *HTTP_IN] +
                           (["-hwaccel", "videotoolbox"] if hw else []) + tail,
                           capture_output=True, text=True, **low_priority())
        err = r.stderr[-600:]
        if r.returncode == 0 and tmp.exists() and frames.exists():
            break
    else:
        raise StepError(f"reading from Drive failed: {err}")
    for f, what in ((tmp, "proxy"), (frames, "frame copy")):
        got = probe(f)["duration"]
        if abs(got - meta["duration"]) > max(1.5, meta["duration"] * 0.02):
            raise StepError(f"{what} is {got:.1f} s but the clip is {meta['duration']:.1f} s (the Drive read was cut short)")
    tmp.replace(out)


# ── 3. look ──────────────────────────────────────────────────────────────────
class Eyes:
    """YuNet for faces, SFace for matching them against the people gallery."""

    def __init__(self):
        import cv2
        from .steps.cut import yunet_path
        self.cv2 = cv2
        self.yunet = str(yunet_path())
        m = config.MODELS / SFACE
        if not (m.exists() and m.stat().st_size > 1_000_000):
            tools.download(SFACE_URL, m, "face recognition model")
        self.rec = cv2.FaceRecognizerSF.create(str(m), "")
        self.gallery = self._gallery()

    def detect(self, img):
        h, w = img.shape[:2]
        det = getattr(self, "_det", {}).get((w, h))
        if det is None:
            det = self.cv2.FaceDetectorYN.create(self.yunet, "", (w, h), 0.7, 0.3, 200)
            self._det = {**getattr(self, "_det", {}), (w, h): det}
        _, f = det.detect(img)
        return [] if f is None else list(f)

    def _gallery(self) -> list[tuple[str, str, np.ndarray]]:
        from . import people
        data = read_json(people.OUT, {}) or {}
        try:
            root = people.kit_root(None)
        except StepError as e:
            log(f"sort: no people gallery ({e}); faces are counted but not named")
            return []
        out = []
        for p in data.get("people", []):
            if not p.get("face_match", True):
                continue
            for ph in p.get("photos", []):
                img = self.cv2.imread(str(root / ph["file"]))
                if img is None:
                    continue
                k = min(1.0, 1024 / max(img.shape[:2]))
                img = self.cv2.resize(img, (int(img.shape[1] * k), int(img.shape[0] * k)))
                fs = self.detect(img)
                if len(fs) != 1:
                    continue
                out.append((p["id"], p.get("caption_name", p["id"]), self.rec.feature(self.rec.alignCrop(img, fs[0])).copy()))
        log(f"sort: people gallery: {len({g[0] for g in out})} people, {len(out)} reference faces")
        return out

    def who(self, img, face) -> tuple[str, str, float] | None:
        if not self.gallery or face[2] < 40:                  # too small to tell who it is
            return None
        feat = self.rec.feature(self.rec.alignCrop(img, face))
        best = max(((pid, name, float(self.rec.match(feat, g, self.cv2.FaceRecognizerSF_FR_COSINE)))
                    for pid, name, g in self.gallery), key=lambda x: x[2])
        return best if best[2] >= MATCH else None


def _dims(display: tuple[int, int], short: int) -> tuple[int, int]:
    """Frame size with the short side `short`, keeping the clip's upright aspect."""
    w, h = display
    if h >= w:
        return short, int(round(short * h / w / 2)) * 2
    return int(round(short * w / h / 2)) * 2, short


def _frames(src: Path, size: tuple[int, int], hdr: bool = False, first_only: bool = False):
    """(t, BGR frame) once a second (or just the first frame), upright, at `size`.
    The raw file is decoded in hardware where possible."""
    w, h = size
    vf = (SDR_FROM_HDR + "," if hdr else "") + ("" if first_only else "fps=1,") + f"scale={w}:{h}"
    cmd = [tools.find("ffmpeg"), "-v", "error"] + (["-hwaccel", "videotoolbox"] if config.IS_MAC else []) + \
        ["-i", str(src), "-an", "-vf", vf] + (["-frames:v", "1"] if first_only else []) + \
        ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **low_priority())
    k, size = 0, w * h * 3
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield k + 0.5, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            k += 1
    finally:
        p.stdout.close()
        p.wait()


def look(src: Path, display: tuple[int, int], hdr: bool, eyes: Eyes, sheet: Path, short: int = 1080) -> dict:
    """Faces, who is on screen, and the contact sheet, from one frame a second of `src`
    (the raw file while it is here, 1080 wide, so faces on stage are big enough to recognise)."""
    from PIL import Image, ImageDraw, ImageFont
    frames, counts, sizes, seen = [], [], [], {}
    def stream():                                          # one frame at a time (4K clips are big)
        n = 0
        for t, img in _frames(src, _dims(display, short), hdr):
            n += 1
            yield t, img
        if not n:                                          # shorter than a second: use the first frame
            yield from ((0.0, img) for _, img in _frames(src, _dims(display, short), hdr, first_only=True))
    for t, img in stream():
        fs = eyes.detect(img)
        counts.append(len(fs))
        sizes.append(max([f[3] for f in fs], default=0) / img.shape[0])
        for f in sorted(fs, key=lambda f: -f[2])[:12]:          # the 12 biggest faces are enough to find faculty
            m = eyes.who(img, f)
            if m:
                pid, name, score = m
                s = seen.setdefault(pid, {"name": name, "seconds": 0, "best": 0.0, "first": t, "last": t})
                s["seconds"] += 1
                s["best"] = round(max(s["best"], score), 3)
                s["last"] = t
        small = img if img.shape[1] <= 270 else __import__("cv2").resize(img, (270, int(270 * img.shape[0] / img.shape[1])))
        frames.append((t, small))
    if not frames:
        raise StepError("no frames could be read from the proxy")
    # contact sheet: up to SHEET_FRAMES frames spread over the clip, timestamped
    pick = [frames[int(i)] for i in np.linspace(0, len(frames) - 1, min(SHEET_FRAMES, len(frames)))]
    tw = 240
    th = int(tw * pick[0][1].shape[0] / pick[0][1].shape[1])
    cols = 4
    rows = (len(pick) + cols - 1) // cols
    canvas = Image.new("RGB", (cols * tw, rows * (th + 22)), (16, 16, 16))
    d = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=16)
    for i, (t, img) in enumerate(pick):
        im = Image.fromarray(img[:, :, ::-1]).resize((tw, th))
        x, y = (i % cols) * tw, (i // cols) * (th + 22)
        canvas.paste(im, (x, y + 22))
        d.text((x + 4, y + 3), f"{t:.0f}s", fill=(255, 215, 0), font=font)
    sheet.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(sheet, quality=82)
    c = np.array(counts)
    return {"frames": len(frames), "faces_max": int(c.max()), "faces_mean": round(float(c.mean()), 2),
            "crowd_ratio": round(float((c >= 6).mean()), 3), "face_ratio": round(float((c >= 1).mean()), 3),
            "closeup_ratio": round(float((np.array(sizes) >= 0.18).mean()), 3),
            "people": {k: v for k, v in sorted(seen.items(), key=lambda kv: -kv[1]["seconds"]) if v["seconds"] >= 1}}


# ── 4. listen ────────────────────────────────────────────────────────────────
def listen(proxy_file: Path, meta: dict) -> dict:
    if not meta["audio"]:
        return {"audio": False}
    sr = 8000
    r = subprocess.run([tools.find("ffmpeg"), "-v", "error", "-i", str(proxy_file), "-vn", "-ac", "1", "-ar", str(sr),
                        "-f", "f32le", "-"], capture_output=True, **low_priority())
    x = np.frombuffer(r.stdout, np.float32)
    hop = sr // 2
    n = len(x) // hop
    if n == 0:
        return {"audio": True, "mean_db": None}
    db = 20 * np.log10(np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1)) + 1e-9)
    med = float(np.median(db))
    peaks, start = [], None
    for i, v in enumerate(db):                     # loud stretches: 8 dB over the clip's median for 1 s or more
        if v > med + 8 and start is None:
            start = i
        elif v <= med + 8 and start is not None:
            if i - start >= 2:
                peaks.append([round(start * 0.5, 1), round(i * 0.5, 1), round(float(db[start:i].max()), 1)])
            start = None
    if start is not None and n - start >= 2:
        peaks.append([round(start * 0.5, 1), round(n * 0.5, 1), round(float(db[start:].max()), 1)])
    return {"audio": True, "mean_db": round(float(db.mean()), 1), "median_db": round(med, 1),
            "p95_db": round(float(np.percentile(db, 95)), 1), "loud_moments": peaks[:12]}


# ── the run ──────────────────────────────────────────────────────────────────
def needs_raw(c: dict) -> bool:
    rec = read_json(_rec_path(c["id"]), {}) or {}
    return not ((rec.get("steps") or {}).get("proxy") and (LIB / "proxies" / f"{c['id']}.mp4").exists())


def process(c: dict, eyes: Eyes, raw: Path | None = None, from_drive_only: bool = False) -> dict:
    rec = read_json(_rec_path(c["id"]), {}) or {}
    rec.update({"id": c["id"], "link": c["link"], "path": c["path"], "size": c["size"]})
    steps = rec.setdefault("steps", {})
    prox = LIB / "proxies" / f"{c['id']}.mp4"
    sheet = LIB / "sheets" / f"{c['id']}.jpg"
    frames = LIB / "_raw" / f"{c['id']}.frames.mp4"           # only when read straight from Drive
    try:
        if not (steps.get("proxy") and prox.exists()):
            t0 = time.time()
            if raw is None and not from_drive_only:
                try:
                    raw = fetch(c)
                except StepError as e:
                    if "not enough disk" not in str(e):
                        raise
                    IN_USE.discard(LIB / "_raw" / f"{c['id']}{Path(c['path']).suffix.lower() or '.mov'}")
                    ensure_space(0.3)                          # the proxy and the frame copy
                    log(f"sort: {c['path']}: too big for the free disk, so reading it straight from Drive")
            if raw is None and from_drive_only:
                ensure_space(0.3)
            if raw:
                steps["fetch"] = now_iso()
                rec["download_s"] = round(time.time() - t0, 1)
                rec["probe"] = probe(raw)
                proxy(raw, rec["probe"], prox)
            else:
                try:
                    rec["probe"] = probe(DRIVE_DL.format(c["id"]))
                except StepError:
                    why = drive_refusal(c["id"])
                    if why:
                        raise StepError(DRIVE_BUSY.format(why)) from None
                    raise
                IN_USE.add(frames)
                from_drive(c, rec["probe"], prox, frames)
                steps["fetch"] = now_iso()
                rec["download_s"] = round(time.time() - t0, 1)
                rec["read_from_drive"] = True
            pm = probe(prox)                                  # the proxy is upright: trust its shape
            rec["probe"].update({"display": [pm["width"], pm["height"]], "orientation": pm["orientation"]})
            steps["proxy"] = now_iso()
            write_json(_rec_path(c["id"]), rec)
        if not (steps.get("look") and sheet.exists()):
            disp = tuple(rec["probe"].get("display") or (probe(prox)["width"], probe(prox)["height"]))
            if raw and raw.exists():
                rec["look"] = look(raw, disp, rec["probe"]["hdr"], eyes, sheet, 1080)
            elif frames.exists():                              # read from Drive: the 1080 frame copy (already SDR)
                rec["look"] = look(frames, disp, False, eyes, sheet, 1080)
            else:                                              # resumed after the raw was deleted
                rec["look"] = look(prox, disp, False, eyes, sheet, 540)
            steps["look"] = now_iso()
        if not steps.get("listen"):
            rec["listen"] = listen(prox, rec["probe"])
            steps["listen"] = now_iso()
        rec.pop("error", None)
        rec["proxy"] = str(prox.relative_to(LIB))
        rec["sheet"] = str(sheet.relative_to(LIB))
    except StepError as e:
        rec["error"] = str(e)[:500]
        if "not enough disk" in str(e):
            write_json(_rec_path(c["id"]), rec)
            raise
    except Exception as e:                             # one bad clip must not stop the run
        rec["error"] = f"{type(e).__name__}: {e}"[:500]
    finally:
        if raw:
            IN_USE.discard(raw)
            raw.unlink(missing_ok=True)                # Drive keeps the original
        IN_USE.discard(frames)
        frames.unlink(missing_ok=True)
        (LIB / "proxies" / f"{c['id']}.part.mp4").unlink(missing_ok=True)
    write_json(_rec_path(c["id"]), rec)
    return rec


def done(rec: dict) -> bool:
    s = rec.get("steps", {})
    return bool(s.get("proxy") and s.get("look") and s.get("listen")) and not rec.get("error")


def run(limit: int | None = None, retry_failed: bool = False, only: list[str] | None = None,
        from_drive: bool = False) -> dict:
    todo = []
    for c in clips():
        rec = read_json(_rec_path(c["id"]), {}) or {}
        if done(rec) or (rec.get("error") and not retry_failed and "not enough disk" not in rec["error"]):
            continue
        if only and not any(o == c["id"] or o.lower() in f"{c['link']}/{c['path']}".lower() for o in only):
            continue
        todo.append(c)
    todo.sort(key=lambda c: c["size"])                 # small clips first: the library fills up fast
    if limit:
        todo = todo[:limit]
    total_gb = sum(c["size"] for c in todo) / 1e9
    log(f"sort: {len(todo)} clips to do ({total_gb:.1f} GB to download), {free_gb():.1f} GB free")
    eyes = Eyes()
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(1)                       # downloads the next clip while this one is analysed
    prefetch = (lambda c: pool.submit(fetch, c) if not from_drive and needs_raw(c) else None)
    nxt = prefetch(todo[0]) if todo else None
    t0, got, n_ok, n_err = time.time(), 0, 0, 0
    for k, c in enumerate(todo):
        raw = None
        if nxt is not None:
            try:
                raw = nxt.result()
            except StepError as e:
                if "not enough disk" in str(e):                # process() reads it straight from Drive instead
                    IN_USE.discard(LIB / "_raw" / f"{c['id']}{Path(c['path']).suffix.lower() or '.mov'}")
                else:
                    log(f"sort: {c['path']}: background download failed ({str(e)[:120]}); retrying now")
            except Exception as e:
                log(f"sort: {c['path']}: background download failed ({type(e).__name__}); retrying now")
        following = todo[k + 1] if k + 1 < len(todo) else None
        nxt = prefetch(following) if following else None
        rec = process(c, eyes, raw, from_drive)
        got += c["size"]
        if rec.get("error"):
            n_err += 1
            log(f"sort: {c['path']} FAILED: {rec['error'][:200]}")
        else:
            n_ok += 1
        el = time.time() - t0
        eta = el / got * (total_gb * 1e9 - got) if got else 0
        ppl = ", ".join(v["name"] for v in (rec.get("look", {}).get("people") or {}).values())
        log(f"sort: {k + 1}/{len(todo)} {c['link']}/{c['path']} {rec.get('probe', {}).get('duration', '?')} s"
            f"{' · ' + ppl if ppl else ''} · {free_gb():.1f} GB free · ~{eta / 60:.0f} min left")
    pool.shutdown(wait=True)
    return {"done": n_ok, "failed": n_err, "minutes": round((time.time() - t0) / 60, 1)}


# ── labels (Claude looks at the contact sheets) ──────────────────────────────
SETTINGS = ["stage", "crowd", "barricade", "backstage", "venue", "outdoor_day", "indoor", "vehicle", "other"]
SHOT_TYPES = ["teacher_close", "teacher_medium", "stage_wide", "teacher_entry", "teacher_reaction", "felicitation",
              "teacher_in_crowd", "barricade_line", "selfie_moment", "gift_or_fan_art", "welcome",
              "crowd_wide", "crowd_medium", "audience_close_reaction", "crowd_peak", "crowd_dancing", "crowd_at_barricade",
              "phones_up", "phone_lights", "chant", "standing_ovation", "posters_banners", "front_row_guests",
              "venue_exterior", "venue_interior_wide", "led_wall_branding", "night_lights", "drone", "backstage",
              "backstage_talk_to_camera", "kota_city", "screen_slides", "setup_or_empty", "unusable"]
REEL_FIT = ["mahol_montage", "single_take", "fan_edit", "reaction_cutaway", "outro_aura", "establishing", "none"]


def _label_schema() -> dict:
    item = {"type": "object", "additionalProperties": False,
            "properties": {
                "id": {"type": "string"},
                "summary": {"type": "string"},
                "setting": {"type": "string", "enum": SETTINGS},
                "shot_types": {"type": "array", "items": {"type": "string", "enum": SHOT_TYPES}},
                "actions": {"type": "array", "items": {"type": "string"}},
                "people": {"type": "string", "enum": ["none", "one", "few", "crowd"]},
                "faculty_on_screen": {"type": "boolean"},
                "quality": {"type": "string", "enum": ["good", "ok", "bad"]},
                "usable": {"type": "boolean"},
                "filler_score": {"type": "integer"},
                "hero_score": {"type": "integer"},
                "best_moments": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                 "properties": {"from": {"type": "number"}, "to": {"type": "number"}, "why": {"type": "string"}},
                                 "required": ["from", "to", "why"]}},
                "reel_fit": {"type": "array", "items": {"type": "string", "enum": REEL_FIT}},
                "tags": {"type": "array", "items": {"type": "string"}}},
            "required": ["id", "summary", "setting", "shot_types", "actions", "people", "faculty_on_screen", "quality",
                         "usable", "filler_score", "hero_score", "best_moments", "reel_fit", "tags"]}
    return {"type": "object", "additionalProperties": False, "required": ["clips"],
            "properties": {"clips": {"type": "array", "items": item}}}


LABEL_PROMPT = """You are sorting raw phone footage from Arivihan's NEETGPT batch launch night in Kota (a huge outdoor
student event: LED wall, faculty on stage in green Arivihan polos, thousands of NEET students, faculty going to the
barricade for selfies), plus some behind-the-scenes clips from before the event. The footage will be cut into
Instagram reels for teacher fan pages: event-atmosphere ("mahol") montages, single long takes, fan edits of what a
teacher says, crowd-reaction cutaways, and black-and-white "aura" outros.

For each clip below, Read its contact sheet (the image path given; frames left to right, top to bottom, each with its
time in seconds) and label it. Use the measurements given (faces per second, the faculty recognised by face, loud
moments) as hints; trust what you see. Be concrete and short.

- summary: one line, what happens ("Ritu Ma'am on stage with the mic, TEAM BIOLOGY slide behind her").
- setting, shot_types (all that apply), actions (laughing, cheering, dancing, selfie, high_five, garlanding, …).
- people: none / one / few / crowd. faculty_on_screen: a faculty member (green polo / on stage / named) is visible.
- quality: good / ok / bad (blur, darkness, shake, obstruction). usable: worth keeping at all.
- filler_score 0-10: how useful as atmosphere/B-roll. hero_score 0-10: how strong as the centre of a reel.
- best_moments: up to 3 stretches worth cutting, in seconds from the clip start, with why.
- reel_fit: which reel types it suits. tags: free keywords (e.g. "led wall", "night", "selfie", "ritu maam").
Never describe a student in a mocking way. Return every clip id given.

Clips:
"""


def label(batch_size: int = 6, limit: int | None = None) -> dict:
    pending = []
    for c in clips():
        rec = read_json(_rec_path(c["id"]), {}) or {}
        if done(rec) and not rec.get("label") and (LIB / rec.get("sheet", "")).exists():
            pending.append(rec)
    if limit:
        pending = pending[:limit]
    log(f"sort labels: {len(pending)} clips to label, {batch_size} per call")
    exe = shutil.which(os.path.expanduser(config.get("claude_cli"))) or config.get("claude_cli")
    schema = json.dumps(_label_schema(), separators=(",", ":"))
    n = 0
    for i in range(0, len(pending), batch_size):
        batch = pending[i:i + batch_size]
        lines = []
        for r in batch:
            lk, ls = r.get("look", {}), r.get("listen", {})
            ppl = "; ".join(f"{v['name']} ({v['seconds']} s)" for v in (lk.get("people") or {}).values()) or "nobody recognised"
            lines.append(f"- id {r['id']} · sheet {LIB / r['sheet']} · {r['probe']['duration']} s · {r['probe']['orientation']}"
                         f" · faces per second avg {lk.get('faces_mean')} (max {lk.get('faces_max')}) · faculty recognised: {ppl}"
                         f" · loud moments (s): {ls.get('loud_moments') or 'none'}")
        cmd = [exe, "-p", "--model", config.get("llm_model"), "--effort", "medium", "--output-format", "json",
               "--json-schema", schema, "--tools", "Read", "--allowedTools", "Read", "--add-dir", str(LIB / "sheets"),
               "--strict-mcp-config", "--no-session-persistence"]
        r = subprocess.run(cmd, input=LABEL_PROMPT + "\n".join(lines), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900, cwd=str(LIB))
        try:
            out = json.loads(r.stdout)
            data = out.get("structured_output") or json.loads(out.get("result") or "{}")
            got = {x["id"]: x for x in data.get("clips", [])}
        except Exception:
            log(f"sort labels: a batch failed: {(r.stderr or r.stdout)[-300:]}")
            continue
        for rec in batch:
            if rec["id"] in got:
                rec["label"] = {**got[rec["id"]], "by": config.get("llm_model"), "at": now_iso()}
                write_json(_rec_path(rec["id"]), rec)
                n += 1
        log(f"sort labels: {n}/{len(pending)} labelled" + (f" (${out.get('total_cost_usd', 0):.3f} this call)" if out.get("total_cost_usd") else ""))
    return {"labelled": n, "pending": len(pending) - n}


# ── index, folders, page ─────────────────────────────────────────────────────
def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ._'-]+", "", s).strip().replace(" ", "_")[:60] or "x"


def index() -> list[dict]:
    recs = [r for r in (read_json(p, {}) for p in sorted((LIB / "clips").glob("*.json"))) if r and done(r)]
    recs.sort(key=lambda r: (-(r.get("label") or {}).get("hero_score", 0), -(r.get("label") or {}).get("filler_score", 0)))
    write_json(LIB / "index.json", {"updated": now_iso(), "clips": recs})
    for d in ("by_category", "by_person"):                     # rebuild the link folders
        shutil.rmtree(LIB / d, ignore_errors=True)
    for r in recs:
        lab = r.get("label") or {}
        name = f"{lab.get('hero_score', 0):02d}-{lab.get('filler_score', 0):02d}_{_slug(lab.get('summary') or r['path'])}_{r['id'][:6]}.mp4"
        cats = [lab["setting"]] if lab.get("setting") else ["unlabelled"]
        cats += [f"type_{t}" for t in lab.get("shot_types", [])[:3]]
        cats += [f"reel_{t}" for t in lab.get("reel_fit", []) if t != "none"]
        if lab and not lab.get("usable", True):
            cats = ["unusable"]
        for cat in cats:
            link = LIB / "by_category" / cat / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(LIB / r["proxy"], link.parent))
        for pid, v in ((r.get("look") or {}).get("people") or {}).items():
            if v["seconds"] >= 2 or v["best"] >= 0.55:
                link = LIB / "by_person" / _slug(v["name"]) / name
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(os.path.relpath(LIB / r["proxy"], link.parent))
    page(recs)
    return recs


LABELS_OUT = config.CONFIG / "footage" / "kota_labels.json"


def export(out: Path = LABELS_OUT) -> dict:
    """What the sort learned about every clip, small enough for git (no pictures, no audience faces):
    the clip's shape, the faculty recognised, the loud moments and Claude's label. Any machine
    with this file and Drive access can find shots without sorting again."""
    clips_out, by_set, by_fit, by_person = [], {}, {}, {}
    for c in clips():
        r = read_json(_rec_path(c["id"]), {}) or {}
        if not done(r):
            continue
        pr, lk, ls, lab = r.get("probe", {}), r.get("look", {}), r.get("listen", {}), r.get("label") or {}
        ppl = [{"name": v["name"], "seconds": v["seconds"], "first": v["first"], "last": v["last"], "best": v["best"]}
               for v in (lk.get("people") or {}).values() if v["seconds"] >= 2 or v["best"] >= 0.55]
        clips_out.append({
            "id": c["id"], "link": c["link"], "path": c["path"],
            "duration": pr.get("duration"), "orientation": pr.get("orientation"), "fps": pr.get("fps"), "hdr": pr.get("hdr"),
            "faces": {k: lk.get(k) for k in ("faces_max", "faces_mean", "crowd_ratio", "face_ratio", "closeup_ratio")},
            "faculty": ppl,
            "loud_moments": ls.get("loud_moments", []),
            "label": {k: v for k, v in lab.items() if k not in ("id", "by", "at")} or None,
        })
        by_set[lab.get("setting", "unlabelled")] = by_set.get(lab.get("setting", "unlabelled"), 0) + 1
        for f in lab.get("reel_fit", []):
            by_fit[f] = by_fit.get(f, 0) + 1
        for p in ppl:
            by_person[p["name"]] = by_person.get(p["name"], 0) + 1
    clips_out.sort(key=lambda x: (x["link"], x["path"]))
    data = {"updated": now_iso(), "about": "Labels for config/footage/kota_inventory.json, written by `fp sort --export`. "
            "Faculty names come from face recognition against config/people.json; other faces are never stored.",
            "clips_sorted": len(clips_out), "labelled": sum(1 for x in clips_out if x["label"]),
            "minutes": round(sum(x["duration"] or 0 for x in clips_out) / 60, 1),
            "by_setting": dict(sorted(by_set.items(), key=lambda kv: -kv[1])),
            "by_reel_fit": dict(sorted(by_fit.items(), key=lambda kv: -kv[1])),
            "clips_per_person": dict(sorted(by_person.items(), key=lambda kv: -kv[1])),
            "clips": clips_out}
    write_json(out, data)
    return data


def page(recs: list[dict]) -> Path:
    import html
    e = html.escape
    cards = []
    for r in recs:
        lab, lk = r.get("label") or {}, r.get("look") or {}
        ppl = ", ".join(v["name"] for v in (lk.get("people") or {}).values() if v["seconds"] >= 2 or v["best"] >= 0.55)
        tags = " ".join(lab.get("shot_types", []) + lab.get("reel_fit", []))
        moments = "; ".join(f"{m['from']:.0f}–{m['to']:.0f}s {m['why']}" for m in lab.get("best_moments", []))
        cards.append(f"""<article class="c" data-set="{e(lab.get('setting', 'unlabelled'))}" data-tags="{e(tags)}" data-ppl="{e(ppl)}"
 data-hero="{lab.get('hero_score', 0)}" data-fill="{lab.get('filler_score', 0)}" data-usable="{str(lab.get('usable', True)).lower()}">
<video preload="none" controls poster="{e(r['sheet'])}" src="{e(r['proxy'])}"></video>
<div class="b"><div class="t"><b>{e(lab.get('setting', 'unlabelled'))}</b><span>hero {lab.get('hero_score', '–')} · filler {lab.get('filler_score', '–')} · {r['probe']['duration']:.0f} s</span></div>
<p>{e(lab.get('summary', r['path']))}</p>{f'<p class="p">👤 {e(ppl)}</p>' if ppl else ''}
{f'<p class="m">✂ {e(moments)}</p>' if moments else ''}<p class="g">{e(tags)}</p>
<p class="f">{e(r['link'])}/{e(r['path'])} · {r['id']}</p></div></article>""")
    sets = sorted({(r.get("label") or {}).get("setting", "unlabelled") for r in recs})
    people_names = sorted({v["name"] for r in recs for v in ((r.get("look") or {}).get("people") or {}).values()
                           if v["seconds"] >= 2 or v["best"] >= 0.55})
    opts = lambda xs: "".join(f'<option value="{e(x)}">{e(x)}</option>' for x in xs)
    out = LIB / "library.html"
    out.write_text(PAGE.replace("{{n}}", str(len(recs))).replace("{{sets}}", opts(sets)).replace("{{people}}", opts(people_names))
                   .replace("{{fits}}", opts([f for f in REEL_FIT if f != "none"])).replace("{{cards}}", "".join(cards)),
                   encoding="utf-8")
    return out


def status() -> str:
    cs = clips()
    recs = [read_json(_rec_path(c["id"]), {}) or {} for c in cs]
    ok = sum(1 for r in recs if done(r))
    lab = sum(1 for r in recs if r.get("label"))
    err = [r for r in recs if r.get("error")]
    gb_left = sum(c["size"] for c, r in zip(cs, recs) if not done(r)) / 1e9
    lines = [f"{ok}/{len(cs)} clips sorted, {lab} labelled, {len(err)} failed · {gb_left:.1f} GB still to download · "
             f"{free_gb():.1f} GB free · library {_size(LIB) / 1e9:.2f} GB at {LIB}"]
    lines += [f"  failed: {r.get('path')}: {r['error'][:120]}" for r in err[:10]]
    return "\n".join(lines)


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kota footage library</title><style>
:root{--bg:#0B0D11;--s:#14171D;--l:#262B35;--fg:#E9ECF2;--m:#969EAD;--f:#626A79;--a:#7C6CFF;--w:#E6A33C;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 Inter,-apple-system,system-ui,sans-serif}
header{position:sticky;top:0;z-index:3;background:rgba(11,13,17,.96);border-bottom:1px solid var(--l);padding:12px 18px;display:flex;gap:10px;flex-wrap:wrap;align-items:center}
h1{font-size:18px;margin:0 12px 0 0}select,input{background:var(--s);color:var(--fg);border:1px solid var(--l);border-radius:8px;padding:5px 8px;font:inherit}
#n{color:var(--m);margin-left:auto}main{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px;padding:16px 18px 60px}
.c{background:var(--s);border:1px solid var(--l);border-radius:12px;overflow:hidden}video{width:100%;aspect-ratio:9/16;background:#000;display:block;object-fit:contain}
.b{padding:9px 11px;display:flex;flex-direction:column;gap:5px}.t{display:flex;justify-content:space-between;gap:6px;font-size:12px;color:var(--m)}
.t b{color:var(--fg);text-transform:uppercase;letter-spacing:.04em;font-size:11px}p{margin:0;font-size:13px}.p{color:#7CF0FF}.m{color:var(--w);font-size:12px}
.g{color:var(--f);font-size:11px}.f{color:var(--f);font-size:10.5px;font-family:ui-monospace,Menlo,monospace}
</style></head><body><header><h1>Kota footage library</h1>
<select id="set"><option value="">every setting</option>{{sets}}</select>
<select id="ppl"><option value="">anyone</option>{{people}}</select>
<select id="fit"><option value="">any reel type</option>{{fits}}</select>
<label>hero ≥ <input id="hero" type="number" min="0" max="10" value="0" style="width:56px"></label>
<label><input id="un" type="checkbox"> show unusable</label><span id="n">{{n}} clips</span></header>
<main id="g">{{cards}}</main><script>
const q=id=>document.getElementById(id);function f(){let n=0;document.querySelectorAll(".c").forEach(c=>{const ok=(!q("set").value||c.dataset.set===q("set").value)&&
(!q("ppl").value||c.dataset.ppl.includes(q("ppl").value))&&(!q("fit").value||c.dataset.tags.split(" ").includes(q("fit").value))&&
(+c.dataset.hero>=+q("hero").value)&&(q("un").checked||c.dataset.usable!=="false");c.style.display=ok?"":"none";n+=ok});q("n").textContent=n+" clips"}
["set","ppl","fit","hero","un"].forEach(i=>q(i).oninput=f);f();</script></body></html>"""
