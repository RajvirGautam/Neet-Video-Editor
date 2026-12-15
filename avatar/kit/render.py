"""Draw plan.json into the finished reel: 1080 x 1920, 30 fps, H.264 + AAC, -14 LUFS, under 45 MB.

Per frame, bottom to top:
  1. the beat's ground: the brand's moving background tinted dark teal (full, card, end), or the
     cutaway's footage filling the frame, darkened at the bottom so the captions read
  2. card beats: the app recording or screen inside the real phone frame (03_Products/_Phone_Frame,
     at the screen box screen_position.json gives), or a picture card
  3. the teacher, cut out of the green screen: scaled from a HEIGHT only (never stretched), centred
     on his face, running off the bottom edge; a slow breathing zoom and a punch-in on each key word.
     Cutaways show him in a small teal-ringed circle instead.
  4. the hook title (top), then the captions (2-5 words, one key word in brand teal, the words not
     yet spoken dimmed), then on the end beat the NEETGPT Batch logo with the call to action
Beat changes cross-fade over 6 frames. Sound: his voice, a licensed track 21 dB under it and ducked
whenever he speaks, a soft whoosh where the layout changes, all normalised to -14 LUFS in two passes.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import key as K
from .common import (FPS, H, TEAL, TEAL_DARK, W, WHITE, YELLOW, KitError, ffprobe, font_for, font_path, log, pack_dir,
                     read_json, resolve, run)
from .plan import media_path

FULL_H = 1460          # his height (head to the frame's bottom edge) in a full beat, before the zoom
CARD_H = 880           # ... in a card beat, under the phone or picture
PHONE_H = 890
PHONE_TOP = 140
CARD_BOX = (70, 150, 1010, 1000)
BUBBLE_D = 300
BUBBLE_C = (540, 1545)
CAPTION_Y = {"full": 1330, "card": 1700, "cutaway": 1250}
XFADE = 6


# ── frames from files ────────────────────────────────────────────────────────
def _vf(w: int, h: int, fit: str) -> str:
    if fit == "native":
        return f"fps={FPS}"
    return f"fps={FPS},scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},setsar=1"


class Seq:
    """A video read forward, scaled/cropped to w x h at 30 fps; holds its last frame at the end (or loops)."""

    def __init__(self, path: Path, w: int, h: int, start: float = 0.0, loop: bool = False, fit: str = "cover"):
        self.w, self.h, self.last = w, h, None
        cmd = ["ffmpeg", "-v", "error"] + (["-stream_loop", "-1"] if loop else []) + \
              ["-ss", f"{max(0.0, start):.3f}", "-i", str(path), "-an", "-vf", _vf(w, h, fit),
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def next(self) -> np.ndarray:
        n = self.w * self.h * 3
        b = self.p.stdout.read(n) if self.p else b""
        if len(b) == n:
            self.last = np.frombuffer(b, np.uint8).reshape(self.h, self.w, 3)
        if self.last is None:
            self.last = np.zeros((self.h, self.w, 3), np.uint8)
        return self.last

    def close(self):
        if self.p:
            self.p.kill()
            self.p.wait()
            self.p = None


def grab(path: Path, t: float, w: int, h: int, fit: str = "cover", loop_len: float | None = None) -> np.ndarray:
    if loop_len:
        t = t % max(0.1, loop_len - 0.05)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1",
                          "-vf", _vf(w, h, fit), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    if len(raw) < w * h * 3:
        return np.zeros((h, w, 3), np.uint8)
    return np.frombuffer(raw[: w * h * 3], np.uint8).reshape(h, w, 3)


def cover_image(path: Path, w: int, h: int) -> np.ndarray:
    im = Image.open(path).convert("RGB")
    k = max(w / im.width, h / im.height)
    im = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))), Image.LANCZOS)
    l, t = (im.width - w) // 2, (im.height - h) // 2
    return np.asarray(im.crop((l, t, l + w, t + h)))


IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


# ── text ─────────────────────────────────────────────────────────────────────
_FONTS: dict = {}


def _font(size: int, text: str = "") -> ImageFont.FreeTypeFont:
    """The brand's display face, or the Hindi font for a Devanagari word (common.font_for)."""
    k = (str(font_for(text) if text else font_path()), size)
    if k not in _FONTS:
        _FONTS[k] = ImageFont.truetype(k[0], size)
    return _FONTS[k]


