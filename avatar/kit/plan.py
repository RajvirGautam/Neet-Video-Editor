"""The edit, as data: avatar/work/<slug>/plan.json. Everything the render does comes from it.

`av plan <slug>` drafts it from the script's sentences, the word clock and meta.json. The team's Claude
Code then edits plan.json by hand (it is the source of truth, as in the PYQ kit): move a beat, change a
layout, swap a cutaway, add a punch-in. Times are seconds on the take's own clock (`av words <slug>`
prints every word with its time), so a change lands on the spoken word.

Beats (one layout each; the voice runs underneath, unbroken):
  full     the teacher cut out over the moving brand background, large, breathing slowly, punch-ins
  card     a phone (app recording or screen) or a picture card on top, the teacher below it
  cutaway  footage or a picture fills the screen; the teacher in a small circle; his voice carries on
  end      the NEETGPT Batch logo and the call to action (the brand pack: end every video on the logo)

The look (from the brand pack's MOTION_GUIDE.md): premium and calm, dark teal, captions of 2-5 words
with one key word in brand teal, the hook in the first 1.5 s, everything inside the middle 80%.
"""
from __future__ import annotations

import re
from pathlib import Path

from .common import KitError, brand_dir, read_json, resolve

MUSIC_BY_FORMAT = {          # licensed tracks in the brand kit's Music folder (Epidemic Sound)
    "message": "ES_Me Time (Instrumental Version) - Zorro.mp3",
    "app": "ES_Mise En Place - Phello.mp3",
    "toppers": "ES_Dance Don't Walk (Instrumental Version) - The Big Let Down.mp3",
    "trick": "ES_Trace - Lennon Hutton.mp3",
    "news": "ES_Trace - Lennon Hutton.mp3",
    "other": "ES_Trace - Lennon Hutton.mp3",
}
WHOOSH = "{brand}/SFX/whoosh-velocity-383019.mp3"
BACKGROUND = "{brand}/Background/Blue Topographic - Motion Background (1).mp4"
LOGO_DARK = "{pack}/01_Brand/NEETGPT_Batch_Logo/neetgpt_batch_logo_for_dark_bg_1000w.png"
APP_KINDS = {"app", "screen"}           # these go in the phone frame
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")


def no_emoji(s: str) -> str:
    """The brand pack asks for no emoji on screen (MOTION_GUIDE.md); the title and caption may keep them."""
    return re.sub(r"\s{2,}", " ", EMOJI.sub("", s or "")).strip()


def _hit(word: str, hilite: list[str]) -> bool:
    w = re.sub(r"[^\w]", "", word, flags=re.U).lower()
    return bool(w) and any(w == re.sub(r"[^\w]", "", h, flags=re.U).lower() for h in hilite)


def sentences(words: list[dict]) -> list[tuple[int, int]]:
    out, a = [], 0
    for i, w in enumerate(words):
        if w.get("end") or i == len(words) - 1:
            out.append((a, i))
            a = i + 1
    return out


def beats_from(words: list[dict], voice_end: float) -> list[dict]:
    """Sentence-long beats: short ones merged (< 2.2 s), long ones split near the middle (> 6.5 s)."""
    spans = []
    for a, b in sentences(words):
        if spans and words[spans[-1][1]]["e"] - words[spans[-1][0]]["s"] < 2.2:
            spans[-1] = (spans[-1][0], b)
        else:
            spans.append((a, b))
    split, todo = [], list(spans)
    while todo:                                  # halve anything over 6.5 s, at a comma near the middle if there is one
        a, b = todo.pop(0)
        if words[b]["e"] - words[a]["s"] > 6.5 and b - a >= 5:
            mid = (words[a]["s"] + words[b]["e"]) / 2
            k = min(range(a + 2, b), key=lambda i: abs(words[i]["s"] - mid)
                    - (0.9 if words[i - 1].get("raw", "").endswith(",") else 0))
            todo[:0] = [(a, k - 1), (k, b)]
        else:
            split.append((a, b))
    beats = []
    for n, (a, b) in enumerate(split):
        beats.append({"from": 0.0 if n == 0 else round(words[a]["s"] - 0.08, 2), "to": None, "_last": words[b]["e"],
                      "says": " ".join(w["w"] for w in words[a:b + 1])})
    for n in range(len(beats) - 1):
        beats[n]["to"] = beats[n + 1]["from"]
    beats[-1]["to"] = round(voice_end + 0.35, 2)
    out = []
    for b in beats:                              # a long pause after a sentence gets its own beat (his face)
        last = b.pop("_last")
        if b["to"] - last > 2.0:
            out += [{**b, "to": round(last + 0.3, 2)}, {"from": round(last + 0.3, 2), "to": b["to"], "says": "", "pause": True}]
        else:
            out.append(b)
    return out


