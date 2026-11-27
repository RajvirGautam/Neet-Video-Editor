"""The H.264 encoder each machine renders with.

Hardware encoders first, because they leave the CPU free (this pipeline shares machines
with other work): VideoToolbox on a Mac, NVENC (NVIDIA), Quick Sync (Intel) or AMF (AMD) on
Windows/Linux. Each candidate is tried on a tiny test encode once; the first that works is
cached in <HOME>/tools.json. libx264 (CPU) is the fallback everywhere. `render_encoder` in
settings forces one.
"""
from __future__ import annotations

import subprocess

from .. import config, tools
from ..util import log, read_json, write_json

ARGS = {
    "h264_videotoolbox": ["-c:v", "h264_videotoolbox", "-b:v", "{bitrate}", "-maxrate", "{maxrate}",
                          "-profile:v", "high", "-allow_sw", "1"],
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "{bitrate}",
                   "-maxrate", "{maxrate}", "-profile:v", "high"],
    "h264_qsv": ["-c:v", "h264_qsv", "-global_quality", "22", "-preset", "medium", "-profile:v", "high"],
    "h264_amf": ["-c:v", "h264_amf", "-quality", "quality", "-rc", "vbr_peak", "-b:v", "{bitrate}",
                 "-maxrate", "{maxrate}"],
    "libx264": ["-c:v", "libx264", "-preset", "{preset}", "-crf", "{crf}", "-profile:v", "high"],
}


def _works(enc: str) -> bool:
    r = subprocess.run([tools.find("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=1080x1920:d=0.2",
                        "-pix_fmt", "yuv420p", "-c:v", enc, "-b:v", "4M", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=60)
    return r.returncode == 0


def choose(force: bool = False) -> str:
    want = config.settings().get("render_encoder", "auto")
    if want and want != "auto":
        return want
    rec = read_json(tools.TOOLS_FILE, {}) or {}
    if rec.get("encoder") and not force:
        return rec["encoder"]
    cands = ["h264_videotoolbox"] if config.IS_MAC else ["h264_nvenc", "h264_qsv", "h264_amf"]
    enc = next((c for c in cands if _works(c)), "libx264")
    rec["encoder"] = enc
    write_json(tools.TOOLS_FILE, rec)
    log(f"render: using the {enc} encoder on this machine")
    return enc


def args(enc: str) -> list[str]:
    s = config.settings()
    vals = {"bitrate": s.get("render_bitrate", "12M"), "maxrate": s.get("render_maxrate", "18M"),
            "preset": s.get("render_preset", "medium"), "crf": str(s.get("render_crf", 20))}
    return [a.format(**vals) for a in ARGS.get(enc, ARGS["libx264"])]
