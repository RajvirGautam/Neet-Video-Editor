"""`av check <slug>`: the checks a finished avatar reel must pass before `av deliver` sends it.

Each check prints its number and its pass mark. A failed check stops delivery; the only way past one is
`av deliver <slug> --waive <name>="<why>"`, and the reason travels with the reel to the dashboard.

  face      the presenter in the FINISHED video is the teacher (median of frames, 0.90), measured again
            after the cut-out, the zoom and the encode
  green     the take's green screen was clean enough to cut him out (from `av take`)
  words     the take says the approved script (from `av take`)
  format    1080 x 1920, 30 fps, H.264 video and AAC sound
  length    15-60 s (the brand guide asks for 15-45 s; longer than 45 passes with a note)
  size      48 MB or less (the dashboard's storage takes 50 MB a file)
  loudness  -14 LUFS (+/- 1.5) with true peaks at or under -1 dBTP
  captions  captions run through the voice
  end       it ends on the NEETGPT Batch logo (the brand pack: end every video on the logo)
  text      no emoji in the on-screen text (the brand pack's motion guide)
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import face as F
from .common import KitError, character, ffprobe, read_json, resolve, settings, write_json
from .plan import EMOJI


def loudness(video: Path) -> tuple[float, float]:
    r = subprocess.run(["ffmpeg", "-nostats", "-v", "info", "-i", str(video), "-af", "ebur128=peak=true",
                        "-f", "null", "-"], capture_output=True, text=True)
    s = r.stderr[r.stderr.rfind("Summary:"):]
    i = re.search(r"I:\s*(-?[\d.]+)\s*LUFS", s)
    p = re.search(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS", s)
    if not i:
        raise KitError("couldn't measure the loudness")
    return float(i.group(1)), (float(p.group(1)) if p and p.group(1) != "-inf" else -99.0)


def final(rdir: Path, slug: str) -> list[dict]:
    plan = read_json(rdir / "plan.json")
    take = read_json(rdir / "take.json")
    meta = read_json(rdir / "meta.json") or {}
    video = rdir / "out" / f"{slug}.mp4"
    if not (plan and take and video.exists()):
        raise KitError("render it first: `av render " + slug + "`")
    ch = character(meta.get("teacher") or take.get("teacher"))
    info = ffprobe(video)
    out = []

    # the face, in the finished video: the middles of the beats that show his face
    full = [b for b in plan["beats"] if b["layout"] == "full"]
    card = [b for b in plan["beats"] if b["layout"] == "card"]
    mid = lambda b: round(b["from"] + (b["to"] - b["from"]) * 0.5, 2)  # noqa: E731
    rows = []
    py = settings().get("face_python")
    if full:
        rows += F.scores(video, ch["face_reference_path"], [mid(b) for b in full][:7], 0.0, py).get("rows", [])
    if card:
        rows += F.scores(video, ch["face_reference_path"], [mid(b) for b in card][:4], 0.5, py).get("rows", [])
    fv = F.verdict({"rows": rows}, float(ch.get("face_min", 0.9)))
    out.append({"name": "face", "label": f"Face in the reel: {ch['display']}",
                "value": f"{fv['median']:.2f}" if fv.get("median") is not None else "none",
                "need": f"{float(ch.get('face_min', 0.9)):.2f}", "ok": bool(fv["ok"]), **({"why": fv["why"]} if fv.get("why") else {})})

    for c in (read_json(rdir / "checks.json", {}) or {}).get("take", []):
        if c["name"] in ("green", "words"):
            out.append(c)

    fmt_ok = info["w"] == 1080 and info["h"] == 1920 and abs(info["fps"] - 30) < 0.1 and info["vcodec"] == "h264" and info["acodec"] == "aac"
    out.append({"name": "format", "label": "Picture and sound", "value": f"{info['w']}x{info['h']} {info['fps']:g}fps {info['vcodec']}/{info['acodec']}",
                "need": "1080x1920 30fps h264/aac", "ok": fmt_ok})
    d = info["duration"]
    out.append({"name": "length", "label": "Length", "value": f"{d:.1f} s", "need": "15-60 s", "ok": 15 <= d <= 60,
                **({"why": "longer than the brand guide's 45 s"} if 45 < d <= 60 else {})})
    mb = info["bytes"] / 1e6
    out.append({"name": "size", "label": "File size", "value": f"{mb:.1f} MB", "need": "48 MB", "ok": mb <= 48})
    li, tp = loudness(video)
    out.append({"name": "loudness", "label": "Loudness", "value": f"{li:.1f} LUFS, peak {tp:.1f} dB",
                "need": "-14 ±1.5 LUFS, peak ≤ -1", "ok": abs(li + 14) <= 1.5 and tp <= -1.0})
    caps = plan.get("captions") or []
    covered = sum(c["to"] - c["from"] for c in caps)
    voice = max(0.1, float(plan["voice_end"]) - (caps[0]["from"] if caps else 0))
    out.append({"name": "captions", "label": "Captions", "value": f"{len(caps)} lines, {min(100, covered / voice * 100):.0f}% of the voice",
                "need": "70%", "ok": bool(caps) and covered / voice >= 0.7})
    last = plan["beats"][-1]
    logo = resolve((plan.get("end") or {}).get("logo", ""), rdir) if (plan.get("end") or {}).get("logo") else None
    out.append({"name": "end", "label": "Ends on the logo", "value": "yes" if last["layout"] == "end" and logo and logo.exists() else "no",
                "need": "yes", "ok": last["layout"] == "end" and bool(logo and logo.exists())})
    texts = [(plan.get("title") or {}).get("text", ""), (plan.get("end") or {}).get("cta", ""), (plan.get("end") or {}).get("offer", "")]
    texts += [w["w"] for c in caps for w in c["words"]]
    emo = [t for t in texts if t and EMOJI.search(t)]
    out.append({"name": "text", "label": "No emoji on screen", "value": "none" if not emo else ", ".join(emo[:3]),
                "need": "none", "ok": not emo})
    cj = read_json(rdir / "checks.json", {}) or {}
    cj["final"] = out
    write_json(rdir / "checks.json", cj)
    return out