def phrases(words: list[dict], hilite: list[str], stop: float) -> list[dict]:
    """Captions: 2-5 words a line (at most 24 letters), broken at sentence ends and pauses, one key word."""
    out, cur = [], []

    def flush():
        if not cur:
            return
        keys = [i for i, w in enumerate(cur) if _hit(w["w"], hilite)]
        if not keys:
            longest = max(range(len(cur)), key=lambda i: len(cur[i]["w"]))
            keys = [longest] if len(cur[longest]["w"]) >= 4 else []
        out.append({"from": round(cur[0]["s"], 2), "to": None, "key": keys[0] if keys else None,
                    "words": [{"w": no_emoji(w["w"]), "s": round(w["s"], 2), "e": round(w["e"], 2)} for w in cur]})
        cur.clear()

    for i, w in enumerate(words):
        if w["s"] >= stop:
            break
        if cur and (len(cur) >= 5 or len(" ".join(x["w"] for x in cur + [w])) > 24
                    or w["s"] - cur[-1]["e"] > 0.35):
            flush()
        cur.append(w)
        if w.get("end") and len(cur) >= 2:
            flush()
    flush()
    for n, p in enumerate(out):
        last = p["words"][-1]["e"] if p["words"] else p["from"] + 1
        nxt = out[n + 1]["from"] if n + 1 < len(out) else stop
        p["to"] = round(min(nxt, last + 0.45), 2)
    return [p for p in out if p["words"]]


def draft(rdir: Path) -> dict:
    meta = read_json(rdir / "meta.json", {}) or {}
    wj = read_json(rdir / "words.json")
    take = read_json(rdir / "take.json")
    if not wj or not take:
        raise KitError("run `av take` first: the plan is built on the take's word clock")
    words, voice_end = wj["words"], float(wj["voice_end"])
    hilite = meta.get("hilite") or []
    beats = beats_from(words, voice_end)

    # layouts: the hook is full-frame (his face), then the team's media in order, each used once
    media = list(meta.get("media") or [])
    pattern = ["card", "full", "cutaway", "full"]
    p = 0
    for n, b in enumerate(beats):
        if n == 0 or not media or n == len(beats) - 1 or b.get("pause"):
            b["layout"] = "full"
            continue
        want = pattern[p % len(pattern)]
        p += 1
        if want == "full":
            b["layout"] = "full"
            continue
        m = media.pop(0)
        kind = m.get("kind", "footage")
        b["layout"] = "card" if kind in APP_KINDS or (want == "card" and kind == "image") else "cutaway"
        b["media"] = m
    end_s = float(meta.get("end_seconds") or 2.6)
    beats.append({"from": beats[-1]["to"], "to": round(beats[-1]["to"] + end_s, 2), "layout": "end"})

    # punch-ins on the highlighted words, in beats that show his face, at least 2.5 s apart
    punch, last = [], -9.0
    for w in words:
        if _hit(w["w"], hilite) and w["s"] - last >= 2.5:
            b = next((b for b in beats if b["from"] <= w["s"] < b["to"]), None)
            if b and b["layout"] in ("full", "card"):
                punch.append(round(w["s"], 2))
                last = w["s"]

    # sound: a licensed track from the brand kit under his voice, and a soft whoosh where the layout changes
    music = None
    mpref = meta.get("music", "auto")
    if mpref and mpref != "none":
        f = MUSIC_BY_FORMAT.get(meta.get("format", "other"), MUSIC_BY_FORMAT["other"]) if mpref == "auto" else mpref
        path = f if ("/" in f or "{" in f) else "{brand}/Music/" + f
        music = {"file": path, "gain_db": -21}
    sfx = [{"at": b["from"], "file": WHOOSH, "gain_db": -14}
           for i, b in enumerate(beats[1:], 1) if b["layout"] != beats[i - 1]["layout"]]

    title_text = no_emoji(meta.get("on_screen_title") or "")
    plan = {
        "v": 1,
        "voice_end": round(voice_end, 2),
        "duration": beats[-1]["to"],
        "title": {"text": title_text, "hilite": meta.get("title_hilite") or [],
                  "from": 0.0, "to": round(max(2.6, min(beats[0]["to"], 4.0)), 2)} if title_text else None,
        "background": {"video": BACKGROUND, "dim": 0.62},
        "beats": beats,
        "punch": punch,
        "captions": phrases(words, hilite, voice_end + 0.3),
        "music": music,
        "sfx": sfx,
        "end": {"cta": no_emoji(meta.get("cta") or ""), "offer": no_emoji(meta.get("offer") or ""), "logo": LOGO_DARK},
    }
    try:
        brand_dir()
    except KitError as e:
        plan["_warning"] = str(e)
    return plan


def media_path(m: dict, rdir: Path) -> Path:
    if m.get("drive"):
        from .footage import local_copy
        return local_copy(m["drive"])
    if not m.get("path"):
        raise KitError(f"a media entry has no path: {m}")
    p = resolve(m["path"], rdir)
    if not p.exists():
        raise KitError(f"media not found: {p}")
    return p
