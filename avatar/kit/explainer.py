"""The explainer look (avatar/EXPLAINER_STYLE.md): what render.py draws when plan.json says "look": "explainer".

This is the user's reference study of 11 Dec 2026. A themed scene sits behind the teacher and changes with a
dissolve. Cards and diagrams arrive every few seconds, built from the words he says. He moves between full size and
a framed picture-in-picture (PiP) when a card needs the room. The captions sit at the top, and the word being said
is in a highlight box. The reel ends on the logo with a call to action.

Every piece of text, every card and every scene is HTML, drawn by the PC's own Chrome (headless, no extra
packages). Chrome shapes Hindi properly, which Pillow can't without raqm. Each piece is cached as a transparent
PNG under out/_html/, keyed by its HTML, so previews and renders reuse them.

The user's rules for every reel (11 Dec 2026):
  - everything on screen is Hinglish in Roman letters (hinglish.py), Poppins Bold;
  - the viewer always knows the topic: a big heading in the first seconds, then the `topic` chip at the very top;
  - a gentle push-in on him on the lines that matter (`punch`), eased in and out, never a jump;
  - nothing covers anything: no card over a caption, over another card, or over him. `fit()` moves cards, or
    moves him into the PiP frame, and `problems()` is the check (`av check` fails on any);
  - transitions stay soft: dissolves and eased moves only, no flash or hard jump (`av check` measures it);
  - pictures and clips from the internet only through `av media`, which records the source and what it shows.

plan.json (look "explainer"), all times on the take's clock:
  theme      a name in THEMES (palette, card style, caption highlight)
  topic      {text, from, to}: the chip at the very top saying what is being explained ("Physics · Newton's 3rd Law")
  scenes     [{from, to, bg: <THEMES' scene name> | image: <path> | video: <path>, start, move: in|out|left|right,
              soft: 0..1 (blur), focus_at: the time a sharp hook scene pulls out of focus to `soft`}]
  avatar     [{from, to, mode: full|small|pip|off}], eased over 0.6 s at each change
  punch      [{at, to, scale}]: a slow push-in on him (1.06-1.14) from `at`, held, eased out after `to`
  cards      [{from, to, kind, y, enter: rise|pop|drop|fade, ...the kind's fields}]; see card_html. A kind with
             steps (list, checks) changes state at each step's `at`. `clip` plays a video in a frame
             ({video, start, vw, vh, caption}: the video's size in the frame). `layer: true` lets a card sit on another on purpose.
  captions   [{from, to, words: [{w, s, e}]}], the script's words in Hinglish, one line at the top
  beats      kept for the checks and gates: full | card (PiP) | end, mirroring `avatar`
  end        {logo, cta, offer}: the logo, which the end check requires
"""
from __future__ import annotations

import hashlib
import html as _h
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import hinglish
from . import key as K
from .common import FPS, H, REPO, W, KitError, ffprobe, log, read_json, resolve, settings

FONTS = (REPO / "assets" / "fonts").as_uri()
# Captions in Helvetica Bold (the user's call, 15 Dec 2026). Helvetica isn't free, so it is never copied into the repo:
# Chrome takes it from the machine's own fonts, else Arial Bold, which has the same shapes.
_CAP_FONT_FILES = [Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts/Helvetica-Bold.ttf",
                   Path("C:/Windows/Fonts/Helvetica-Bold.ttf"), Path("/Library/Fonts/Helvetica-Bold.ttf")]
CAP_SRC = ",".join(['local("Helvetica Bold")', 'local("Helvetica-Bold")']
                   + [f'url("{p.as_uri()}")' for p in _CAP_FONT_FILES if p.is_file()]
                   + ['local("Arial Bold")', 'local("Arial-BoldMT")'])
BUSY_KINDS = {"html", "define", "list", "picture", "clip", "checks", "cta"}   # big cards: the scene behind goes soft
DISSOLVE = 0.8            # scene change, seconds (0.6 felt quick: the user's note, 15 Dec 2026, "smooth rakho")
MOVE = 0.6                # full <-> PiP
PIP = (590, 1262, 1000, 1850)       # x0, y0, x1, y1 of the PiP frame (the references: bottom right)
PIP_R = 46
FULL_H = 1010             # his height (head to the frame's bottom) at full size: the top half stays free for cards
SMALL = 0.74             # "small" mode: his size against full (the hook's pull-back, the references at ~2.5 s)
TOPIC_Y = 30              # the topic chip's top edge
CAP_Y = 128               # the caption band's top edge, under the chip
GAP = 18                  # the least room between two things on screen

# ── themes ───────────────────────────────────────────────────────────────────
THEMES = {
    # physics: night-blue blueprint, gold accent (Gaurav Sir, Suryabhan Sir)
    "physics_night": {
        "ink": "#0b1530", "ink2": "#060b1a", "line": "rgba(120,170,255,.10)", "doodle": "rgba(150,195,255,.16)",
        "accent": "#F5B841", "accent_ink": "#1d1303", "accent2": "#4FD1E8", "red": "#E23B4E",
        "card": "#ffffff", "card_ink": "#0d1a33", "card_sub": "#4a5a78", "tag": "#F5B841", "tag_ink": "#1d1303",
        "pip_bg": "linear-gradient(180deg,#1a2a52,#0a1430)", "shade_top": 0.55,
    },
    # physics, other palettes (a reel takes one; the next one may differ)
    "physics_teal": {
        "ink": "#0a2a2e", "ink2": "#04141a", "line": "rgba(110,220,220,.09)", "doodle": "rgba(140,230,225,.15)",
        "accent": "#F5B841", "accent_ink": "#1d1303", "accent2": "#3DD9C5", "red": "#E23B4E",
        "card": "#ffffff", "card_ink": "#0a2228", "card_sub": "#47666b", "tag": "#F5B841", "tag_ink": "#1d1303",
        "pip": ([22, 62, 66], [6, 26, 32]), "shade_top": 0.55,
    },
    "physics_indigo": {
        "ink": "#1b1540", "ink2": "#0a0820", "line": "rgba(170,150,255,.09)", "doodle": "rgba(185,170,255,.15)",
        "accent": "#F5B841", "accent_ink": "#1d1303", "accent2": "#8C7BFF", "red": "#E23B4E",
        "card": "#ffffff", "card_ink": "#16123a", "card_sub": "#5a5680", "tag": "#F5B841", "tag_ink": "#1d1303",
        "pip": ([44, 36, 96], [14, 12, 40]), "shade_top": 0.55, "glow": "rgba(140,123,255,.16)",
    },
    # biology: bright lab, teal accent
    "bio_lab": {
        "ink": "#dfe7ec", "ink2": "#b9c7cf", "line": "rgba(20,80,100,.08)", "doodle": "rgba(20,110,130,.14)",
        "accent": "#FCD140", "accent_ink": "#1d1303", "accent2": "#1497A8", "red": "#D7263D",
        "card": "#ffffff", "card_ink": "#0d2a33", "card_sub": "#4d6670", "tag": "#1d4ed8", "tag_ink": "#ffffff",
        "pip_bg": "linear-gradient(180deg,#e9f0f3,#c9d6dc)", "shade_top": 0.35,
    },
    # warm and light (the user's call, 15 Dec 2026): sunlit walls and real scenes from the script behind him, cream
    # keyword tags, captions in a soft dark pill, flares between scenes. Nothing loud: the scene does the explaining.
    "warm_light": {
        "ink": "#3a2a1c", "ink2": "#1e150d", "line": "rgba(255,230,200,.08)", "doodle": "rgba(255,225,190,.14)",
        "accent": "#FFC247", "accent_ink": "#241503", "accent2": "#E8742B", "red": "#D9443A",
        "card": "#FFF8EE", "card_ink": "#2a1b0c", "card_sub": "#7a6450", "tag": "#FFF6E6", "tag_ink": "#2a1b0c",
        "pip": ([96, 74, 54], [40, 29, 20]), "shade_top": 0.22, "cap": "pill", "panel": "rgba(34,24,15,.74)",
    },
    # chemistry: dark, magenta accent
    "chem_dark": {
        "ink": "#1c1418", "ink2": "#0c080a", "line": "rgba(255,120,170,.07)", "doodle": "rgba(255,140,185,.14)",
        "accent": "#F2C14E", "accent_ink": "#1d1303", "accent2": "#E0457B", "red": "#E0457B",
        "card": "#ffffff", "card_ink": "#1c1418", "card_sub": "#6b5560", "tag": "#E0457B", "tag_ink": "#ffffff",
        "pip_bg": "linear-gradient(180deg,#3a2a30,#1a1215)", "shade_top": 0.5,
    },
}

# faint doodles per subject, drawn into the scenes (SVG text and shapes; no real people, no app UI)
DOODLES = {
    "physics": ["F = ma", "v = u + at", "E = mc²", "λ = h/p", "W = F·s", "P = VI", "∮ E·dA = q/ε₀", "τ = r × F",
                "s = ut + ½at²", "V = IR", "KE = ½mv²", "ω = 2πf"],
    "biology": ["DNA", "ATP", "C₆H₁₂O₆", "mRNA", "Na⁺/K⁺", "O₂ + CO₂", "2n → n", "pH 7.4"],
    "chemistry": ["H₂O", "NaCl", "ΔG = ΔH − TΔS", "pV = nRT", "sp³", "Kₐ", "e⁻", "Ln³⁺"],
}


