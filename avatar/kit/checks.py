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
  letters   every letter on screen draws: no empty boxes (Hindi words are drawn in the Hindi font)
  layout    (explainer) nothing covers anything: no card over a caption, another card or him; nothing cut off
  smooth    (explainer) no hard jump between two frames: transitions are dissolves and eased moves
  sources   (explainer) every picture or clip from the internet has its source and what it shows recorded

Then the GATES (docs/GATES.md, flow `marketing`, kind `avatar`) measure the finished file itself: it decodes
cleanly with its index at the front, no black or frozen stretch, no dead air, the face (sampled where the
plan puts him on screen), these checks all passed or waived, and the AI label. `av deliver` sends a reel
only with a passing gates report for its exact bytes; the face, format and AI label are never waived.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import face as F
from .common import KitError, character, face_python, ffprobe, missing_letters, read_json, resolve, write_json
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
    py = face_python()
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
    texts = drawn_texts(plan)
    emo = [t for t in texts if t and EMOJI.search(t)]
    out.append({"name": "text", "label": "No emoji on screen", "value": "none" if not emo else ", ".join(emo[:3]),
                "need": "none", "ok": not emo})
    boxes = sorted({c for t in texts for w in (t or "").split() for c in missing_letters(w)})
    out.append({"name": "letters", "label": "Every letter draws", "value": "yes" if not boxes else
                "empty boxes for " + " ".join(boxes[:12]), "need": "no empty boxes", "ok": not boxes})
    if plan.get("look") == "explainer":
        out += explainer_checks(rdir, plan, video)
    cj = read_json(rdir / "checks.json", {}) or {}
    cj["final"] = out
    write_json(rdir / "checks.json", cj)
    return out


def jumps(video: Path) -> list[tuple[float, float]]:
    """(time, size) of the biggest frame-to-frame changes: the mean difference of two neighbouring frames,
    0-255, measured small and grey."""
    import numpy as np
    w, h = 90, 160
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    prev, n, out = None, 0, []
    while True:
        b = p.stdout.read(w * h)
        if len(b) < w * h:
            break
        f = np.frombuffer(b, np.uint8).astype(np.int16)
        if prev is not None:
            out.append((round(n / 30, 2), float(np.abs(f - prev).mean())))
        prev, n = f, n + 1
    p.wait()
    return out


SMOOTH_MAX = 22.0          # a hard cut between two different pictures is 30-60; the softest dissolve step is under 6


def explainer_checks(rdir: Path, plan: dict, video: Path) -> list[dict]:
    from .explainer import Composer
    from .media_web import unverified
    out = []
    probs = Composer(rdir, plan, False).problems()
    out.append({"name": "layout", "label": "Nothing covers anything", "value": "clear" if not probs else
                "; ".join(f"{p['t']:.1f}s {p['a']} over {p['b']}" for p in probs[:3]), "need": "clear", "ok": not probs})
    js = jumps(video)
    big = max(js, key=lambda x: x[1]) if js else (0, 0)
    out.append({"name": "smooth", "label": "Smooth transitions", "value": f"largest jump {big[1]:.1f} at {big[0]:.1f}s",
                "need": f"under {SMOOTH_MAX:.0f}", "ok": big[1] < SMOOTH_MAX})
    bad = unverified(rdir, plan)
    out.append({"name": "sources", "label": "Internet pictures checked", "value": "all recorded" if not bad else
                "not checked: " + ", ".join(bad[:3]), "need": "source and what it shows", "ok": not bad})
    return out


def drawn_texts(plan: dict) -> list[str]:
    """Every piece of text the render draws: the hook, the end card's lines and the captions."""
    texts = [(plan.get("title") or {}).get("text", ""), (plan.get("end") or {}).get("cta", ""),
             (plan.get("end") or {}).get("offer", "")]
    if plan.get("look") == "explainer":                 # the explainer's cards draw text too
        from .explainer import card_texts
        texts += [x for c in plan.get("cards") or [] for x in card_texts(c)]
        texts.append((plan.get("topic") or {}).get("text") or "")
    return texts + [w["w"] for c in plan.get("captions") or [] for w in c["words"]]


def presenter_times(plan: dict, most: int = 16) -> list[list[float]]:
    """Where the plan puts the teacher on screen, for the face gate: [[t, below], ...]. In a "full" beat he fills
    the frame (any face counts); in a "card" beat he stands under the card (only a face below half height).
    Two samples in a beat of 2 s or more, one in a shorter one; at most `most`, spread over the reel."""
    pts = []
    for b in plan.get("beats") or []:
        below = {"full": 0.0, "card": 0.5}.get(b.get("layout"))
        if below is None:
            continue
        span = float(b["to"]) - float(b["from"])
        for f in ((0.3, 0.7) if span >= 2.0 else (0.5,)):
            pts.append([round(float(b["from"]) + span * f, 2), below])
    if len(pts) > most:
        pts = [pts[i * len(pts) // most] for i in range(most)]
    return pts


def run_gates(rdir: Path, slug: str, waive: dict[str, str] | None = None, quiet: bool = False) -> dict:
    """The marketing gates on the finished reel (docs/GATES.md). Writes out/<slug>.mp4.gates.json and returns the
    report; `waive` holds the reasons the person gave (`av deliver --waive`): a waived check counts for the
    producer gate, and a gate of the same name is waived only if the flow allows it (never the face)."""
    import gates
    plan = read_json(rdir / "plan.json")
    meta = read_json(rdir / "meta.json") or {}
    take = read_json(rdir / "take.json") or {}
    video = rdir / "out" / f"{slug}.mp4"
    final_checks = (read_json(rdir / "checks.json", {}) or {}).get("final")
    if not plan or not final_checks:
        raise KitError(f"run `av check {slug}` first")
    waive = {k: v for k, v in (waive or {}).items() if str(v).strip()}
    producer = [{**c, **({"waived": waive[c["name"]]} if not c["ok"] and c["name"] in waive else {})}
                for c in final_checks]
    return gates.run_flow("marketing", video, kind="avatar", teacher=meta.get("teacher") or take.get("teacher"),
                          presenter_times=presenter_times(plan), producer_checks=producer,
                          drawn_here=gates.needs_shaping(*drawn_texts(plan)), waive=waive, quiet=quiet)