def text_block(runs: list[tuple[str, tuple]], size: int, max_w: int, line_gap: float = 1.12,
               stroke: int = 5) -> Image.Image:
    """Words (text, RGBA colour) wrapped to max_w, centred, with a dark stroke and a soft shadow."""
    f = _font(size)                                   # the brand face: the space and the line height
    space = f.getlength(" ")
    lines, cur, cw = [], [], 0.0
    for txt, col in runs:
        ft = _font(size, txt)                         # a Hindi word gets the Hindi font
        wl = ft.getlength(txt)
        if cur and cw + space + wl > max_w:
            lines.append(cur)
            cur, cw = [], 0.0
        cur.append((txt, col, wl, ft))
        cw += (space if len(cur) > 1 else 0) + wl
    if cur:
        lines.append(cur)
    used = [f] + [ft for ln in lines for *_, ft in ln]
    asc, desc = max(x.getmetrics()[0] for x in used), max(x.getmetrics()[1] for x in used)
    lh = int((asc + desc) * line_gap)
    widths = [sum(w for _, _, w, _ in ln) + space * (len(ln) - 1) for ln in lines]
    bw, bh = int(max(widths) + 2 * stroke + 24), int(lh * len(lines) + 2 * stroke + 24)
    im = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    y = 12 + stroke
    for ln, lw in zip(lines, widths):
        x = (bw - lw) / 2
        for txt, col, wl, ft in ln:                   # every word on one baseline, whatever its font
            d.text((x, y + asc), txt, font=ft, fill=col, stroke_width=stroke, stroke_fill=(6, 28, 33, col[3]),
                   anchor="ls")
            x += wl + space
        y += lh
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    shadow.putalpha(im.getchannel("A").point(lambda v: v * 0.55).filter(ImageFilter.GaussianBlur(9)))
    out = Image.new("RGBA", (bw, bh + 6), (0, 0, 0, 0))
    out.alpha_composite(shadow, (0, 6))
    out.alpha_composite(im, (0, 0))
    return out


def _hilite_runs(text: str, hilite: list[str], base=WHITE, hi=TEAL) -> list[tuple[str, tuple]]:
    words = text.split()
    marks = [False] * len(words)
    for h in hilite or []:
        hw = h.split()
        for i in range(len(words) - len(hw) + 1):
            if [re.sub(r"[^\w]", "", x, flags=re.U).lower() for x in words[i:i + len(hw)]] == \
               [re.sub(r"[^\w]", "", x, flags=re.U).lower() for x in hw]:
                for k in range(i, i + len(hw)):
                    marks[k] = True
    return [(w, (*(hi if m else base), 255)) for w, m in zip(words, marks)]


