"""`av find <slug> "<query>" [--pictures]`: search free scenes on the internet and make a numbered sheet to LOOK at.

The user's call (15 Dec 2026): the background must show what the teacher is saying, like the reference reels, and
it comes from the internet, never from HeyGen. Clips come from Mixkit and Coverr (free licences, no watermark: the
"coverr-premium" clips carry one and AI-made "user-ai-generation" clips are skipped); pictures from Wikimedia
Commons and Openverse (only licences that allow commercial use). Nothing is downloaded here except small
previews: pick a number on the sheet, then fetch it with `av media … --vertical --focus …`, which records the
source and licence.
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw

from .common import KitError, write_json

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}
API_UA = {"User-Agent": "Mozilla/5.0 (compatible; ArivihanAvatarKit/1.0; educational reels)"}
TW, TH = 360, 236


def _get(url: str, headers=UA, timeout: int = 40) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
        return r.read()


def _clips(query: str, n: int) -> list[dict]:
    out: list[dict] = []
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
    pages = [("mixkit", f"https://mixkit.co/free-stock-video/{slug}/", "Mixkit Free License"),
             ("coverr", "https://coverr.co/s?" + urllib.parse.urlencode({"q": query}), "Coverr License")]
    for site, page, lic in pages:
        try:
            b = _get(page).decode("utf-8", "replace")
        except Exception:                                   # noqa: BLE001 (a site that refuses is skipped)
            continue
        seen = set()
        for m in re.finditer(r'https://(?:assets\.mixkit\.co/videos/(\d+)/\d+-360|cdn\.coverr\.co/videos/([a-z0-9-]+)/360p)\.mp4', b):
            base = m.group(1) or m.group(2)
            if base in seen or "premium" in base or "user-ai-generation" in base or base.startswith("coverr-temp"):
                continue
            seen.add(base)
            if site == "mixkit":
                big = f"https://assets.mixkit.co/videos/{base}/{base}-1080.mp4"
            else:
                big = f"https://cdn.coverr.co/videos/{base}/1080p.mp4"
            out.append({"kind": "clip", "site": site, "url": big, "small": m.group(0), "page": page, "licence": lic, "title": base})
            if sum(1 for o in out if o["site"] == site) >= n:
                break
    return out


def _pictures(query: str, n: int) -> list[dict]:
    out: list[dict] = []
    try:
        u = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode({
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrsearch": query + " filetype:bitmap",
            "gsrlimit": n, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 360})
        d = json.loads(_get(u, API_UA))
        for p in sorted((d.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0)):
            ii = (p.get("imageinfo") or [{}])[0]
            lic = ((ii.get("extmetadata") or {}).get("LicenseShortName") or {}).get("value", "")
            out.append({"kind": "image", "site": "commons", "url": ii.get("url"), "small": ii.get("thumburl"), "w": ii.get("width"),
                        "h": ii.get("height"), "page": ii.get("descriptionurl"), "licence": lic, "title": p["title"]})
    except Exception:                                       # noqa: BLE001
        pass
    try:
        u = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(
            {"q": query, "license_type": "commercial", "page_size": n, "mature": "false"})
        for r in json.loads(_get(u, API_UA)).get("results", []):
            out.append({"kind": "image", "site": "openverse", "url": r.get("url"), "small": r.get("thumbnail"), "w": r.get("width"),
                        "h": r.get("height"), "page": r.get("foreign_landing_url"), "title": r.get("title"),
                        "licence": f"CC {str(r.get('license', '')).upper()} {r.get('license_version', '')}".strip()})
    except Exception:                                       # noqa: BLE001
        pass
    return [o for o in out if o.get("url") and o.get("small") and (o.get("w") or 0) >= 900]


def _tile(it: dict) -> Image.Image:
    t = Image.new("RGB", (TW, TH), (25, 25, 25))
    try:
        if it["kind"] == "clip":
            pr = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height:format=duration", "-of", "json",
                                 it["small"]], capture_output=True, text=True, timeout=60)
            info = json.loads(pr.stdout or "{}")
            d = float((info.get("format") or {}).get("duration") or 4)
            it["seconds"] = round(d, 1)
            raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{d * 0.4:.2f}", "-i", it["small"], "-frames:v", "1",
                                  "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=90).stdout
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            it["w"], it["h"] = (1920, 1080) if im.width > im.height else (1080, 1920)
        else:
            im = Image.open(io.BytesIO(_get(it["small"], API_UA))).convert("RGB")
        im.thumbnail((TW, TH - 24))
        t.paste(im, ((TW - im.width) // 2, 0))
    except Exception:                                       # noqa: BLE001
        it["broken"] = True
    lab = f"{it['i']}  {it['site']}  " + (f"{it.get('seconds')}s" if it["kind"] == "clip" else f"{it.get('w')}x{it.get('h')}")
    ImageDraw.Draw(t).text((6, TH - 20), lab, fill=(255, 230, 0))
    return t


def find(rdir: Path, query: str, video: bool = True, n: int = 15) -> dict:
    items = _clips(query, n) if video else _pictures(query, n)
    if not items:
        raise KitError(f"nothing found for {query!r}" + (" (try --pictures, or one plain word like 'bus' or 'traffic')" if video else ""))
    for i, it in enumerate(items):
        it["i"] = i
    with ThreadPoolExecutor(6) as ex:
        tiles = list(ex.map(_tile, items))
    keep = [(it, t) for it, t in zip(items, tiles) if not it.get("broken")]
    cols = 5
    rows = max(1, (len(keep) + cols - 1) // cols)
    sheet = Image.new("RGB", (cols * TW, rows * TH))
    for k, (_, t) in enumerate(keep):
        sheet.paste(t, ((k % cols) * TW, (k // cols) * TH))
    sdir = rdir / "assets" / "_find"
    sdir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")[:40] + ("" if video else "-pictures")
    path = sdir / f"{name}.jpg"
    sheet.save(path, quality=82)
    found = [it for it, _ in keep]
    write_json(sdir / f"{name}.json", found)
    return {"sheet": str(path), "items": found}
