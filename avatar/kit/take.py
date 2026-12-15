"""`av take <slug> <heygen.mp4>`: take the HeyGen video in and measure it before anything is edited.

  1. copies it to avatar/work/<slug>/take.mp4
  2. the picture: size, length, frame rate; how clean the green screen is; the box he stands in
  3. THE FACE: nine frames against the teacher's reference; the median must reach face_min (0.90)
  4. THE WORDS: whisper.cpp hears the take; the approved script is laid on those times (words.json),
     and the share of the script the take really says is the script match (0.70 or more)
Nothing is rendered if the face or the words fail: a wrong avatar, or a take that isn't the approved
script, stops here with the reason.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

from . import face as F
from . import key as K
from . import words as WD
from .common import KitError, character, face_python, ffprobe, log, read_json, write_json
from .render import grab

FACE_TIMES = (0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90)
GREEN_MIN = 0.85
MATCH_MIN = 0.70        # 0.80 failed right takes (whisper mishears Hinglish); the user chose 0.70, 15 Dec 2026


def ingest(rdir: Path, src: Path) -> dict:
    meta = read_json(rdir / "meta.json") or {}
    script = (rdir / "script.txt").read_text(encoding="utf-8").strip() if (rdir / "script.txt").exists() else ""
    if not script:
        raise KitError(f"{rdir / 'script.txt'} is empty: paste the approved script there first (exactly what he says)")
    ch = character(meta.get("teacher") or "")
    src = Path(src).expanduser()
    if not src.exists():
        raise KitError(f"no such file: {src}")
    dst = rdir / "take.mp4"
    if src.resolve() != dst.resolve():
        shutil.copyfile(src, dst)
    (rdir / "take_raw.mp4").unlink(missing_ok=True)      # a new take: the old one's untrimmed copy is stale
    info = ffprobe(dst)
    if not info["audio"]:
        raise KitError("the take has no sound")
    if not 8 <= info["duration"] <= 90:
        raise KitError(f"the take is {info['duration']:.0f} s long; an avatar reel's take is 15-60 s")
    log(f"take: {info['w']}x{info['h']}, {info['fps']:g} fps, {info['duration']:.1f} s")

    times = [round(info["duration"] * f, 2) for f in FACE_TIMES]
    frames = [grab(dst, t, info["w"], info["h"], fit="native") for t in times[::2]]
    screen = K.screen_report(frames)
    box = K.subject_box(frames)
    if not box:
        raise KitError("couldn't find him against the green: is this a green-screen take?")
    log(f"green screen: {screen['border_green'] * 100:.0f}% of the border is clean green (needs {GREEN_MIN * 100:.0f}%)")

    log(f"face: checking {len(times)} frames against {ch['display']}'s reference…")
    res = F.scores(dst, ch["face_reference_path"], times, python=face_python())
    fv = F.verdict(res, float(ch.get("face_min", 0.9)))
    boxes = [r["box"] for r in res.get("rows", []) if r.get("box") and r.get("score") is not None]
    if not boxes:
        raise KitError("no clear face found in the take")
    face_box = [float(np.median([b[i] for b in boxes])) for i in range(4)]
    log(f"face: median {fv.get('median')} over {fv.get('frames')} frames (needs {ch.get('face_min', 0.9)})"
        + ("" if fv["ok"] else "  ← NOT HIM"))

    log("words: listening to the take…")
    heard = WD.hear(dst, rdir)
    wj = WD.clock(script, heard)
    wj["heard"] = heard
    write_json(rdir / "words.json", wj)
    m = wj["match"]
    log(f"words: the take says {m['score'] * 100:.0f}% of the script (needs {MATCH_MIN * 100:.0f}%)"
        + (f"; maybe not said: {' | '.join(m['missing'])}" if m["missing"] else ""))

    take = {"file": "take.mp4", "w": info["w"], "h": info["h"], "fps": info["fps"], "duration": info["duration"],
            "box": box, "face": [round(v) for v in face_box], "screen": screen, "face_check": fv,
            "teacher": ch["id"], "source": str(src)}
    write_json(rdir / "take.json", take)
    # only now the silence before his first word and after his last goes (never a word): whisper hears the whole
    # take, as it did before, because cutting the lead-in first made it mishear the opening (15 Dec 2026: a take
    # that matched 96% fell to 71%). trim_take moves every time in words.json and take.json with the cut.
    from .trim import trim_take
    if trim_take(rdir):
        take, wj = read_json(rdir / "take.json"), read_json(rdir / "words.json")
    checks = take_checks(take, wj, ch)
    cj = read_json(rdir / "checks.json", {}) or {}
    cj["take"] = checks
    cj.pop("final", None)
    write_json(rdir / "checks.json", cj)
    return {"take": take, "checks": checks}


def take_checks(take: dict, wj: dict, ch: dict) -> list[dict]:
    fv, m = take["face_check"], wj["match"]
    need = float(ch.get("face_min", 0.9))
    return [
        {"name": "face", "label": f"Face: {ch['display']}", "value": f"{fv['median']:.2f}" if fv.get("median") is not None else "none",
         "need": f"{need:.2f}", "ok": bool(fv["ok"]), **({"why": fv["why"]} if fv.get("why") else {})},
        {"name": "green", "label": "Green screen", "value": f"{take['screen']['border_green'] * 100:.0f}%",
         "need": f"{GREEN_MIN * 100:.0f}%", "ok": take["screen"]["border_green"] >= GREEN_MIN},
        {"name": "words", "label": "Says the approved script", "value": f"{m['score'] * 100:.0f}%",
         "need": f"{MATCH_MIN * 100:.0f}%", "ok": m["score"] >= MATCH_MIN,
         **({"why": "maybe not said: " + " | ".join(m["missing"])} if m["missing"] else {})},
    ]
