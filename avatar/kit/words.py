"""The word clock: every word of the approved script on the moment the teacher says it, and how much of
the script the take really says.

whisper.cpp (the repo's own, the same model as the fan pages) hears the TIMES well and the WORDS badly:
for Hinglish it writes Devanagari one moment and Roman the next. So what it heard is never shown on
screen. The captions spell the script as the team typed it; whisper only says when each word was spoken.

Both sides are reduced to a consonant skeleton in Latin letters (vowels dropped, aspirates merged, the
places Devanagari, Urdu and Roman spellings disagree) and aligned end to end (Needleman-Wunsch), the
method the PYQ kit's tools/whisper_align.py proved on Hindi takes (16 Nov 2026). One misheard word
can't move a caption far, because the whole script is aligned in one pass.

The share of the script's consonants that line up with what was heard is the SCRIPT MATCH. HeyGen reads
the script word for word, so a low match means the take is not the approved script (a wrong paste, a
missing paragraph): `checks` stops the reel below 0.70 (the user lowered it from 0.80 on 15 Dec 2026: right takes failed).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from .common import KitError, log, run

DEV = {**dict.fromkeys("कखक़ख़", "k"), **dict.fromkeys("गघग़", "g"), **dict.fromkeys("चछ", "c"),
       **dict.fromkeys("जझज़", "j"), **dict.fromkeys("टठतथ", "t"), **dict.fromkeys("डढदध", "d"),
       **dict.fromkeys("ड़ढ़", "r"), **dict.fromkeys("ङञणनऩ", "n"), **dict.fromkeys("पफफ़", "p"),
       **dict.fromkeys("बभ", "b"), "म": "m", "य": "y", **dict.fromkeys("रऱ", "r"), "ल": "l", "व": "v",
       **dict.fromkeys("शषस", "s"), "ह": "h", "ं": "n", "ँ": "n", "ऋ": "r", "ृ": "r"}
URD = {"ب": "b", "پ": "p", "ت": "t", "ٹ": "t", "ث": "s", "ج": "j", "چ": "c", "ح": "h", "خ": "k", "د": "d",
       "ڈ": "d", "ذ": "j", "ر": "r", "ڑ": "r", "ز": "j", "ژ": "j", "س": "s", "ش": "s", "ص": "s", "ض": "j",
       "ط": "t", "ظ": "j", "غ": "g", "ف": "p", "ق": "k", "ک": "k", "ك": "k", "گ": "g", "ل": "l", "م": "m",
       "ن": "n", "ں": "n", "و": "v", "ہ": "h", "ه": "h", "ی": "y", "ي": "y", "ے": "y"}
ROMAN = [("sh", "s"), ("ch", "c"), ("kh", "k"), ("gh", "g"), ("th", "t"), ("dh", "d"), ("ph", "p"),
         ("bh", "b"), ("jh", "j"), ("z", "j"), ("f", "p"), ("w", "v"), ("q", "k"), ("x", "ks")]
PUNCT = re.compile(r"^[\"'“”‘’(\[]+|[\"'“”‘’)\],.;:।—–-]+$")


def skeleton(word: str) -> str:
    out: list[str] = []
    w = word.lower()
    if re.search(r"[a-z]", w):
        for a, b in ROMAN:
            w = w.replace(a, b)
        out = [ch for ch in w if ch in "bcdgjklmnprstvy" or (ch == "h" and not out)]
    else:
        for ch in w:
            if ch in DEV:
                out.append(DEV[ch])
            elif ch in URD:
                out.append(URD[ch])
    return re.sub(r"(.)\1+", r"\1", "".join(out))


def align(a: str, b: str) -> list[int | None]:
    """For each position of a, the position of b it aligns with (None for a gap). Needleman-Wunsch."""
    n, m = len(a), len(b)
    MATCH, MIS, GAP = 2, -1, -1
    prev = [j * GAP for j in range(m + 1)]
    back = bytearray((n + 1) * (m + 1))
    for j in range(1, m + 1):
        back[j] = 2
    for i in range(1, n + 1):
        cur = [i * GAP] + [0] * m
        back[i * (m + 1)] = 1
        ai = a[i - 1]
        for j in range(1, m + 1):
            d = prev[j - 1] + (MATCH if ai == b[j - 1] else MIS)
            u = prev[j] + GAP
            lft = cur[j - 1] + GAP
            if d >= u and d >= lft:
                cur[j] = d
            elif u >= lft:
                cur[j] = u
                back[i * (m + 1) + j] = 1
            else:
                cur[j] = lft
                back[i * (m + 1) + j] = 2
        prev = cur
    out: list[int | None] = [None] * n
    i, j = n, m
    while i > 0 or j > 0:
        k = back[i * (m + 1) + j] if i and j else (1 if i else 2)
        if k == 0:
            out[i - 1] = j - 1
            i -= 1
            j -= 1
        elif k == 1:
            i -= 1
        else:
            j -= 1
    return out


def script_tokens(text: str) -> list[dict]:
    """The script's words in order, each with how it shows on screen and whether a sentence ends on it."""
    toks = []
    for line in text.replace("\r\n", "\n").split("\n"):
        for raw in line.split():
            show = PUNCT.sub("", raw)
            if not show:
                continue
            toks.append({"w": show, "raw": raw, "end": bool(re.search(r"[.?!।]+[\"'”’)]*$", raw))})
        if toks:
            toks[-1]["end"] = True                       # a line break ends a sentence too
    return toks