def css(theme: dict) -> str:
    t = theme
    pill = t.get("cap") == "pill"
    # the caption line: Helvetica Bold; the key words in it in Poppins Bold, tracking -20 (the user's call, 15 Dec 2026).
    # "pill": the line sits in a soft dark rounded box and the spoken word turns the accent colour (no jumping box).
    cap_css = (f""".cap{{display:inline-block;max-width:1000px;font-family:Cap,Arial,sans-serif;font-weight:700;font-size:50px;
  line-height:1.25;color:#fff;text-align:center;padding:12px 30px 14px;letter-spacing:-.3px;border-radius:22px;
  background:rgba(22,16,10,.56);box-shadow:0 10px 30px rgba(0,0,0,.22);text-shadow:0 2px 6px rgba(0,0,0,.35)}}
.cap .w{{display:inline-block;padding:0 1px}}
.cap .em{{font-family:P;font-weight:700;letter-spacing:-.02em;color:{t['accent']}}}
.cap .hi{{color:{t['accent']}}}
.cap .hi.em{{color:#fff;background:{t['accent2']};border-radius:10px;padding:0 10px;margin:0 -9px;text-shadow:none}}"""
               if pill else
               f""".cap{{font-family:Cap,Arial,sans-serif;font-weight:700;font-size:52px;line-height:1.3;color:#fff;text-align:center;
  padding:8px 50px;letter-spacing:-.3px;text-shadow:0 2px 3px rgba(0,0,0,.55),0 4px 18px rgba(0,0,0,.45)}}
.cap .w{{padding:0 6px;margin:0 -3px;border-radius:10px;display:inline-block}}
.cap .em{{font-family:P;font-weight:700;letter-spacing:-.02em;color:{t['accent']}}}
.cap .hi{{background:{t['accent']};color:{t['accent_ink']};text-shadow:none;box-shadow:0 6px 18px rgba(0,0,0,.25)}}""")
    return f"""
@font-face{{font-family:Cap;font-weight:700;src:{CAP_SRC}}}
@font-face{{font-family:P;font-weight:500;src:url("{FONTS}/hindi/Poppins/Poppins-Medium.ttf")}}
@font-face{{font-family:P;font-weight:600;src:url("{FONTS}/hindi/Poppins/Poppins-SemiBold.ttf")}}
@font-face{{font-family:P;font-weight:700;src:url("{FONTS}/hindi/Poppins/Poppins-Bold.ttf")}}
@font-face{{font-family:P;font-weight:800;src:url("{FONTS}/hindi/Poppins/Poppins-ExtraBold.ttf")}}
@font-face{{font-family:P;font-weight:900;src:url("{FONTS}/hindi/Poppins/Poppins-Black.ttf")}}
@font-face{{font-family:Hand;src:url("{FONTS}/hindi/Kalam/Kalam-Regular.ttf")}}
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{background:transparent;font-family:P,sans-serif;-webkit-font-smoothing:antialiased}}
.slot{{position:absolute;left:0;width:1080px;overflow:hidden}}
.row{{display:flex;justify-content:center;width:100%}}
/* captions */
{cap_css}
/* the key words on cards: Poppins Bold, tracking -20 */
.tag,.pt,.head .big,.card .word,.it,.stamp,.list .t{{letter-spacing:-.02em}}
/* the topic chip at the very top */
.topic{{display:inline-flex;align-items:center;gap:16px;padding:12px 34px 12px 24px;border-radius:999px;
  background:rgba(6,10,24,.66);border:2px solid rgba(255,255,255,.16);color:#fff;font-weight:700;font-size:38px;
  box-shadow:0 8px 24px rgba(0,0,0,.3)}}
.topic .dot{{width:18px;height:18px;border-radius:50%;background:{t['accent']};box-shadow:0 0 12px {t['accent']}}}
.topic .s{{color:{t['accent']};font-weight:700}}
/* a pill (board | class) */
.pill{{display:inline-flex;align-items:center;gap:22px;padding:18px 40px;border-radius:999px;background:#1f3fae;
  color:#fff;font-weight:800;font-size:50px;box-shadow:0 14px 40px rgba(0,0,0,.35),inset 0 0 0 3px rgba(255,255,255,.16)}}
.pill .bar{{width:4px;height:52px;background:rgba(255,255,255,.55);border-radius:2px}}
.pill .b{{color:{t['accent']}}}
/* a label tag */
.tag{{display:inline-block;padding:12px 30px;border-radius:14px;background:{t['tag']};color:{t['tag_ink']};
  font-weight:800;font-size:46px;box-shadow:0 12px 30px rgba(0,0,0,.3)}}
/* a numbered keyword point (the references' "① point" tag): a cream tag, the number in the accent */
.pt{{display:inline-flex;align-items:center;gap:20px;padding:14px 34px 14px 16px;border-radius:20px;background:{t['tag']};
  color:{t['tag_ink']};font-weight:700;font-size:46px;line-height:1.15;box-shadow:0 14px 34px rgba(0,0,0,.28);
  border:2px solid rgba(0,0,0,.05)}}
.pt .n{{width:62px;height:62px;flex:none;border-radius:50%;background:{t['accent2']};color:#fff;font-weight:800;font-size:36px;
  display:flex;align-items:center;justify-content:center}}
.pt .sub{{display:block;font-weight:600;font-size:32px;opacity:.72;margin-top:2px}}
/* a picture or clip in a soft glass frame (the user's screenshot, 15 Dec 2026) */
.glass{{padding:12px;border-radius:40px;background:rgba(255,255,255,.16);border:2px solid rgba(255,255,255,.6);
  box-shadow:0 30px 80px rgba(0,0,0,.38)}}
.glass .cap2{{font-weight:700;font-size:36px;color:#fff;text-align:center;padding:14px 6px 4px;letter-spacing:-.02em;
  text-shadow:0 2px 8px rgba(0,0,0,.45)}}
/* a heading with a small kicker: the big word in the accent */
/* the hook title: a hard drop shadow under a soft one, so it holds on any background (the user's note, 15 Dec 2026) */
.head{{text-align:center;color:#fff;text-shadow:0 3px 0 rgba(0,0,0,.42),0 8px 26px rgba(0,0,0,.6)}}
.head .k{{font-weight:800;font-size:58px;letter-spacing:-.02em}}
.head .big{{font-weight:900;font-size:128px;line-height:1.02;letter-spacing:-.02em;color:{t['accent']};
  text-shadow:0 5px 0 rgba(60,30,5,.55),0 10px 34px rgba(0,0,0,.6),0 0 40px rgba(245,184,65,.3)}}
.head .s{{font-weight:700;font-size:46px;margin-top:8px}}
/* a white card */
.card{{background:{t['card']};color:{t['card_ink']};border-radius:28px;padding:34px 40px;
  box-shadow:0 26px 60px rgba(0,0,0,.38);border-top:10px solid {t['accent2']}}}
.card .lab{{display:inline-block;font-weight:700;font-size:30px;color:{t['accent2']};background:rgba(79,209,232,.14);
  padding:4px 16px;border-radius:10px;margin-bottom:10px}}
.card .word{{font-weight:900;font-size:76px;line-height:1.1}}
.card .mean{{font-weight:600;font-size:40px;margin-top:8px}}
.card .parts{{font-weight:600;font-size:32px;color:{t['card_sub']};margin-top:14px;padding-top:14px;
  border-top:2px solid rgba(0,0,0,.08)}}
/* a picture in a frame, a little tilted, like a photo on a board */
.pic{{background:#fff;padding:16px;border-radius:22px;box-shadow:0 30px 70px rgba(0,0,0,.45)}}
.pic img{{display:block;border-radius:12px}}
.pic .cap2{{font-weight:700;font-size:34px;color:{t['card_ink']};text-align:center;padding:14px 6px 4px}}
/* a stamp */
.stamp{{display:inline-flex;align-items:center;gap:18px;padding:16px 34px;border-radius:16px;background:{t['red']};
  color:#fff;font-weight:900;font-size:56px;box-shadow:0 16px 36px rgba(0,0,0,.4),inset 0 0 0 4px rgba(255,255,255,.25)}}
/* a checklist / list that builds */
.list{{background:{t.get('panel', 'rgba(8,14,32,.78)')};border:2px solid rgba(255,255,255,.12);border-radius:30px;padding:30px 36px;
  box-shadow:0 26px 60px rgba(0,0,0,.4);backdrop-filter:blur(6px)}}
.list .t{{font-weight:800;font-size:46px;color:{t['accent']};margin-bottom:16px}}
.it{{display:flex;align-items:center;gap:24px;padding:16px 10px;font-weight:700;font-size:50px;color:#fff}}
.it + .it{{border-top:2px solid rgba(255,255,255,.08)}}
.box{{width:62px;height:62px;border-radius:16px;border:4px solid rgba(255,255,255,.55);flex:none;
  display:flex;align-items:center;justify-content:center}}
.it.on .box{{background:#22c55e;border-color:#22c55e}}
.it.dim{{opacity:.38}}
.num{{width:66px;height:66px;border-radius:50%;background:{t['accent']};color:{t['accent_ink']};flex:none;
  display:flex;align-items:center;justify-content:center;font-weight:900;font-size:40px}}
.it.dim .num{{background:rgba(255,255,255,.25)}}
/* the end card */
.cta .it{{font-size:54px}}
"""


