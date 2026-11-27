"""Step 2 · audio — one small 16 kHz mono WAV per video. Everything after this works from it.

The WAV lives in this machine's scratch folder (<HOME>/work/<id>/), never in the shared
data folder: an hour of audio is 115 MB and nobody else needs it. Once the transcript is
written it is deleted, unless keep_audio is true.

Also measures the sound (loudness of every 20 ms frame), which the speech step uses to cut
the audio at its quiet points, and which flags silent files early (raw footage may carry
no voice at all).
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from .. import catalog, config, tools
from ..util import StepError, log, run

FRAME = 320          # 20 ms at 16 kHz


def wav_path(source_id: str) -> Path:
    return config.local_dir(source_id) / "audio16k.wav"


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise StepError(f"{path} is not 16 kHz mono 16-bit; delete it and re-run the audio step")
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def frame_db(samples: np.ndarray) -> np.ndarray:
    """RMS level of every 20 ms frame, in dBFS."""
    n = len(samples) // FRAME
    if n == 0:
        return np.full(1, -100.0)
    x = samples[: n * FRAME].astype(np.float32).reshape(n, FRAME) / 32768.0
    rms = np.sqrt(np.mean(x * x, axis=1) + 1e-12)
    return 20 * np.log10(rms)


def sound_stats(db: np.ndarray) -> dict:
    floor = float(np.percentile(db, 10))
    loud = float(np.percentile(db, 95))
    thr = max(floor + 0.35 * (loud - floor), floor + 6)
    return {
        "noise_floor_db": round(floor, 1),
        "loud_db": round(loud, 1),
        "sound_threshold_db": round(thr, 1),
        "sound_ratio": round(float(np.mean(db > thr)), 3),
        "silent": bool(loud < -55 or loud - floor < 6),
    }


def run_audio(src: dict, force: bool = False, heartbeat=lambda: None) -> dict:
    sid = src["id"]
    out = wav_path(sid)
    if not src.get("has_audio"):
        catalog.mark_step(sid, "audio", ok=False, problem="no audio stream in the file")
        raise StepError(f"{src['name']} has no audio stream; nothing to transcribe.")
    if force or not out.exists():
        video = catalog.video_path(src)
        log(f"audio {sid}: extracting from {video.name}")
        tmp = out.with_name("audio16k.part.wav")
        run([tools.find("ffmpeg"), "-y", "-v", "error", "-i", video, "-vn", "-map", "0:a:0",
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", tmp], "audio extraction")
        tmp.replace(out)
    heartbeat()
    stats = sound_stats(frame_db(load_wav(out)))
    stats["seconds"] = round(out.stat().st_size / 32000, 1)
    catalog.mark_step(sid, "audio", ok=True, **stats)
    log(f"audio {sid}: floor {stats['noise_floor_db']} dB, sound in {stats['sound_ratio'] * 100:.0f}% of frames"
        + ("  (SILENT)" if stats["silent"] else ""))
    return stats
