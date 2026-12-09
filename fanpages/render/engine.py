"""Edit + render: one moment, one template → a finished 1080×1920 reel and its record.

  plan()    decides everything first: which track (rotated per page), which SFX and stickers,
            the hook text, the length. The plan is hashed into the render id, so the same plan
            is never rendered twice and a changed hook or template makes a new render.
  render()  1. cut: face samples for the moment (steps/cut.py)
            2. graphics layer: hook, captions, watermark, still stickers (graphics.py)
            3. audio pass 1 (audio only, cheap): measures the finished mix's loudness
            4. one ffmpeg pass: video (background, crop or card, grade, zooms, animated
               stickers, graphics, progress bar, end hold) + audio (voice cleaned, music
               levelled to its measured loudness and ducked under the voice, SFX on cues,
               normalised to -14 LUFS / -1.5 dBTP with pass 1's numbers), hardware encoder
               where the machine has one, at low priority
            5. thumbnail, then the ten checks (fanpages/checks.py; the tenth runs the gates), then the record

DATA/renders/<render id>/
  plan.json  record.json  video.mp4  thumb.jpg  graph.txt (the exact ffmpeg filtergraph)
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from .. import assets, catalog, config, pages, templates, tools
from ..steps.cut import run_cut
from ..util import StepError, log, low_priority, now_iso, read_json, write_json
from . import encoders, graphics, reframe

RENDERS = config.DATA / "renders"


def _esc(p: Path | str) -> str:
    """A file path inside an ffmpeg filtergraph (Windows drive colons and quotes escaped)."""
    s = Path(p).as_posix().replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"'{s}'"


def _lufs_gain(asset: dict, rel_db: float) -> float:
    """dB to apply so this asset sits rel_db below the voice (levels measured at `fp assets scan`).
    Music (≥ 3 s) by integrated loudness; short sounds by peak (a 0.1 s click has no usable LUFS);
    never more than +12 dB of boost, so a mis-measured file can't blow up the mix."""
    target = float(config.settings().get("loudness_lufs", -14)) + rel_db
    lufs, peak = asset.get("lufs"), asset.get("peak_db")
    if isinstance(lufs, (int, float)) and (asset.get("duration") or 0) >= 3:
        g = target - lufs
    elif isinstance(peak, (int, float)):
        g = (-3.0 + rel_db) - peak                 # peak lands rel_db below -3 dBFS
    else:
        g = rel_db
    return round(max(-40.0, min(12.0, g)), 2)


def recent_for_page(page_id: str | None, field: str, n: int) -> list[str]:
    if not page_id:
        return []
    out = [p.get(field) for p in reversed(pages.posts(page_id))]
    from .. import queue as q                                  # planned-but-not-posted count too
    out += [i.get(field) for i in reversed(q.items(page=page_id)) if i.get("status") not in ("posted", "rejected")]
    return [x for x in out if x][:n]


