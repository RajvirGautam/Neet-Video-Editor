"""The gates. Each takes (ctx, spec) and returns {"result": pass|fail|skip, "value", "need", "why", "fix"}.

A gate raises CantCheck when this machine can't measure what it must (the runner turns that into a FAIL:
an unchecked gate is how a bad video ships). Pass marks come from the flow config, never from here.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import media
from .core import ROOT

LABELS = {
    "machine": "This machine can check it", "integrity": "File plays end to end", "format": "Picture and sound",
    "length": "Length", "size": "File size", "loudness": "Loudness", "black": "No black gaps",
    "freeze": "No frozen picture", "silence": "No dead air", "face": "Presenter is the teacher",
    "hook": "Opens on moving footage", "answer_page": "Ends on the answer page", "producer": "Maker's own checks",
    "ai_label": "AI label for YouTube",
}


class CantCheck(Exception):
    def __init__(self, msg: str, fix: str = ""):
        super().__init__(msg)
        self.fix = fix


def ok(value="", need="", **kw) -> dict:
    return {"result": "pass", "value": value, "need": need, **kw}


def bad(value="", need="", why="", fix="") -> dict:
    return {"result": "fail", "value": value, "need": need, "why": why, "fix": fix}


def skip(why: str) -> dict:
    return {"result": "skip", "why": why}


def _probe(ctx) -> dict:
    return ctx.once("probe", lambda: media.probe(ctx.video))


def _an(ctx) -> dict:
    return ctx.once("analysis", lambda: media.analyse(ctx.video))


def _spans(xs, limit=4) -> str:
    return ", ".join(f"{a:.1f}–{b:.1f} s" for a, b in xs[:limit]) + (f" (+{len(xs) - limit} more)" if len(xs) > limit else "")


# ── the face checker's own Python (torch + facenet-pytorch live in .venv-face, never in .venv) ──────────────
def face_python() -> str | None:
    """A Python that has torch and facenet-pytorch, or None. Order: settings face_python, avatar settings,
    the repo's .venv-face, the main checkout's .venv-face (for a git worktree), this Python."""
    cands = []
    try:
        from fanpages import config
        cands.append(config.get("face_python") or "")
    except Exception:                                    # noqa: BLE001
        pass
    try:
        av = json.loads((ROOT / "avatar" / "settings.local.json").read_text(encoding="utf-8"))
        cands.append(av.get("face_python") or "")
    except (OSError, ValueError):
        pass
    exe = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    cands.append(str(ROOT / ".venv-face" / exe))
    try:                                                 # a worktree shares the main checkout's environments
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True, timeout=10).stdout.strip()
        if common:
            cands.append(str(Path(common).parent / ".venv-face" / exe))
    except Exception:                                    # noqa: BLE001
        pass
    for c in cands:
        if c and Path(c).exists() and _has_face(c):
            return c
    return None


_FACE_OK: dict = {}


def _has_face(py: str) -> bool:
    if py not in _FACE_OK:
        try:
            r = subprocess.run([py, "-c", "import torch, facenet_pytorch"], capture_output=True, timeout=180)
            _FACE_OK[py] = r.returncode == 0
        except Exception:                                # noqa: BLE001
            _FACE_OK[py] = False
    return _FACE_OK[py]


FACE_FIX = "run setup-face.bat (Windows) or ./setup-face.sh: it puts the face checker in its own .venv-face"


def _flow_needs_faces(ctx) -> bool:
    for g in ctx.flow["gates"]:
        if g["gate"] == "face" and (not g.get("kinds") or ctx.kind in g["kinds"]):
            return True
    return False


# ── machine ───────────────────────────────────────────────────────────────────
def gate_machine(ctx, spec) -> dict:
    probs, fixes, seen = [], [], []
    ff, fp = media._tools()
    for name, exe in (("ffmpeg", ff), ("ffprobe", fp)):
        try:
            subprocess.run([exe, "-version"], capture_output=True, timeout=30, check=True)
            seen.append(name)
        except Exception:                                # noqa: BLE001
            probs.append(f"{name} not found")
            fixes.append("run setup.bat (Windows) or ./setup.sh")
    if _flow_needs_faces(ctx):
        if face_python():
            seen.append("face checker")
        else:
            probs.append("no face checker (torch + facenet-pytorch)")
            fixes.append(FACE_FIX)
    if spec.get("raqm") and ctx.facts.get("drawn_here", True):
        try:
            from PIL import features
            if features.check("raqm"):
                seen.append("Hindi shaping")
            else:
                probs.append("Pillow has no raqm: Hindi text drawn here comes out with its vowel signs in the wrong place")
                fixes.append("Windows: put FriBiDi's fribidi-0.dll on PATH (python -m gates doctor says how)")
        except Exception as e:                           # noqa: BLE001
            probs.append(f"can't test Pillow's shaping: {e}")
    need_gb = float(spec.get("min_free_gb", 2))
    where = ctx.video.parent if ctx.video.parent.exists() else ROOT
    free = shutil.disk_usage(where).free / 1e9
    if free < need_gb:
        probs.append(f"{free:.1f} GB free on the video's disk")
        fixes.append(f"free at least {need_gb:.0f} GB")
    else:
        seen.append(f"{free:.0f} GB free")
    if probs:
        return bad("; ".join(probs), "ffmpeg, the face checker, Hindi shaping and disk room", fix="; ".join(dict.fromkeys(fixes)))
    return ok(", ".join(seen))


# ── the file ──────────────────────────────────────────────────────────────────
def gate_integrity(ctx, spec) -> dict:
    p = _probe(ctx)
    probs, fix = [], []
    if p["n_video"] != 1 or p["n_audio"] != 1:
        probs.append(f"{p['n_video']} video and {p['n_audio']} audio streams")
        fix.append("export one video and one audio track")
    if not p["duration"]:
        probs.append("no duration")
    if p.get("v_duration") and p.get("a_duration"):
        drift = abs(p["v_duration"] - p["a_duration"])
        if drift > float(spec.get("av_drift_s", 0.3)):
            probs.append(f"picture {p['v_duration']:.2f} s but sound {p['a_duration']:.2f} s")
            fix.append("re-export so picture and sound end together")
    boxes = media.box_order(ctx.video)
    if not boxes or "moov" not in boxes:
        probs.append("not a complete MP4 (no index)")
        fix.append("export again; the file may be cut short")
    elif spec.get("faststart") and "mdat" in boxes and boxes.index("moov") > boxes.index("mdat"):
        probs.append("the MP4's index is at the end, so the dashboard can't start playing it until it's all downloaded")
        fix.append("export with 'fast start' (ffmpeg -movflags +faststart)")
    an = _an(ctx)
    if an["n_errors"]:
        probs.append(f"{an['n_errors']} decoding error(s): {an['errors'][0][:120]}")
        fix.append("the file is damaged: export it again")
    if probs:
        return bad("; ".join(probs), "decodes cleanly, 1 video + 1 audio, ends together, index first", fix="; ".join(dict.fromkeys(fix)))
    return ok(f"decoded {p['duration']:.1f} s cleanly", "decodes cleanly")


def gate_format(ctx, spec) -> dict:
    p = _probe(ctx)
    W, H, fps = int(spec["width"]), int(spec["height"]), float(spec["fps"])
    rates = [int(x) for x in spec.get("sample_rates", [48000])]
    need = f"{W}x{H} {fps:g}fps {spec['vcodec']}/{spec['acodec']} {'/'.join(f'{r // 1000:g}' if r % 1000 == 0 else f'{r / 1000:g}' for r in rates)}kHz"
    value = (f"{p['w']}x{p['h']} {p['fps'] or 0:.3g}fps {p['vcodec']}/{p['acodec'] or 'none'} "
             f"{p['sample_rate'] / 1000:g}kHz")
    probs = []
    if (p["w"], p["h"]) != (W, H):
        probs.append(f"{p['w']}x{p['h']}, not {W}x{H}" + (" (landscape)" if p["w"] > p["h"] else ""))
    sar = p["sar"] if p["sar"] not in ("0:1", "N/A") else "1:1"
    if sar != "1:1":
        probs.append(f"pixels aren't square (SAR {sar}): the picture is stretched on a phone")
    if p["rotation"]:
        probs.append(f"a {p['rotation']}° rotation flag: players turn it")
    if not p["fps"] or abs(p["fps"] - fps) > 0.05:
        probs.append(f"{p['fps'] or 0:.3g} fps")
    elif p["avg_fps"] and abs(p["avg_fps"] - fps) > 0.5:
        probs.append(f"variable frame rate (average {p['avg_fps']:.2f} fps)")
    if p["vcodec"] != spec["vcodec"]:
        probs.append(f"video is {p['vcodec']}")
    if p["pix_fmt"] not in spec.get("pix_fmt", ["yuv420p"]):
        probs.append(f"pixel format {p['pix_fmt']} (browsers and phones need yuv420p)")
    if p["acodec"] != spec["acodec"]:
        probs.append(f"sound is {p['acodec'] or 'missing'}")
    if p["sample_rate"] and p["sample_rate"] not in rates:
        probs.append(f"sound at {p['sample_rate']} Hz")
    if probs:
        return bad(value, need, why="; ".join(probs), fix=f"export as {need}, square pixels, no rotation")
    return ok(value, need)


def gate_length(ctx, spec) -> dict:
    d = _probe(ctx)["duration"] or 0
    lo, hi = ctx.by_kind(spec["by_kind"], [8, 180])
    need = f"{lo:g}–{hi:g} s"
    if d > hi:
        return bad(f"{d:.1f} s", need, why=spec.get("why_max", ""),
                   fix="split it into parts" if ctx.flow["flow"] == "pyq" else f"cut it to {hi:g} s or less")
    if d < lo:
        return bad(f"{d:.1f} s", need, why="too short to stand as a reel", fix=f"make it at least {lo:g} s")
    note = spec.get("why_" + ctx.kind, "") if ctx.kind == "avatar" and d > 45 else ""
    return ok(f"{d:.1f} s", need, **({"note": note} if note else {}))


def gate_size(ctx, spec) -> dict:
    mb = ctx.video.stat().st_size / 1e6
    lim = float(spec["max_mb"])
    if mb > lim:
        d = _probe(ctx)["duration"] or 1
        kbps = int(lim * 8000 / d * 0.95) - 192
        return bad(f"{mb:.1f} MB", f"≤ {lim:g} MB", why=spec.get("why", ""),
                   fix=f"export at about {max(kbps, 500)} kbit/s video (192 kbit/s sound) to fit")
    return ok(f"{mb:.1f} MB", f"≤ {lim:g} MB")


def gate_loudness(ctx, spec) -> dict:
    an = _an(ctx)
    tgt, tol, pk = float(spec["target"]), float(spec["tolerance"]), float(spec["max_peak"])
    need = f"{tgt:g} ± {tol:g} LUFS, peak ≤ {pk:g} dBTP"
    if an["lufs"] is None:
        return bad("not measurable", need, why="no sound to measure", fix="the video needs its sound track")
    value = f"{an['lufs']:.1f} LUFS, peak {an['true_peak'] if an['true_peak'] is not None else '-inf'} dBTP"
    probs, fix = [], []
    if abs(an["lufs"] - tgt) > tol:
        diff = tgt - an["lufs"]
        probs.append("too quiet" if diff > 0 else "too loud")
        fix.append(f"{'raise' if diff > 0 else 'lower'} the mix by about {abs(diff):.0f} dB")
    if an["true_peak"] is not None and an["true_peak"] > pk:
        probs.append("peaks clip on phone speakers")
        fix.append(f"limit true peaks to {pk:g} dBTP")
    if probs:
        return bad(value, need, why="; ".join(probs), fix=" and ".join(fix) + ", then render again")
    return ok(value, need)


def gate_black(ctx, spec) -> dict:
    an = _an(ctx)
    lim = float(spec["max_s"])
    long_ = [[a, b] for a, b in an["black"] if b - a > lim]
    if long_:
        return bad(f"black at {_spans(long_)}", f"none over {lim:g} s", why="a black gap reads as a broken video",
                   fix="fill the gap or cut it out")
    return ok("none" if not an["black"] else f"only short dips ({len(an['black'])})", f"none over {lim:g} s")


def _tail_cut(ctx, spec, spans) -> list[list[float]]:
    """The spans that count: a span running into the end is allowed for its last `tail_s` seconds."""
    end = _an(ctx)["end"] or (_probe(ctx)["duration"] or 0)
    tail = float(ctx.by_kind(spec.get("tail_s", {}), 1.0) or 0)
    out = []
    for a, b in spans:
        if b >= end - 0.15:                              # runs to the end: the allowed hold
            b = min(b, end - tail)
            if b <= a:
                continue
        out.append([a, b])
    return out


def gate_freeze(ctx, spec) -> dict:
    an = _an(ctx)
    lim = float(spec["max_s"])
    long_ = [[a, b] for a, b in _tail_cut(ctx, spec, an["freezes"]) if b - a > lim]
    tail = float(ctx.by_kind(spec.get("tail_s", {}), 1.0) or 0)
    need = f"none over {lim:g} s" + (f" (a {tail:g} s hold at the end is allowed)" if tail >= 2 else "")
    if long_:
        return bad(f"frozen at {_spans(long_)}", need, why="the picture stops while the video runs",
                   fix="check the render at those times; a stuck clip or a missing shot freezes the picture")
    return ok("none", need)


def gate_silence(ctx, spec) -> dict:
    an = _an(ctx)
    lim = float(spec["max_s"])
    long_ = [[a, b] for a, b in _tail_cut(ctx, spec, an["silences"]) if b - a > lim]
    need = f"no silence over {lim:g} s"
    if long_:
        return bad(f"silent at {_spans(long_)}", need, why="dead air: the viewer thinks the sound broke",
                   fix="close the gap or put sound under it")
    return ok("none", need)


# ── what the video shows ──────────────────────────────────────────────────────
def gate_hook(ctx, spec) -> dict:
    an = _an(ctx)
    first, lim = float(spec["first_s"]), float(spec["max_still_s"])
    still = max([min(b, first) - max(a, 0) for a, b in an["freezes"] if a < first] or [0])
    need = f"moving in the first {first:g} s (still ≤ {lim:g} s)"
    if still > lim:
        return bad(f"still for {still:.1f} s at the start", need,
                   why="a PYQ reel opens on moving footage, never a still title", fix="open on the Veo hook clip")
    return ok("moving" if still == 0 else f"still {still:.1f} s", need)


def _hold(ctx) -> list[float] | None:
    """The still stretch that runs into the end (the answer page), or None."""
    an = _an(ctx)
    end = an["end"]
    tails = [[a, b] for a, b in an["freezes"] if b >= end - 0.15]
    return tails[-1] if tails else None


def gate_answer_page(ctx, spec) -> dict:
    if not ctx.last:
        return skip(f"part {ctx.part} of {ctx.parts}: only the last part ends on the answer page")
    need = f"a still, paper-white page held ≥ {float(spec['min_hold_s']):g} s at the end"
    h = _hold(ctx)
    end = _an(ctx)["end"]
    held = (end - h[0]) if h else 0.0
    if held < float(spec["min_hold_s"]):
        return bad(f"held {held:.1f} s" if h else "the end isn't a still page", need,
                   why="every PYQ reel ends on the answer page, held 7 s", fix="append the answer page (PYQ kit: tools/deliver.py does it)")
    times = [h[0] + 0.5, (h[0] + end) / 2, end - 0.4]
    stats = [media.paper_stats(img) for img in (media.frame(ctx.video, t) for t in times) if img is not None]
    if not stats:
        raise CantCheck("couldn't read the last frames")
    bright = min(s["bright"] for s in stats)
    sat = max(s["saturation"] for s in stats)
    value = f"held {held:.1f} s, {bright * 100:.0f}% paper-white"
    if bright < float(spec["min_bright"]) or sat > float(spec["max_saturation"]):
        return bad(value, need, why="the last frame doesn't look like the answer sheet (ruled paper, handwriting)",
                   fix="end on the in-house answer page from the sheet's column AK, not a title or the presenter")
    faces = ctx._cache.get("faces")
    if faces and faces[0]:
        tail_rows = [r for r in faces[1].get("rows", []) if r["t"] >= h[0] and r.get("score") is not None]
        if tail_rows:
            return bad(value + ", but a face is on it", need, why="the presenter is still on screen over the page",
                       fix="the page covers the whole frame for its last 7 s")
    return ok(value, need)


def _profile(ctx) -> tuple[dict, Path]:
    """The face to match: an avatar teacher (avatar/characters) or a PYQ presenter (config/gates/presenters)."""
    if ctx.flow["flow"] == "pyq":
        pid = ctx.facts.get("presenter") or "ritesh"
        folder = ROOT / "config" / "gates" / "presenters"
    else:
        pid = ctx.facts.get("teacher") or ""
        folder = ROOT / "avatar" / "characters"
    f = folder / f"{pid}.json"
    if not pid or not f.exists():
        have = ", ".join(sorted(x.stem for x in folder.glob("*.json"))) or "none"
        raise LookupError(f"no face profile for {pid or '(no teacher given)'} (have: {have})")
    prof = json.loads(f.read_text(encoding="utf-8"))
    ref = folder / prof["face_reference"]
    if not ref.exists():
        raise LookupError(f"the reference photo {ref.name} is missing")
    return prof, ref


def gate_face(ctx, spec) -> dict:
    try:
        prof, ref = _profile(ctx)
    except LookupError as e:
        return bad("no reference", "the teacher's face profile", why=str(e), fix="pass the right teacher/presenter")
    fmin = float(spec.get("min", prof.get("face_min", 0.9)))
    other = float(spec.get("other_below", 0.5))
    need_n = int(spec.get("min_frames", 4))
    need = f"median ≥ {fmin:.2f} ({prof.get('display', '')})"
    py = face_python()
    if not py:
        raise CantCheck("no face checker (torch + facenet-pytorch)", FACE_FIX)
    pts = ctx.facts.get("presenter_times")
    if pts:
        times, belows = [float(t) for t, _ in pts], [float(b) for _, b in pts]
    else:
        end = _an(ctx)["end"]
        h = _hold(ctx) if ctx.flow["flow"] == "pyq" and ctx.last else None
        stop = (h[0] - 0.3) if h and end - h[0] >= 3 else end - 0.5
        n = int(spec.get("samples", 15))
        times = [round(0.5 + (stop - 0.5) * (i + 0.5) / n, 2) for i in range(n)] if stop > 1 else []
        if h:
            times.append(round((h[0] + end) / 2, 2))        # the answer page: the face must NOT be there
        belows = [0.0] * len(times)
    if not times:
        return bad("too short to sample", need, why="no stretch to sample the presenter in")
    rows: list[dict] = []
    from avatar.kit import face as F                       # the same model and calibration as the avatar kit
    for below in sorted(set(belows)):
        ts = [t for t, b in zip(times, belows) if b == below]
        res = F.scores(ctx.video, ref, ts, below, py)
        if res.get("error"):
            raise CantCheck(res["error"])
        rows += res.get("rows", [])
    ctx._cache["faces"] = (True, {"rows": rows})
    h = _hold(ctx) if ctx.flow["flow"] == "pyq" and ctx.last and not pts else None
    body = [r for r in rows if not (h and r["t"] >= h[0])]
    seen = [r["score"] for r in body if r.get("score") is not None]
    him = sorted(s for s in seen if s >= other)
    others = [s for s in seen if s < other]
    if len(him) < need_n:
        why = (f"only {len(him)} of {len(body)} sampled frames show someone who could be {prof.get('display', 'the teacher')}"
               + (f"; {len(others)} show other people (best {max(others):.2f})" if others else ""))
        return bad(f"{len(him)} frames", need, why=why,
                   fix="check it's the right presenter's HeyGen avatar" if others else "the presenter must be on screen")
    import statistics
    med = statistics.median(him)
    value = f"median {med:.2f} over {len(him)} frames (low {him[0]:.2f})" + (f"; {len(others)} cutaway faces left out" if others else "")
    if med < fmin:
        return bad(value, need, why="a look-alike or the wrong avatar: the real presenter scores 0.92 or more",
                   fix="use the presenter's own HeyGen avatar; never lower the pass mark")
    return ok(value, need)


# ── what the maker and the platform need ──────────────────────────────────────
def gate_producer(ctx, spec) -> dict:
    pc = ctx.facts.get("producer_checks")
    if pc is None:
        return bad("not given", "every check passed or waived", why="the maker's checks weren't passed to the gates",
                   fix="run the maker's own checks first (av check / the render's nine checks)")
    failed = [c for c in pc if not c.get("ok") and not c.get("waived")]
    waived = [c for c in pc if not c.get("ok") and c.get("waived")]
    value = f"{len(pc) - len(failed) - len(waived)} of {len(pc)} passed" + (f", {len(waived)} waived" if waived else "")
    if failed:
        names = "; ".join(f"{c.get('label') or c.get('name')}" + (f" {c['value']}" if c.get("value") not in (None, "") else "")
                          for c in failed)
        return bad(value, "every check passed or waived", why=names, fix="fix those checks, then render again")
    return ok(value, "every check passed or waived")


def gate_ai_label(ctx, spec) -> dict:
    """The video is an AI avatar: the report marks it synthetic, and this checks that the YouTube uploader in this
    repo really sets "altered or synthetic content" for this kind (a regression there would ship it unlabelled)."""
    src = ROOT / "supabase" / "functions" / "uploads" / "index.ts"
    need = "YouTube's 'altered or synthetic content' label set on upload"
    try:
        code = src.read_text(encoding="utf-8")
    except OSError:
        raise CantCheck("the uploader's code isn't in this copy of the repo")
    line = next((ln for ln in code.splitlines() if "containsSyntheticMedia" in ln and "=" in ln and "true" in ln), "")
    kinds = set(re.findall(r'"([a-z_]+)"', line))
    if ctx.kind in kinds or ("synthetic" in line and "gates" in line):
        return ok("labelled as AI on upload", need)
    return bad("not labelled", need, why=f"the uploader doesn't set the label for {ctx.kind} reels",
               fix="supabase/functions/uploads must set containsSyntheticMedia for this kind (never optional)")