TICK = ('<svg width="40" height="40" viewBox="0 0 24 24"><path d="M4 12.5l5 5L20 6.5" fill="none" stroke="#fff" '
        'stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def esc(s) -> str:
    return _h.escape(str(s or ""))


# ── the cards (HTML) ────────────────────────────────────────────────────────
def card_html(c: dict, state: int, rdir: Path) -> str:
    """The card's inner HTML in a 1080-wide row. `state` counts the steps that have arrived."""
    k = c["kind"]
    w = int(c.get("w", 940))
    if k == "pill":
        return f'<div class="row"><div class="pill">{esc(c["a"])}<span class="bar"></span><span class="b">{esc(c["b"])}</span></div></div>'
    if k == "tag":
        return f'<div class="row"><div class="tag">{esc(c["text"])}</div></div>'
    if k == "point":
        n = f'<span class="n">{esc(c["n"])}</span>' if c.get("n") not in (None, "") else ""
        sub = f'<span class="sub">{esc(c["sub"])}</span>' if c.get("sub") else ""
        size = f' style="font-size:{int(c["size"])}px"' if c.get("size") else ""
        return f'<div class="row"><div class="pt"{size}>{n}<span>{esc(c["text"])}{sub}</span></div></div>'
    if k == "heading":
        return (f'<div class="row"><div class="head" style="width:{w}px">' + (f'<div class="k">{esc(c.get("kicker"))}</div>' if c.get("kicker") else "")
                + f'<div class="big">{esc(c["text"])}</div>' + (f'<div class="s">{esc(c.get("sub"))}</div>' if c.get("sub") else "") + "</div></div>")
    if k == "define":
        return (f'<div class="row"><div class="card" style="width:{w}px"><div class="lab">{esc(c.get("label", "Meaning"))}</div>'
                f'<div class="word">{esc(c["word"])}</div><div class="mean">{esc(c.get("meaning"))}</div>'
                + (f'<div class="parts">{esc(c.get("parts"))}</div>' if c.get("parts") else "") + "</div></div>")
    if k == "picture":
        p = resolve(c["image"], rdir)
        iw = int(c.get("img_w", 820))
        glass = c.get("frame") == "glass"
        rad = 28 if glass else 12
        tilt = float(c.get("tilt", 0 if glass else -2))
        return (f'<div class="row"><div class="{"glass" if glass else "pic"}" style="transform:rotate({tilt}deg)">'
                + f'<div style="{"height:%dpx;" % int(c["img_h"]) if c.get("img_h") else ""}overflow:hidden;border-radius:{rad}px">'
                + f'<img src="{p.as_uri()}" style="display:block;width:{iw}px{";height:100%;object-fit:cover;object-position:" + str(c.get("img_pos", "center")) if c.get("img_h") else ""}"></div>'
                + (f'<div class="cap2">{esc(c.get("caption"))}</div>' if c.get("caption") else "")
                + "</div></div>")
    if k == "stamp":
        # room all round: the stamp is turned a few degrees, and its corners must not be cut by the slot's edge
        return (f'<div class="row" style="justify-content:{c.get("align", "center")};padding:40px 70px">'
                f'<div class="stamp" style="transform:rotate({float(c.get("tilt", -4))}deg)">{esc(c["text"])}'
                f'<span style="display:inline-flex;width:56px;height:56px;border-radius:50%;background:#fff;align-items:center;justify-content:center">'
                f'{TICK.replace("#fff", "#16a34a")}</span></div></div>')
    if k in ("checks", "list", "cta"):
        items = c["items"]
        rows = []
        for i, it in enumerate(items):
            arrived = i < state
            if k == "list":
                cls = "it" + ("" if arrived else " dim")
                lead = f'<span class="num">{i + 1}</span>'
            else:
                cls = "it" + (" on" if arrived else "")
                lead = f'<span class="box">{TICK if arrived else ""}</span>'
            rows.append(f'<div class="{cls}">{lead}<span>{esc(it["text"])}</span></div>')
        title = f'<div class="t">{esc(c["title"])}</div>' if c.get("title") else ""
        return f'<div class="row"><div class="list {"cta" if k == "cta" else ""}" style="width:{w}px">{title}{"".join(rows)}</div></div>'
    if k == "clip":                 # a video in a frame: the frame is drawn here, the video pasted into its hole
        glass = c.get("frame") == "glass"
        return (f'<div class="row"><div class="{"glass" if glass else "pic"}"><div style="width:{int(c.get("vw", 860))}px;height:{int(c.get("vh", 520))}px;'
                f'background:#000;border-radius:{28 if glass else 12}px"></div>' + (f'<div class="cap2">{esc(c.get("caption"))}</div>' if c.get("caption") else "")
                + "</div></div>")
    if k == "html":                 # `states`: [{at, html}] replace the drawing step by step (a diagram that builds)
        sts = c.get("states") or []
        if sts and 0 < state <= len(sts):
            return sts[state - 1]["html"]
        if sts and state > len(sts) and state != 99:
            return sts[-1]["html"]
        return c["html"]
    raise KitError(f"unknown card kind {k!r}")


def card_steps(c: dict) -> list[float]:
    """The times a card changes state (its items arriving)."""
    return [float(it["at"]) for it in (c.get("items") or c.get("states") or []) if it.get("at") is not None]


def card_texts(c: dict) -> list[str]:
    out = [c.get(f) for f in ("a", "b", "text", "kicker", "sub", "word", "meaning", "parts", "caption", "title", "label")]
    out += [it.get("text") for it in c.get("items", [])]
    return [x for x in out if x]


# ── scenes (HTML backgrounds) ───────────────────────────────────────────────
# A scene is "<style>/<motif>/<variant>" (the user's call, 11 Dec 2026: not the same background in every reel; pick it
# from the script and the video, without spoiling the look). The style is the surface, the motif the faint drawings
# of the topic, the variant where the glow sits. Everything is drawn in the reel's own palette at low strength, so
# the text and the teacher always stay the clearest things on screen. Old names ("physics_a") still work.
STYLES = ["blueprint", "chalk", "notebook", "spotlight", "dots", "waves"]

MOTIF_WORDS = {
    "motion": "bus brake gati inertia jadatva velocity speed motion force bal newton momentum sanveg acceleration car "
              "train road friction veg chal rukne jhuk dhakka push pull",
    "optics": "light prakash lens mirror ray refraction reflection prism roshni optics image focus",
    "electric": "current voltage circuit charge resistance battery bijli vidyut capacitor magnet chumbak field ampere",
    "waves": "wave tarang sound dhwani frequency amplitude vibration oscillation shm pendulum",
    "gravity": "gravity gurutvakarshan planet orbit satellite earth prithvi moon chand mass weight",
    "thermo": "heat garmi temperature thermo thermodynamics gas pressure entropy energy urja",
    "atom": "atom electron proton neutron nucleus quantum photon orbital bohr radioactive",
    "cell": "cell koshika mitosis meiosis organelle nucleus membrane tissue division",
    "dna": "dna rna gene chromosome heredity genetics replication protein mutation",
    "molecule": "bond molecule reaction carbon organic acid base salt compound element mole hybridisation",
}
MOTIF_FORMULAS = {
    "motion": ["F = ma", "p = mv", "v = u + at", "s = ut + ½at²", "F = Δp/Δt", "a = Δv/Δt"],
    "optics": ["1/f = 1/v − 1/u", "n = c/v", "m = v/u", "P = 1/f", "i = r"],
    "electric": ["V = IR", "P = VI", "Q = CV", "F = qE", "R = ρl/A"],
    "waves": ["v = fλ", "T = 1/f", "y = A sin ωt", "ω = 2πf"],
    "gravity": ["F = Gm₁m₂/r²", "g = GM/R²", "v = √(2gR)", "T² ∝ r³"],
    "thermo": ["PV = nRT", "ΔU = Q − W", "Q = mcΔT", "η = 1 − T₂/T₁"],
    "atom": ["E = hν", "λ = h/p", "E = mc²", "rₙ ∝ n²"],
    "cell": ["2n → n", "G1 → S → G2 → M", "ATP", "mitosis"],
    "dna": ["A = T", "G ≡ C", "5′ → 3′", "DNA → RNA → protein"],
    "molecule": ["sp³", "C₆H₆", "H₂O", "pH = −log[H⁺]", "ΔG = ΔH − TΔS"],
}
SUBJECT_MOTIF = {"physics": "motion", "chemistry": "molecule", "biology": "cell"}


def _motif_svg(m: str, c: str, x: float, y: float, k: float, rot: float) -> str:
    """One drawing of the topic, centred on (x, y), k times its size, in colour c."""
    g = f'<g transform="translate({x:.0f} {y:.0f}) rotate({rot:.1f}) scale({k:.2f})" fill="none" stroke="{c}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round">'
    if m == "motion":          # a bus on a road, with motion lines
        d = ('<rect x="-150" y="-60" width="300" height="110" rx="18"/><rect x="-125" y="-40" width="60" height="40" rx="6"/>'
             '<rect x="-50" y="-40" width="60" height="40" rx="6"/><rect x="25" y="-40" width="60" height="40" rx="6"/>'
             '<circle cx="-90" cy="58" r="22"/><circle cx="90" cy="58" r="22"/><line x1="-230" y1="85" x2="230" y2="85"/>'
             '<line x1="-260" y1="-30" x2="-185" y2="-30"/><line x1="-280" y1="0" x2="-185" y2="0"/><line x1="-250" y1="30" x2="-185" y2="30"/>')
    elif m == "optics":        # a lens and rays meeting at its focus
        d = ('<path d="M 0 -130 Q 45 0 0 130 Q -45 0 0 -130 Z"/><line x1="-230" y1="-80" x2="0" y2="-80"/>'
             '<line x1="0" y1="-80" x2="200" y2="0"/><line x1="-230" y1="0" x2="200" y2="0"/><line x1="-230" y1="80" x2="0" y2="80"/>'
             '<line x1="0" y1="80" x2="200" y2="0"/><circle cx="200" cy="0" r="6"/>')
    elif m == "electric":      # a battery, a resistor and a bulb in a loop
        d = ('<path d="M -180 -100 H 180 V 100 H 40"/><path d="M -40 100 H -180 V -100"/>'
             '<path d="M -40 100 l 10 -18 l 14 36 l 14 -36 l 14 36 l 14 -36 l 14 36 l 0 -18"/>'
             '<line x1="-195" y1="-20" x2="-165" y2="-20"/><line x1="-205" y1="0" x2="-155" y2="0"/>'
             '<circle cx="180" cy="0" r="28"/><path d="M 165 -10 l 30 20 M 165 10 l 30 -20"/>')
    elif m == "waves":         # a wave with its wavelength marked
        d = ('<path d="M -240 0 Q -200 -90 -160 0 T -80 0 T 0 0 T 80 0 T 160 0 T 240 0"/>'
             '<line x1="-200" y1="-110" x2="-40" y2="-110"/><path d="M -200 -120 v 20 M -40 -120 v 20"/>')
    elif m == "gravity":       # a planet, its orbit and a moon
        d = ('<circle r="60"/><ellipse rx="220" ry="80" transform="rotate(-15)"/><circle cx="205" cy="-55" r="18"/>'
             '<path d="M -40 -40 q 40 20 80 0"/>')
    elif m == "thermo":        # a thermometer and rising heat
        d = ('<rect x="-22" y="-150" width="44" height="200" rx="22"/><circle cy="80" r="40"/><line x1="0" y1="60" x2="0" y2="-90"/>'
             '<path d="M 90 60 q -25 -40 0 -80 t 0 -80"/><path d="M 140 60 q -25 -40 0 -80 t 0 -80"/>')
    elif m == "atom":          # a nucleus with three orbits
        d = ('<circle r="22"/><ellipse rx="170" ry="60"/><ellipse rx="170" ry="60" transform="rotate(60)"/>'
             '<ellipse rx="170" ry="60" transform="rotate(-60)"/><circle cx="170" cy="0" r="10"/>')
    elif m == "cell":          # a cell with its nucleus and organelles
        d = ('<ellipse rx="210" ry="150"/><circle cx="-30" cy="-10" r="55"/><circle cx="-30" cy="-10" r="18"/>'
             '<ellipse cx="110" cy="60" rx="45" ry="20"/><ellipse cx="90" cy="-80" rx="35" ry="16" transform="rotate(25 90 -80)"/>'
             '<circle cx="-140" cy="70" r="10"/><circle cx="40" cy="100" r="8"/>')
    elif m == "dna":           # a double helix
        d = ('<path d="M -60 -200 C 60 -150 60 -100 -60 -50 C -180 0 -180 50 -60 100 C 60 150 60 200 -60 250"/>'
             '<path d="M -60 -200 C -180 -150 -180 -100 -60 -50 C 60 0 60 50 -60 100 C -180 150 -180 200 -60 250"/>'
             + "".join(f'<line x1="{-110 - 20 * ((i % 2) * 2 - 1)}" y1="{-175 + i * 50}" x2="{-10 + 20 * ((i % 2) * 2 - 1)}" y2="{-175 + i * 50}"/>' for i in range(9)))
    elif m == "molecule":      # a benzene ring and a ball-and-stick bond
        d = ('<path d="M 0 -90 L 78 -45 L 78 45 L 0 90 L -78 45 L -78 -45 Z"/><circle r="45"/>'
             '<line x1="78" y1="-45" x2="170" y2="-100"/><circle cx="185" cy="-108" r="20"/><line x1="-78" y1="45" x2="-170" y2="100"/>'
             '<circle cx="-185" cy="108" r="20"/>')
    else:
        d = '<circle r="80"/><line x1="-120" y1="0" x2="120" y2="0"/><line x1="0" y1="-120" x2="0" y2="120"/>'
    return g + d + "</g>"


def parse_scene(name: str) -> tuple[str, str, str]:
    """(style, motif, variant) from "style/motif/variant", or from an old "physics_a"."""
    if "/" in name:
        parts = (name.split("/") + ["", "", ""])[:3]
        st = parts[0] if parts[0] in STYLES else "blueprint"
        mo = parts[1] if parts[1] in MOTIF_FORMULAS else "motion"
        return st, mo, parts[2] or "a"
    subject = name.split("_")[0]
    return "blueprint", SUBJECT_MOTIF.get(subject, "motion"), name.split("_")[-1]


def scene_html(name: str, theme: dict, seed: int) -> str:
    """A designed background in the reel's palette: a surface (the style), faint drawings and formulas of the topic
    (the motif), and a soft glow (the variant)."""
    rnd = np.random.default_rng(seed)
    t = theme
    style, motif, var = parse_scene(name)
    glow = {"a": (540, 380), "b": (300, 620), "c": (800, 520)}.get(var, (540, 420))
    c = t["doodle"]
    svg: list[str] = []
    defs = ""
    # the surface
    if style == "blueprint":
        defs = (f'<pattern id="g" width="54" height="54" patternUnits="userSpaceOnUse"><path d="M 54 0 L 0 0 0 54" fill="none" '
                f'stroke="{t["line"]}" stroke-width="1.5"/></pattern>')
        svg.append('<rect width="1080" height="1920" fill="url(#g)"/>')
    elif style == "chalk":
        defs = ('<filter id="n"><feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="3"/>'
                '<feColorMatrix values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 .05 0"/></filter>')
        svg.append('<rect width="1080" height="1920" filter="url(#n)"/>')
        for _ in range(5):                                   # wiped chalk smudges
            x, y = int(rnd.integers(80, 1000)), int(rnd.integers(300, 1800))
            svg.append(f'<ellipse cx="{x}" cy="{y}" rx="{int(rnd.integers(140, 260))}" ry="{int(rnd.integers(30, 60))}" '
                       f'fill="rgba(255,255,255,.025)" transform="rotate({rnd.uniform(-15, 15):.0f} {x} {y})"/>')
    elif style == "notebook":
        svg += [f'<line x1="0" y1="{y}" x2="1080" y2="{y}" stroke="{t["line"]}" stroke-width="2"/>' for y in range(260, 1920, 64)]
        svg.append(f'<line x1="120" y1="0" x2="120" y2="1920" stroke="{t["accent2"]}" stroke-opacity=".18" stroke-width="3"/>')
    elif style == "dots":
        defs = (f'<pattern id="d" width="46" height="46" patternUnits="userSpaceOnUse"><circle cx="23" cy="23" r="2.6" '
                f'fill="{t["line"]}"/></pattern><linearGradient id="beam" x1="0" y1="0" x2="1" y2="1">'
                f'<stop offset="0" stop-color="{t["accent2"]}" stop-opacity=".08"/><stop offset="1" stop-color="{t["accent2"]}" stop-opacity="0"/></linearGradient>'
                '<filter id="soft" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="70"/></filter>')
        svg += ['<rect width="1080" height="1920" fill="url(#d)"/>',
                '<path d="M 0 260 L 640 0 L 1080 0 L 1080 220 L 0 1000 Z" fill="url(#beam)" filter="url(#soft)"/>']
    elif style == "waves":
        for k in range(7):
            y0 = 380 + k * 210 + int(rnd.integers(-30, 30))
            a = int(rnd.integers(30, 70))
            svg.append(f'<path d="M -40 {y0} q 135 {-a} 270 0 t 270 0 t 270 0 t 270 0 t 270 0" fill="none" '
                       f'stroke="{t["accent2"]}" stroke-opacity="{.05 + .02 * (k % 3):.2f}" stroke-width="3"/>')
    # spotlight: the surface is the gradient and the glow alone, with bokeh
    if style == "spotlight":
        for _ in range(9):
            svg.append(f'<circle cx="{int(rnd.integers(0, 1080))}" cy="{int(rnd.integers(200, 1900))}" r="{int(rnd.integers(30, 110))}" '
                       f'fill="{t["accent2"]}" fill-opacity="{rnd.uniform(.03, .07):.3f}"/>')
    # the motif: two or three drawings of the topic, away from the middle, plus its formulas in handwriting
    if style != "spotlight":
        spots = [(200, 820), (860, 1250), (230, 1620), (850, 640)]
        rnd.shuffle(spots)
        for (x, y) in spots[: 2 + int(rnd.integers(0, 2))]:
            svg.append(_motif_svg(motif, c, x + int(rnd.integers(-40, 40)), y + int(rnd.integers(-40, 40)),
                                  float(rnd.uniform(.55, .85)), float(rnd.uniform(-14, 14))))
    words = list(MOTIF_FORMULAS.get(motif, [])) + list(DOODLES.get({"motion": "physics", "optics": "physics", "electric": "physics",
                                                                    "waves": "physics", "gravity": "physics", "thermo": "physics",
                                                                    "atom": "physics", "cell": "biology", "dna": "biology"}.get(motif, "chemistry"), []))[:4]
    rnd.shuffle(words)
    tspots = [(110, 330), (690, 250), (560, 1060), (90, 1300), (700, 1560), (380, 1820)]
    for (x, y), wd in zip(tspots[: 4 if style != "spotlight" else 2], words):
        x += int(rnd.integers(-30, 30))
        svg.append(f'<text x="{x}" y="{y}" transform="rotate({rnd.uniform(-10, 10):.1f} {x} {y})" font-size="{int(rnd.integers(42, 62))}" '
                   f'fill="{c}" font-family="Hand">{esc(wd)}</text>')
    glow_a = .20 if style == "spotlight" else .15
    return f"""<div style="position:relative;width:1080px;height:1920px;background:radial-gradient(1200px 900px at {glow[0]}px {glow[1]}px,
 {t['ink']} 0%, {t['ink2']} 75%)">
<svg width="1080" height="1920" style="position:absolute;left:0;top:0"><defs>{defs}</defs>{''.join(svg)}</svg>
<div style="position:absolute;left:{glow[0] - 420}px;top:{glow[1] - 420}px;width:840px;height:840px;border-radius:50%;
 background:radial-gradient(circle,{t['glow'] if 'glow' in t else 'rgba(245,184,65,.16)'},rgba(0,0,0,0) 70%);opacity:{glow_a / .15:.2f}"></div></div>"""


def pick_motif(text: str, subject: str) -> str:
    """The topic's drawings, from the words of the script (in Hinglish): the motif with most words, else the subject's."""
    from .hinglish import text as hing
    words = {"".join(ch for ch in w.lower() if ch.isalnum()) for w in hing(text).split()}
    best, n = SUBJECT_MOTIF.get(subject, "motion"), 0
    for m, ws in MOTIF_WORDS.items():
        k = sum(1 for w in ws.split() if w in words)
        if k > n:
            best, n = m, k
    return best


# ── Chrome: HTML to transparent PNGs ────────────────────────────────────────
def chrome() -> str:
    c = settings().get("chrome")
    for p in [c, r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome") or "",
              shutil.which("chromium") or ""]:
        if p and Path(p).exists():
            return str(p)
    raise KitError("the explainer look draws its cards with Chrome or Edge, and neither is installed")


class Html:
    """Renders HTML pieces (each in a 1080-wide slot of a given height) to RGBA, in batches, cached by content."""

    def __init__(self, cache: Path, style: str):
        self.cache, self.style = cache, style
        cache.mkdir(parents=True, exist_ok=True)
        self.todo: dict[str, tuple[str, int]] = {}
        self.got: dict[str, tuple[Image.Image, int, int]] = {}

    def key(self, body: str, h: int) -> str:
        return hashlib.sha1((self.style + "|" + str(h) + "|" + body).encode("utf-8")).hexdigest()[:20]

    def want(self, body: str, h: int) -> str:
        k = self.key(body, h)
        if k not in self.got and not (self.cache / f"{k}.png").exists():
            self.todo[k] = (body, h)
        return k

    def run(self):
        items = list(self.todo.items())
        self.todo.clear()
        batch, total = [], 0
        for k, (body, h) in items:
            if batch and total + h > 14000:
                self._shoot(batch)
                batch, total = [], 0
            batch.append((k, body, h))
            total += h
        if batch:
            self._shoot(batch)

    def _shoot(self, batch):
        total = sum(h for _, _, h in batch)
        y, slots = 0, []
        for k, body, h in batch:
            slots.append(f'<div class="slot" style="top:{y}px;height:{h}px">{body}</div>')
            y += h
        page = f'<!doctype html><html><head><meta charset="utf-8"><style>{self.style}</style></head><body style="height:{total}px">{"".join(slots)}</body></html>'
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "p.html"
            f.write_text(page, encoding="utf-8")
            shot = Path(td) / "s.png"
            r = subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                                "--force-device-scale-factor=1", "--default-background-color=00000000",
                                "--allow-file-access-from-files", f"--user-data-dir={Path(td) / 'u'}",
                                "--virtual-time-budget=3000", f"--window-size=1080,{total}", f"--screenshot={shot}", f.as_uri()],
                               capture_output=True, text=True, timeout=180)
            if not shot.exists():
                raise KitError("Chrome didn't draw the cards: " + (r.stderr or "")[-300:])
            im = Image.open(shot).convert("RGBA")
            im.load()
        y = 0
        for k, _, h in batch:
            im.crop((0, y, W, y + h)).save(self.cache / f"{k}.png")
            y += h

    def get(self, k: str) -> tuple[Image.Image, int, int]:
        """(the trimmed image, its x and y in the slot)."""
        if k not in self.got:
            im = Image.open(self.cache / f"{k}.png").convert("RGBA")
            bb = im.getchannel("A").getbbox() or (0, 0, 1, 1)
            self.got[k] = (im.crop(bb), bb[0], bb[1])
        return self.got[k]

    def solid(self, k: str) -> tuple[int, int, int, int]:
        """The piece's box in its slot without its soft shadow (alpha over 64), for the overlap check."""
        im, x, y = self.get(k)
        bb = im.getchannel("A").point(lambda v: 255 if v > 64 else 0).getbbox() or (0, 0, im.width, im.height)
        return (x + bb[0], y + bb[1], x + bb[2], y + bb[3])