def plan(moment: dict, template: str, page: dict | None = None, track: str | None = None,
         hook: str | None = None, trim: tuple[float, float] = (0.0, 0.0)) -> dict:
    t = templates.load(template)
    bad = templates.blocking(t)
    if bad:
        raise StepError(f"template {template} can't be used yet: " + "; ".join(bad))
    s = round(moment["s"] + trim[0], 2)
    e = round(moment["e"] + trim[1], 2)
    duration = round(e - s + float(t.get("end_hold", 0)), 2)
    pid = page["id"] if page else None
    seed = f"{moment['id']}{template}{pid}"

    if track is None:
        ref = (page or {}).get("music", {}).get(moment["kind"]) or t["music"].get("asset")
        if ref:
            got = assets.pick(ref, recent=recent_for_page(pid, "track", int(config.settings().get("track_gap_posts", 8))),
                              kind="music", want={"kinds": moment["kind"]}, seed=seed)
            track = got["id"] if got else None
            if not got and t["music"].get("required"):
                raise StepError(f"template {template} needs music from {ref}, and the kit has none there yet")
    elif track in ("none", ""):
        track = None
    sfx = []
    for k, x in enumerate(t["sfx"]):
        a = assets.pick(x["asset"], kind="sfx", seed=f"{seed}{k}")
        if a:
            sfx.append({"id": a["id"], "at": x.get("at", "start"), "gain_db": float(x.get("gain_db", -6))})
    overlays = []
    recent_ov = recent_for_page(pid, "overlays_key", 6)
    for k, o in enumerate(t["overlays"]):
        a = assets.pick(o["asset"], recent=recent_ov, kind="overlays", seed=f"{seed}o{k}")
        if a:
            overlays.append({**o, "asset": a["id"], "animated": bool(a.get("animated"))})
    p = {
        "moment_id": moment["id"], "source_id": moment["source_id"], "kind": moment["kind"],
        "teacher": moment.get("teacher"), "s": s, "e": e, "duration": duration,
        "template": template, "page": pid, "handle": (page or {}).get("handle", ""),
        "hook": (hook if hook is not None else moment.get("hook", "")).strip(),
        "track": track, "sfx": sfx, "overlays": overlays,
    }
    key = json.dumps({k: p[k] for k in ("moment_id", "s", "e", "template", "hook", "track", "sfx", "overlays", "handle")},
                     sort_keys=True, ensure_ascii=False)
    p["template_hash"] = hashlib.sha1(json.dumps(t, sort_keys=True).encode()).hexdigest()[:8]
    p["render_id"] = f"{moment['id']}.{template}.{hashlib.sha1((key + p['template_hash']).encode()).hexdigest()[:6]}"
    return p


def face_layout(t: dict, src: dict, cut: dict) -> list:
    """Where the teacher's face lands on the canvas over time, for this template's layout."""
    CW, CH = t["canvas"]["width"], t["canvas"]["height"]
    W, H = src["width"], src["height"]
    lay = t["layout"]
    if lay["mode"] == "fill":
        cw, ch = reframe.window(W, H, CW, CH, float(lay.get("zoom", 1.0)))
        keys = reframe.camera(cut, cw, ch, float(lay.get("face_y", 0.38)))
        return reframe.face_boxes_on_canvas(cut, "fill", keys, cw, ch, (CW, CH))
    cardw = int(CW * float(lay.get("card_width", 1.0))) // 2 * 2
    cardh = int(round(cardw * H / W / 2)) * 2
    top = int(float(lay.get("card_y", 0.5)) * CH - cardh / 2)
    return reframe.face_boxes_on_canvas(cut, "card", [], 0, 0, (CW, CH), (cardw / W, (CW - cardw) / 2, top))


def _ffmpeg_major() -> int:
    r = subprocess.run([tools.find("ffmpeg"), "-version"], capture_output=True, text=True)
    m = re.search(r"ffmpeg version n?(\d+)", r.stdout)
    return int(m.group(1)) if m else 7


def _graph_arg(path: Path) -> list[str]:
    return ["-/filter_complex", str(path)] if _ffmpeg_major() >= 7 else ["-filter_complex_script", str(path)]