def _whisper_cpp_ready() -> bool:
    try:
        from fanpages import config, tools
        tools.whisper_cli()
        return config.whisper_model_path().exists()
    except Exception:
        return False


def hear(take: Path, work: Path) -> list[dict]:
    """whisper.cpp on the take's voice, in pieces under its 30 s window, as the fan pages do; without it,
    openai-whisper through settings "whisper_python"."""
    import json
    import subprocess
    from .common import settings
    wav = work / "_voice16k.wav"
    run(["ffmpeg", "-v", "error", "-y", "-i", take, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav],
        "reading the voice")
    if not _whisper_cpp_ready():
        py = settings().get("whisper_python")
        if not py:
            wav.unlink(missing_ok=True)
            raise KitError("no speech-to-text on this machine: run ./setup.sh in the repo (whisper.cpp), or set "
                           "\"whisper_python\" in avatar/settings.local.json to a Python with openai-whisper")
        r = subprocess.run([py, str(Path(__file__).with_name("hear_whisper.py")), str(wav),
                            settings().get("whisper_model", "base")], capture_output=True, text=True)
        wav.unlink(missing_ok=True)
        lines = (r.stdout or "").strip().splitlines()
        if r.returncode or not lines:
            raise KitError("whisper failed: " + (r.stderr or "").strip()[-600:])
        return json.loads(lines[-1])
    from fanpages.steps import audio, speech
    pdir = work / "_pieces"
    shutil.rmtree(pdir, ignore_errors=True)
    pdir.mkdir(parents=True)
    try:
        samples = audio.load_wav(wav)
        db = audio.frame_db(samples)
        pieces = speech.plan_pieces(db, audio.sound_stats(db)["sound_threshold_db"])
        if not pieces:
            raise KitError("no speech found in the take's audio")
        paths = []
        for k, (a, b) in enumerate(pieces):
            p = pdir / f"p{k:04d}.wav"
            speech.write_piece(samples, a, b, p)
            paths.append(p)
        thr = audio.sound_stats(db)["sound_threshold_db"]
        words = _transcribe(samples, pieces, pdir, "p")
        # whisper.cpp sometimes stops early in a long piece (11 Dec 2026: it heard the first 6 s of a 25 s piece and
        # nothing after). Wherever he is speaking but nothing was heard, listen again in short pieces.
        for rnd in range(3):
            holes = unheard(db, thr, words, len(db))
            if not holes:
                break
            log(f"  heard nothing in {len(holes)} stretch(es) with speech "
                f"({', '.join(f'{a / speech.FPS:.1f}-{b / speech.FPS:.1f}s' for a, b in holes)}); listening again")
            new = _transcribe(samples, [p for h in holes for p in split(db, *h)], pdir, f"r{rnd}")
            words = sorted(words + [w for w in new if not _covered(w, words)], key=lambda w: w["s"])
        return words
    finally:
        shutil.rmtree(pdir, ignore_errors=True)
        wav.unlink(missing_ok=True)


