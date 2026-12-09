"""python -m gates.selftest — prove the gates catch what they claim, on videos built to be wrong.

A gate that never fails is indistinguishable from no gate. This builds small synthetic videos in a temp
folder: one correct video per flow, then one per defect (a black gap, a frozen stretch, dead air, too loud,
landscape, stretched pixels, the wrong presenter, no answer page, a still opening, the MP4 index at the end,
a cut-off file). It asserts the correct ones pass and each broken one fails the gate meant to catch it, and
nothing else unexpected. It takes a few minutes (the face gate loads its model for each video).

The presenter frames are the reference photos themselves, so the face gate's plumbing is what's tested
here, not its calibration (that's in avatar/kit/face.py and config/gates/presenters/*.json).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import core, media

ROOT = core.ROOT
W, H, FPS = 1080, 1920, 30
RITESH = ROOT / "config" / "gates" / "presenters" / "ritesh_reference.jpg"
GAURAV = ROOT / "avatar" / "characters" / "gaurav_reference.jpg"


def _images(d: Path) -> dict:
    """The answer page (ruled paper, handwriting strokes, a watermark), a still title card and an end card."""
    import random
    from PIL import Image, ImageDraw
    rnd = random.Random(7)
    page = Image.new("RGB", (W, H), (250, 249, 244))
    g = ImageDraw.Draw(page)
    for y in range(260, H - 120, 64):
        g.line([(60, y), (W - 60, y)], fill=(170, 195, 235), width=2)
    g.line([(150, 120), (150, H - 80)], fill=(235, 150, 150), width=3)
    for y in range(250, H - 200, 64):
        x = 180
        while x < W - 140:
            n = rnd.randint(3, 7)
            pts = [(x + i * 12, y - rnd.randint(4, 30)) for i in range(n)]
            g.line(pts, fill=(25, 35, 90), width=4)
            x += n * 12 + rnd.randint(18, 40)
    g.text((W // 2 - 120, H // 2), "ARIVIHAN", fill=(225, 225, 225))
    page.save(d / "page.png")
    title = Image.new("RGB", (W, H), (20, 40, 70))
    ImageDraw.Draw(title).rectangle([140, 800, W - 140, 1100], fill=(240, 200, 40))
    title.save(d / "title.png")
    end = Image.new("RGB", (W, H), (8, 60, 64))
    ImageDraw.Draw(end).ellipse([340, 760, 740, 1160], fill=(240, 240, 240))
    end.save(d / "end.png")
    return {"page": d / "page.png", "title": d / "title.png", "end": d / "end.png"}


_GAIN: dict = {}


def _gain(ff: str, d: Path, target: float) -> float:
    """dB to bring the test sound (limited pink noise) to `target` LUFS, measured once."""
    if target not in _GAIN:
        probe = d / "noise.wav"
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=8:c=pink:r=48000:a=0.2",
                        "-af", "alimiter=limit=0.6,aformat=channel_layouts=stereo", str(probe)], check=True)
        r = subprocess.run([ff, "-hide_banner", "-nostats", "-i", str(probe), "-af", "ebur128", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        import re
        i = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])
        _GAIN[target] = target - i
    return _GAIN[target]


def build(out: Path, d: Path, segs: list[tuple], *, total_lufs: float, mute: list[tuple] = (), gain_extra: float = 0.0,
          size=(W, H), sar: str = "1", faststart: bool = True) -> Path:
    """segs: ("move", s) | ("face", img, s) | ("still", img, s) | ("black", s). Pink-noise sound at total_lufs."""
    ff, _ = media._tools()
    w, h = size
    ins, chains = [], []
    for k, s in enumerate(segs):
        kind, dur = s[0], s[-1]
        norm = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={FPS},format=yuv420p,setsar={sar}"
        if kind == "move":
            ins += ["-f", "lavfi", "-i", f"testsrc2=s={w}x{h}:r={FPS}:d={dur}"]
            chains.append(f"[{k}:v]{norm}[s{k}]")
        elif kind == "black":
            ins += ["-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={FPS}:d={dur}"]
            chains.append(f"[{k}:v]{norm}[s{k}]")
        elif kind == "face":
            ins += ["-loop", "1", "-framerate", str(FPS), "-t", str(dur), "-i", str(s[1])]
            chains.append(f"[{k}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                          f"zoompan=z='1+0.0015*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={FPS},"
                          f"format=yuv420p,setsar={sar}[s{k}]")
        elif kind == "still":
            ins += ["-loop", "1", "-framerate", str(FPS), "-t", str(dur), "-i", str(s[1])]
            chains.append(f"[{k}:v]{norm}[s{k}]")
    total = sum(s[-1] for s in segs)
    ai = len(segs)
    ins += ["-f", "lavfi", "-i", f"anoisesrc=d={total}:c=pink:r=48000:a=0.2"]
    vol = _gain(ff, d, total_lufs) + gain_extra
    mutes = "".join(f",volume=enable='between(t,{a},{b})':volume=0" for a, b in mute)
    chains.append(f"{''.join(f'[s{k}]' for k in range(len(segs)))}concat=n={len(segs)}:v=1:a=0[v]")
    chains.append(f"[{ai}:a]alimiter=limit=0.6,volume={vol:.2f}dB{mutes},aformat=channel_layouts=stereo[a]")
    cmd = [ff, "-v", "error", "-y", *ins, "-filter_complex", ";".join(chains), "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p", "-r", str(FPS),
           "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-t", f"{total}"]
    if faststart:
        cmd += ["-movflags", "+faststart"]
    subprocess.run(cmd + [str(out)], check=True)
    return out


def cases(d: Path, img: dict) -> list[dict]:
    """(name, flow, build kwargs, facts, gates expected to FAIL)."""
    P = lambda *segs: list(segs)  # noqa: E731
    pyq_ok = P(("move", 3), ("face", RITESH, 13), ("still", img["page"], 8))
    pyq_mute = [(16, 24)]                                      # the answer page holds silently
    av_ok = P(("face", GAURAV, 16), ("still", img["end"], 3))
    av_checks = [{"name": "words", "ok": True, "label": "Script"}, {"name": "end", "ok": True, "label": "Ends on the logo"}]
    pyq = dict(flow="pyq", kind="pyq", facts={"presenter": "ritesh"})
    av = dict(flow="marketing", kind="avatar", facts={"teacher": "gaurav", "producer_checks": av_checks, "drawn_here": False})
    fan = dict(flow="marketing", kind="fan_edit", facts={"drawn_here": False})
    return [
        {"name": "pyq: correct, last part", **pyq, "segs": pyq_ok, "b": {"total_lufs": -16, "mute": pyq_mute}, "fail": set()},
        {"name": "pyq: part 1 of 2 (no page needed)", **pyq, "segs": P(("move", 3), ("face", RITESH, 19)),
         "b": {"total_lufs": -16}, "facts": {"presenter": "ritesh", "part": 1, "parts": 2}, "fail": set()},
        {"name": "pyq: no answer page", **pyq, "segs": P(("move", 3), ("face", RITESH, 21)), "b": {"total_lufs": -16},
         "fail": {"answer_page"}},
        {"name": "pyq: still title at the start", **pyq, "segs": P(("still", img["title"], 3), ("face", RITESH, 13), ("still", img["page"], 8)),
         "b": {"total_lufs": -16, "mute": pyq_mute}, "fail": {"hook"}},
        {"name": "pyq: wrong presenter", **pyq, "segs": P(("move", 3), ("face", GAURAV, 13), ("still", img["page"], 8)),
         "b": {"total_lufs": -16, "mute": pyq_mute}, "fail": {"face"}},
        {"name": "pyq: black gap", **pyq, "segs": P(("move", 3), ("face", RITESH, 6), ("black", 1.2), ("face", RITESH, 6), ("still", img["page"], 8)),
         "b": {"total_lufs": -16, "mute": [(16.2, 24.2)]}, "fail": {"black"}},
        {"name": "pyq: dead air", **pyq, "segs": pyq_ok, "b": {"total_lufs": -16, "mute": [(6, 10), (16, 24)]}, "fail": {"silence"}},
        {"name": "pyq: too loud", **pyq, "segs": pyq_ok, "b": {"total_lufs": -16, "gain_extra": 7, "mute": pyq_mute}, "fail": {"loudness"}},
        {"name": "pyq: index at the end", **pyq, "segs": pyq_ok, "b": {"total_lufs": -16, "mute": pyq_mute, "faststart": False},
         "fail": {"integrity"}},
        {"name": "pyq: cut-off file", **pyq, "segs": pyq_ok, "b": {"total_lufs": -16, "mute": pyq_mute}, "truncate": 0.6,
         "fail": {"integrity"}, "loose": True},
        {"name": "avatar: correct", **av, "segs": av_ok, "b": {"total_lufs": -14, "mute": [(16, 19)]}, "fail": set()},
        {"name": "avatar: wrong teacher", **av, "segs": P(("face", RITESH, 16), ("still", img["end"], 3)),
         "b": {"total_lufs": -14, "mute": [(16, 19)]}, "fail": {"face"}},
        {"name": "avatar: a maker's check failed", **av, "segs": av_ok, "b": {"total_lufs": -14, "mute": [(16, 19)]},
         "facts": {**av["facts"], "producer_checks": av_checks + [{"name": "captions", "ok": False, "label": "Captions", "value": "40%"}]},
         "fail": {"producer"}},
        {"name": "avatar: landscape", **av, "segs": av_ok, "b": {"total_lufs": -14, "mute": [(16, 19)], "size": (1920, 1080)},
         "fail": {"format"}, "loose": True},
        {"name": "fan edit: frozen 5 s", **fan, "segs": P(("move", 4), ("still", img["title"], 5), ("move", 4)),
         "b": {"total_lufs": -14}, "fail": {"freeze"}},
        {"name": "fan edit: stretched pixels", **fan, "segs": P(("move", 10)), "b": {"total_lufs": -14, "sar": "4/3"},
         "fail": {"format"}},
        {"name": "fan edit: too short", **fan, "segs": P(("move", 5)), "b": {"total_lufs": -14}, "fail": {"length"}},
    ]


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                # noqa: BLE001
            pass
    only = sys.argv[1:]
    tmp = Path(tempfile.mkdtemp(prefix="gates-selftest-"))
    results = []
    try:
        img = _images(tmp)
        for i, c in enumerate(cases(tmp, img)):
            if only and not any(o.lower() in c["name"].lower() for o in only):
                continue
            v = tmp / f"case{i:02d}.mp4"
            t0 = time.time()
            build(v, tmp, c["segs"], **c["b"])
            if c.get("truncate"):
                data = v.read_bytes()
                v.write_bytes(data[: int(len(data) * c["truncate"])])
            rep = core.run_flow(c["flow"], v, kind=c["kind"], quiet=True, write=False, **c["facts"])
            failed = {g["name"] for g in rep["gates"] if g["result"] == "fail"}
            want = c["fail"]
            good = (want <= failed) if c.get("loose") else (failed == want)
            results.append((good, c["name"], want, failed, time.time() - t0))
            print(f"  {'ok  ' if good else 'BAD '} {c['name']:<38} expected {sorted(want) or 'pass'}, got {sorted(failed) or 'pass'}"
                  f"  ({time.time() - t0:.0f} s)")
            if not good:
                for g in rep["gates"]:
                    if g["result"] == "fail" or g["name"] in want:
                        print(f"         {g['name']}: {g['result']} {g.get('value', '')} {g.get('why', '')}"[:220])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bad = [r for r in results if not r[0]]
    print(f"\n  {len(results) - len(bad)} of {len(results)} cases behaved as expected")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