def build_graph(p: dict, t: dict, src: dict, video: Path, cut: dict, gfx: dict, rdir: Path,
                measured: dict | None) -> tuple[list[str], list[str], list[str], dict]:
    """ffmpeg inputs, the video and audio filter chains, and geometry for the checks."""
    CW, CH, FPS = t["canvas"]["width"], t["canvas"]["height"], t["canvas"]["fps"]
    D = p["duration"]
    clip = round(p["e"] - p["s"], 3)
    hold = round(D - clip, 3)
    W, H = src["width"], src["height"]
    words_dur = D
    inputs = ["-ss", f"{p['s']:.3f}", "-t", f"{clip:.3f}", "-i", str(video),
              "-f", "concat", "-safe", "0", "-i", gfx["ffconcat"]]
    n_in = 2
    g, geo = [], {}
    lay = t["layout"]

    # ── video base ──
    base = f"[0:v]setpts=PTS-STARTPTS,fps={FPS},setsar=1"
    if hold > 0:
        base += f",tpad=stop_mode=clone:stop_duration={hold:.3f}"
    if lay["mode"] == "fill":
        cw, ch = reframe.window(W, H, CW, CH, float(lay.get("zoom", 1.0)))
        keys = reframe.camera(cut, cw, ch, float(lay.get("face_y", 0.38)))
        xe = reframe.expr([(k[0], k[1]) for k in keys])
        ye = reframe.expr([(k[0], k[2]) for k in keys])
        g.append(f"{base},crop=w={cw}:h={ch}:x='{xe}':y='{ye}',scale={CW}:{CH}:flags=lanczos,setsar=1[v0]")
        geo["faces"] = reframe.face_boxes_on_canvas(cut, "fill", keys, cw, ch, (CW, CH))
        geo["crop"] = [cw, ch]
    else:
        cardw = int(CW * float(lay.get("card_width", 1.0))) // 2 * 2
        cardh = int(round(cardw * H / W / 2)) * 2
        top = int(float(lay.get("card_y", 0.5)) * CH - cardh / 2)
        bgt = t["background"]
        g.append(f"{base},split=2[c0][c1]")
        if bgt["type"] == "color":
            g.append(f"color=c={bgt.get('color', '#101014')}:s={CW}x{CH}:r={FPS}:d={D:.3f}[bg]")
            g.append("[c1]nullsink")
        elif bgt["type"] == "asset" and bgt.get("asset"):
            a = assets.pick(bgt["asset"], kind="backgrounds", seed=p["moment_id"])
            still = assets.path(a).suffix.lower() in assets.STILL
            inputs += (["-loop", "1"] if still else ["-stream_loop", "-1"]) + ["-t", f"{D:.3f}", "-i", str(assets.path(a))]
            g.append(f"[{n_in}:v]scale={CW}:{CH}:force_original_aspect_ratio=increase,crop={CW}:{CH},fps={FPS},setsar=1[bg]")
            g.append("[c1]nullsink")
            n_in += 1
        else:                                         # blur of the video itself, done small for speed
            dim = float(bgt.get("dim", 0.45))
            sw, sh = CW // 4 // 2 * 2, CH // 4 // 2 * 2
            r = max(2, int(bgt.get("blur", 40)) // 4)
            g.append(f"[c1]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},boxblur={r}:2,"
                     f"scale={CW}:{CH},colorchannelmixer=rr={1 - dim:.2f}:gg={1 - dim:.2f}:bb={1 - dim:.2f}[bg]")
        card = f"[c0]scale={cardw}:{cardh}:flags=lanczos"
        if int(lay.get("card_radius", 0)) > 0:
            from PIL import Image, ImageDraw
            m = Image.new("L", (cardw, cardh), 0)
            ImageDraw.Draw(m).rounded_rectangle([0, 0, cardw - 1, cardh - 1], radius=int(lay["card_radius"]), fill=255)
            mp = rdir / "card_mask.png"
            m.save(mp)
            inputs += ["-loop", "1", "-t", f"{D:.3f}", "-i", str(mp)]
            g.append(f"{card},format=yuva420p[cv];[{n_in}:v]format=gray,scale={cardw}:{cardh}[cm];[cv][cm]alphamerge[card]")
            n_in += 1
        else:
            g.append(f"{card}[card]")
        g.append(f"[bg][card]overlay=x={(CW - cardw) // 2}:y={top}:shortest=1[v0]")
        geo["faces"] = reframe.face_boxes_on_canvas(cut, "card", [], 0, 0, (CW, CH), (cardw / W, (CW - cardw) / 2, top))
        geo["card"] = [(CW - cardw) // 2, top, cardw, cardh]
    cur = "v0"

    # ── grade ──
    gr = t["grade"]
    fx = []
    if any(abs(float(gr.get(k, d)) - d) > 1e-3 for k, d in (("contrast", 1), ("saturation", 1), ("brightness", 0), ("gamma", 1))):
        fx.append(f"eq=contrast={gr.get('contrast', 1)}:saturation={gr.get('saturation', 1)}:"
                  f"brightness={gr.get('brightness', 0)}:gamma={gr.get('gamma', 1)}")
    if gr.get("lut"):
        lut = assets.in_category(gr["lut"], "luts")[0]
        fx.append(f"lut3d=file={_esc(assets.path(lut))}")
    if gr.get("vignette"):
        fx.append("vignette=PI/5")
    if fx:
        g.append(f"[{cur}]{','.join(fx)}[vg]")
        cur = "vg"

    # ── zooms (punch-ins) ──
    res = lambda cue: templates.resolve_time(cue, words_dur, p.get("_words"), gfx.get("hook_end") or 3.0)
    ze = reframe.zoom_expr(t["zooms"], res)
    if ze:
        g.append(f"[{cur}]scale=w='trunc({CW}*({ze})/2)*2':h='trunc({CH}*({ze})/2)*2':eval=frame,"
                 f"crop={CW}:{CH}:x='(iw-{CW})/2':y='(ih-{CH})*0.4'[vz]")
        cur = "vz"

    # ── animated stickers (MOV/WebM with alpha) ──
    for k, o in enumerate(x for x in p["overlays"] if x.get("animated")):
        a = assets.get(o["asset"])
        at = res(o.get("at", "hook_end"))
        dur = float(o.get("dur", 1.5))
        pre = ["-c:v", "libvpx-vp9"] if a.get("alpha_webm") else []
        loop = ["-stream_loop", "-1"] if (a.get("duration") or 0) < dur else []
        inputs += loop + pre + ["-i", str(assets.path(a))]
        ow = int(float(o.get("width", 0.3)) * CW) // 2 * 2
        g.append(f"[{n_in}:v]scale={ow}:-2,format=rgba,setpts=PTS-STARTPTS+{at:.3f}/TB[ov{k}]")
        x = f"{float(o.get('x', 0.5)) * CW:.0f}-w/2"
        y = f"{float(o.get('y', 0.3)) * CH:.0f}-h/2"
        g.append(f"[{cur}][ov{k}]overlay=x={x}:y={y}:enable='between(t,{at:.3f},{at + dur:.3f})':eof_action=pass[va{k}]")
        cur = f"va{k}"
        n_in += 1

    # ── graphics layer, progress bar, finish ──
    g.append(f"[1:v]fps={FPS},format=rgba[gfx]")
    g.append(f"[{cur}][gfx]overlay=0:0:eof_action=pass:format=auto[vgx]")
    cur = "vgx"
    pr = t["progress"]
    tail = []
    if pr.get("enabled"):
        y = int(float(pr.get("y", 0)) * CH)
        tail.append(f"drawbox=x=0:y={y}:w='iw*t/{D:.3f}':h={int(pr.get('height', 8))}:color={pr.get('color', '#FFD400')}@1:t=fill")
    tail += [f"trim=duration={D:.3f}", "format=yuv420p"]
    g.append(f"[{cur}]{','.join(tail)}[vout]")

    ga: list[str] = []
    # ── audio ──
    v = t["voice"]
    va = f"[0:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,highpass=f={int(v.get('highpass', 80))}"
    if v.get("denoise"):
        va += ",afftdn=nf=-25"
    if float(v.get("gain_db", 0)):
        va += f",volume={float(v['gain_db'])}dB"
    va += f",apad=whole_dur={D:.3f}"
    mix = []
    m = t["music"]
    if p["track"]:
        ta = assets.get(p["track"])
        start = float((ta.get("meta") or {}).get("start_at", 0))
        inputs += ["-ss", f"{start:.2f}", "-stream_loop", "-1", "-i", str(assets.path(ta))]
        gain = _lufs_gain(ta, float(m.get("gain_db", -15)) + float((ta.get("meta") or {}).get("gain_db", 0)))
        fi, fo = float(m.get("fade_in", 0.4)), float(m.get("fade_out", 1.2))
        ga.append(f"[{n_in}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={D:.3f},asetpts=PTS-STARTPTS,"
                 f"volume={gain}dB,afade=t=in:st=0:d={fi},afade=t=out:st={max(0, D - fo):.3f}:d={fo}[mus]")
        n_in += 1
        if m.get("duck", True):
            ga.append(f"{va},asplit=2[voice][key]")
            ga.append(f"[mus][key]sidechaincompress=threshold=0.02:ratio={float(m.get('duck_ratio', 8))}:"
                     f"attack=15:release=350:makeup=1[musd]")
            mix += ["[voice]", "[musd]"]
        else:
            ga.append(f"{va}[voice]")
            mix += ["[voice]", "[mus]"]
    else:
        ga.append(f"{va}[voice]")
        mix.append("[voice]")
    for k, x in enumerate(p["sfx"]):
        a = assets.get(x["id"])
        at = res(x["at"])
        ms = int(at * 1000)
        inputs += ["-i", str(assets.path(a))]
        ga.append(f"[{n_in}:a]aresample=48000,aformat=channel_layouts=stereo,volume={_lufs_gain(a, x['gain_db'])}dB,"
                 f"adelay={ms}|{ms}[sx{k}]")
        mix.append(f"[sx{k}]")
        n_in += 1
    I, TP = float(config.settings().get("loudness_lufs", -14)), float(config.settings().get("true_peak_db", -1.5))
    ln = f"loudnorm=I={I}:TP={TP}:LRA=11"
    if measured:
        clamp = lambda v, lo, hi: max(lo, min(hi, float(v)))
        measured = {**measured, "input_i": clamp(measured["input_i"], -99, -0.1),
                    "input_tp": clamp(measured["input_tp"], -99, 99), "input_lra": clamp(measured["input_lra"], 0, 99),
                    "input_thresh": clamp(measured["input_thresh"], -99, -0.1),
                    "target_offset": clamp(measured["target_offset"], -99, 99)}
        ln += (f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}"
               f":measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:linear=true")
    else:
        ln += ":print_format=json"
    ga.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:dropout_transition=0:normalize=0,{ln},"
             f"aresample=48000,atrim=duration={D:.3f}[aout]")
    return inputs, g, ga, geo


