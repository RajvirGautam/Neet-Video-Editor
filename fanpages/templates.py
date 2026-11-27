"""Templates: the look of a reel, as a stack of layers, in assets/templates/<name>.json.

Bottom to top:
  background   behind the video in "card" layout: a blur of the video itself, a colour, or an asset
  video        the moment, reframed to 9:16 ("fill": crop following the teacher's face; "card":
               the whole frame, scaled to the width, so the board stays visible), with zooms
  grade        colour: a LUT from assets/luts and/or contrast/saturation/brightness/gamma, vignette
  overlays     stickers/elements (PNG, or MOV/WebM with alpha), each with a time cue and position
  hook         the on-screen hook line for the first seconds (the moment's hook, editable at review)
  captions     the teacher's words, from the word clock, a few at a time, the spoken word highlighted
  watermark    the page handle
  progress     a thin bar filling across the clip
audio:
  voice        cleaned (high-pass, optional denoise), then everything is normalised to -14 LUFS
  music        a track from a category, ducked under the voice, faded in and out
  sfx          sounds on cues (start, hook end, a caption keyword, the end)

Time cues anywhere a time is asked for: a number of seconds, "start", "end", "hook_end",
"end-1.5", "start+2", or "word:<text>" (when the teacher says it; first match).

"extends": "<other template>" inherits everything from another template and changes only what
it lists, so a page's set can be variations of one base. Anything a template leaves out
comes from DEFAULT below.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import assets
from .util import StepError, read_json

DIR = assets.ROOT / "templates"

TEXT = {
    "font": "fonts/_default/Anton-Regular.ttf",
    "size": 92,                    # px at 1080 wide
    "fill": "#FFFFFF",
    "stroke": "#000000",
    "stroke_width": 7,
    "box": None,                   # a colour for a solid box behind the text, or null
    "box_padding": 26,
    "box_radius": 22,
    "shadow": "#00000099",         # drop shadow colour, or null
    "shadow_offset": [0, 6],
    "max_width": 0.86,             # of the canvas width; longer text wraps
    "line_spacing": 1.08,
    "align": "center",
    "uppercase": False,
}

DEFAULT = {
    "name": "",
    "description": "",
    "kinds": [],                   # which kinds of moment it suits; [] = any
    "canvas": {"width": 1080, "height": 1920, "fps": 30},
    "layout": {
        "mode": "fill",            # fill | card
        "zoom": 1.0,               # fill: extra zoom on the face (1.0 = full height)
        "face_y": 0.38,            # fill: where the face sits, as a fraction of the height
        "card_y": 0.50,            # card: centre of the video, as a fraction of the height
        "card_width": 1.0,         # card: video width, as a fraction of the canvas
        "card_radius": 0,
    },
    "background": {"type": "blur", "blur": 40, "dim": 0.45, "color": "#101014", "asset": None},
    "zooms": [],                   # [{"at": "hook_end", "scale": 1.12, "ramp": 0.25, "hold": 1.5}]
    "grade": {"lut": None, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0, "gamma": 1.0, "vignette": False},
    "overlays": [],                # [{"asset": "overlays/fire", "at": "hook_end", "dur": 1.2, "x": 0.82, "y": 0.3, "width": 0.22, "anim": "pop"}]
    "hook": {"enabled": True, "start": 0.0, "end": 3.2, "y": 0.15, "anim": "pop",
             "style": {**TEXT, "size": 96, "box": "#FFD400", "fill": "#111111", "stroke_width": 0, "shadow": None}},
    "captions": {"enabled": True, "y": 0.70, "max_words": 3, "max_gap": 0.6, "anim": "pop",
                 "style": {**TEXT, "font": "fonts/_default/Hind-Bold.ttf", "size": 76, "stroke_width": 8},
                 "active": {"fill": "#FFD400"}},
    "watermark": {"enabled": True, "text": "{handle}", "y": 0.955,
                  "style": {**TEXT, "font": "fonts/_default/Poppins-ExtraBold.ttf", "size": 34, "fill": "#FFFFFFCC",
                            "stroke_width": 0, "shadow": "#00000088"}},
    "progress": {"enabled": False, "color": "#FFD400", "height": 8, "y": 0.0},
    "voice": {"highpass": 80, "denoise": False, "gain_db": 0.0},
    "music": {"asset": None, "required": False, "gain_db": -20.0, "duck": True, "duck_ratio": 8,
              "fade_in": 0.4, "fade_out": 1.2},
    "sfx": [],                     # [{"asset": "sfx/whoosh", "at": "start", "gain_db": -6}]
    "end_hold": 0.0,               # seconds of freeze after the last word
    "face_required": True,         # the "Face in frame" check; false for screen-only footage
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def names() -> list[str]:
    return sorted(p.stem for p in DIR.glob("*.json")) if DIR.exists() else []


def load(name: str, _seen: tuple = ()) -> dict:
    f = DIR / f"{name}.json"
    if not f.exists():
        raise StepError(f"no template {name!r} in assets/templates/ (have: {', '.join(names()) or 'none'})")
    if name in _seen:
        raise StepError(f"template {name!r} extends itself in a loop: {' → '.join(_seen + (name,))}")
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise StepError(f"template {name}: bad JSON: {e}")
    base = load(raw["extends"], _seen + (name,)) if raw.get("extends") else DEFAULT
    t = _merge(base, {k: v for k, v in raw.items() if k != "extends"})
    # a style given in a layer merges onto that layer's default style, not onto nothing
    for layer in ("hook", "captions", "watermark"):
        if "style" in (raw.get(layer) or {}):
            t[layer]["style"] = _merge(base[layer]["style"], raw[layer]["style"])
    t["name"] = name
    return t


def problems(t: dict) -> list[str]:
    """What is wrong or missing in a template, against the kit as it is now. Empty = usable."""
    out = []
    if t["layout"]["mode"] not in ("fill", "card"):
        out.append(f"layout.mode must be fill or card, not {t['layout']['mode']!r}")
    for layer in ("hook", "captions", "watermark"):
        f = t[layer]["style"].get("font")
        if t[layer].get("enabled") and f and not assets.font(f).exists():
            out.append(f"{layer}: font {f} not found")
    if t["grade"].get("lut") and not assets.in_category(t["grade"]["lut"], "luts"):
        out.append(f"grade.lut {t['grade']['lut']} is not in the kit")
    m = t["music"].get("asset")
    if m and not assets.in_category(m, "music"):
        out.append(("" if t["music"].get("required") else "(optional) ") + f"music {m}: nothing in the kit yet")
    for s in t["sfx"]:
        if not assets.in_category(s["asset"], "sfx"):
            out.append(f"(optional) sfx {s['asset']}: nothing in the kit yet")
    for o in t["overlays"]:
        if not assets.in_category(o["asset"], "overlays"):
            out.append(f"(optional) overlay {o['asset']}: nothing in the kit yet")
    if t["background"]["type"] == "asset" and not (t["background"].get("asset") and
                                                    assets.in_category(t["background"]["asset"], "backgrounds")):
        out.append("background.asset is missing from the kit")
    return out


def blocking(t: dict) -> list[str]:
    return [p for p in problems(t) if not p.startswith("(optional)")]


def resolve_time(cue, duration: float, words: list[dict] | None = None, hook_end: float = 3.0) -> float:
    """A time cue → seconds from the start of the clip."""
    if isinstance(cue, (int, float)):
        t = float(cue)
    else:
        c = str(cue).strip()
        if c.startswith("word:"):
            target = c[5:].strip().lower()
            hit = next((w for w in (words or []) if target in w["w"].lower()), None)
            t = hit["s"] if hit else hook_end
        else:
            base, sign, rest = c, 0, ""
            for op in ("+", "-"):
                if op in c[1:]:
                    i = c.index(op, 1)
                    base, sign, rest = c[:i], 1 if op == "+" else -1, c[i + 1:]
                    break
            anchor = {"start": 0.0, "end": duration, "hook_end": hook_end}.get(base.strip())
            if anchor is None:
                try:
                    anchor = float(base)
                except ValueError:
                    raise StepError(f"unknown time cue {cue!r}")
            t = anchor + sign * float(rest or 0)
    return max(0.0, min(duration, t))
