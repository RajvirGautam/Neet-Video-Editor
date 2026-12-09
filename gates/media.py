"""Measurements of a finished file: the probe, ONE decoding pass that every picture/sound gate reads, the MP4
box order, and frame statistics. Everything here measures; nothing changes the file.

The single pass decodes the whole video once, at low priority, and reports:
  decode errors (ffmpeg's [error] lines), black stretches (blackdetect), frozen stretches (freezedetect),
  silences (silencedetect) and EBU R128 loudness with true peak (ebur128).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

FFMPEG = FFPROBE = None


def _tools() -> tuple[str, str]:
    global FFMPEG, FFPROBE
    if FFMPEG is None:
        try:
            from fanpages import tools
            FFMPEG, FFPROBE = tools.find("ffmpeg"), tools.find("ffprobe")
        except Exception:                                # noqa: BLE001  a machine without the pipeline's tools folder
            import shutil
            FFMPEG, FFPROBE = shutil.which("ffmpeg") or "ffmpeg", shutil.which("ffprobe") or "ffprobe"
    return FFMPEG, FFPROBE


def _low() -> dict:
    try:
        from fanpages.util import low_priority
        return low_priority()
    except Exception:                                    # noqa: BLE001
        return {}


def _rate(s: str | None) -> float | None:
    try:
        n, d = (s or "0/0").split("/")
        return float(n) / float(d) if float(d) else None
    except (ValueError, ZeroDivisionError):
        return None


def probe(video: Path) -> dict:
    _, fp = _tools()
    r = subprocess.run([fp, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    if r.returncode:
        raise ValueError(f"ffprobe can't read it: {(r.stderr or '').strip()[-300:]}")
    j = json.loads(r.stdout or "{}")
    streams = j.get("streams") or []
    vs = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    aus = [s for s in streams if s.get("codec_type") == "audio"]
    v, a = (vs[0] if vs else {}), (aus[0] if aus else {})
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if not rot and (v.get("tags") or {}).get("rotate"):
        rot = int(float(v["tags"]["rotate"]))
    fmt = j.get("format") or {}
    dur = float(fmt.get("duration") or 0) or None
    return {
        "n_video": len(vs), "n_audio": len(aus), "duration": dur, "bytes": int(fmt.get("size") or video.stat().st_size),
        "format": fmt.get("format_name", ""), "bit_rate": int(fmt.get("bit_rate") or 0),
        "w": int(v.get("width") or 0), "h": int(v.get("height") or 0), "vcodec": v.get("codec_name", ""),
        "pix_fmt": v.get("pix_fmt", ""), "sar": v.get("sample_aspect_ratio") or "1:1",
        "fps": _rate(v.get("r_frame_rate")), "avg_fps": _rate(v.get("avg_frame_rate")), "rotation": rot,
        "v_duration": float(v.get("duration") or 0) or None,
        "acodec": a.get("codec_name", ""), "sample_rate": int(a.get("sample_rate") or 0),
        "channels": int(a.get("channels") or 0), "a_duration": float(a.get("duration") or 0) or None,
    }


def box_order(video: Path) -> list[str]:
    """The MP4's top-level boxes in file order (ftyp, moov, mdat …); [] when it isn't an ISO-BMFF file."""
    out = []
    size = video.stat().st_size
    with video.open("rb") as f:
        pos = 0
        while pos + 8 <= size and len(out) < 64:
            f.seek(pos)
            hdr = f.read(8)
            n, typ = int.from_bytes(hdr[:4], "big"), hdr[4:8].decode("latin-1")
            if n == 1:
                n = int.from_bytes(f.read(8), "big")
            elif n == 0:
                n = size - pos
            if n < 8 or not typ.isprintable():
                break
            out.append(typ)
            pos += n
    return out


_ERR_SKIP = re.compile(r"deprecated|Last message repeated|Guessed Channel Layout", re.I)


def analyse(video: Path, *, noise_db: float = -50, silence_min: float = 1.0, freeze_min: float = 1.0,
            freeze_noise_db: float = -55, black_min: float = 0.25) -> dict:
    """One full decode. Times are seconds from the start; an interval still open at the end runs to `end`."""
    ff, _ = _tools()
    info = probe(video)
    graph = []
    if info["n_video"]:
        graph.append(f"[0:v:0]scale=270:-2,blackdetect=d={black_min}:pix_th=0.10,"
                     f"freezedetect=n={freeze_noise_db}dB:d={freeze_min}[v]")
    if info["n_audio"]:
        graph.append(f"[0:a:0]silencedetect=n={noise_db}dB:d={silence_min},ebur128=peak=true:framelog=quiet[a]")
    if not graph:
        raise ValueError("no video or audio stream to decode")
    cmd = [ff, "-hide_banner", "-nostats", "-loglevel", "level+info", "-i", str(video),
           "-filter_complex", ";".join(graph)]
    for lab in ("v", "a"):
        if f"[{lab}]" in "".join(graph):
            cmd += ["-map", f"[{lab}]"]
    cmd += ["-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200, **_low())
    log = r.stderr or ""
    end = info["duration"] or 0.0
    errors = [ln.split("] ", 1)[-1].strip() for ln in log.splitlines()
              if ln.startswith("[error]") or ln.startswith("[fatal]") or "[error]" in ln[:40]]
    errors = [e for e in errors if not _ERR_SKIP.search(e)]
    if r.returncode and not errors:
        errors = [f"ffmpeg stopped with code {r.returncode}"]

    def pairs(start_pat: str, end_pat: str) -> list[list[float]]:
        out, open_at = [], None
        for ln in log.splitlines():
            m = re.search(start_pat, ln)
            if m:
                open_at = float(m.group(1))
                continue
            m = re.search(end_pat, ln)
            if m and open_at is not None:
                out.append([round(open_at, 2), round(float(m.group(1)), 2)])
                open_at = None
        if open_at is not None:
            out.append([round(open_at, 2), round(end, 2)])
        return out

    black = [[round(float(a), 2), round(float(b), 2)]
             for a, b in re.findall(r"black_start:\s*(-?[\d.]+)\s+black_end:\s*(-?[\d.]+)", log)]
    freezes = pairs(r"freezedetect\.freeze_start:\s*(-?[\d.]+)", r"freezedetect\.freeze_end:\s*(-?[\d.]+)")
    silences = pairs(r"silence_start:\s*(-?[\d.]+)", r"silence_end:\s*(-?[\d.]+)")
    summ = log[log.rfind("Summary:"):] if "Summary:" in log else ""
    i = re.search(r"I:\s*(-?[\d.]+)\s*LUFS", summ)
    tp = re.search(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summ)
    return {"errors": errors[:20], "n_errors": len(errors), "black": black, "freezes": freezes, "silences": silences,
            "lufs": float(i.group(1)) if i else None,
            "true_peak": (float(tp.group(1)) if tp and tp.group(1) != "-inf" else None), "end": end}


def frame(video: Path, t: float, width: int = 270):
    """One frame as an RGB numpy array (small: statistics only)."""
    import numpy as np
    ff, _ = _tools()
    r = subprocess.run([ff, "-v", "error", "-ss", f"{max(0.0, t):.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", f"scale={width}:-2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=120)
    raw = r.stdout
    if not raw:
        return None
    h = len(raw) // (width * 3)
    return np.frombuffer(raw[:h * width * 3], dtype=np.uint8).reshape(h, width, 3)


def paper_stats(img) -> dict:
    """How much of a frame looks like a sheet of paper: bright, low-saturation pixels."""
    import numpy as np
    x = img.astype(np.float32) / 255.0
    mx, mn = x.max(axis=2), x.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    luma = 0.299 * x[..., 0] + 0.587 * x[..., 1] + 0.114 * x[..., 2]
    paper = (luma > 0.62) & (sat < 0.22)
    return {"bright": round(float(paper.mean()), 3), "saturation": round(float(sat.mean()), 3),
            "luma": round(float(luma.mean()), 3)}
