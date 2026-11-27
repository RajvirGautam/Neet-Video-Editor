"""The graphics layer: hook, captions, watermark and still stickers, drawn with Pillow.

ffmpeg builds differ per machine (the Homebrew one has no text rendering at all; Windows builds
do), so all text is drawn here instead, the same everywhere. Pillow's raqm layout engine shapes
Devanagari correctly (matras, conjuncts); `fp doctor` says if a machine lacks it.

Output: full-canvas transparent PNGs, one per moment something changes (a caption word lights
up, the hook appears, a sticker pops), plus a few in-between frames for pop animations, listed
with durations in an ffconcat file. ffmpeg overlays that one stream on the video, so a reel
with 150 caption states costs one overlay, not 150.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from .. import assets
from ..templates import resolve_time

RAQM = features.check("raqm")
POP = [0.55, 0.9, 1.06, 1.0]              # pop-in scale per frame
FADE = [0.25, 0.55, 0.85, 1.0]


def rgba(c) -> tuple[int, int, int, int] | None:
    if not c:
        return None
    c = c.lstrip("#")
    if len(c) == 6:
        c += "FF"
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4, 6))


@functools.lru_cache(maxsize=64)
def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    eng = ImageFont.Layout.RAQM if RAQM else ImageFont.Layout.BASIC
    return ImageFont.truetype(path, size, layout_engine=eng)


def wrap(words: list[str], f: ImageFont.FreeTypeFont, max_w: float) -> list[list[int]]:
    """Word indexes per line, greedy, never wider than max_w (a single long word gets its own line)."""
    lines, cur = [], []
    for i, w in enumerate(words):
        test = " ".join(words[j] for j in cur + [i])
        if cur and f.getlength(test) > max_w:
            lines.append(cur)
            cur = []
        cur.append(i)
    if cur:
        lines.append(cur)
    return lines


def text_block(text: str, style: dict, canvas_w: int, colors: list | None = None) -> Image.Image:
    """Text (optionally coloured per word) with stroke, box and shadow, as a tight RGBA image."""
    if style.get("uppercase"):
        text = text.upper()
    f = font(str(assets.font(style.get("font"))), int(style["size"]))
    words = text.split()
    if not words:
        return Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    stroke = int(style.get("stroke_width") or 0)
    lines = wrap(words, f, style.get("max_width", 0.86) * canvas_w - 2 * stroke)
    asc, desc = f.getmetrics()
    lh = int((asc + desc) * style.get("line_spacing", 1.08))
    space = f.getlength(" ")
    widths = [sum(f.getlength(words[i]) for i in ln) + space * (len(ln) - 1) for ln in lines]
    pad = int(style.get("box_padding", 0)) if style.get("box") else 0
    so = style.get("shadow_offset", [0, 6]) if style.get("shadow") else [0, 0]
    W = int(max(widths) + 2 * (stroke + pad) + abs(so[0]) + 8)
    H = int(lh * len(lines) + 2 * (stroke + pad) + abs(so[1]) + 8)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if style.get("box"):
        ImageDraw.Draw(img).rounded_rectangle([0, 0, W - abs(so[0]) - 1, H - abs(so[1]) - 1],
                                              radius=int(style.get("box_radius", 0)), fill=rgba(style["box"]))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0)) if style.get("shadow") else None
    ds = ImageDraw.Draw(shadow) if shadow else None
    align = style.get("align", "center")
    y = stroke + pad
    for li, ln in enumerate(lines):
        if align == "left":
            x = stroke + pad
        elif align == "right":
            x = W - abs(so[0]) - stroke - pad - widths[li]
        else:
            x = (W - abs(so[0]) - widths[li]) / 2
        for i in ln:
            col = rgba((colors[i] if colors and colors[i] else None) or style.get("fill", "#FFFFFF"))
            if ds:
                ds.text((x + so[0], y + so[1]), words[i], font=f, fill=rgba(style["shadow"]),
                        stroke_width=stroke, stroke_fill=rgba(style["shadow"]))
            d.text((x, y), words[i], font=f, fill=col, stroke_width=stroke,
                   stroke_fill=rgba(style.get("stroke")) if stroke else None)
            x += f.getlength(words[i]) + space
        y += lh
    if shadow:
        img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4)))
    img.alpha_composite(layer)
    return img


def sticker(ref: str, width_px: int, seed: str, recent: list[str]) -> tuple[Image.Image, str] | None:
    a = assets.pick(ref, recent=recent, kind="overlays", seed=seed)
    if not a or a.get("animated"):
        return None
    im = Image.open(assets.path(a)).convert("RGBA")
    h = int(im.height * width_px / im.width)
    return im.resize((width_px, max(1, h)), Image.LANCZOS), a["id"]


def scaled(im: Image.Image, k: float) -> Image.Image:
    if abs(k - 1) < 1e-3:
        return im
    return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.BILINEAR)


def caption_chunks(words: list[dict], max_words: int, max_gap: float) -> list[list[int]]:
    chunks, cur = [], []
    for i, w in enumerate(words):
        if cur and (len(cur) >= max_words or w["s"] - words[cur[-1]]["e"] > max_gap
                    or re.search(r"[।?!.,]$", words[cur[-1]]["w"])):
            chunks.append(cur)
            cur = []
        cur.append(i)
    if cur:
        chunks.append(cur)
    return chunks


class Layer:
    """One element on the timeline: an image shown from a to b at a centre point, with an entrance."""
    def __init__(self, img, a, b, cx, cy, anim=None, z=0, tag=""):
        self.img, self.a, self.b, self.cx, self.cy, self.anim, self.z, self.tag = img, a, b, cx, cy, anim, z, tag

    def box(self):
        return [self.cx - self.img.width / 2, self.cy - self.img.height / 2,
                self.cx + self.img.width / 2, self.cy + self.img.height / 2]


SAFE_ZONES = [[0.0, 0.0, 1.0, 0.10],      # status bar + "Reels"/"Shorts" title
              [0.0, 0.82, 1.0, 1.0],      # username, caption, audio line
              [0.86, 0.45, 1.0, 0.86]]    # like / comment / share / remix rail


def zones(CW: int, CH: int) -> list[list[float]]:
    from .. import config
    z = config.settings().get("safe_zones") or SAFE_ZONES
    return [[r[0] * CW, r[1] * CH, r[2] * CW, r[3] * CH] for r in z]


def _hits(box, rects) -> bool:
    return any(min(box[2], r[2]) - max(box[0], r[0]) > 2 and min(box[3], r[3]) - max(box[1], r[1]) > 2 for r in rects)


def _covers_face(box, faces, a, b) -> bool:
    for tm, f in faces or []:
        if f and a - 0.2 <= tm <= b + 0.2:
            w = min(box[2], f[2]) - max(box[0], f[0])
            h = min(box[3], f[3]) - max(box[1], f[1])
            if w > 0 and h > 0 and w * h > 0.08 * (f[2] - f[0]) * (f[3] - f[1]):
                return True
    return False


def place_hook(text: str, h: dict, CW: int, CH: int, faces, a: float, b: float, caption_top: float):
    """The hook image and its centre, placed off the face and out of the app's areas.
    Tries the template's position at shrinking sizes, then the gap under the face; a template
    with "place": "fixed" is drawn where it says (and the check judges it)."""
    style = dict(h["style"])
    if h.get("place", "auto") == "fixed" or not faces:
        im = text_block(text, style, CW)
        return im, CW / 2, h["y"] * CH + im.height / 2, "fixed"
    rects = zones(CW, CH)
    base = int(style["size"])
    sizes = [s for s in (base, int(base * 0.9), int(base * 0.8), int(base * 0.7), int(base * 0.62), 54) if s >= 54]
    in_hook = [f for tm, f in faces if f and a - 0.2 <= tm <= b + 0.2]
    face_bottom = max([f[3] for f in in_hook] or [0])
    safe_top = 0.10 * CH + 10
    rail_left = min([r[0] for r in rects if r[0] > CW / 2] or [CW])
    under_w = max(0.5, min(0.9, 2 * (rail_left - CW / 2 - 12) / CW))      # narrow enough to clear the button rail
    tries = []
    for size in dict.fromkeys(sizes):
        # 1. where the template puts it; 2. as high as the app allows, nearly full width; 3. under the face
        for where, top, maxw in (("template", max(h["y"] * CH, safe_top), style.get("max_width", 0.86)),
                                 ("top", safe_top, 0.94),
                                 ("under face", face_bottom + 24 if face_bottom else None, under_w)):
            if top is None:
                continue
            im = text_block(text, {**style, "size": size, "max_width": maxw}, CW)
            box = [CW / 2 - im.width / 2, top, CW / 2 + im.width / 2, top + im.height]
            if where == "under face" and box[3] > caption_top - 16:
                continue
            if not _hits(box, rects) and not _covers_face(box, faces, a, b):
                return im, CW / 2, top + im.height / 2, f"{where}, {size}px"
    im = text_block(text, style, CW)
    return im, CW / 2, h["y"] * CH + im.height / 2, "no clear spot (check will hold it)"


def build(t: dict, moment: dict, words: list[dict], duration: float, hook_text: str, handle: str,
          out_dir: Path, recent_overlays: list[str], faces: list | None = None) -> dict:
    """Draws every frame of the graphics layer. Returns the ffconcat path, element boxes (for the
    checks) and the stickers used (for the lineage record)."""
    CW, CH = t["canvas"]["width"], t["canvas"]["height"]
    fps = t["canvas"]["fps"]
    out_dir.mkdir(parents=True, exist_ok=True)
    layers: list[Layer] = []
    used = []
    hook_end = 0.0
    hook_place = None

    h = t["hook"]
    if h.get("enabled") and hook_text:
        a = resolve_time(h.get("start", 0), duration)
        b = resolve_time(h.get("end", 3.2), duration)
        hook_end = b
        cap_top = t["captions"]["y"] * CH - t["captions"]["style"]["size"] if t["captions"].get("enabled") else CH * 0.82
        im, cx, cy, hook_place = place_hook(hook_text, h, CW, CH, faces, a, b, cap_top)
        layers.append(Layer(im, a, b, cx, cy, h.get("anim"), 10, "hook"))

    c = t["captions"]
    if c.get("enabled") and words:
        chunks = caption_chunks(words, int(c.get("max_words", 3)), float(c.get("max_gap", 0.6)))
        for k, ch in enumerate(chunks):
            start = words[ch[0]]["s"]
            linger = min(duration, words[ch[-1]]["e"] + 0.5)           # gone soon after the last word
            end = min(words[chunks[k + 1][0]]["s"], linger) if k + 1 < len(chunks) else linger
            for j, wi in enumerate(ch):
                a = max(start, words[wi]["s"]) if j else start
                b = words[ch[j + 1]]["s"] if j + 1 < len(ch) else end
                if b - a < 0.02:
                    continue
                cols = [c["active"].get("fill") if q == j else None for q in range(len(ch))]
                im = text_block(" ".join(words[q]["w"] for q in ch), c["style"], CW, cols)
                layers.append(Layer(im, a, b, CW / 2, c["y"] * CH, c.get("anim") if j == 0 else None, 5, "captions"))

    wm = t["watermark"]
    if wm.get("enabled") and handle:
        im = text_block(wm.get("text", "{handle}").replace("{handle}", handle), wm["style"], CW)
        layers.append(Layer(im, 0, duration, CW / 2, wm["y"] * CH, None, 1, "watermark"))

    for k, o in enumerate(t["overlays"]):
        got = sticker(o["asset"], int(float(o.get("width", 0.22)) * CW), f"{moment['id']}{k}", recent_overlays + used)
        if not got:
            continue
        im, aid = got
        used.append(aid)
        a = resolve_time(o.get("at", "hook_end"), duration, words, hook_end or 3.0)
        b = min(duration, a + float(o.get("dur", 1.2)))
        layers.append(Layer(im, a, b, float(o.get("x", 0.5)) * CW, float(o.get("y", 0.3)) * CH,
                            o.get("anim", "pop"), 8, "overlay"))

    # every moment the picture changes, plus animation frames after each entrance
    marks = {0.0, duration}
    for L in layers:
        marks.update({L.a, L.b})
        if L.anim:
            marks.update(L.a + i / fps for i in range(1, len(POP)))
    marks = sorted(m for m in marks if 0 <= m <= duration)

    def state(tm: float):
        live = []
        for L in sorted(layers, key=lambda L: L.z):
            if L.a <= tm < L.b:
                k = int(round((tm - L.a) * fps))
                f = 1.0
                if L.anim and k < len(POP):
                    f = (POP if L.anim == "pop" else FADE)[k]
                live.append((L, f))
        return live

    frames, cache = [], {}
    for i, tm in enumerate(marks[:-1]):
        live = state(tm + 1e-4)
        key = tuple((id(L), round(f, 3)) for L, f in live)
        if key not in cache:
            canvas = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
            for L, f in live:
                im = L.img
                if L.anim == "fade" and f < 1:
                    im = im.copy()
                    im.putalpha(im.getchannel("A").point(lambda v: int(v * f)))
                elif f != 1:
                    im = scaled(im, f)
                canvas.alpha_composite(im, (int(L.cx - im.width / 2), int(L.cy - im.height / 2)))
            name = f"g{len(cache):05d}.png"
            canvas.save(out_dir / name, compress_level=1)
            cache[key] = name
        frames.append((cache[key], marks[i + 1] - tm))
    lst = out_dir / "graphics.ffconcat"
    with lst.open("w", encoding="utf-8") as fh:
        fh.write("ffconcat version 1.0\n")
        for name, d in frames:
            fh.write(f"file '{name}'\nduration {max(d, 1 / fps):.4f}\n")
        fh.write(f"file '{frames[-1][0]}'\n")
    boxes = {}
    for L in layers:
        boxes.setdefault(L.tag, []).append({"a": round(L.a, 2), "b": round(L.b, 2),
                                            "box": [round(v) for v in L.box()],
                                            "size": int((t[L.tag]["style"]["size"]) if L.tag in t and "style" in t[L.tag] else 0)})
    return {"ffconcat": str(lst), "images": len(cache), "boxes": boxes, "overlays_used": used,
            "hook_end": hook_end, "hook_place": hook_place, "raqm": RAQM}
