"""Cut the silence before his first word and after his last (the user's note, 15 Dec 2026), never into a word.

`speech_span` hears where the voice really starts and stops (ffmpeg silencedetect; a breath or click shorter
than BLIP inside the silence doesn't count as speech). `trim_take` keeps PRE_ROLL before the first word and
POST_ROLL after the last, writes take.mp4 again (the original kept as take_raw.mp4) and moves every time in
words.json, take.json and plan.json by the same amount, so captions and cards stay on their words.
Run by `av take` on every new take; `av trim <slug>` does it to a reel that is already planned.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from .common import ffprobe, log, read_json, write_json

NOISE_DB = -40          # quieter than this is silence
MIN_SIL = 0.25          # silences shorter than this are pauses inside speech
BLIP = 0.12             # a sound this short inside the lead-in or tail is a breath or click, not a word
PRE_ROLL = 0.15         # kept before the first word, so its start is never clipped
POST_ROLL = 0.40        # kept after the last word, so it ends naturally
WORTH = (0.30, 0.50)    # trim only if at least this much silence is at the start / the end


def silences(path: Path) -> list[tuple[float, float]]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                        f"silencedetect=noise={NOISE_DB}dB:d={MIN_SIL}", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out, start = [], None
    for ln in r.stderr.splitlines():
        m = re.search(r"silence_start: ([\d.]+)", ln)
        if m:
            start = float(m.group(1))
        m = re.search(r"silence_end: ([\d.]+)", ln)
        if m and start is not None:
            out.append((start, float(m.group(1))))
            start = None
    if start is not None:
        out.append((start, ffprobe(path)["duration"]))
    return out


def speech_span(path: Path) -> tuple[float, float, float]:
    """(first speech, last speech, length of the file)."""
    dur = ffprobe(path)["duration"]
    sil = silences(path)
    a, b = 0.0, dur
    if sil and sil[0][0] <= 0.05:
        a, k = sil[0][1], 1
        while k < len(sil) and sil[k][0] - a < BLIP:          # a blip, then silence again: still the lead-in
            a, k = sil[k][1], k + 1
    if sil and sil[-1][1] >= dur - 0.05:
        b, k = sil[-1][0], len(sil) - 2
        while k >= 0 and b - sil[k][1] < BLIP:
            b, k = sil[k][0], k - 1
    if b <= a:
        return 0.0, dur, dur
    return a, b, dur


def _shift(o, off: float, keys=("from", "to", "at", "s", "e", "start_at")):
    """Every time in a plan (from/to/at, word s/e) moved back by off; nothing goes below 0."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k in keys and isinstance(v, (int, float)) and not isinstance(v, bool):
                o[k] = round(max(0.0, v - off), 2)
            else:
                _shift(v, off, keys)
    elif isinstance(o, list):
        for v in o:
            _shift(v, off, keys)


def _after_voice(words: list[dict], v0: float, per: float = 0.12) -> None:
    """whisper sometimes squeezes the opening words into the silence before he speaks; after the cut they pile up
    near 0 s. Find the first word with room for every word before it (`per` s each) after his voice starts at v0,
    and spread the ones before it evenly from v0 to it."""
    k = next((i for i, w in enumerate(words) if i and w.get("s") is not None and w["s"] >= v0 + per * i), None)
    if not k or all(w.get("s") is not None and w["s"] >= v0 - 0.01 for w in words[:k]) and \
            all(words[i + 1]["s"] - words[i]["s"] >= per * 0.5 for i in range(k - 1)):
        return                                         # nothing squeezed
    end, step = words[k]["s"], (words[k]["s"] - v0) / k
    for i in range(k):
        words[i]["s"] = round(v0 + i * step, 2)
        words[i]["e"] = round(v0 + (i + 1) * step, 2) if i + 1 < k else round(end, 2)


def trim_take(rdir: Path, force: bool = False) -> dict | None:
    """Cut take.mp4 to the speech plus a little air. Returns {cut_start, cut_end, new length} or None."""
    take = rdir / "take.mp4"
    a, b, dur = speech_span(take)
    t0, t1 = max(0.0, a - PRE_ROLL), min(dur, b + POST_ROLL)
    if not force and t0 < WORTH[0] and dur - t1 < WORTH[1]:
        log(f"silence: {a:.2f} s before his first word, {dur - b:.2f} s after the last; nothing to cut")
        return None
    raw = rdir / "take_raw.mp4"
    if not raw.exists():
        shutil.copyfile(take, raw)
    tmp = rdir / "take_trim.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t0:.3f}", "-i", str(take), "-t", f"{t1 - t0:.3f}",
                    "-c:v", "libx264", "-crf", "12", "-preset", "medium", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(tmp)], check=True)
    tmp.replace(take)
    new = ffprobe(take)["duration"]
    log(f"silence: cut {t0:.2f} s from the start and {dur - t1:.2f} s from the end (take {dur:.1f} s -> {new:.1f} s)")
    wj = read_json(rdir / "words.json")
    if wj:
        _shift(wj.get("words"), t0)
        _shift(wj.get("heard"), t0)
        _after_voice(wj.get("words") or [], a - t0)
        for k in ("voice_start", "voice_end"):
            if isinstance(wj.get(k), (int, float)):
                wj[k] = round(min(new, max(0.0, wj[k] - t0)), 2)
        write_json(rdir / "words.json", wj)
    tj = read_json(rdir / "take.json")
    if tj:
        tj["duration"] = new
        tj["trimmed"] = {"start": round(t0, 3), "end": round(t1, 3), "of": round(dur, 3)}
        write_json(rdir / "take.json", tj)
    pj = read_json(rdir / "plan.json")
    if pj:
        _shift(pj, t0)
        for k in ("voice_end", "duration"):
            if isinstance(pj.get(k), (int, float)):
                pj[k] = round(min(new, pj[k] - t0), 2)
        write_json(rdir / "plan.json", pj)
    return {"cut_start": round(t0, 3), "cut_end": round(dur - t1, 3), "length": new}
