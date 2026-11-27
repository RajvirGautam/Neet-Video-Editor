"""Step 3 · speech — Hindi/Hinglish speech to text with the time of every word (whisper.cpp).

Method (from arts-reels' clock, adapted for hour-long raw footage):
  * Whole-file decoding drifts on long audio (HIN-C14-4M-02: the last word landed 10 s past
    the end of the clip). So the audio is cut into pieces of 12–28 s, each cut placed at the
    quietest moment near the target length, and every piece is decoded on its own. A piece is
    under whisper's 30 s window, so it decodes in one pass and cannot drift.
  * Pieces with no sound in them are not decoded at all (saves time, and whisper invents
    words over silence and music).
  * All pieces go to one whisper-cli process per batch (several -f/-of pairs), so the model
    loads once per batch rather than once per piece.
  * Known whisper.cpp failures are filtered: three or more words on one start time (a phrase
    repeated from memory), times that jump back, words stretched over seconds, one character
    repeated, and the stock phrases it hallucinates over music or silence.

Writes data/sources/<id>/transcript.json, transcript.txt (readable) and transcript.srt.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
import wave
from pathlib import Path

import numpy as np

from .. import catalog, config, tools
from ..util import StepError, log, read_json, srt_ts, ts, write_json
from .audio import FRAME, frame_db, load_wav, sound_stats, wav_path

SR = 16000
FPS = SR // FRAME          # 50 frames a second

# whole-piece outputs whisper produces over music, noise or silence
HALLUCINATIONS = {
    "धन्यवाद", "धन्यवाद।", "शुक्रिया", "thank you", "thank you.", "thanks for watching",
    "please subscribe", "subscribe", "like and subscribe", "सब्सक्राइब", "सब्सक्राइब करें",
    "चैनल को सब्सक्राइब करें", "you", "bye", "bye.", "हाँ", "हम्म",
}
TAG = re.compile(r"^[\[\(（*♪♫].*|.*[\]\)）♪♫]$")
SENT_END = re.compile(r"[।?!.]$")


# ── cutting the audio into pieces ─────────────────────────────────────────────
def plan_pieces(db: np.ndarray, thr: float) -> list[tuple[int, int]]:
    """Frame ranges [a, b) of 12–28 s, each cut at the quietest moment near the target."""
    s = config.settings()
    lo, tgt, hi = (int(s[k] * FPS) for k in ("chunk_min_s", "chunk_target_s", "chunk_max_s"))
    smooth = np.convolve(db, np.ones(15) / 15, mode="same")      # 300 ms
    n = len(db)
    pieces, a = [], 0
    while a < n:
        if n - a <= hi:
            pieces.append((a, n))
            break
        win = smooth[a + lo: a + hi]
        idx = np.arange(a + lo, a + hi)
        score = win + 0.15 * np.abs(idx - (a + tgt)) / FPS          # quiet first, near the target second
        b = int(idx[int(np.argmin(score))])
        pieces.append((a, b))
        a = b
    return [(a, b) for a, b in pieces if b - a >= FPS // 2 and float(smooth[a:b].max()) > thr]


def write_piece(samples: np.ndarray, a: int, b: int, path: Path) -> None:
    pad = np.zeros(int(0.2 * SR), dtype=np.int16)                 # a little silence either side helps whisper
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(np.concatenate([pad, samples[a * FRAME: b * FRAME], pad]).tobytes())


# ── whisper.cpp ───────────────────────────────────────────────────────────────
def whisper_batch(wavs: list[Path], on_piece=None) -> None:
    exe = tools.whisper_cli()
    model = config.whisper_model_path()
    if not model.exists():
        raise StepError(f"Whisper model not found at {model}. Run `python -m fanpages setup`.")
    cmd = [exe, "-m", str(model), "-l", config.get("whisper_language"), "-ml", "1", "-sow", "-oj", "-np", "-sns",
           "-t", str(config.whisper_threads()), "-bs", str(config.get("whisper_beam")),
           "-bo", str(config.get("whisper_beam"))]
    if not config.settings().get("whisper_fallback", False):
        # No temperature fallback: whisper re-decodes "unsure" stretches up to 5 more times, which on
        # Hinglish was ~4/5 of the time for the same words (M3, 2026-11-27: 66 s → 13 s for 44 s of
        # audio, text identical). Repeat loops it might have rescued are filtered in clean().
        cmd.append("-nf")
    if config.get("whisper_prompt"):
        cmd += ["--prompt", config.get("whisper_prompt")]
    for w in wavs:
        cmd += ["-f", str(w), "-of", str(w.with_suffix(""))]
    # whisper writes each piece's JSON as soon as that piece is done; report them as they land, so
    # progress, the resume point and the claim's heartbeat move per piece, not per batch (a batch on
    # a slow CPU-only PC can take longer than the claim's stale timeout).
    errlog = wavs[0].with_name("whisper.stderr.txt")
    reported = 0
    with errlog.open("w", encoding="utf-8", errors="replace") as err:
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err)
        try:
            while True:
                code = p.poll()
                while reported < len(wavs) and wavs[reported].with_suffix(".json").exists() and (
                        code is not None or reported + 1 < len(wavs) and wavs[reported + 1].with_suffix(".json").exists()
                        or _settled(wavs[reported].with_suffix(".json"))):
                    if on_piece:
                        on_piece(reported)
                    reported += 1
                if code is not None:
                    break
                time.sleep(0.5)
        except BaseException:
            p.kill()
            raise
    if code:
        raise StepError("whisper-cli failed:\n" + errlog.read_text(encoding="utf-8", errors="replace")[-1500:])
    while on_piece and reported < len(wavs):
        on_piece(reported)
        reported += 1


def _settled(path: Path) -> bool:
    """A JSON whisper finished writing: it parses."""
    try:
        json.loads(path.read_bytes().decode("utf-8", "replace"))
        return True
    except (ValueError, OSError):
        return False


def read_words(json_path: Path) -> list[dict]:
    seg = json.loads(json_path.read_bytes().decode("utf-8", "replace")).get("transcription", [])
    return [{"w": t["text"].strip(), "s": t["offsets"]["from"] / 1000, "e": t["offsets"]["to"] / 1000}
            for t in seg if t.get("text", "").strip()]


def clean(raw: list[dict]) -> tuple[list[dict], int]:
    """Returns the kept words and how many non-speech tags ([संगीत], (music), ♪) whisper wrote."""
    tags = sum(1 for w in raw if TAG.match(w["w"]))
    raw = [w for w in raw if not TAG.match(w["w"]) and "�" not in w["w"]]
    out, i = [], 0
    while i < len(raw):
        j = i
        while j + 1 < len(raw) and abs(raw[j + 1]["s"] - raw[i]["s"]) < 0.02:
            j += 1
        if j - i >= 2:                                   # 3+ words on one start time: a recited phrase
            i = j + 1
            continue
        w = raw[i]
        i += 1
        if out and w["s"] < out[-1]["s"]:
            continue                                     # jumps back in time
        bare = w["w"].strip(" ,.।?!-")
        if not bare or w["e"] - w["s"] > 2.5 or (len(bare) > 2 and len(set(bare)) <= 1):
            continue                                     # degenerate token
        if len(out) >= 2 and out[-1]["w"] == w["w"] and out[-2]["w"] == w["w"]:
            continue                                     # a word looping
        out.append(w)
    text = " ".join(w["w"] for w in out).strip().lower()
    if text.strip(" .।!") in {h.strip(" .।!") for h in HALLUCINATIONS}:
        return [], tags + 1
    return out, tags


# ── lines ─────────────────────────────────────────────────────────────────────
def make_lines(words: list[dict]) -> list[dict]:
    gap, max_len = config.get("line_gap_s"), config.get("line_max_s")
    lines, cur = [], []
    for k, w in enumerate(words):
        if cur and (w["s"] - words[k - 1]["e"] > gap or w["e"] - words[cur[0]]["s"] > max_len):
            lines.append(cur)
            cur = []
        cur.append(k)
        if SENT_END.search(w["w"]) and w["e"] - words[cur[0]]["s"] > 1.5:
            lines.append(cur)
            cur = []
    if cur:
        lines.append(cur)
    return [{"i": n, "s": words[ix[0]]["s"], "e": words[ix[-1]]["e"], "w0": ix[0], "w1": ix[-1] + 1,
             "text": " ".join(words[k]["w"] for k in ix)} for n, ix in enumerate(lines)]


def verdict(n_words: int, speech_s: float, duration: float, tags: int, pieces_decoded: int) -> str:
    if n_words < 15 or speech_s < 10:
        return "none"
    if speech_s / max(duration, 1) < 0.15:
        return "little"
    return "ok"


# ── the step ──────────────────────────────────────────────────────────────────
def engine() -> dict:
    return {"engine": "whisper.cpp", "build": config.get("whisper_build"), "variant": tools.whisper_variant(),
            "model": config.whisper_model_path().name, "language": config.get("whisper_language"),
            "beam": config.get("whisper_beam"), "fallback": bool(config.settings().get("whisper_fallback")),
            "machine": config.machine(), "platform": config.platform_tag()}


def run_speech(src: dict, force: bool = False, heartbeat=lambda: None) -> dict:
    sid = src["id"]
    d = config.source_dir(sid)
    out = d / "transcript.json"
    if out.exists() and not force:
        log(f"speech {sid}: already transcribed (use --force to redo)")
        return json.loads(out.read_text(encoding="utf-8"))
    wav = wav_path(sid)
    if not wav.exists():
        raise StepError(f"no audio on this machine for {sid}; run the audio step first")

    samples = load_wav(wav)
    duration = len(samples) / SR
    db = frame_db(samples)
    stats = sound_stats(db)
    pieces = plan_pieces(db, stats["sound_threshold_db"])
    eng = engine()

    # resume point: what this machine already decoded of this exact plan
    local = config.local_dir(sid)
    partial_f = local / "speech_partial.json"
    plan_hash = hashlib.sha1(json.dumps([pieces, eng["model"], eng["language"], eng["beam"], eng["fallback"],
                                         config.get("whisper_prompt")]).encode()).hexdigest()[:12]
    partial = read_json(partial_f, {}) or {}
    done = partial.get("done", {}) if partial.get("plan") == plan_hash and not force else {}
    log(f"speech {sid}: {duration / 60:.1f} min of audio → {len(pieces)} pieces with sound"
        + (f", resuming after {len(done)} done" if done else "") + f"  [{eng['variant']}]")

    work = local / "pieces"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    batch = max(1, int(config.get("whisper_batch")))
    todo = [k for k in range(len(pieces)) if str(k) not in done]
    import time as _t
    t0 = _t.time()
    audio_done = 0.0
    last_log = 0.0
    try:
        for b0 in range(0, len(todo), batch):
            ks = todo[b0: b0 + batch]
            paths = []
            for k in ks:
                a, b = pieces[k]
                p = work / f"p{k:05d}.wav"
                write_piece(samples, a, b, p)
                paths.append(p)
            def landed(j, ks=ks, paths=paths):
                nonlocal audio_done, last_log
                k, p = ks[j], paths[j]
                a, b = pieces[k]
                got, t = clean(read_words(p.with_suffix(".json")))
                off, end = a / FPS - 0.2, b / FPS                 # -0.2 undoes the padding
                got = [{"w": w["w"], "s": round(max(a / FPS, w["s"] + off), 3),
                        "e": round(min(end, w["e"] + off), 3)} for w in got]
                done[str(k)] = {"words": [w for w in got if w["e"] > w["s"]], "tags": t}
                audio_done += (b - a) / FPS
                write_json(partial_f, {"plan": plan_hash, "done": done})
                heartbeat()
                if _t.time() - last_log > 20 or len(done) == len(pieces):
                    last_log = _t.time()
                    speed = audio_done / max(_t.time() - t0, 1e-6)
                    left = sum((pieces[x][1] - pieces[x][0]) / FPS for x in range(len(pieces)) if str(x) not in done)
                    log(f"speech {sid}: {len(done)}/{len(pieces)} pieces · {speed:.1f}x realtime"
                        + (f" · ~{left / speed / 60:.0f} min left" if left else ""))

            whisper_batch(paths, on_piece=landed)
            for p in paths:
                p.unlink(missing_ok=True)
                p.with_suffix(".json").unlink(missing_ok=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    words, tags, piece_log = [], 0, []
    for k, (a, b) in enumerate(pieces):
        rec = done.get(str(k), {"words": [], "tags": 0})
        words += rec["words"]
        tags += rec["tags"]
        piece_log.append({"s": round(a / FPS, 2), "e": round(b / FPS, 2), "words": len(rec["words"]), "tags": rec["tags"]})
    words.sort(key=lambda w: w["s"])
    lines = make_lines(words)
    speech_s = sum(l["e"] - l["s"] for l in lines)
    v = verdict(len(words), speech_s, duration, tags, len(pieces))
    data = {
        "source_id": sid, "name": src["name"], "teacher": src.get("teacher"),
        "duration": round(duration, 3), **eng, "speech": v, "speech_seconds": round(speech_s, 1),
        "non_speech_tags": tags, "sound": stats, "pieces": piece_log, "words": words, "lines": lines,
    }
    write_json(out, data)
    (d / "transcript.txt").write_text(
        f"# {src['name']}  ({sid})  teacher: {src.get('teacher')}  {ts(duration)}  speech: {v}\n\n"
        + "\n".join(f"L{l['i']:<5} [{ts(l['s'])} – {ts(l['e'])}]  {l['text']}" for l in lines) + "\n",
        encoding="utf-8")
    (d / "transcript.srt").write_text(
        "\n".join(f"{n + 1}\n{srt_ts(l['s'])} --> {srt_ts(l['e'])}\n{l['text']}\n" for n, l in enumerate(lines)),
        encoding="utf-8")
    catalog.mark_step(sid, "speech", ok=True, speech=v, words=len(words), lines=len(lines),
                      speech_seconds=round(speech_s, 1), pieces=len(pieces), non_speech_tags=tags,
                      variant=eng["variant"], model=eng["model"])
    partial_f.unlink(missing_ok=True)
    if not config.get("keep_audio"):
        wav.unlink(missing_ok=True)
    log(f"speech {sid}: {len(words)} words in {len(lines)} lines, {speech_s / 60:.1f} min of speech → {v}")
    return data
