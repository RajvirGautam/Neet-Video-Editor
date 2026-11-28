"""Montage reels: event-atmosphere ("mahol") reels made of short clips with hard cuts.

See docs/TARGET_LOOK.md (the second kind of reel). A plan file (JSON) lists the clips in order,
the label, the music and any overlays. `fp montage <plan.json>` renders it in three steps.

1. **Prepare.** Every clip becomes a 1080×1920, 30 fps, SDR intermediate of exactly the planned
   length:
   - HDR iPhone footage (HLG) is converted to standard colour;
   - vertical or horizontal footage is cropped to fill the frame;
   - a source can be a local file or an http(s) URL, and only the needed seconds are read.
   Intermediates are cached by their inputs.
2. **Timing.** With a music track and `snap_to_beats`, each clip lasts a whole number of beats, so
   every cut lands on the beat.
3. **Render.**
   - hard cuts;
   - the label, drawn with Pillow (text plus colour emoji);
   - overlays such as light leaks, screen-blended on top;
   - the clips' live sound under the music;
   - two-pass loudness to the pipeline's target (−14 LUFS);
   - the machine's hardware encoder.

Plan:
    {
      "name": "kota-mahol-01",
      "label": {"text": "Arivihan Kota Mahol 🔥🔥", "style": "outline"},
      "music": {"file": "...", "start": 10.0, "gain_db": 0, "snap_to_beats": true, "fade_out": 1.2},
      "live_gain_db": -12,
      "clips": [{"src": "<path or URL>", "start": 5.0, "beats": 6, "note": "crowd wide"}, ...],
      "overlays": [{"file": "...", "at": 0.0, "opacity": 0.9}, {"file": "...", "at_clip": 9}]
    }

An overlay is placed at "at" seconds, or with "at_clip" on the cut into that clip (0-based),
starting "lead" seconds (0.35) before it. "sfx" entries ({"file", "at" or "at_clip", "from",
"gain_db"}) are mixed in the same way: a riser that ends on the drop, a boom on it.

Per clip, optional: "focus_x" (0–1, where to crop a horizontal source, e.g. the teacher's face),
"punch" (zoom punch-in on the cut), "flash" (a white flash on the cut), "push" (slow push-in).

With "period" in "music" (from `fanpages.music`), the plan's own beat grid is used as given and
"start" must sit on a beat; otherwise the grid is found from the track.

Sources are read once into data/montage/_segs/ (1080×1920, standard colour, a few seconds
from "start"), so a new track or a new label re-renders without reading Drive again.

Each clip gives "beats" (with snap_to_beats) or "dur" in seconds. Paths can be URLs,
"{editing_pack}/..." or "{neet_assets}/..." (the `kits` setting), "~/...", or relative to the plan file.

Output: DATA/montage/<name>/video.mp4, thumb.jpg and record.json (the plan, the resolved timings
and the measured loudness).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import assets, config, tools
from .render import encoders
from .util import StepError, log, low_priority, now_iso, write_json

OUT = config.DATA / "montage"
W, H, FPS = 1080, 1920, 30
HDR_TRC = {"arib-std-b67", "smpte2084"}
# HLG viewed as standard gamma, primaries bt2020 → bt709, then a small lift so it matches SDR clips.
SDR_FROM_HDR = ("colorspace=all=bt709:iall=bt2020:itrc=bt2020-10:fast=0:format=yuv420p,"
                "eq=contrast=1.06:saturation=1.12:gamma=0.97")
EMOJI_FONTS = [Path("/System/Library/Fonts/Apple Color Emoji.ttc"),          # macOS
               Path("C:/Windows/Fonts/seguiemj.ttf"),                          # Windows
               assets.ROOT / "fonts" / "NotoColorEmoji.ttf"]                   # bundled, if added
EMOJI = re.compile("([\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF](?:[\uFE0F\u200D\U0001F3FB-\U0001F3FF]"
                   "|[\U0001F000-\U0001FAFF\u2600-\u27BF])*)")

LABEL_STYLES = {
    # Instagram-native text with a coloured outline ("Rupesh Sir with Students 🥹")
    "outline": {"font": "fonts/_default/Poppins-ExtraBold.ttf", "size": 66, "fill": "#FFFFFF", "stroke": "#E5242B",
                "stroke_width": 7, "y": 0.18, "max_width": 0.84, "line_spacing": 1.05},
    # plain white, small, lower middle ("Pw Aagaz kota Mahol 🔥🔥")
    "plain": {"font": "fonts/_default/Poppins-ExtraBold.ttf", "size": 46, "fill": "#FFFFFF", "stroke": "#00000055",
              "stroke_width": 2, "y": 0.69, "max_width": 0.9, "line_spacing": 1.05},
}


def _resolve(p: str, base: Path) -> str:
    """A path in a plan: a URL, "{editing_pack}/..." or "{neet_assets}/..." (the `kits` setting),
    "~/...", absolute, or relative to the plan file."""
    if re.match(r"^https?://", p):
        return p
    kits = config.settings().get("kits") or {}
    p = re.sub(r"\{(\w+)\}", lambda m: str(kits.get(m.group(1), m.group(0))), p)
    if "{" in p:
        raise StepError(f"unknown kit in {p!r}; set it under \"kits\" in config/settings.local.json")
    q = Path(p).expanduser()
    return str(q if q.is_absolute() else (base / q).resolve())


def _probe(src: str) -> dict:
    r = subprocess.run([tools.find("ffprobe"), "-v", "error", "-print_format", "json", "-show_format",
                        "-show_streams", src], capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise StepError(f"can't read {src[-80:]}: {r.stderr[-300:]}")
    info = json.loads(r.stdout)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise StepError(f"no video stream in {src[-80:]}")
    return {"duration": float(info.get("format", {}).get("duration") or 0),
            "hdr": v.get("color_transfer") in HDR_TRC, "audio": a is not None}


# ── 1. prepare ───────────────────────────────────────────────────────────────
SEGS = OUT / "_segs"
SEG_MIN = 8.0                               # seconds read from a source, so other cut lengths reuse it


def _crop_vf(fx: float, fy: float = 0.5) -> str:
    return (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{H}:x='(iw-ow)*{fx:.4f}':y='(ih-oh)*{fy:.4f}',fps={FPS},setsar=1,format=yuv420p")


def segment(clip: dict, need: float, enc: str) -> Path:
    """The source from clip["start"] for at least `need` seconds, as a local 1080×1920 / 30 fps /
    standard-colour file. Read once (from Drive, if the source is a URL) and reused."""
    from .library import HTTP_IN
    src, start = clip["src"], float(clip.get("start", 0))
    fx = min(1.0, max(0.0, float(clip.get("focus_x", 0.5))))
    key = hashlib.sha1(json.dumps([src, round(start, 2), round(fx, 3), SDR_FROM_HDR, W, H, FPS, "seg1"]).encode()).hexdigest()[:14]
    f, mf = SEGS / f"{key}.mp4", SEGS / f"{key}.json"
    info = json.loads(mf.read_text()) if mf.exists() and f.exists() else None
    if info and (info["length"] >= need - 0.01 or info["length"] >= info["available"] - 0.05):
        if need > info["available"] + 0.05:
            raise StepError(f"clip {clip.get('note') or src[-40:]}: {start:.2f} s + {need:.2f} s runs past its end "
                            f"({start + info['available']:.2f} s)")
        return f
    remote = src.startswith("http")
    try:
        meta = (info or {}).get("meta") or _probe(src)
    except StepError:
        m = re.search(r"[?&]id=([\w-]+)", src)
        if remote and m:
            from .library import drive_refusal
            why = drive_refusal(m.group(1))
            if why:
                raise StepError(f"Drive won't serve {clip.get('note') or 'a clip'} right now ({why}) "
                                f"[drive-refused:{m.group(1)}]") from None
        raise
    available = meta["duration"] - start
    if need > available + 0.05:
        raise StepError(f"clip {clip.get('note') or src[-40:]}: {start:.2f} s + {need:.2f} s runs past its end "
                        f"({meta['duration']:.2f} s)")
    length = min(available, max(SEG_MIN, need + 1.0))
    SEGS.mkdir(parents=True, exist_ok=True)
    vf = (SDR_FROM_HDR + "," if meta["hdr"] else "") + _crop_vf(fx)
    cmd = [tools.find("ffmpeg"), "-v", "error", "-y"] + (HTTP_IN if remote else []) + ["-ss", f"{start:.3f}", "-i", src]
    if meta["audio"]:
        amap = ["-map", "0:v:0", "-map", "0:a:0"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        amap = ["-map", "0:v:0", "-map", "1:a:0"]
    tmp = f.with_suffix(".part.mp4")
    cmd += amap + ["-t", f"{length:.3f}", "-vf", vf, "-af", "aresample=48000,aformat=channel_layouts=stereo"] + \
        (["-c:v", "h264_videotoolbox", "-b:v", "14M"] if enc == "h264_videotoolbox" else ["-c:v", "libx264", "-crf", "16", "-preset", "veryfast"]) + \
        ["-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, **low_priority())
    if r.returncode:
        m = re.search(r"[?&]id=([\w-]+)", src)
        if remote and m:
            from .library import drive_refusal
            why = drive_refusal(m.group(1))
            if why:
                raise StepError(f"Drive won't serve {clip.get('note') or 'a clip'} right now ({why}) "
                                f"[drive-refused:{m.group(1)}]")
        raise StepError(f"reading {clip.get('note') or src[-40:]} failed:\n{r.stderr[-800:]}")
    tmp.replace(f)
    mf.write_text(json.dumps({"src": src, "start": start, "length": round(length, 3), "available": round(available, 3),
                              "meta": meta}))
    return f


def _effects(clip: dict, dur: float) -> str:
    """Per-frame zoom (punch-in on the cut, slow push) and a flash, on a 1080×1920 clip."""
    punch = 0.14 if clip.get("punch") is True else float(clip.get("punch") or 0)
    push = 0.06 if clip.get("push") is True else float(clip.get("push") or 0)
    vf = []
    if punch or push:
        z = f"(1+{punch}*pow(max(0,1-t/0.4),2)+{push}*t/{max(dur, 0.1):.3f})"
        vf.append(f"scale=w='trunc({W}*{z}/2)*2':h='trunc({H}*{z}/2)*2':eval=frame:flags=bicubic,crop={W}:{H},setsar=1")
    if clip.get("flash"):
        vf.append(f"eq=brightness='{0.45 if clip['flash'] is True else float(clip['flash'])}*max(0,1-t/0.22)':eval=frame")
    return ",".join(vf)


def prepare(clip: dict, dur: float, work: Path, enc: str, force: bool = False) -> Path:
    """One clip → a 1080×1920 / 30 fps / SDR / 48 kHz stereo intermediate of exactly `dur` seconds."""
    seg = segment(clip, dur, enc)
    fx = _effects(clip, dur)
    key = hashlib.sha1(json.dumps([seg.name, round(dur, 4), fx, enc]).encode()).hexdigest()[:12]
    out = work / f"clip_{key}.mp4"
    if out.exists() and not force:
        return out
    tmp = out.with_suffix(".part.mp4")
    cmd = [tools.find("ffmpeg"), "-v", "error", "-y", "-i", str(seg), "-t", f"{dur:.4f}"] + \
        (["-vf", fx + ",setsar=1,format=yuv420p"] if fx else []) + encoders.args(enc) + \
        ["-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, **low_priority())
    if r.returncode:
        raise StepError(f"preparing {clip.get('note') or clip['src'][-40:]} failed:\n{r.stderr[-800:]}")
    tmp.replace(out)
    return out


# ── 2. timing ────────────────────────────────────────────────────────────────
def beat_grid(music: str, start: float, seconds: float) -> tuple[float, float]:
    """(time of the first beat at or after `start`, beat period in seconds), from the whole-track
    analysis in fanpages.music (one steady grid, checked not to drift)."""
    import math
    from . import music as mu
    a = mu.analyse(music)
    k = max(0, math.ceil((start - a["first_beat"]) / a["period"] - 1e-6))
    return a["first_beat"] + k * a["period"], a["period"]


# ── 3. label ─────────────────────────────────────────────────────────────────
def _emoji_font(px: int):
    for p in EMOJI_FONTS:
        if p.exists():
            for size in (160, 137, 109, 96, 64, px):
                try:
                    return ImageFont.truetype(str(p), size)
                except OSError:
                    continue
    return None


def _run_image(run: str, is_emoji: bool, st: dict, font) -> Image.Image:
    size = int(st["size"])
    if is_emoji:
        ef = _emoji_font(size)
        if ef is None:
            log(f"montage: no colour emoji font on this machine; dropping {run!r} from the label")
            return Image.new("RGBA", (1, size), (0, 0, 0, 0))
        box = ef.getbbox(run)
        im = Image.new("RGBA", (box[2] - box[0] + 4, box[3] - box[1] + 4), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((-box[0] + 2, -box[1] + 2), run, font=ef, embedded_color=True)
        k = size * 1.05 / max(1, im.height)
        return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
    sw = int(st.get("stroke_width") or 0)
    asc, desc = font.getmetrics()
    im = Image.new("RGBA", (int(font.getlength(run)) + 2 * sw + 2, asc + desc + 2 * sw), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((sw, sw), run, font=font, fill=st["fill"], stroke_width=sw,
                            stroke_fill=st.get("stroke") if sw else None)
    return im


def label_image(text: str, style: str | dict) -> tuple[Image.Image, dict]:
    """The label as a full-canvas RGBA image, wrapped and centred; and the box it occupies."""
    st = dict(LABEL_STYLES[style]) if isinstance(style, str) else {**LABEL_STYLES["outline"], **style}
    font = ImageFont.truetype(str(assets.font(st["font"])), int(st["size"]))
    space = font.getlength(" ")
    words = []
    for wd in text.split():
        parts = [p for p in EMOJI.split(wd) if p]
        ims = [_run_image(p, bool(EMOJI.fullmatch(p)), st, font) for p in parts]
        wim = Image.new("RGBA", (sum(i.width for i in ims), max(i.height for i in ims)), (0, 0, 0, 0))
        x = 0
        for i in ims:
            wim.alpha_composite(i, (x, (wim.height - i.height) // 2))
            x += i.width
        words.append(wim)
    maxw = st["max_width"] * W
    lines, cur = [], []
    for wim in words:
        if cur and sum(i.width for i in cur) + space * len(cur) + wim.width > maxw:
            lines.append(cur)
            cur = []
        cur.append(wim)
    if cur:
        lines.append(cur)
    lh = int(max(i.height for ln in lines for i in ln) * st.get("line_spacing", 1.05))
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    top = int(st["y"] * H - lh * len(lines) / 2)
    for k, ln in enumerate(lines):
        lw = int(sum(i.width for i in ln) + space * (len(ln) - 1))
        x = (W - lw) // 2
        for i in ln:
            canvas.alpha_composite(i, (x, top + k * lh + (lh - i.height) // 2))
            x += int(i.width + space)
    return canvas, {"x0": (W - maxw) / 2, "y0": top, "y1": top + lh * len(lines)}


# ── render ───────────────────────────────────────────────────────────────────
def _loudness(cmd: list[str]) -> dict:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **low_priority())
    m = re.search(r"\{\s*\"input_i\".*?\}", r.stderr, re.S)
    if r.returncode or not m:
        raise StepError("loudness measurement failed:\n" + r.stderr[-800:])
    return json.loads(m.group(0))


def render(plan_file: Path, force: bool = False) -> dict:
    plan_file = Path(plan_file).resolve()
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    base = plan_file.parent
    name = plan["name"]
    work = OUT / name
    work.mkdir(parents=True, exist_ok=True)
    enc = encoders.choose()
    s = config.settings()

    # timing
    music = plan.get("music") or {}
    mfile = _resolve(music["file"], base) if music.get("file") else None
    clips = [{**c, "src": _resolve(c["src"], base)} for c in plan["clips"]]
    beat = None
    if mfile and music.get("period") and all("beats" in c for c in clips):      # the plan's own grid (fanpages.music)
        mstart, period = float(music.get("start", 0)), float(music["period"])
        beat = {"first": round(mstart, 3), "period": round(period, 5), "bpm": round(60 / period, 1),
                "drop_at": music.get("drop_at")}
        durs = [c["beats"] * period for c in clips]
        log(f"montage {name}: {60 / period:.1f} BPM from the track analysis; cuts on the beat"
            + (f", drop at {music['drop_at']:.2f} s" if music.get("drop_at") is not None else ""))
    elif mfile and music.get("snap_to_beats", True) and all("beats" in c for c in clips):
        approx = sum(c["beats"] for c in clips) * 0.5 + 2
        mstart, period = beat_grid(mfile, float(music.get("start", 0)), approx)
        beat = {"first": round(mstart, 3), "period": round(period, 4), "bpm": round(60 / period, 1)}
        durs = [c["beats"] * period for c in clips]
        log(f"montage {name}: music at {60 / period:.1f} BPM, first beat at {mstart:.2f} s; cuts on the beat")
    else:
        mstart = float(music.get("start", 0))
        durs = [float(c["dur"]) if "dur" in c else float(c["beats"]) * 0.5 for c in clips]
    D = round(sum(durs), 3)

    # 1. prepare
    t0 = time.time()
    prepared = []
    for k, (c, d) in enumerate(zip(clips, durs)):
        log(f"montage {name}: clip {k + 1}/{len(clips)} {c.get('note', '')} ({d:.2f} s)")
        prepared.append(prepare(c, d, work, enc, force))

    # label
    lab = plan.get("label") or {}
    label_png = None
    if lab.get("text"):
        img, _ = label_image(lab["text"], lab.get("style", "outline"))
        label_png = work / "label.png"
        img.save(label_png)

    # inputs
    inputs: list[str] = []
    for p in prepared:
        inputs += ["-i", str(p)]
    n = len(prepared)
    idx = n
    g = ["".join(f"[{i}:v][{i}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[cv][ca]"]
    cur = "cv"
    for k, ov in enumerate(plan.get("overlays", [])):
        op = float(ov.get("opacity", 0.9))
        if "at_clip" in ov:            # centred on the cut into that clip
            at = max(0.0, sum(durs[:int(ov["at_clip"])]) - float(ov.get("lead", 0.35)))
        else:
            at = float(ov.get("at", 0))
        inputs += ["-i", _resolve(ov["file"], base)]
        g.append(f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},format=gbrp,"
                 f"setpts=PTS-STARTPTS,tpad=start_duration={at:.3f}:start_mode=add:color=black:stop_mode=add:"
                 f"stop_duration={D:.3f}:color=black,trim=duration={D:.3f}[ov{k}]")
        g.append(f"[{cur}]format=gbrp[b{k}];[b{k}][ov{k}]blend=all_mode=screen:all_opacity={op},scale=out_range=tv,format=yuv420p[vo{k}]")
        cur = f"vo{k}"
        idx += 1
    if label_png:
        fade_in = float(lab.get("fade_in", 0.25))
        inputs += ["-loop", "1", "-t", f"{D:.3f}", "-i", str(label_png)]
        g.append(f"[{idx}:v]format=rgba,fade=t=in:st=0:d={fade_in}:alpha=1[lbl]")
        g.append(f"[{cur}][lbl]overlay=0:0:format=auto[vl]")
        cur = "vl"
        idx += 1
    g.append(f"[{cur}]trim=duration={D:.3f},scale=out_range=tv,format=yuv420p[vout]")   # standard (limited) range

    live = float(plan.get("live_gain_db", -12 if mfile else 0))
    ga = [f"[ca]volume={live}dB[live]"]
    if mfile:
        fo = float(music.get("fade_out", 1.2))
        inputs += ["-ss", f"{mstart:.3f}", "-t", f"{D + 0.5:.3f}", "-i", mfile]
        ga.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,"
                  f"volume={float(music.get('gain_db', 0))}dB,afade=t=out:st={max(0, D - fo):.3f}:d={fo}[mus]")
        ga.append("[live][mus]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix0]")
        idx += 1
    else:
        ga.append("[live]anull[mix0]")
    fx_in = []
    for k, fx in enumerate(plan.get("sfx", [])):
        at = (max(0.0, sum(durs[:int(fx["at_clip"])]) - float(fx.get("lead", 0))) if "at_clip" in fx
              else float(fx.get("at", 0)))
        frm = float(fx.get("from", 0))
        if at < 0:                                   # starts before the reel: skip its head
            frm, at = frm - at, 0.0
        inputs += ["-ss", f"{frm:.3f}", "-i", _resolve(fx["file"], base)]
        ga.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,"
                  f"volume={float(fx.get('gain_db', -6))}dB,adelay={int(at * 1000)}:all=1[fx{k}]")
        fx_in.append(f"[fx{k}]")
        idx += 1
    if fx_in:
        ga.append(f"[mix0]{''.join(fx_in)}amix=inputs={1 + len(fx_in)}:duration=first:dropout_transition=0:normalize=0[mix]")
    else:
        ga.append("[mix0]anull[mix]")
    I, TP = float(s.get("loudness_lufs", -14)), float(s.get("true_peak_db", -1.5))
    ff = tools.find("ffmpeg")

    # loudness: measure the mix, then normalise linearly with those numbers
    graph1 = ";".join(g[:1] + ["[cv]nullsink"] + ga + [f"[mix]loudnorm=I={I}:TP={TP}:LRA=11:print_format=json[aout]"])
    m = _loudness([ff, "-hide_banner", "-nostats", "-y"] + inputs + ["-filter_complex", graph1, "-map", "[aout]",
                                                                   "-f", "null", "-"])
    cl = lambda v, lo, hi: max(lo, min(hi, float(v)))
    ln = (f"loudnorm=I={I}:TP={TP}:LRA=11:measured_I={cl(m['input_i'], -99, -0.1)}:measured_TP={cl(m['input_tp'], -99, 99)}"
          f":measured_LRA={cl(m['input_lra'], 0, 99)}:measured_thresh={cl(m['input_thresh'], -99, -0.1)}"
          f":offset={cl(m['target_offset'], -99, 99)}:linear=true")
    graph = ";".join(g + ga + [f"[mix]{ln},aresample=48000,atrim=duration={D:.3f}[aout]"])
    (work / "graph.txt").write_text(graph.replace(";", ";\n"), encoding="utf-8")
    out = work / "video.part.mp4"
    cmd = [ff, "-hide_banner", "-v", "error", "-y"] + inputs + ["-filter_complex", graph, "-map", "[vout]", "-map", "[aout]"] + \
        encoders.args(enc) + ["-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709",
                              "-color_trc", "bt709", "-r", str(FPS), "-g", str(FPS * 2), "-c:a", "aac", "-b:a", "192k",
                              "-ar", "48000", "-t", f"{D:.3f}", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, **low_priority())
    if r.returncode:
        raise StepError("montage render failed:\n" + r.stderr[-1500:])
    final = work / "video.mp4"
    out.replace(final)
    subprocess.run([ff, "-v", "error", "-y", "-ss", f"{D * 0.6:.2f}", "-i", str(final), "-frames:v", "1",
                    "-vf", "scale=540:-2", str(work / "thumb.jpg")])
    from .checks import measure
    rec = {"name": name, "plan_file": str(plan_file), "plan": plan, "duration": D, "beat": beat,
           "timeline": [{"note": c.get("note", ""), "src": c["src"][-80:], "start": c.get("start", 0),
                         "role": c.get("role"), "who": c.get("who"), "clip_id": c.get("clip_id"),
                         "at": round(sum(durs[:k]), 3), "dur": round(d, 3)} for k, (c, d) in enumerate(zip(clips, durs))],
           "encoder": enc, "measured_mix": m, "measured_out": measure(final), "render_seconds": round(time.time() - t0, 1),
           "machine": config.machine(), "created": now_iso(), "file": str(final)}
    write_json(work / "record.json", rec)
    log(f"montage {name}: {final} ({D:.1f} s, {rec['measured_out']['lufs']} LUFS) in {rec['render_seconds']} s")
    return rec