# ── the compositor ───────────────────────────────────────────────────────────
class Composer:
    def __init__(self, rdir: Path, plan: dict, sequential: bool):
        self.rdir, self.plan, self.seq = rdir, plan, sequential
        take = read_json(rdir / "take.json")
        if not take:
            raise KitError("run `av take` first")
        self.take_path = rdir / take["file"]
        self.tw, self.th, self.take_len = take["w"], take["h"], take["duration"]
        x0, y0, x1, y1 = take["box"]
        self.box = (x0, y0, x1, y1)
        fx0, fy0, fx1, fy1 = take["face"]
        self.anchor = ((fx0 + fx1) / 2 - x0, (fy0 + fy1) / 2 - y0)     # his face centre, in the crop
        self.face_h = fy1 - fy0
        ch = y1 - y0                                    # top of his head to the bottom of the take
        self.base_full = FULL_H / ch                    # one scale for both axes: never stretched
        self.base_card = CARD_H / ch
        self.beats = plan["beats"]
        self.punch = plan.get("punch") or []
        bg = plan.get("background") or {}
        self.bg_path = resolve(bg["video"], rdir) if bg.get("video") else None
        if self.bg_path and not self.bg_path.exists():
            log(f"  ! background not found ({self.bg_path}); using plain dark teal")
            self.bg_path = None
        self.bg_dim = float(bg.get("dim", 0.62))
        self.bg_len = ffprobe(self.bg_path)["duration"] if self.bg_path else None
        self.teal = Image.new("RGB", (W, H), TEAL_DARK)
        g = np.linspace(0, 1, H, dtype=np.float32)
        shade = 1 - 0.58 * np.clip((g - 0.52) / 0.48, 0, 1) - 0.35 * np.clip((0.16 - g) / 0.16, 0, 1)
        self.cut_shade = shade[:, None, None]
        self._phone()
        self._title()
        self.cap_cache: dict = {}
        self.media_src: dict[int, object] = {}
        if sequential:
            self.take_src = Seq(self.take_path, self.tw, self.th, fit="native")
            self.bg_src = Seq(self.bg_path, W, H, loop=True) if self.bg_path else None
        self.end_assets = None
        self.prev_beat, self.prev_frame, self.fade_from = None, None, None

    # pieces built once
    def _phone(self):
        f = pack_dir() / "03_Products" / "_Phone_Frame"
        pos = json.loads((f / "screen_position.json").read_text())
        frame = Image.open(f / "phone_frame_transparent.png").convert("RGBA")
        k = PHONE_H / frame.height
        self.phone = frame.resize((round(frame.width * k), PHONE_H), Image.LANCZOS)
        sx0, sy0, sx1, sy1 = [round(v * k) for v in pos["screen_box_px"]]
        self.phone_xy = ((W - self.phone.width) // 2, PHONE_TOP)
        self.screen = (self.phone_xy[0] + sx0, self.phone_xy[1] + sy0, sx1 - sx0, sy1 - sy0)
        m = Image.new("L", (sx1 - sx0, sy1 - sy0), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, m.width - 1, m.height - 1), radius=round(pos["screen_corner_radius_px"] * k), fill=255)
        self.screen_mask = m
        cw, chh = CARD_BOX[2] - CARD_BOX[0], CARD_BOX[3] - CARD_BOX[1]
        cm = Image.new("L", (cw, chh), 0)
        ImageDraw.Draw(cm).rounded_rectangle((0, 0, cw - 1, chh - 1), radius=34, fill=255)
        self.card_mask = cm
        sh = Image.new("L", (cw + 80, chh + 80), 0)
        ImageDraw.Draw(sh).rounded_rectangle((40, 52, cw + 40, chh + 52), radius=34, fill=150)
        self.card_shadow = sh.filter(ImageFilter.GaussianBlur(22))
        d = BUBBLE_D
        bm = Image.new("L", (d * 4, d * 4), 0)
        ImageDraw.Draw(bm).ellipse((0, 0, d * 4 - 1, d * 4 - 1), fill=255)
        self.bubble_mask = bm.resize((d, d), Image.LANCZOS)
        ring = Image.new("RGBA", (d * 4 + 48, d * 4 + 48), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse((0, 0, d * 4 + 47, d * 4 + 47), outline=(*TEAL, 255), width=24)
        self.bubble_ring = ring.resize((d + 12, d + 12), Image.LANCZOS)

    def _title(self):
        t = self.plan.get("title")
        self.title = None
        if t and t.get("text"):
            img = text_block(_hilite_runs(t["text"], t.get("hilite")), 82, 900, stroke=6)
            self.title = (img, ((W - img.width) // 2, 215), float(t.get("from", 0)), float(t["to"]))

    def _end(self):
        if self.end_assets is None:
            e = self.plan.get("end") or {}
            logo = None
            if e.get("logo"):
                p = resolve(e["logo"], self.rdir)
                if p.exists():
                    lg = Image.open(p).convert("RGBA")
                    k = 640 / lg.width
                    logo = lg.resize((640, round(lg.height * k)), Image.LANCZOS)
            cta = text_block([(w, (*WHITE, 255)) for w in e.get("cta", "").split()], 58, 860, stroke=0) if e.get("cta") else None
            offer = text_block([(w, (*YELLOW, 255)) for w in e.get("offer", "").split()], 62, 860, stroke=0) if e.get("offer") else None
            self.end_assets = (logo, cta, offer)
        return self.end_assets

    # per frame
    def beat_at(self, t: float) -> tuple[int, dict]:
        for i, b in enumerate(self.beats):
            if b["from"] <= t < b["to"]:
                return i, b
        return len(self.beats) - 1, self.beats[-1]

    def _bg(self, t: float) -> Image.Image:
        if not self.bg_path:
            return self.teal.copy()
        f = self.bg_src.next() if self.seq else grab(self.bg_path, t, W, H, loop_len=self.bg_len)
        return Image.blend(Image.fromarray(f), self.teal, self.bg_dim)

    def _media(self, i: int, b: dict, t: float, w: int, h: int) -> np.ndarray:
        m = b["media"]
        p = media_path(m, self.rdir)
        local = float(m.get("start", 0)) + (t - b["from"])
        if p.suffix.lower() in IMAGE_EXT:
            if i not in self.media_src:
                self.media_src[i] = cover_image(p, w, h)
            return self.media_src[i]
        if not self.seq:
            return grab(p, local, w, h)
        if i not in self.media_src:
            self.media_src[i] = Seq(p, w, h, start=local)
        return self.media_src[i].next()

    def _zoom(self, t: float) -> float:
        z = 0.022 * (0.5 - 0.5 * math.cos(2 * math.pi * t / 6.5))
        for p in self.punch:
            dt = t - p
            if 0 <= dt < 1.1:
                z += 0.075 * (dt / 0.12 if dt < 0.12 else math.exp(-(dt - 0.12) / 0.28))
        return 1 + z

    def _him(self, take_rgb: np.ndarray) -> Image.Image:
        x0, y0, x1, y1 = self.box
        return K.key(take_rgb[y0:y1, x0:x1])

    def _place(self, canvas: Image.Image, him: Image.Image, base: float, t: float):
        s = base * self._zoom(t)
        im = him.resize((max(1, round(him.width * s)), max(1, round(him.height * s))), Image.BICUBIC)
        ax, ay = self.anchor
        face_y = H - (him.height - ay) * base           # at the base size his bottom sits on the frame's edge
        canvas.paste(im, (round(W / 2 - ax * s), round(face_y - ay * s)), im)

    def _bubble(self, canvas: Image.Image, him: Image.Image):
        ax, ay = self.anchor
        side = self.face_h * 2.3
        cx, cy = ax, ay + 0.32 * self.face_h
        crop = him.crop((round(cx - side / 2), round(cy - side / 2), round(cx + side / 2), round(cy + side / 2)))
        crop = crop.resize((BUBBLE_D, BUBBLE_D), Image.LANCZOS)
        disc = Image.new("RGBA", (BUBBLE_D, BUBBLE_D), (*TEAL_DARK, 255))
        disc.alpha_composite(crop)
        disc.putalpha(self.bubble_mask)
        x, y = BUBBLE_C[0] - BUBBLE_D // 2, BUBBLE_C[1] - BUBBLE_D // 2
        canvas.paste(disc, (x, y), disc)
        canvas.paste(self.bubble_ring, (x - 6, y - 6), self.bubble_ring)

    def _caption(self, t: float, layout: str, canvas: Image.Image):
        caps = self.plan.get("captions") or []
        for n, c in enumerate(caps):
            if c["from"] <= t < c["to"]:
                said = sum(1 for w in c["words"] if w["s"] <= t + 0.02)
                k = (n, said)
                if k not in self.cap_cache:
                    runs = []
                    for i, w in enumerate(c["words"]):
                        col = TEAL if i == c.get("key") else WHITE
                        runs.append((w["w"], (*col, 255 if i < said else 105)))
                    self.cap_cache = {kk: v for kk, v in self.cap_cache.items() if kk[0] >= n - 1}
                    self.cap_cache[k] = text_block(runs, 66, 880)
                img = self.cap_cache[k]
                y = CAPTION_Y.get(layout, 1330) - img.height // 2
                canvas.alpha_composite(img, ((W - img.width) // 2, y)) if canvas.mode == "RGBA" else \
                    canvas.paste(img, ((W - img.width) // 2, y), img)
                return

    def frame(self, t: float, take_rgb: np.ndarray | None = None) -> np.ndarray:
        i, b = self.beat_at(t)
        lay = b["layout"]
        if self.seq:
            take_rgb = self.take_src.next() if t < self.take_len else self.take_src.last
        elif take_rgb is None and lay != "end":
            take_rgb = grab(self.take_path, min(t, self.take_len - 0.05), self.tw, self.th, fit="native")
        if self.seq and self.prev_beat is not None and i != self.prev_beat:
            for k in list(self.media_src):              # close what ended
                if k < i and isinstance(self.media_src[k], Seq):
                    self.media_src[k].close()
                    del self.media_src[k]
            self.fade_from = (self.prev_frame, t)
        if lay == "cutaway":
            canvas = Image.fromarray((self._media(i, b, t, W, H).astype(np.float32) * self.cut_shade).astype(np.uint8))
        else:
            canvas = self._bg(t) if lay != "end" else Image.blend(self._bg(t), self.teal, 0.6)
        if lay == "card":
            m = b["media"]
            if m.get("kind") in ("app", "screen"):
                sx, sy, sw, sh = self.screen
                canvas.paste(Image.fromarray(self._media(i, b, t, sw, sh)), (sx, sy), self.screen_mask)
                canvas.paste(self.phone, self.phone_xy, self.phone)
            else:
                cw, ch = CARD_BOX[2] - CARD_BOX[0], CARD_BOX[3] - CARD_BOX[1]
                canvas.paste((0, 0, 0), (CARD_BOX[0] - 40, CARD_BOX[1] - 40), self.card_shadow)
                canvas.paste(Image.fromarray(self._media(i, b, t, cw, ch)), CARD_BOX[:2], self.card_mask)
        if lay in ("full", "card", "cutaway") and take_rgb is not None:
            him = self._him(take_rgb)
            if lay == "cutaway":
                self._bubble(canvas, him)
            else:
                self._place(canvas, him, self.base_full if lay == "full" else self.base_card, t)
        if lay == "end":
            logo, cta, offer = self._end()
            y = 560
            if logo:
                canvas.paste(logo, ((W - logo.width) // 2, y), logo)
                y += logo.height + 90
            for blk in (cta, offer):
                if blk:
                    canvas.paste(blk, ((W - blk.width) // 2, y), blk)
                    y += blk.height + 24
        if self.title and lay != "end":
            img, xy, t0, t1 = self.title
            if t0 <= t < t1:
                a = min(1.0, (t1 - t) / 0.3)
                if a < 1:
                    img = img.copy()
                    img.putalpha(img.getchannel("A").point(lambda v: int(v * a)))
                canvas.paste(img, xy, img)
        if lay != "end":
            self._caption(t, lay, canvas)
        out = np.asarray(canvas, dtype=np.uint8)
        if self.seq and self.fade_from and self.fade_from[0] is not None:
            k = (t - self.fade_from[1]) * FPS
            n = XFADE * (2 if lay == "end" else 1)
            if k < n:
                a = (k + 1) / (n + 1)
                out = (out.astype(np.float32) * a + self.fade_from[0].astype(np.float32) * (1 - a)).astype(np.uint8)
            else:
                self.fade_from = None
        self.prev_beat, self.prev_frame = i, out
        return out

    def close(self):
        for s in list(self.media_src.values()):
            if isinstance(s, Seq):
                s.close()
        if self.seq:
            self.take_src.close()
            if self.bg_src:
                self.bg_src.close()


def composer(rdir: Path, plan: dict, sequential: bool):
    """The explainer look (explainer.py) when the plan asks for it, else the classic NEETGPT look."""
    if plan.get("look") == "explainer":
        from .common import write_json
        from .explainer import Composer as Explainer, sync_beats
        sync_beats(plan)
        c = Explainer(rdir, plan, sequential)
        for fix in c.fit():                                    # nothing may cover anything: move what overlaps
            log(f"  layout: {fix}")
        c.beats = sync_beats(plan)["beats"]                   # the checks read the beats; they follow `avatar`
        write_json(rdir / "plan.json", plan)
        probs = c.problems()
        write_json(rdir / "out" / "layout.json", probs)
        for p in probs:
            log(f"  ! layout at {p['t']:.1f}s: {p['a']} {'runs off' if p['kind'] == 'edge' else 'overlaps'} {p['b']}")
        return c
    return Composer(rdir, plan, sequential)


# ── stills for the review, the full render ───────────────────────────────────
def stills(rdir: Path, plan: dict) -> list[dict]:
    out = rdir / "out" / "frames"
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.jpg"):
        f.unlink()
    c = composer(rdir, plan, sequential=False)
    shots = []
    ts = []
    for b in plan["beats"]:
        ts.append(round(b["from"] + min(1.2, (b["to"] - b["from"]) * 0.45), 2))
    for cd in plan.get("cards") or []:                # the explainer: each card once it has landed
        ts.append(round(min(float(cd["to"]) - 0.1, float(cd["from"]) + 0.6), 2))
    if plan.get("title"):
        ts.insert(0, round(min(1.0, plan["title"]["to"] - 0.4), 2))
    for t in sorted(set(ts)):
        img = Image.fromarray(c.frame(t))
        f = out / f"t{t:06.2f}.jpg"
        img.save(f, quality=88)
        _, b = c.beat_at(t)
        cap = next((" ".join(w["w"] for w in x["words"]) for x in plan.get("captions") or [] if x["from"] <= t < x["to"]), "")
        shots.append({"t": t, "layout": b["layout"], "file": f.name, "caption": cap})
    c.close()
    # a contact sheet the person (and Claude) can look at in one go
    cols, tw, th = 5, 216, 384
    rows = math.ceil(len(shots) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * (th + 30)), (20, 20, 20))
    d = ImageDraw.Draw(sheet)
    lf = _font(18)
    for n, s in enumerate(shots):
        im = Image.open(out / s["file"]).resize((tw, th), Image.LANCZOS)
        x, y = (n % cols) * tw, (n // cols) * (th + 30)
        sheet.paste(im, (x, y))
        d.text((x + 6, y + th + 4), f"{s['t']:.1f}s · {s['layout']}", font=lf, fill=(230, 230, 230))
    sheet.save(rdir / "out" / "sheet.jpg", quality=85)
    return shots


def _mix_graph(plan: dict, rdir: Path, T: float, n_take_input: int = 1) -> tuple[list[str], str]:
    """ffmpeg inputs (after the video input 0) and the audio filter graph ending in [mix]."""
    ins, parts, mixes = [], [], []
    take = rdir / read_json(rdir / "take.json")["file"]
    ins += ["-i", str(take)]
    parts.append(f"[1:a]aresample=48000,apad=whole_dur={T:.3f},asplit=2[voice][key]")
    mixes.append("[voice]")
    k = 2
    m = plan.get("music")
    if m:
        p = resolve(m["file"], rdir)
        if p.exists():
            ins += ["-stream_loop", "-1", "-i", str(p)]
            g = float(m.get("gain_db", -21))
            parts.append(f"[{k}:a]aresample=48000,atrim=0:{T:.3f},asetpts=N/SR/TB,volume={g}dB,"
                         f"afade=t=in:d=0.8,afade=t=out:st={max(0, T - 1.6):.3f}:d=1.6[bed]")
            parts.append("[bed][key]sidechaincompress=threshold=0.025:ratio=5:attack=25:release=400:makeup=1[music]")
            mixes.append("[music]")
            k += 1
        else:
            log(f"  ! music not found ({p}); voice only")
            parts.append("[key]anullsink")
    else:
        parts.append("[key]anullsink")
    # a flare's own sound (the team's light-leak clips carry a soft whoosh), unless the plan says "sound": false
    flare_sfx = [{"file": f["file"], "at": f["at"], "gain_db": f.get("gain_db", -20)}
                 for f in plan.get("flares") or [] if f.get("sound", True)]
    for s in (plan.get("sfx") or []) + flare_sfx:
        p = resolve(s["file"], rdir)
        if not p.exists() or (p.suffix.lower() in (".mp4", ".mov", ".webm") and not ffprobe(p)["audio"]):
            continue
        ins += ["-i", str(p)]
        ms = max(0, int(float(s["at"]) * 1000) - 120)
        parts.append(f"[{k}:a]aresample=48000,volume={float(s.get('gain_db', -14))}dB,adelay={ms}|{ms}[s{k}]")
        mixes.append(f"[s{k}]")
        k += 1
    parts.append(f"{''.join(mixes)}amix=inputs={len(mixes)}:normalize=0:duration=first,atrim=0:{T:.3f}[mix]")
    return ins, ";".join(parts)


def render(rdir: Path, plan: dict, slug: str) -> dict:
    out = rdir / "out"
    out.mkdir(parents=True, exist_ok=True)
    T = float(plan["duration"])
    n = int(round(T * FPS))
    silent = out / "_video.mp4"
    kbps = int(min(6000, 0.9 * 44 * 8 * 1024 / max(T, 1)))      # a talking head needs no more; storage is the free plan's limit
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "19",
                            "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", str(silent)], stdin=subprocess.PIPE)
    c = composer(rdir, plan, sequential=True)
    try:
        for i in range(n):
            enc.stdin.write(c.frame(i / FPS).tobytes())
            if i % (FPS * 5) == 0:
                log(f"  render {i / FPS:5.1f} / {T:.1f} s")
    finally:
        c.close()
        enc.stdin.close()
        enc.wait()
    if enc.returncode:
        raise KitError("the video encode failed (ffmpeg)")
    # sound, normalised to -14 LUFS in two passes
    ins, graph = _mix_graph(plan, rdir, T)
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(silent)] + ins +
                       ["-filter_complex", graph + ";[mix]loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json[o]",
                        "-map", "[o]", "-f", "null", "-"], capture_output=True, text=True)
    mj = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not mj:
        raise KitError("couldn't measure the loudness:\n" + r.stderr[-800:])
    ms = json.loads(mj[-1])
    ln = (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={ms['input_i']}:measured_TP={ms['input_tp']}:"
          f"measured_LRA={ms['input_lra']}:measured_thresh={ms['input_thresh']}:offset={ms['target_offset']}:linear=true")
    final = out / f"{slug}.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-i", silent] + ins +
        ["-filter_complex", graph + f";[mix]{ln},aresample=48000[o]", "-map", "0:v", "-map", "[o]",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{T:.3f}", "-movflags", "+faststart", final],
        "the sound mix")
    silent.unlink(missing_ok=True)
    run(["ffmpeg", "-v", "error", "-y", "-i", final, "-vf", "scale=720:1280", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "27", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out / "preview.mp4"], "the 720p preview")
    tt = min(1.0, (plan.get("title") or {}).get("to", 1.5) - 0.4) if plan.get("title") else 1.0
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.2, tt):.2f}", "-i", final, "-frames:v", "1", "-vf", "scale=540:960",
         "-q:v", "3", out / "thumb.jpg"], "the thumbnail")
    return {"video": str(final), "preview": str(out / "preview.mp4"), "thumb": str(out / "thumb.jpg")}
