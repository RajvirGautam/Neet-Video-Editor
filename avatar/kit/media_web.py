"""`av media <slug> <url>`: a picture or a short clip from the internet, for a card or a scene (the user's call,
11 Dec 2026: "images ya video internet se dhund sakte ho, par unhe verify bhi karna script ke according").

It downloads the file into the reel's assets/ folder, checks it is a real image or video of a usable size, makes
it ready for the render (a PNG, or a silent 1080-wide H.264 clip of at most 12 s) and saves stills of a clip, so
whoever picked it can LOOK at it. Every file is recorded in assets/sources.json with where it came from, its
licence and what it shows. `av check` fails a reel that uses a file from the internet without that record, or
whose record has no `shows` (the person or editor who looked at it and wrote what it shows, against the script).

Where to look: Wikimedia Commons (and other public-domain or CC sources: NASA, NIH, Openverse), and for moving
scenes the free stock-video sites Mixkit (Mixkit Free License) and Coverr (Coverr License; never "coverr-premium",
which is watermarked, nor "user-ai-generation" clips). `av find` searches them and makes a sheet to look at. Never
a watermarked stock picture, another coaching brand's material, an app's screen (the brand rule: only our own
recordings), a real person's face in close-up, or anything that makes a claim the script doesn't. Never generate
pictures or clips with HeyGen (the user's call, 15 Dec 2026): scenes come from the internet.
"""
from __future__ import annotations

import io
import re
import subprocess
import time
import urllib.request
from pathlib import Path

from .common import KitError, ffprobe, read_json, write_json

UA = "Mozilla/5.0 (compatible; ArivihanAvatarKit/1.0; educational reels)"
MAX_BYTES = 60 * 1024 * 1024
MIN_SIDE = 480


def _download(url: str) -> tuple[bytes, str]:
    if not re.match(r"^https://", url):
        raise KitError("give an https:// link to the file itself")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        kind = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise KitError("the file is over 60 MB; pick a smaller one")
    return data, kind


def _vertical_box(w: int, h: int, focus: float) -> tuple[int, int, int, int]:
    """The 9:16 box (x, y, cw, ch) inside a w x h picture, its centre at `focus` (0 = left edge, 1 = right edge)."""
    if w / h > 9 / 16:
        cw, ch = round(h * 9 / 16) // 2 * 2, h // 2 * 2
    else:
        cw, ch = w // 2 * 2, round(w * 16 / 9) // 2 * 2
    x = round(min(max(0.0, focus * w - cw / 2), w - cw))
    return x, (h - ch) // 2, cw, ch


def fetch(rdir: Path, url: str, name: str, shows: str = "", page: str = "", licence: str = "", start: float = 0.0,
          seconds: float = 8.0, vertical: bool = False, focus: float = 0.5) -> dict:
    """Download, check and record one file. Returns its sources.json entry.

    `vertical`: for a scene behind the teacher. The file is cut to 9:16 around `focus` (0 left .. 1 right), so the
    subject stays in the frame instead of the centre crop the render would make, and made 1080x1920."""
    name = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or f"web-{int(time.time())}"
    adir = rdir / "assets"
    adir.mkdir(parents=True, exist_ok=True)
    data, kind = _download(url)
    entry = {"name": name, "url": url, "page": page, "licence": licence, "shows": shows.strip(),
             "fetched": time.strftime("%Y-%m-%d %H:%M")}
    is_video = kind.startswith("video/") or re.search(r"\.(mp4|webm|mov|ogv|m4v)(\?|$)", url, re.I)
    if not is_video:
        from PIL import Image
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
        except Exception as e:                       # noqa: BLE001
            raise KitError(f"that link isn't a picture ({kind or 'unknown type'}): {e}")
        if min(im.size) < MIN_SIDE:
            raise KitError(f"the picture is only {im.size[0]}x{im.size[1]}; it would look soft on a phone (need {MIN_SIDE}px on the short side)")
        im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
        if vertical:
            x, y, cw, ch = _vertical_box(im.width, im.height, focus)
            im = im.crop((x, y, x + cw, y + ch)).convert("RGB").resize((1080, 1920), Image.LANCZOS)
            entry.update({"vertical": True, "focus": focus, "crop_px": [cw, ch]})
        out = adir / f"{name}.png"
        im.save(out)
        entry.update({"file": f"assets/{name}.png", "kind": "image", "size": list(im.size)})
    else:
        raw = adir / f"_{name}.download"
        raw.write_bytes(data)
        try:
            info = ffprobe(raw)
        except Exception as e:                       # noqa: BLE001
            raw.unlink(missing_ok=True)
            raise KitError(f"that link isn't a video ffmpeg can read: {e}")
        if min(info["w"], info["h"]) < 360:
            raw.unlink(missing_ok=True)
            raise KitError(f"the clip is only {info['w']}x{info['h']}; pick a sharper one")
        out = adir / f"{name}.mp4"
        seconds = max(1.0, min(12.0, seconds))
        if vertical:
            x, y, cw, ch = _vertical_box(info["w"], info["h"], focus)
            vf = f"crop={cw}:{ch}:{x}:{y},scale=1080:1920:flags=lanczos,fps=30"
            entry.update({"vertical": True, "focus": focus, "crop_px": [cw, ch]})
        else:
            # keep the long side up to 1920: a landscape clip made 1080 wide would be blurred when a scene crops it
            vf = "scale='if(gte(iw,ih),min(1920,iw),-2)':'if(gte(iw,ih),-2,min(1920,ih))',fps=30"
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, start):.2f}", "-i", str(raw), "-t", f"{seconds:.2f}",
                            "-an", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                            "-pix_fmt", "yuv420p", str(out)], capture_output=True, text=True)
        raw.unlink(missing_ok=True)
        if r.returncode or not out.exists():
            raise KitError("couldn't convert the clip: " + r.stderr[-300:])
        d = ffprobe(out)["duration"]
        stills = []
        for n, f in enumerate((0.15, 0.5, 0.85)):
            st = adir / f"{name}_still{n + 1}.jpg"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{d * f:.2f}", "-i", str(out), "-frames:v", "1",
                            "-vf", "scale=540:-2", str(st)], capture_output=True)
            if st.exists():
                stills.append(f"assets/{st.name}")
        entry.update({"file": f"assets/{name}.mp4", "kind": "video", "seconds": round(d, 2), "stills": stills})
    src = read_json(adir / "sources.json", []) or []
    src = [e for e in src if e.get("name") != name] + [entry]
    write_json(adir / "sources.json", src)
    return entry


def verify(rdir: Path, name: str, shows: str) -> dict:
    """Record what a fetched file shows, after looking at it."""
    adir = rdir / "assets"
    src = read_json(adir / "sources.json", []) or []
    for e in src:
        if e.get("name") == name:
            e["shows"] = shows.strip()
            write_json(adir / "sources.json", src)
            return e
    raise KitError(f"no fetched file named {name!r} in this reel")


def unverified(rdir: Path, plan: dict) -> list[str]:
    """Files under assets/ that the plan uses and that have no source record with `shows`."""
    src = {e.get("file"): e for e in (read_json(rdir / "assets" / "sources.json", []) or [])}
    used = []
    for c in plan.get("cards") or []:
        used += [c.get("image"), c.get("video")]
    for s in plan.get("scenes") or []:
        used += [s.get("image"), s.get("video")]
    bad = []
    for u in used:
        if not u or not str(u).replace("\\", "/").startswith("assets/"):
            continue
        e = src.get(str(u).replace("\\", "/"))
        if not e or not e.get("shows"):
            bad.append(str(u))
    return sorted(set(bad))