# ── motion helpers ──────────────────────────────────────────────────────────
def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def ease_io(x: float) -> float:
    """Cubic ease in and out: starts and stops without a jolt (the moves and the push-ins)."""
    x = min(1.0, max(0.0, x))
    return 4 * x ** 3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def ease_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def back_out(x: float, s: float = 1.9) -> float:
    x = min(1.0, max(0.0, x)) - 1
    return x * x * ((s + 1) * x + s) + 1


def fade(im: Image.Image, a: float) -> Image.Image:
    if a >= 0.999:
        return im
    im = im.copy()
    im.putalpha(im.getchannel("A").point(lambda v: int(v * a)))
    return im


# ── the compositor ──────────────────────────────────────────────────────────
def _hit(a, b, gap: float = 0.0) -> bool:
    """Do boxes a and b (x0, y0, x1, y1) overlap, or come closer than `gap`?"""
    return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap


class Composer:
    def __init__(self, rdir: Path, plan: dict, sequential: bool):
        from .render import Seq, grab
        self.Seq, self.grab = Seq, grab
        self.rdir, self.plan, self.seq = rdir, plan, sequential
        take = read_json(rdir / "take.json")
        if not take:
            raise KitError("run `av take` first")
        self.take_path = rdir / take["file"]
        self.tw, self.th, self.take_len = take["w"], take["h"], take["duration"]
        self.box = tuple(take["box"])
        fx0, fy0, fx1, fy1 = take["face"]
        x0, y0, x1, y1 = self.box
        self.anchor = ((fx0 + fx1) / 2 - x0, (fy0 + fy1) / 2 - y0)
        self.face_h = fy1 - fy0
        self.crop_h = y1 - y0
        self.head_top = max(0.0, (fy0 - y0) - 0.45 * self.face_h)     # the top of his hair, in the cut-out
        self.theme = THEMES[plan.get("theme", "physics_night")]
        self.html = Html(rdir / "out" / "_html", css(self.theme))
        self.beats = plan["beats"]
        self._prepare()
        if sequential:
            self.take_src = Seq(self.take_path, self.tw, self.th, fit="native")
        self.vsrc: dict = {}
        self.prev = None

    # everything Chrome draws, asked for up front and drawn in a few batches
    def _prepare(self):
        p, hh = self.plan, self.html
        self.scene_keys = []
        for n, s in enumerate(p.get("scenes") or []):
            if s.get("bg"):
                self.scene_keys.append(hh.want(scene_html(s["bg"], self.theme, seed=n + 7), H))
            else:
                self.scene_keys.append(None)
        self.card_keys = []
        for c in p.get("cards") or []:
            steps = card_steps(c)
            n_states = len(steps) + 1 if steps else 1
            body_h = int(c.get("h", 1100))
            self.card_keys.append([hh.want(card_html(c, (st if steps else 99), self.rdir), body_h) for st in range(n_states)])
        self.cap_keys = []
        em = self._emphasis()
        for c in p.get("captions") or []:
            ks = []
            for i in range(len(c["words"])):
                spans = "".join(f'<span class="w{" hi" if j == i else (" em" if self._norm(w["w"]) in em else "")}">{esc(w["w"])}</span> '
                                for j, w in enumerate(c["words"]))
                ks.append(hh.want(f'<div class="row"><div class="cap">{spans}</div></div>', 260))
            self.cap_keys.append(ks)
        tp = p.get("topic") or {}
        self.topic_key = None
        if tp.get("text"):
            a, _, b = str(tp["text"]).partition("·")
            inner = f'{esc(a.strip())} <span class="s">· {esc(b.strip())}</span>' if b else esc(a.strip())
            self.topic_key = hh.want(f'<div class="row"><div class="topic"><span class="dot"></span>{inner}</div></div>', 120)
        e = p.get("end") or {}
        self.logo = None
        if e.get("logo"):
            lp = resolve(e["logo"], self.rdir)
            if lp.exists():
                lg = Image.open(lp).convert("RGBA")
                k = 560 / lg.width
                self.logo = lg.resize((560, round(lg.height * k)), Image.LANCZOS)
        if hh.todo:
            log(f"  drawing {len(hh.todo)} cards, captions and scenes with Chrome")
            hh.run()
        self.scene_img = {}
        g = np.linspace(0, 1, H, dtype=np.float32)
        shade = 1 - self.theme["shade_top"] * np.clip((0.16 - g) / 0.16, 0, 1)
        self.top_shade = shade[:, None, None]
        # his outline in the cut-out (from one frame), for the overlap check
        self.body = None
        try:
            x0, y0, x1, y1 = self.box
            rgb = self.grab(self.take_path, min(1.0, self.take_len / 2), self.tw, self.th, fit="native")
            a = np.asarray(K.key(rgb[y0:y1, x0:x1]).getchannel("A")) > 60
            ys, xs = np.nonzero(a)
            if len(xs):
                self.body = (float(np.percentile(xs, 1)), float(ys.min()), float(np.percentile(xs, 99)), float(y1 - y0))
        except Exception:                                          # noqa: BLE001 (the check then uses the face box)
            pass
        if not self.body:
            ax, _ = self.anchor
            self.body = (ax - 1.6 * self.face_h, self.head_top, ax + 1.6 * self.face_h, float(self.crop_h))

    @staticmethod
    def _norm(w: str) -> str:
        return "".join(ch for ch in str(w).lower() if ch.isalnum())

    def _emphasis(self) -> set[str]:
        """Words drawn in the accent colour: the plan's `emphasis`, else meta's hilite (in Hinglish)."""
        from .hinglish import roman
        words = self.plan.get("emphasis")
        if words is None:
            words = (read_json(self.rdir / "meta.json", {}) or {}).get("hilite") or []
        out = set()
        for w in words:
            for part in str(w).split():
                out.add(self._norm(roman(part)))
        return {w for w in out if len(w) >= 3}

    # video frames (scenes and clip cards), read forward while rendering, grabbed for stills
    def _video(self, key, path: Path, local: float, w: int, h: int) -> np.ndarray:
        if not self.seq:
            return self.grab(path, max(0.0, local), w, h)
        src = self.vsrc.get(key)
        if src is None:
            src = self.vsrc[key] = self.Seq(path, w, h, start=max(0.0, local))
        return src.next()

    # the ground: a scene, moving slowly, dissolving into the next
    def _scene_frame(self, n: int, t: float) -> np.ndarray:
        s = self.plan["scenes"][n]
        span = max(0.5, float(s["to"]) - float(s["from"]) + DISSOLVE)
        u = min(1.0, max(0.0, (t - float(s["from"]) + DISSOLVE / 2) / span))     # a steady, slow drift
        mv = s.get("move", "in")
        z = 1.0 + 0.07 * (u if mv != "out" else 1 - u)
        dx = {"left": -1, "right": 1}.get(mv, 0) * 30 * u
        if s.get("video"):
            p = resolve(s["video"], self.rdir)
            fr = self._video(("scene", n), p, float(s.get("start", 0)) + max(0.0, t - float(s["from"]) + DISSOLVE / 2), W, H)
            im = Image.fromarray(fr)
        else:
            if n not in self.scene_img:
                if self.scene_keys[n]:
                    im0 = Image.open(self.html.cache / f"{self.scene_keys[n]}.png").convert("RGB")
                else:
                    from .render import cover_image
                    im0 = Image.fromarray(cover_image(resolve(s["image"], self.rdir), W, H))
                self.scene_img[n] = im0
            im = self.scene_img[n]
        cw, ch = W / z, H / z
        x0 = (W - cw) / 2 + dx
        y0 = (H - ch) / 2
        f = np.asarray(im.resize((W, H), Image.BICUBIC, box=(x0, y0, x0 + cw, y0 + ch)), dtype=np.float32)
        if (s.get("video") or s.get("image")) and float(s.get("dim", 0.35)) > 0:     # a photo or clip sits back
            f = f * (1 - float(s.get("dim", 0.35)))
        return f

    def _ground(self, t: float) -> Image.Image:
        sc = self.plan.get("scenes") or []
        cur = next((i for i, s in enumerate(sc) if float(s["from"]) <= t < float(s["to"])), len(sc) - 1)
        f = self._scene_frame(cur, t)
        # dissolve: the end of one scene into the start of the next, eased
        nxt = cur + 1
        if nxt < len(sc) and t > float(sc[cur]["to"]) - DISSOLVE / 2:
            a = ease_io((t - (float(sc[cur]["to"]) - DISSOLVE / 2)) / DISSOLVE)
            f = f * (1 - a) + self._scene_frame(nxt, t) * a
        prv = cur - 1
        if prv >= 0 and t < float(sc[cur]["from"]) + DISSOLVE / 2:
            a = ease_io((t - (float(sc[cur]["from"]) - DISSOLVE / 2)) / DISSOLVE)
            f = self._scene_frame(prv, t) * (1 - a) + f * a
        b = max(self._busy(t), self._scene_soft(t))
        if b > 0.01:                       # a big card is up: the scene goes soft and a little darker, so the card leads
            small = Image.fromarray(f.clip(0, 255).astype(np.uint8)).resize((W // 6, H // 6), Image.BILINEAR)
            # the blur grows with b (no sharp ghost under a blurred copy), and the scene dims a little
            soft = np.asarray(small.filter(ImageFilter.GaussianBlur(0.8 + 3.0 * b)).resize((W, H), Image.BICUBIC), dtype=np.float32)
            k = min(1.0, b * 2.0)
            f = (f * (1 - k) + soft * k) * (1 - 0.22 * b)
        f = f * self.top_shade
        return Image.fromarray(f.clip(0, 255).astype(np.uint8)).convert("RGBA")

    def _scene_soft(self, t: float) -> float:
        """A scene's own `soft` (0..1): a busy photo kept a little soft all along, so the words on it stay clear."""
        sc = self.plan.get("scenes") or []
        if not sc:
            return 0.0

        def at(x):
            cur = next((s for s in sc if float(s["from"]) <= x < float(s["to"])), sc[-1])
            if cur.get("focus_at") is not None and x < float(cur["focus_at"]):
                return 0.0                     # the hook: sharp until focus_at, then the focus pulls off (rack focus)
            return float(cur.get("soft", 0) or 0)
        # averaged across the dissolve, so it eases between scenes instead of stepping
        return sum(at(t + d) for d in (-0.3, -0.15, 0, 0.15, 0.3)) / 5

    def _busy(self, t: float) -> float:
        """0..1: how much a big card (diagram, picture, list…) is on screen now, eased in and out over 0.5 s."""
        if self.plan.get("soften") is False:
            return 0.0
        v = 0.0
        for c in self.plan.get("cards") or []:
            if c["kind"] not in BUSY_KINDS or c.get("soften") is False:
                continue
            a, z = float(c["from"]), float(c["to"])
            if a - 0.5 < t < z + 0.5:
                v = max(v, min(ease_io((t - a + 0.5) / 0.5), ease_io((z + 0.5 - t) / 0.5)))
        return v

    # flares between scenes: the team's light-leak clips laid over everything but the words, blended "screen"
    def _flares(self, canvas: Image.Image, t: float):
        for n, fl in enumerate(self.plan.get("flares") or []):
            a = float(fl["at"])
            d = float(fl.get("dur") or self._flare_len(fl))
            if not (a <= t < a + d):
                continue
            u = (t - a) / d
            env = min(1.0, ease_io(u / 0.3), ease_io((1 - u) / 0.55)) * float(fl.get("strength", 0.5))
            fr = np.asarray(self._video(("flare", n), resolve(fl["file"], self.rdir), float(fl.get("start", 0)) + t - a, W, H),
                            dtype=np.float32)
            # the clips jump from bright to dark between frames: smooth them over time, so the light glides
            if self.seq:
                prev = self._flare_prev.get(n) if hasattr(self, "_flare_prev") else None
                if prev is not None:
                    fr = prev * 0.6 + fr * 0.4
                self.__dict__.setdefault("_flare_prev", {})[n] = fr
            # strong at the edges, soft over the middle, so his face and the words never wash out
            if not hasattr(self, "_flare_mask"):
                yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
                r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H * 0.55) / (H * 0.55)) ** 2)
                self._flare_mask = (0.25 + 0.75 * np.clip((r - 0.35) / 0.65, 0, 1))[..., None]
            fr = fr * self._flare_mask * env
            arr = np.asarray(canvas, dtype=np.float32)
            rgb = 255 - (255 - arr[..., :3]) * (255 - fr) / 255
            canvas.paste(Image.fromarray(np.concatenate([rgb, arr[..., 3:]], axis=2).clip(0, 255).astype(np.uint8), "RGBA"))

    def _flare_len(self, fl: dict) -> float:
        if "_len" not in fl:
            try:
                fl["_len"] = round(min(2.0, ffprobe(resolve(fl["file"], self.rdir))["duration"]), 2)
            except Exception:                                  # noqa: BLE001
                fl["_len"] = 1.0
        return fl["_len"]

    # him: full size, or in the PiP frame, eased between
    def _segs(self):
        return self.plan.get("avatar") or [{"from": 0, "to": 1e9, "mode": "full"}]

    def _mode_at(self, tt: float) -> str:
        segs = self._segs()
        s = next((s for s in segs if float(s["from"]) <= tt < float(s["to"])),
                 segs[-1] if tt >= float(segs[-1]["to"]) else segs[0])
        return s["mode"]

    def _mode(self, t: float) -> tuple[float, float]:
        """(pip 0..1, visible 0..1) at time t."""
        segs = self._segs()
        m_now = self._mode_at(t)
        pip = 1.0 if m_now == "pip" else 0.0
        vis = 0.0 if m_now == "off" else 1.0
        for s in segs[1:]:
            c = float(s["from"])
            if c - 0.001 <= t < c + MOVE:
                before, after = self._mode_at(c - 0.01), s["mode"]
                u = ease_io((t - c) / MOVE)
                pb, pa = (1.0 if before == "pip" else 0.0), (1.0 if after == "pip" else 0.0)
                vb, va = (0.0 if before == "off" else 1.0), (0.0 if after == "off" else 1.0)
                if before == "off" or after == "off":          # fading in or out keeps the size it had
                    pb = pa = pa if before == "off" else pb
                pip = pb + (pa - pb) * u
                vis = vb + (va - vb) * u
        return pip, vis

    def _small(self, t: float) -> float:
        """0..1: how far into the "small" mode he is (full size, scaled down and lower, the screen above him free),
        eased over MOVE at each change, like the PiP move."""
        segs = self._segs()
        v = 1.0 if self._mode_at(t) == "small" else 0.0
        for s in segs[1:]:
            c = float(s["from"])
            if c - 0.001 <= t < c + MOVE:
                b, a = (1.0 if self._mode_at(c - 0.01) == "small" else 0.0), (1.0 if s["mode"] == "small" else 0.0)
                v = b + (a - b) * ease_io((t - c) / MOVE)
        return v

    def _punch(self, t: float) -> float:
        """How far into a push-in he is (0..1) and its scale: eased in over 0.5 s, held, eased out over 0.7 s."""
        z = 1.0
        for p in self.plan.get("punch") or []:
            if isinstance(p, (int, float)):
                p = {"at": float(p), "to": float(p) + 1.2}
            a, b = float(p["at"]), float(p.get("to", float(p["at"]) + 1.2))
            k = float(p.get("scale", 1.1)) - 1
            if a <= t < b + 0.7:
                u = ease_io((t - a) / 0.5) if t < b else 1 - ease_io((t - b) / 0.7)
                z = max(z, 1 + k * min(u, ease_io((t - a) / 0.5)))
        return z

    def _geom(self, t: float) -> dict:
        """Where he is at time t: scale, top-left, the PiP frame (or None), how visible."""
        pip, vis = self._mode(t)
        ax, ay = self.anchor
        sF = FULL_H / self.crop_h * (1 - (1 - SMALL) * self._small(t))     # "small": the same framing, scaled down
        fF = (W / 2, H - (self.crop_h - ay) * sF)
        px0, py0, px1, py1 = PIP
        sP = 0.32 * (py1 - py0) / self.face_h
        fP = ((px0 + px1) / 2, py0 + 0.40 * (py1 - py0))
        sP = max(sP, (py1 - fP[1]) / max(1.0, self.crop_h - ay) * 1.02)     # his body reaches the frame's bottom
        e = pip
        s = sF + (sP - sF) * e
        fx, fy = fF[0] + (fP[0] - fF[0]) * e, fF[1] + (fP[1] - fF[1]) * e
        pos = (fx - ax * s, fy - ay * s)
        z = self._punch(t)
        if z > 1.0005:
            # full size: grow from the top of his head, so nothing above him gets covered; in the PiP: from his face
            pvx, pvy = ax, (self.head_top if e < 0.5 else ay)
            sx, sy = pos[0] + pvx * s, pos[1] + pvy * s
            s2 = s * (1 + (z - 1) * (0.6 if e >= 0.5 else 1.0))
            pos = (sx - pvx * s2, sy - pvy * s2)
            s = s2
        rect = None
        if e > 0.001:
            rect = (px0 * e, py0 * e, W + (px1 - W) * e, H + (py1 - H) * e)
        return {"s": s, "pos": pos, "e": e, "vis": vis, "rect": rect}

    def him_box(self, t: float):
        """His outline on screen at time t (None when he isn't there)."""
        g = self._geom(t)
        if g["vis"] < 0.3:
            return None
        b0, b1, b2, b3 = self.body
        s, (x, y) = g["s"], g["pos"]
        bb = (x + b0 * s, y + b1 * s, x + b2 * s, min(H, y + b3 * s))
        if g["rect"]:
            r = g["rect"]
            bb = (max(bb[0], r[0]), max(bb[1], r[1]), min(bb[2], r[2]), min(bb[3], r[3]))
            if g["e"] > 0.5:                     # in the frame, the frame itself is what must stay clear
                bb = r
        return bb

    def _him(self, canvas: Image.Image, rgb: np.ndarray, t: float):
        g = self._geom(t)
        vis, e, s = g["vis"], g["e"], g["s"]
        if vis <= 0.01:
            return
        x0, y0, x1, y1 = self.box
        him = K.key(rgb[y0:y1, x0:x1])
        im = him.resize((max(1, round(him.width * s)), max(1, round(him.height * s))), Image.BICUBIC)
        pos = (round(g["pos"][0]), round(g["pos"][1]))
        if not g["rect"]:
            canvas.alpha_composite(fade(im, vis), dest=(max(0, pos[0]), max(0, pos[1])),
                                   source=(max(0, -pos[0]), max(0, -pos[1])))
            return
        px0, py0, px1, py1 = PIP
        rx0, ry0, rx1, ry1 = g["rect"]
        rad = int(PIP_R * e)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if not hasattr(self, "_pipbg"):
            gg = np.linspace(0, 1, py1 - py0, dtype=np.float32)[:, None]
            pa, pb = self.theme.get("pip") or (([26, 42, 82], [10, 20, 48]) if "1a2a52" in self.theme.get("pip_bg", "") else ([60, 60, 70], [20, 20, 26]))
            a, b = np.array(pa, np.float32), np.array(pb, np.float32)
            col = (a * (1 - gg) + b * gg)[:, None, :].repeat(px1 - px0, axis=1)
            self._pipbg = Image.fromarray(col.astype(np.uint8)).convert("RGBA")
        bg = self._pipbg.resize((max(1, round(rx1 - rx0)), max(1, round(ry1 - ry0))))
        layer.paste(fade(bg, e), (round(rx0), round(ry0)))
        layer.alpha_composite(im, dest=(max(0, pos[0]), max(0, pos[1])), source=(max(0, -pos[0]), max(0, -pos[1])))
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).rounded_rectangle((rx0, ry0, rx1, ry1), radius=rad, fill=255)
        layer.putalpha(Image.fromarray((np.asarray(layer.getchannel("A"), np.float32) * np.asarray(mask, np.float32) / 255 * vis).astype(np.uint8)))
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((rx0 + 6, ry0 + 18, rx1 + 6, ry1 + 18), radius=rad, fill=(0, 0, 0, int(150 * e * vis)))
        canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)))
        canvas.alpha_composite(layer)
        ac = tuple(int(self.theme["accent"][i:i + 2], 16) for i in (1, 3, 5))
        ImageDraw.Draw(canvas).rounded_rectangle((rx0, ry0, rx1, ry1), radius=rad, outline=(*ac, int(255 * e * vis)), width=6)

    # where each thing sits once it has landed (for the overlap check and fit)
    def card_box(self, i: int, t: float):
        c = self.plan["cards"][i]
        steps = card_steps(c)
        st = sum(1 for a in steps if a <= t) if steps else 0
        x0, y0, x1, y1 = self.html.solid(self.card_keys[i][min(st, len(self.card_keys[i]) - 1)])
        dy = int(c.get("y", 300))
        return (x0, y0 + dy, x1, y1 + dy)

    def caption_box(self, t: float):
        for c, keys in zip(self.plan.get("captions") or [], self.cap_keys):
            if float(c["from"]) <= t < float(c["to"]):
                boxes = []
                for k in {keys[0], keys[-1]}:
                    x0, y0, x1, y1 = self.html.solid(k)
                    boxes.append((x0, CAP_Y + y0, x1, CAP_Y + y1))
                return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        return None

    def topic_box(self, t: float):
        tp = self.plan.get("topic") or {}
        if not self.topic_key or not (float(tp.get("from", 0)) <= t < float(tp.get("to", 1e9))):
            return None
        x0, y0, x1, y1 = self.html.solid(self.topic_key)
        return (x0, TOPIC_Y + y0, x1, TOPIC_Y + y1)

    def logo_box(self, t: float):
        b = self.beats[-1]
        if b.get("layout") != "end" or t < float(b["from"]) + 0.5 or not self.logo:
            return None
        ly = int(self.plan["end"].get("logo_y", 250))
        return ((W - self.logo.width) // 2, ly, (W + self.logo.width) // 2, ly + self.logo.height)

    def layout(self, t: float) -> list[tuple[str, tuple, int | None]]:
        """Everything on screen at time t that must not overlap: (what, box, card index or None)."""
        out = []
        for name, b in (("the topic", self.topic_box(t)), ("the caption", self.caption_box(t)), ("the logo", self.logo_box(t)),
                        ("him", self.him_box(t))):
            if b:
                out.append((name, b, None))
        for i, c in enumerate(self.plan.get("cards") or []):
            if float(c["from"]) + 0.4 <= t <= float(c["to"]):
                out.append((f"card {i + 1} ({c['kind']}{': ' + card_texts(c)[0][:24] if card_texts(c) else ''})", self.card_box(i, t), i))
        return out

    def problems(self, step: float = 0.1) -> list[dict]:
        """Every overlap and cut-off, once per pair, with the first second it happens."""
        seen, out = set(), []
        T = float(self.plan["duration"])
        cards = self.plan.get("cards") or []
        for n in range(int(T / step) + 1):
            t = round(n * step, 2)
            items = self.layout(t)
            for name, b, i in items:
                if i is not None and (b[0] < 12 or b[2] > W - 12 or b[1] < 0 or b[3] > H - 12) and (name, "edge") not in seen:
                    seen.add((name, "edge"))
                    out.append({"t": t, "a": name, "b": "the frame's edge", "ai": i, "bi": None, "kind": "edge"})
            for x in range(len(items)):
                for y in range(x + 1, len(items)):
                    (na, ba, ia), (nb, bb, ib) = items[x], items[y]
                    if ia is None and ib is None and {na, nb} != {"him", "the caption"} and {na, nb} != {"him", "the topic"}:
                        continue
                    if ia is not None and ib is not None and (cards[ia].get("layer") or cards[ib].get("layer")):
                        continue
                    if _hit(ba, bb, 0 if "him" in (na, nb) else 6) and (na, nb) not in seen:
                        seen.add((na, nb))
                        out.append({"t": t, "a": na, "b": nb, "ai": ia, "bi": ib, "kind": "overlap"})
        return out

    def fit(self) -> list[str]:
        """Move what overlaps: cards down from the captions, up off him (or him into the PiP frame), the later of
        two cards under the earlier (or a picture made smaller, or the earlier card out sooner). Changes
        self.plan; returns what it did. What it can't fix stays in problems(), and `av check` fails on it."""
        done: list[str] = []
        for _ in range(16):
            probs = [p for p in self.problems(0.1) if p["kind"] == "overlap"]
            if not probs or not any(self._fix(p, done) for p in probs):
                break
        return done

    def _resize(self, i: int, f: float) -> bool:
        """Make a picture or clip card smaller by f (to 0.55 of what the plan asked at the least)."""
        c = self.plan["cards"][i]
        if c["kind"] not in ("picture", "clip"):
            return False
        keys = ("img_w", "img_h") if c["kind"] == "picture" else ("vw", "vh")
        base = c.setdefault("_size", [c.get(keys[0], 820 if c["kind"] == "picture" else 860), c.get(keys[1])])
        cur = float(c.get(keys[0], base[0]))
        new = max(base[0] * 0.55, cur * f)
        if new >= cur - 4:
            return False
        k = new / cur
        c[keys[0]] = int(new)
        if c.get(keys[1]):
            c[keys[1]] = int(float(c[keys[1]]) * k)
        elif c["kind"] == "clip":
            c[keys[1]] = int(520 * new / 860)
        self.card_keys[i] = [self.html.want(card_html(c, (st if card_steps(c) else 99), self.rdir), int(c.get("h", 1100)))
                             for st in range(len(card_steps(c)) + 1 if card_steps(c) else 1)]
        if self.html.todo:
            self.html.run()
        return True

    def _fix(self, p: dict, done: list[str]) -> bool:
        cards = self.plan.get("cards") or []
        segs = self.plan.get("avatar") or []
        t, ia, ib = p["t"], p["ai"], p["bi"]
        if ia is None and ib is None:                     # him under the caption: nothing to move
            return False
        lay = {n: b for n, b, k in self.layout(t)}
        top_free = max([b[3] for b in (self.topic_box(t), self.caption_box(t)) if b] or [0]) + GAP
        hb = self.him_box(t)
        floor = (hb[1] if hb else H) - GAP
        if (ia is None) != (ib is None):                  # a card and one of: the caption, the topic, the logo, him
            i = ia if ia is not None else ib
            other_name = p["a"] if ia is None else p["b"]
            other = lay.get(other_name)
            c = cards[i]
            cb = self.card_box(i, t)
            if other is None:
                return False
            if other_name in ("the caption", "the topic", "the logo"):
                c["y"] = int(c.get("y", 300) + other[3] + GAP - cb[1])
                done.append(f"card {i + 1} moved down below the {other_name[4:]}")
                return True
            k = next((n for n, s in enumerate(segs) if float(s["from"]) <= t < float(s["to"])), None)
            s = segs[k] if k is not None else None
            if s and s["mode"] == "pip" and k and t - float(s["from"]) < MOVE:      # still moving into the frame
                new = max(float(segs[k - 1]["from"]) + 0.5, float(c["from"]) - MOVE - 0.05)
                if new < float(s["from"]) - 0.01:
                    segs[k - 1]["to"] = s["from"] = round(new, 2)
                    done.append(f"he moves into the frame a moment before card {i + 1}")
                    return True
            if s and s["mode"] == "full" and k and segs[k - 1]["mode"] == "pip" and t - float(s["from"]) < MOVE + 0.3:
                new = round(float(c["to"]) + 0.3, 2)                             # coming back while the card is up
                if new < float(s["to"]) - 0.5:
                    segs[k - 1]["to"] = s["from"] = new
                    done.append(f"he comes back to full size after card {i + 1} leaves")
                    return True
            need = cb[3] - (other[1] - GAP)
            if cb[1] - need >= top_free:
                c["y"] = int(c.get("y", 300) - need)
                done.append(f"card {i + 1} moved up off him")
                return True
            if s and s["mode"] == "full":
                a, b = round(float(c["from"]) - MOVE - 0.05, 2), round(float(c["to"]) + 0.3, 2)
                self.plan["avatar"] = set_mode(segs, a, b, "pip")
                done.append(f"he moves into the frame for card {i + 1}")
                return True
            h = cb[3] - cb[1]
            if h > 0 and self._resize(i, max(0.55, (other[1] - GAP - top_free) / h)):
                c["y"] = int(c.get("y", 300) - (cb[1] - top_free)) if cb[1] > top_free else c.get("y", 300)
                done.append(f"card {i + 1} made smaller to clear him")
                return True
            return False
        # cards on screen together: stack them all, top to bottom in the order they sit, between the captions and
        # him; pictures made smaller if they don't fit; else the earlier card leaves before the later comes
        group = sorted({k for _, _, k in self.layout(t) if k is not None and not cards[k].get("layer")},
                       key=lambda k: (self.card_box(k, t)[1], float(cards[k]["from"])))
        room = floor - top_free
        hs = {k: self.card_box(k, t)[3] - self.card_box(k, t)[1] for k in group}
        total = sum(hs.values()) + GAP * (len(group) - 1)
        if total > room:
            fixed = sum(h for k, h in hs.items() if cards[k]["kind"] not in ("picture", "clip"))
            flex = total - GAP * (len(group) - 1) - fixed
            if flex > 0:
                f = (room - fixed - GAP * (len(group) - 1)) / flex
                if f > 0.5 and any(self._resize(k, max(0.55, f)) for k in group if cards[k]["kind"] in ("picture", "clip")):
                    done.append("a picture made smaller so the cards on screen together all fit")
                    return True
        else:
            y, moved = top_free, False
            for k in group:
                cb = self.card_box(k, t)
                if abs(cb[1] - y) > 1:
                    cards[k]["y"] = int(cards[k].get("y", 300) + y - cb[1])
                    moved = True
                y += hs[k] + GAP
            if moved:
                done.append("cards " + ", ".join(str(k + 1) for k in group) + " stacked so none covers another")
                return True
        first, later = (ia, ib) if float(cards[ia]["from"]) <= float(cards[ib]["from"]) else (ib, ia)
        new_to = round(float(cards[later]["from"]) - 0.3, 2)
        if new_to - float(cards[first]["from"]) >= 1.0 and new_to < float(cards[first]["to"]):
            cards[first]["to"] = new_to
            done.append(f"card {first + 1} now leaves before card {later + 1} comes")
            return True
        return False

    # cards: in with a rise, a pop or a drop; out with a soft fade and a slight shrink; steps cross-fade
    def _cards(self, canvas: Image.Image, t: float):
        for n, (c, keys) in enumerate(zip(self.plan.get("cards") or [], self.card_keys)):
            t0, t1 = float(c["from"]), float(c["to"])
            if not (t0 <= t < t1 + 0.3):
                continue
            steps = card_steps(c)
            st = sum(1 for a in steps if a <= t) if steps else 0
            im, x, y = self.html.get(keys[st])
            y += int(c.get("y", 300))
            if c["kind"] == "clip":                            # the video goes into the frame's black hole
                hole = self._hole(keys[st], im)
                im = im.copy()
                vw, vh = hole[2] - hole[0], hole[3] - hole[1]
                fr = Image.fromarray(self._video(("clip", n), resolve(c["video"], self.rdir),
                                                 float(c.get("start", 0)) + (t - t0), vw, vh)).convert("RGBA")
                m = Image.new("L", (vw, vh), 0)
                ImageDraw.Draw(m).rounded_rectangle((0, 0, vw - 1, vh - 1), radius=28 if c.get("frame") == "glass" else 12, fill=255)
                im.paste(fr, hole[:2], m)
            if steps and st > 0 and t - steps[st - 1] < 0.25:      # the new state fades over the old one
                old, ox, oy = self.html.get(keys[st - 1])
                im2 = Image.new("RGBA", (W, max(y + im.height, oy + int(c.get("y", 300)) + old.height)), (0, 0, 0, 0))
                im2.alpha_composite(old, (ox, oy + int(c.get("y", 300))))
                im2.alpha_composite(fade(im, ease_io((t - steps[st - 1]) / 0.25)), (x, y))
                bb = im2.getchannel("A").getbbox()
                im, x, y = im2.crop(bb), bb[0], bb[1]
            kind = c.get("enter", "rise")
            u = (t - t0) / (0.55 if kind != "pop" else 0.6)
            a, sc, dy, rot, blur = 1.0, 1.0, 0.0, 0.0, 0.0
            if u < 1:
                if kind == "rise":
                    e = ease_io(u)
                    a, sc, dy, blur = ease_io(min(1.0, u * 1.6)), 0.96 + 0.04 * e, 24 * (1 - e), 6 * (1 - e)
                elif kind == "pop":
                    a, sc = ease_io(min(1.0, u * 2.0)), 0.82 + 0.18 * back_out(u, 1.1)
                elif kind == "drop":
                    e = ease_out(u)
                    # a short drop that settles: it stays in its own place, so it never sweeps over the card above
                    a, dy, rot, sc = min(1.0, u * 2.5), -26 * (1 - e), -5 * (1 - e), 1.04 - 0.04 * e
                else:
                    a = ease_io(u)
            if t >= t1:                                            # out: fade, shrink a little, lift a little
                v = ease_io((t - t1) / 0.3)
                blur = max(blur, 5 * v)
                a *= 1 - v
                sc *= 1 - 0.04 * v
                dy -= 14 * v
            if a <= 0.01:
                continue
            if sc != 1.0 or rot:
                cx, cy = x + im.width / 2, y + im.height / 2
                im = im.resize((max(1, round(im.width * sc)), max(1, round(im.height * sc))), Image.BICUBIC)
                if rot:
                    im = im.rotate(rot, Image.BICUBIC, expand=True)
                x, y = round(cx - im.width / 2), round(cy - im.height / 2)
            if blur > 0.4:
                im = im.filter(ImageFilter.GaussianBlur(blur))
            canvas.alpha_composite(fade(im, a), dest=(max(0, x), max(0, int(y + dy))),
                                   source=(max(0, -x), max(0, -int(y + dy))))

    def _hole(self, key: str, im: Image.Image) -> tuple[int, int, int, int]:
        """Where a clip card's black placeholder is, in its trimmed image."""
        if not hasattr(self, "_holes"):
            self._holes = {}
        if key not in self._holes:
            a = np.asarray(im)
            dark = (a[..., 3] > 250) & (a[..., :3].astype(int).sum(axis=2) < 12)
            ys, xs = np.nonzero(dark)
            self._holes[key] = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1) if len(xs) else (16, 16, im.width - 16, im.height - 16)
        return self._holes[key]

    def _captions(self, canvas: Image.Image, t: float):
        for c, keys in zip(self.plan.get("captions") or [], self.cap_keys):
            if not (float(c["from"]) <= t < float(c["to"])):
                continue
            i = max(0, sum(1 for w in c["words"] if float(w["s"]) <= t + 0.03) - 1)
            im, x, y = self.html.get(keys[i])
            a = min(1.0, (t - float(c["from"])) / 0.12, (float(c["to"]) - t) / 0.12)
            canvas.alpha_composite(fade(im, max(0.0, a)), (x, CAP_Y + y))
            return

    def _topic(self, canvas: Image.Image, t: float):
        tp = self.plan.get("topic") or {}
        if not self.topic_key:
            return
        a0, a1 = float(tp.get("from", 0)), float(tp.get("to", 1e9))
        if not (a0 <= t < a1 + 0.4):
            return
        im, x, y = self.html.get(self.topic_key)
        a = ease_io((t - a0) / 0.4) * (1 - ease_io((t - a1) / 0.4) if t >= a1 else 1)
        canvas.alpha_composite(fade(im, a), (x, int(TOPIC_Y + y - 10 * (1 - ease_io((t - a0) / 0.4)))))

    def _end(self, canvas: Image.Image, t: float):
        b = self.beats[-1]
        if b.get("layout") != "end" or t < float(b["from"]) or not self.logo:
            return
        u = ease_io((t - float(b["from"])) / 0.6)
        lg = fade(self.logo, u)
        canvas.alpha_composite(lg, ((W - lg.width) // 2, int(int(self.plan["end"].get("logo_y", 250)) + 30 * (1 - u))))

    def beat_at(self, t: float) -> tuple[int, dict]:
        for i, b in enumerate(self.beats):
            if float(b["from"]) <= t < float(b["to"]):
                return i, b
        return len(self.beats) - 1, self.beats[-1]

    def frame(self, t: float, take_rgb: np.ndarray | None = None) -> np.ndarray:
        if self.seq:
            take_rgb = self.take_src.next() if t < self.take_len else self.take_src.last
        elif take_rgb is None:
            take_rgb = self.grab(self.take_path, min(t, self.take_len - 0.05), self.tw, self.th, fit="native")
        canvas = self._ground(t)
        self._end(canvas, t)
        if take_rgb is not None:
            self._him(canvas, take_rgb, t)
        self._cards(canvas, t)
        self._flares(canvas, t)
        self._topic(canvas, t)
        self._captions(canvas, t)
        return np.asarray(canvas.convert("RGB"), dtype=np.uint8)

    def close(self):
        if self.seq:
            self.take_src.close()
        for s in self.vsrc.values():
            s.close()


def set_mode(segs: list[dict], a: float, b: float, mode: str) -> list[dict]:
    """The avatar segments with [a, b) set to `mode` (only where he is on screen), joined up, and no short
    hop back to full size between two PiP stretches (under 1.4 s), which would look restless."""
    a = max(0.0, a)
    cuts = sorted({float(s["from"]) for s in segs} | {float(s["to"]) for s in segs} | {a, b})
    out = []
    for x, y in zip(cuts, cuts[1:]):
        if y - x < 0.005:
            continue
        m = next((s["mode"] for s in segs if float(s["from"]) <= x < float(s["to"])), None)
        if m is None:
            continue
        if a <= x and y <= b and m != "off":
            m = mode
        if out and out[-1]["mode"] == m and abs(out[-1]["to"] - x) < 0.01:
            out[-1]["to"] = round(y, 2)
        else:
            out.append({"from": round(x, 2), "to": round(y, 2), "mode": m})
    for k in range(1, len(out) - 1):
        if out[k]["mode"] == "full" and out[k - 1]["mode"] == out[k + 1]["mode"] == "pip" and out[k]["to"] - out[k]["from"] < 1.4:
            out[k]["mode"] = "pip"
    merged = []
    for s in out:
        if merged and merged[-1]["mode"] == s["mode"]:
            merged[-1]["to"] = s["to"]
        else:
            merged.append(s)
    return merged


def drawn_texts(plan: dict) -> list[str]:
    """Every text the explainer draws (for the emoji and letters checks)."""
    out = [w["w"] for c in plan.get("captions") or [] for w in c["words"]]
    out += [(plan.get("topic") or {}).get("text") or ""]
    for c in plan.get("cards") or []:
        out += card_texts(c)
    return out


# ── the draft: what `av plan --look explainer` writes before the editor adds the cards ─────────────────────
SUBJECT_THEME = {"physics": ("physics_night", "physics"), "chemistry": ("chem_dark", "chemistry"),
                 "biology": ("bio_lab", "biology"), "zoology": ("bio_lab", "biology"), "botany": ("bio_lab", "biology")}
WHOOSH = "{brand}/SFX/whoosh-velocity-383019.mp3"


def caption_lines(words: list[dict], stop: float) -> list[dict]:
    """Top captions, one line each, in Hinglish: each sentence (or run of words between pauses over 0.35 s) is
    split evenly into lines of about 26 letters and at most 5 words, so no line is left with one word."""
    from .hinglish import caption_words
    from .plan import no_emoji
    words = [{**w, "w": r} for w, r in zip(words, caption_words(words))]
    groups, cur = [], []                              # a sentence, or the words between two pauses
    for w in words:
        if w["s"] >= stop:
            break
        if cur and w["s"] - cur[-1]["e"] > 0.35:
            groups.append(cur)
            cur = []
        cur.append(w)
        if w.get("end"):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    out = []
    for g in groups:                                  # split evenly, so no line is left with one word
        chars = len(" ".join(x["w"] for x in g))
        n = max(math.ceil(chars / 26), math.ceil(len(g) / 5), 1)
        n = min(n, len(g))
        target = chars / n
        line, size, made = [], 0, 0
        for w in g:
            if line and size + len(w["w"]) / 2 >= target and made < n - 1:
                out.append(line)
                line, size, made = [], 0, made + 1
            line.append(w)
            size += len(w["w"]) + 1
        if line:
            out.append(line)
    caps = []
    for n, ln in enumerate(out):
        caps.append({"from": round(ln[0]["s"] if n else 0.0, 2), "to": None,
                     "words": [{"w": no_emoji(w["w"]), "s": round(w["s"], 2), "e": round(w["e"], 2)} for w in ln]})
    for n, c in enumerate(caps):
        c["to"] = round(caps[n + 1]["from"], 2) if n + 1 < len(caps) else round(min(stop, c["words"][-1]["e"] + 0.45), 2)
    return [c for c in caps if c["words"]]


# every subject starts in the user's warm, light look (15 Dec 2026); what changes from reel to reel are its scenes and walls
PALETTES = {"physics": ["warm_light"], "chemistry": ["warm_light"], "biology": ["warm_light"]}


def pick_look(rdir: Path, subject: str, script: str) -> dict:
    """This reel's palette, its two background styles and the topic's drawings: the motif from the script, the
    palette and styles different from the last reel's (work/_looks.json), so no two reels in a row look alike."""
    from .common import WORK
    seen = read_json(WORK / "_looks.json", {}) or {}
    mine = seen.get(rdir.name)
    if mine:                                           # planning the same reel again keeps its look
        return mine
    last = seen.get("_last") or {}
    h = int(hashlib.sha1(rdir.name.encode()).hexdigest(), 16)
    pals = PALETTES.get(subject, ["warm_light"])
    pal = [p for p in pals if p != last.get("theme")] or pals
    surf = [x for x in STYLES if x != "spotlight" and x not in (last.get("styles") or [])]
    look = {"theme": pal[h % len(pal)], "styles": [surf[h % len(surf)], surf[(h // 7 + 1) % len(surf)]],
            "motif": pick_motif(script, subject)}
    if look["styles"][0] == look["styles"][1]:
        look["styles"][1] = "spotlight"
    seen[rdir.name] = look
    seen["_last"] = look
    from .common import write_json
    write_json(WORK / "_looks.json", seen)
    return look


IMPACT = {"sabse", "dhyan", "zaroori", "important", "yaad", "trick", "galti", "galat", "mistake", "pakka", "pakke",
          "concept", "neet", "exam", "aasaan", "easy", "hamesha", "kabhi", "sirf", "secret", "formula", "niyam", "rule",
          "matlab", "samjho", "samjhiye", "dekho", "trap", "answer", "sahi", "kyun", "never", "always", "must"}


def punches(words: list[dict], meta: dict, stop: float) -> list[dict]:
    """A gentle push-in on the lines that matter: a sentence ending in "!", or a word from IMPACT or meta's hilite.
    At most one every 3 s, never in the first second or the last second before the end card."""
    from .hinglish import roman
    from .plan import sentences
    want = IMPACT | {Composer._norm(roman(p)) for w in meta.get("hilite") or [] for p in str(w).split()}
    out: list[dict] = []
    for a, b in sentences(words):
        hit = next((k for k in range(a, b + 1) if Composer._norm(roman(words[k]["w"])) in want), None)
        if hit is None and str(words[b].get("raw", words[b]["w"])).rstrip().endswith("!"):
            hit = max(a, b - 2)
        if hit is None:
            continue
        at = round(float(words[hit]["s"]) - 0.15, 2)
        to = round(min(float(words[b]["e"]), at + 1.8), 2)
        if at < 1.0 or to > stop - 1.0 or (out and at - out[-1]["to"] < 2.3):
            continue
        out.append({"at": at, "to": max(to, round(at + 0.9, 2)), "scale": 1.1})
    return out


def draft(rdir: Path) -> dict:
    """The explainer's skeleton: themed scenes that change every sentence or two, the teacher at full size, top
    captions, a hook (pill and heading) and the end card (logo and Follow/Save/Share). The editor then adds the
    cards for what he says, and moves him into the PiP frame where a card needs the room."""
    from .common import CHARACTERS
    from .plan import LOGO_DARK, no_emoji, sentences
    meta = read_json(rdir / "meta.json", {}) or {}
    wj = read_json(rdir / "words.json")
    if not wj or not read_json(rdir / "take.json"):
        raise KitError("run `av take` first: the plan is built on the take's word clock")
    words, voice_end = wj["words"], float(wj["voice_end"])
    ch = read_json(CHARACTERS / f"{meta.get('teacher', '')}.json", {}) or {}
    subj = (ch.get("subject") or "Physics").strip()
    theme, doodles = SUBJECT_THEME.get(subj.lower(), ("physics_night", "physics"))
    look = pick_look(rdir, doodles, (rdir / "script.txt").read_text(encoding="utf-8") if (rdir / "script.txt").exists() else "")
    theme = look["theme"]
    end_from = round(voice_end + 0.35, 2)
    end_to = round(max(end_from + 4.2, 15.2), 2)                 # the gates want 15 s at least
    # scenes: a new one every 3-5 s, at a sentence start
    cuts, last = [0.0], 0.0
    for a, _ in sentences(words):
        s = float(words[a]["s"])
        if s - last >= 3.0 and end_from - s >= 2.0:
            cuts.append(round(s - 0.05, 2))
            last = s
    cuts.append(end_from)
    variants, moves = ["a", "b", "c"], ["in", "right", "out", "left"]
    st = look["styles"]
    scenes = [{"from": cuts[i], "to": cuts[i + 1], "bg": f"{st[(i // 2) % 2]}/{look['motif']}/{variants[i % 3]}", "move": moves[i % 4]}
              for i in range(len(cuts) - 1)]
    scenes.append({"from": end_from, "to": end_to, "bg": f"spotlight/{look['motif']}/a", "move": "out"})
    first_end = float(words[sentences(words)[0][1]]["e"])
    # the focus pulls inside the first scene, at least 0.6 s before it dissolves into the next
    # (2.4-3.4 s in: the references pull at about 2.5 s)
    hook_to = round(max(1.5, min(max(2.4, min(3.4, first_end + 0.2)), (cuts[1] if len(cuts) > 2 else end_from) - 0.6)), 2)
    # the hook (the references, 15 Dec 2026): the first scene sharp and full size with him big in it and only the
    # audience badge on top; at hook_to the focus pulls off, he steps back ("small") and the title lands above him
    cards = [{"kind": "pill", "a": "NEET 2027", "b": subj, "y": 250, "from": 0.25, "to": hook_to, "enter": "rise", "h": 200}]
    title = no_emoji(hinglish.text(meta.get("topic") or meta.get("on_screen_title") or ""))
    title_to = round(min(hook_to + 2.0, cuts[2] if len(cuts) > 3 else end_from), 2)
    if title:
        cards.append({"kind": "heading", "text": title, "y": 380, "from": round(hook_to + 0.15, 2), "to": title_to,
                      "enter": "pop", "h": 460, "w": 960})
    scenes[0].update({"focus_at": hook_to, "soft": 0.8})
    cards.append({"kind": "cta", "w": 760, "y": 930, "from": round(end_from + 0.3, 2), "to": end_to, "enter": "rise", "h": 560,
                  "items": [{"text": "Follow karo", "at": round(end_from + 1.2, 2)}, {"text": "Save karo", "at": round(end_from + 2.2, 2)},
                            {"text": "Share karo", "at": round(end_from + 3.2, 2)}]})
    # the topic chip: from when the hook leaves to the end card, so the viewer always knows what this is about
    topic = {"text": f"{subj} · {title}" if title else subj, "from": title_to if title else hook_to, "to": end_from}
    return {
        "v": 2, "look": "explainer", "theme": theme, "voice_end": round(voice_end, 2), "duration": end_to,
        "topic": topic,
        "scenes": scenes,
        "avatar": [{"from": 0.0, "to": hook_to, "mode": "full"}, {"from": hook_to, "to": round(end_from - 0.15, 2), "mode": "small"},
                   {"from": round(end_from - 0.15, 2), "to": end_to, "mode": "off"}],
        "cards": cards,
        "captions": caption_lines(words, voice_end + 0.3),
        "beats": [{"from": 0.0, "to": end_from, "layout": "full"}, {"from": end_from, "to": end_to, "layout": "end"}],
        "title": None, "punch": punches(words, meta, end_from), "music": None,
        "sfx": [{"at": end_from, "file": WHOOSH, "gain_db": -17}],
        "end": {"cta": "", "offer": "", "logo": LOGO_DARK, "logo_y": 560},
    }


def sync_beats(plan: dict) -> dict:
    """The checks read `beats`: rebuild them from `avatar` (full -> full, pip -> card) and the end card."""
    end = next((b for b in plan.get("beats") or [] if b.get("layout") == "end"), None)
    stop = float(end["from"]) if end else float(plan["duration"])
    out = []
    for s in plan.get("avatar") or []:
        a, b = float(s["from"]), min(float(s["to"]), stop)
        if b > a and s["mode"] in ("full", "small", "pip"):
            lay = "card" if s["mode"] == "pip" else "full"
            if out and out[-1]["layout"] == lay and abs(out[-1]["to"] - a) < 0.2:
                out[-1]["to"] = round(b, 2)
            else:
                out.append({"from": round(a, 2), "to": round(b, 2), "layout": lay})
    if end:
        out.append(end)
    plan["beats"] = out
    return plan
