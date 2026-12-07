"""Music for reels: every track's tempo, beats, bars and drops, so cuts land on the beat and the
best shot lands on the drop.

Where tracks come from (all of them are scanned):
- the kits' music folders (`music_dirs` in settings, `{editing_pack}/…` and `{neet_assets}/…` paths);
- assets/_local/music/ — drop the team's own audios here (not in git);
- data/music/uploads/ — tracks added on the studio page.

What `analyse()` finds for a track (cached in data/music/<key>.json):
- **beats:** one tempo for the whole track, found from onsets (bass plus full band), then refined
  to a hundredth of a millisecond so the grid doesn't drift over a reel;
- **bars:** which beat is the "1";
- **energy** per beat (loudness and bass);
- **drops:** beats where the next two bars are much louder than the two before and the level
  jumps on the beat itself (the moment the beat comes back after a build or a break), strongest
  first. The strongest drop also fixes which beat is the "1";
- **hype**, a 0–10 score from tempo, loudness after the drops, bass and drop strength.

`window()` picks where to start the music so a drop lands a given number of beats into a reel.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np

from . import config, tools
from .util import StepError, log, read_json, write_json

SR, HOP, WIN = 22050, 256, 1024
CACHE = config.DATA / "music"
UPLOADS = CACHE / "uploads"
LOCAL = config.REPO / "assets" / "_local" / "music"
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
MIN_TRACK_S = 40                       # shorter files are sound effects, not tracks
DEFAULT_DIRS = ["{editing_pack}/1 Editing Pack/Sfx/background music",
                "{editing_pack}/1 Editing Pack/Sfx/NO COPYRIGHT MUSIC",
                "{neet_assets}/Music"]


def _expand(p: str) -> Path | None:
    kits = config.settings().get("kits") or {}
    for k, v in kits.items():
        p = p.replace("{" + k + "}", str(v))
    return None if "{" in p else Path(p).expanduser()


def sources() -> list[tuple[Path, str]]:
    """(folder, what it is) for every place tracks come from."""
    out = []
    for d in config.settings().get("music_dirs") or DEFAULT_DIRS:
        q = _expand(d)
        if q:
            out.append((q, "kit: " + q.name))
    out += [(LOCAL, "team's own (assets/_local/music)"), (UPLOADS, "added on the studio page")]
    return out


def _source_note(path: Path, where: str) -> str:
    n = path.name
    if n.startswith("ES_"):
        return "Epidemic Sound (needs Arivihan's Epidemic licence)"
    if "NO COPYRIGHT" in str(path) or "background music" in str(path):
        return "YouTube Audio Library (free to use)"
    if "Team Drive" in str(path):
        return "Team's Drive · a released song: add it in the Instagram app, or be sure you have the rights"
    return where


def _decode(path: str | Path, start: float = 0.0, dur: float | None = None) -> np.ndarray:
    cmd = [tools.find("ffmpeg"), "-v", "error", "-ss", f"{start:.3f}"] + (["-t", f"{dur:.3f}"] if dur else []) + \
          ["-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise StepError(f"can't decode {Path(path).name}: {r.stderr[-300:].decode(errors='replace')}")
    return np.frombuffer(r.stdout, np.float32).copy()


def _spectra(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per frame: spectral flux (full band, bass band) on log magnitudes."""
    n = max(0, (len(x) - WIN) // HOP)
    w = np.hanning(WIN).astype(np.float32)
    fr = np.fft.rfftfreq(WIN, 1 / SR)
    low = (fr >= 30) & (fr < 150)
    full_f, low_f, prev = np.zeros(n, np.float32), np.zeros(n, np.float32), None
    for a in range(0, n, 2048):                               # in chunks: whole tracks are long
        idx = np.arange(a, min(n, a + 2048))
        frames = np.stack([x[i * HOP:i * HOP + WIN] for i in idx]) * w
        mag = np.log1p(np.abs(np.fft.rfft(frames, axis=1)) * 10).astype(np.float32)
        if prev is not None:
            mag_prev = np.vstack([prev[None, :], mag[:-1]])
        else:
            mag_prev = np.vstack([mag[:1], mag[:-1]])
        d = np.maximum(0, mag - mag_prev)
        full_f[idx] = d.mean(axis=1)
        low_f[idx] = d[:, low].mean(axis=1)
        prev = mag[-1]
    return full_f, low_f


def _norm(v: np.ndarray) -> np.ndarray:
    v = v - np.median(v)
    s = np.percentile(np.abs(v), 95) or 1.0
    return np.clip(v / s, 0, 4)


def _tempo(onset: np.ndarray) -> tuple[float, float]:
    """(period in frames, phase in frames) for a steady beat, refined so it doesn't drift."""
    c = onset - onset.mean()
    ac = np.correlate(c, c, "full")[len(c) - 1:]
    fps = SR / HOP
    lags = np.arange(len(ac)) / fps
    ok = (lags > 60 / 190) & (lags < 60 / 65)
    prior = np.exp(-0.5 * (np.log2(60 / np.maximum(lags, 1e-6) / 125) / 0.9) ** 2)   # favour 90–170 BPM
    score = np.where(ok, ac * prior, -np.inf)
    p0 = float(np.argmax(score))
    k = int(p0)
    if 0 < k < len(ac) - 1:                                   # parabolic peak
        a, b, cc = ac[k - 1], ac[k], ac[k + 1]
        den = a - 2 * b + cc
        p0 = k + (0.5 * (a - cc) / den if den else 0)
    fps = SR / HOP
    # The autocorrelation can land on a related tempo (×2, ×3/2, ×4/3 …). Try each one in
    # 80–180 BPM and keep the grid the hits really fall on (highest mean onset per beat).
    best = None
    for m in (1, 0.5, 2, 2 / 3, 1.5, 0.75, 4 / 3):
        p = p0 * m
        if not 80 <= 60 * fps / p <= 180:
            continue
        r = _refine(onset, p)
        if r and (best is None or r[0] > best[0] * 1.02):
            best = r
    if best is None:
        best = _refine(onset, p0) or (0, p0, 0.0)
    return best[1], best[2]


def _refine(onset: np.ndarray, p0: float) -> tuple[float, float, float] | None:
    """(mean onset on the grid, period, phase), period searched within ±1.5% of p0, so the grid
    doesn't drift over a whole track."""
    frames = np.arange(len(onset))
    best = None
    for p in np.linspace(p0 * 0.985, p0 * 1.015, 241):
        nb = int((len(onset) - 1) / p)
        if nb < 8:
            continue
        ph = np.linspace(0, p, 48, endpoint=False)
        pos = ph[:, None] + p * np.arange(nb)[None, :]
        sc = np.interp(pos, frames, onset).mean(axis=1)
        j = int(np.argmax(sc))
        if best is None or sc[j] > best[0]:
            best = (float(sc[j]), float(p), float(ph[j]))
    return best


def analyse(path: str | Path, force: bool = False) -> dict:
    path = Path(path)
    st = path.stat()
    key = hashlib.sha1(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}|v4".encode()).hexdigest()[:16]
    cf = CACHE / f"{key}.json"
    if cf.exists() and not force:
        return read_json(cf)
    x = _decode(path)
    if len(x) < SR * 8:
        raise StepError(f"{path.name} is too short to be a track")
    full_f, low_f = _spectra(x)
    onset = 0.5 * _norm(full_f) + 0.5 * _norm(low_f)
    p, ph = _tempo(onset)
    fps = SR / HOP
    period = p / fps
    first = ph / fps
    beats = np.arange(first, len(x) / SR - 0.05, period)
    # loudness and bass per beat
    e_db, b_db = [], []
    fr = np.fft.rfftfreq(4096, 1 / SR)
    lowm = fr < 150
    for t in beats:
        seg = x[int(t * SR):int((t + period) * SR)]
        if len(seg) < 64:
            seg = np.zeros(64, np.float32)
        e_db.append(20 * np.log10(np.sqrt((seg ** 2).mean()) + 1e-9))
        sp = np.abs(np.fft.rfft(seg[:4096], 4096))
        b_db.append(20 * np.log10(sp[lowm].mean() + 1e-9))
    e_db, b_db = np.array(e_db), np.array(b_db)
    energy = e_db + 0.5 * (b_db - np.median(b_db))
    # bars: the beat phase with the most bass onsets is the "1"
    lowo = _norm(low_f)
    at = lambda ts: np.interp(ts * fps, np.arange(len(lowo)), lowo)
    down = int(np.argmax([at(beats[o::4]).sum() for o in range(4)]))
    # drops: beats where the next two bars are far louder than the two before, with a sudden
    # jump on the beat itself (checked on every beat: a drop is the surest "1" a track has)
    loud_ref = np.percentile(energy, 70)
    cand = []
    for b in range(8, len(beats) - 8):
        after, before = energy[b:b + 8].mean(), energy[b - 8:b].mean()
        rise = after - before
        jump = energy[b] - energy[b - 2:b].max()
        bass_rise = b_db[b:b + 8].mean() - b_db[b - 8:b].mean()
        if rise >= 3.0 and after >= loud_ref - 1.0 and jump >= 2.0:
            cand.append({"beat": b, "t": round(float(beats[b]), 3), "rise_db": round(float(rise), 1),
                         "jump_db": round(float(jump), 1), "bass_rise_db": round(float(bass_rise), 1),
                         "score": round(float(rise + 0.5 * max(0, bass_rise) + 0.3 * jump), 1)})
    drops = []
    for c in sorted(cand, key=lambda c: -c["score"]):
        if all(abs(c["beat"] - d["beat"]) >= 16 for d in drops):
            drops.append(c)
    drops = sorted(drops[:6], key=lambda d: -d["score"])
    if drops:                                                 # the strongest drop is on a "1"
        down = drops[0]["beat"] % 4
    bpm = 60 / period
    main = float(np.percentile(e_db, 85))
    hype = (min(1, max(0, (bpm - 85) / 60)) * 3 + min(1, max(0, (main + 22) / 14)) * 3 +
            min(1, (drops[0]["score"] if drops else 0) / 10) * 3 + min(1, max(0, (np.percentile(b_db, 85) - np.median(b_db)) / 12)))
    res = {"file": str(path), "name": path.stem, "duration": round(len(x) / SR, 2), "bpm": round(bpm, 2),
           "period": round(period, 5), "first_beat": round(first, 4), "downbeat": down, "beats": len(beats),
           "drops": drops, "hype": round(float(hype), 1), "loud_db": round(main, 1),
           "energy": [round(float(v), 1) for v in energy]}
    write_json(cf, res)
    return res


def tracks(force: bool = False) -> list[dict]:
    """Every track from every source, analysed, most hype first."""
    out, seen = [], set()
    for folder, where in sources():
        if not folder.exists():
            continue
        for f in sorted(folder.rglob("*")):
            if f.suffix.lower() not in AUDIO_EXT or not f.is_file() or f.stat().st_size < 50_000 or f.resolve() in seen:
                continue
            seen.add(f.resolve())
            try:
                a = analyse(f, force)
            except StepError as e:
                log(f"music: {f.name}: {e}")
                continue
            if a["duration"] < MIN_TRACK_S:
                continue
            out.append({**{k: v for k, v in a.items() if k != "energy"}, "source": _source_note(f, where)})
    return sorted(out, key=lambda t: -t["hype"])


def find(name_or_file: str) -> dict:
    """A track by file path or (part of) its name."""
    p = Path(name_or_file).expanduser()
    if p.exists():
        return {**analyse(p), "source": _source_note(p, "file")}
    hits = [t for t in tracks() if name_or_file.lower() in t["name"].lower()]
    if not hits:
        raise StepError(f"no track matching {name_or_file!r} (see `fp music`)")
    return hits[0]


def window(track: dict, intro_beats: int, after_beats: int) -> dict:
    """Where to start the music so a drop lands `intro_beats` into the reel, with `after_beats` of
    music after it. The strongest drop that fits wins; with no drop, the loudest stretch."""
    period, first = track["period"], track["first_beat"]
    n = track["beats"]
    ok = [d for d in track["drops"] if d["beat"] - intro_beats >= 0 and d["beat"] + after_beats < n - 1]
    if ok:
        d = ok[0]
        b = d["beat"]
    else:
        e = np.array(track.get("energy") or analyse(track["file"])["energy"])
        span = intro_beats + after_beats
        if n <= span + 1:
            raise StepError(f"{track['name']} is too short for a reel of {span} beats")
        sums = np.convolve(e, np.ones(after_beats), "valid")[intro_beats:n - after_beats - 1]
        b = intro_beats + int(np.argmax(sums))
        b -= (b - track["downbeat"]) % 4
        b = max(intro_beats, b)
        d = None
    start_beat = b - intro_beats
    return {"start": round(first + start_beat * period, 4), "period": period, "bpm": track["bpm"],
            "drop_beat_in_track": b, "drop_in_track": round(first + b * period, 3),
            "drop_at": round(intro_beats * period, 3), "drop": d}


def summary() -> str:
    rows = tracks()
    if not rows:
        return "No tracks found. Put tracks in the kits' music folders or assets/_local/music/."
    lines = [f"{'hype':>4}  {'BPM':>5}  {'len':>5}  drops (s)            track · source"]
    for t in rows:
        ds = ", ".join(f"{d['t']:.0f}" for d in t["drops"][:4]) or "—"
        lines.append(f"{t['hype']:>4}  {t['bpm']:>5.1f}  {t['duration']:>4.0f}s  {ds:<20} {t['name']} · {t['source']}")
    return "\n".join(lines)