def _transcribe(samples, pieces, pdir: Path, tag: str) -> list[dict]:
    from fanpages.steps import speech
    paths = []
    for k, (a, b) in enumerate(pieces):
        p = pdir / f"{tag}{k:04d}.wav"
        speech.write_piece(samples, a, b, p)
        paths.append(p)
    speech.whisper_batch(paths)
    words = []
    for (a, b), p in zip(pieces, paths):
        got, _ = speech.clean(speech.read_words(p.with_suffix(".json")))
        off, end = a / speech.FPS - 0.2, b / speech.FPS       # -0.2 undoes the piece's padding
        for w in got:
            s, e = round(max(a / speech.FPS, w["s"] + off), 3), round(min(end, w["e"] + off), 3)
            if e > s:
                words.append({"w": w["w"], "s": s, "e": e})
    return words


def _covered(w: dict, words: list[dict]) -> bool:
    """Is a word heard again (at a stretch's padded edge) already there: half of it inside a word heard before?"""
    d = max(0.01, w["e"] - w["s"])
    return any(min(w["e"], x["e"]) - max(w["s"], x["s"]) > 0.5 * d for x in words)


def unheard(db, thr: float, words: list[dict], n: int, min_s: float = 2.0) -> list[tuple[int, int]]:
    """Stretches (in frames) of at least `min_s` seconds with no heard word in which he is speaking most of the
    time: whisper skipped them."""
    from fanpages.steps import speech
    F = speech.FPS
    edges = [0.0] + [x for w in words for x in (w["s"], w["e"])] + [n / F]
    out = []
    for k in range(0, len(edges), 2):
        a, b = edges[k], edges[k + 1] if k + 1 < len(edges) else n / F
        if b - a < min_s:
            continue
        fa, fb = int(a * F), min(n, int(b * F))
        if fb - fa > 0 and float((db[fa:fb] > thr).mean()) >= 0.4:
            out.append((max(0, fa - F // 5), min(n, fb + F // 5)))
    return out


def split(db, a: int, b: int, most_s: float = 10.0) -> list[tuple[int, int]]:
    """A stretch in pieces of at most `most_s` seconds, each cut at its quietest moment."""
    from fanpages.steps import speech
    F = speech.FPS
    out = []
    while b - a > most_s * F:
        lo, hi = a + int(most_s * F * 0.6), a + int(most_s * F)
        cut = lo + int(db[lo:hi].argmin())
        out.append((a, cut))
        a = cut
    out.append((a, b))
    return out


# whisper writes numbers as digits and spelled letters as capitals ("2018", "V1", "HF0", "PYQ"); a script says them
# in words ("do hazaar atharah", "vi van", "ech ef not", "pi vai kyu"), in Devanagari or Roman. Read the heard side
# out loud first, so both sides have the same consonants (15 Dec 2026: a right take scored 77% on this alone).
LETTERS = {"a": "e", "b": "bi", "c": "si", "d": "di", "e": "i", "f": "ef", "g": "ji", "h": "ech", "i": "ai", "j": "je",
           "k": "ke", "l": "el", "m": "em", "n": "en", "o": "o", "p": "pi", "q": "kyu", "r": "ar", "s": "es", "t": "ti",
           "u": "yu", "v": "vi", "w": "dabalyu", "x": "eks", "y": "vay", "z": "jed"}
EN_NUM = ["jiro", "van", "tu", "thri", "phor", "phaiv", "siks", "sevan", "et", "nain", "ten"]
HI_NUM = ["", "ek", "do", "tin", "car", "panc", "chah", "sat", "ath", "nau", "das", "gyarah", "barah", "terah", "caudah",
          "pandrah", "solah", "satrah", "atharah", "unnis", "bis", "ikkis", "bais", "teis", "caubis", "paccis", "chabbis",
          "sattais", "atthais", "untis", "tis"]


def spoken(word: str) -> str:
    """A heard word as it is said: digits and spelled capitals in words; anything else unchanged."""
    if not re.search(r"\d|[A-Z]", word):
        return word
    out, prev = [], ""
    for run in re.findall(r"[A-Za-z]+|\d+|[^A-Za-z\d]+", word):
        if run.isdigit():
            n = int(run)
            if run == "0" and prev.isalpha():
                out.append("not")                          # f0, v0: "f naught"
            elif 2000 <= n <= 2030:
                out.append("do hajar " + HI_NUM[n - 2000])  # years are said in Hindi
            elif n <= 10:
                out.append(EN_NUM[n])
            else:
                out += [EN_NUM[int(d)] for d in run]
        elif run.isalpha() and (run.isupper() or len(run) == 1) and len(run) <= 5:
            out += [LETTERS[ch.lower()] for ch in run]      # V, HF, PYQ: spelled letter by letter
        else:
            out.append(run)
        prev = run
    return " ".join(out)


def clock(script: str, heard: list[dict]) -> dict:
    """Script words on heard times, plus the script match."""
    toks = script_tokens(script)
    if not toks:
        raise KitError("the script is empty")
    S, s_own = [], []
    for i, t in enumerate(toks):
        sk = skeleton(t["w"])
        S.append(sk)
        s_own += [i] * len(sk)
    Hs, h_own = [], []
    for j, w in enumerate(heard):
        sk = "".join(skeleton(x) for x in spoken(w["w"]).split())
        Hs.append(sk)
        h_own += [j] * len(sk)
    a, b = "".join(S), "".join(Hs)
    m = align(a, b) if a and b else [None] * len(a)
    hits = sum(1 for i, j in enumerate(m) if j is not None and a[i] == b[j])
    score = hits / max(1, len(a))
    # each script word: the heard word its first lined-up consonant falls in, and the last one for its end
    first: dict[int, int] = {}
    last: dict[int, int] = {}
    matched = [0] * len(toks)
    for i, j in enumerate(m):
        if j is None:
            continue
        k = s_own[i]
        first.setdefault(k, h_own[j])
        last[k] = h_own[j]
        if a[i] == b[j]:
            matched[k] += 1
    out = []
    for k, t in enumerate(toks):
        if k in first:
            out.append({**t, "s": heard[first[k]]["s"], "e": heard[last[k]]["e"]})
        else:
            out.append({**t, "s": None, "e": None})
    # fill words with no consonants (or none that lined up) between their neighbours
    known = [k for k, w in enumerate(out) if w["s"] is not None]
    if not known:
        raise KitError("none of the script lines up with what the take says: is this the right script?")
    for k, w in enumerate(out):
        if w["s"] is not None:
            continue
        lo = max((q for q in known if q < k), default=None)
        hi = min((q for q in known if q > k), default=None)
        if lo is None:
            w["s"] = max(0.0, out[hi]["s"] - 0.3 * (hi - k))
        elif hi is None:
            w["s"] = out[lo]["e"] + 0.25 * (k - lo)
        else:
            w["s"] = out[lo]["e"] + (out[hi]["s"] - out[lo]["e"]) * (k - lo) / (hi - lo)
        w["e"] = w["s"] + 0.25
    for k in range(1, len(out)):                           # never earlier than the word before
        if out[k]["s"] < out[k - 1]["s"]:
            out[k]["s"] = out[k - 1]["s"]
        out[k]["e"] = max(out[k]["e"], out[k]["s"] + 0.08)
    for w in out:                                          # whisper stretches a word over a pause after it
        w["e"] = min(w["e"], w["s"] + 1.5)
    for w in out:
        w["s"], w["e"] = round(w["s"], 3), round(w["e"], 3)
    # runs of 3+ script words with nothing heard: lines the take may have left out
    missing, run_ = [], []
    for k, t in enumerate(toks):
        if len(S[k]) >= 2 and matched[k] == 0:
            run_.append(t["w"])
        else:
            if len(run_) >= 3:
                missing.append(" ".join(run_))
            run_ = []
    if len(run_) >= 3:
        missing.append(" ".join(run_))
    return {"words": out, "match": {"score": round(score, 3), "missing": missing},
            "voice_start": heard[0]["s"] if heard else 0.0, "voice_end": heard[-1]["e"] if heard else 0.0}