def _loudness_pass(inputs: list[str], audio_graph: list[str], rdir: Path) -> dict:
    """Audio-only run of the same mix, to measure it for two-pass loudness normalisation."""
    gfile = rdir / "graph_pass1.txt"
    gfile.write_text(";\n".join(audio_graph), encoding="utf-8")
    cmd = [tools.find("ffmpeg"), "-hide_banner", "-nostats", "-y"] + inputs + _graph_arg(gfile) + \
          ["-map", "[aout]", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **low_priority())
    if r.returncode:
        raise StepError("loudness pass failed:\n" + r.stderr[-1500:])
    m = re.search(r"\{\s*\"input_i\".*?\}", r.stderr, re.S)
    if not m:
        raise StepError("loudness pass printed no measurement")
    return json.loads(m.group(0))


def _encode(cmd: list[str], duration: float, heartbeat, what: str) -> None:
    p = subprocess.Popen(cmd + ["-progress", "pipe:1", "-nostats"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace", **low_priority())
    last = 0.0
    err_tail = []
    import threading
    def drain():
        for line in p.stderr:
            err_tail.append(line)
            del err_tail[:-40]
    th = threading.Thread(target=drain, daemon=True)
    th.start()
    for line in p.stdout:
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                done = int(line.split("=")[1]) / 1e6
            except ValueError:
                continue
            if time.time() - last > 10:
                last = time.time()
                log(f"render {what}: {min(100, done / duration * 100):.0f}%")
                heartbeat()
    code = p.wait()
    th.join(timeout=2)
    if code:
        raise StepError(f"ffmpeg render failed (exit {code}):\n" + "".join(err_tail)[-2000:])


def render(p: dict, force: bool = False, heartbeat=lambda: None) -> dict:
    """Renders a plan (see plan()). Returns the render record; re-uses a finished identical render."""
    from .. import checks
    rdir = RENDERS / p["render_id"]
    rec_f = rdir / "record.json"
    old = read_json(rec_f)
    if old and old.get("status") == "rendered" and (rdir / "video.mp4").exists() and not force:
        return old
    rdir.mkdir(parents=True, exist_ok=True)
    with catalog.claim_dir(rdir, "render", p["render_id"]) as beat:
        def hb():
            beat()
            heartbeat()
        t = templates.load(p["template"])
        idx = read_json(config.MOMENTS_INDEX) or {}
        moment = next((m for m in idx.get("moments", []) if m["id"] == p["moment_id"]), None)
        if not moment:
            raise StepError(f"moment {p['moment_id']} is not in the moment index (run `fp report`)")
        src = catalog.get(p["source_id"])
        video = catalog.video_path(src)
        cut = run_cut({**moment, "s": p["s"], "e": p["e"]})
        hb()
        tr = read_json(config.SOURCES / p["source_id"] / "transcript.json") or {}
        words = [{"w": w["w"], "s": round(w["s"] - p["s"], 3), "e": round(w["e"] - p["s"], 3)}
                 for w in tr.get("words", []) if w["s"] >= p["s"] - 0.05 and w["e"] <= p["e"] + 0.05]
        p["_words"] = words
        gdir = rdir / "gfx"
        shutil.rmtree(gdir, ignore_errors=True)
        faces = face_layout(t, src, cut)
        gfx = graphics.build({**t, "overlays": [o for o in p["overlays"] if not o.get("animated")]}, moment, words,
                             p["duration"], p["hook"], p.get("handle", ""), gdir, [], faces)
        hb()
        inputs, gv, ga, geo = build_graph(p, t, src, video, cut, gfx, rdir, None)
        measured = _loudness_pass(inputs, ga, rdir)
        hb()
        inputs, gv, ga, geo = build_graph(p, t, src, video, cut, gfx, rdir, measured)
        gfile = rdir / "graph.txt"
        gfile.write_text(";\n".join(gv + ga), encoding="utf-8")
        vout = "[vout]"
        enc = encoders.choose()
        out = rdir / "video.part.mp4"
        threads = int(config.settings().get("render_threads", 0) or 0)
        cmd = [tools.find("ffmpeg"), "-hide_banner", "-v", "error", "-y"] + inputs + _graph_arg(gfile) + \
              ["-map", vout, "-map", "[aout]", "-r", str(t["canvas"]["fps"])] + encoders.args(enc) + \
              ["-pix_fmt", "yuv420p", "-g", str(t["canvas"]["fps"] * 2), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
               "-t", f"{p['duration']:.3f}", "-movflags", "+faststart"] + (["-threads", str(threads)] if threads else []) + [str(out)]
        t0 = time.time()
        log(f"render {p['render_id']}: {p['duration']:.0f} s with {enc}")
        _encode(cmd, p["duration"], hb, p["render_id"])
        out.replace(rdir / "video.mp4")
        took = time.time() - t0
        thumb_at = min(p["duration"] - 0.1, max(0.5, (gfx.get("hook_end") or 2) / 2))
        subprocess.run([tools.find("ffmpeg"), "-v", "error", "-y", "-ss", f"{thumb_at:.2f}", "-i", str(rdir / "video.mp4"),
                        "-frames:v", "1", "-vf", "scale=540:-2", str(rdir / "thumb.jpg")], **low_priority())
        shutil.rmtree(gdir, ignore_errors=True)
        p.pop("_words", None)
        rec = {**p, "status": "rendered", "file": "video.mp4", "size": (rdir / "video.mp4").stat().st_size,
               "encoder": enc, "render_seconds": round(took, 1), "machine": config.machine(), "created": now_iso(),
               "measured_mix": measured, "graphics": {k: gfx[k] for k in ("images", "boxes", "raqm", "hook_end")},
               "geometry": {k: v for k, v in geo.items() if k != "faces"}, "face_ratio": cut["face_ratio"],
               "crowd_ratio": cut.get("crowd_ratio"), "detector": cut["detector"]}
        write_json(rdir / "faces.json", geo.get("faces", []))
        write_json(rdir / "plan.json", p)
        rec["checks"] = checks.run(rec, t, geo.get("faces", []))
        write_json(rec_f, rec)
        log(f"render {p['render_id']}: done in {took:.0f} s · checks: "
            f"{'all passed' if rec['checks']['passed'] else ', '.join(rec['checks']['failed'] + rec['checks']['waiting'])}")
        return rec
