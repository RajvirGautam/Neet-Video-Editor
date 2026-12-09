"""Cut the teacher out of the HeyGen green screen.

THE KEY is green dominance, as in the PYQ kit (manim-video-solution-generator, compile.key_np):
dom = g - max(r, b). The screen is far greener than anything he wears, so a pixel whose green leads by
26+ is screen (transparent) and one that leads by 8 or less is him (solid), with a ramp between for hair
and the edges of his glasses.

THE SPILL: green light bounces off the screen onto his ears, hair and the rims of his glasses. Left alone
it shows as a yellow-green fringe on every frame over a dark background (QA of two PYQ reels, 23 Nov 2026).
Green above max(r, b) is pulled back to it, harder at the edges where the spill lives.

NEVER STRETCHED: callers scale him from a height only (keep the aspect), as the PYQ kit's rule says;
a box with a width and a height squeezes him by the same amount on every frame and nobody notices.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

SCREEN_DOM = 26.0     # green lead at which a pixel is all screen
SUBJECT_DOM = 8.0     # green lead at or under which a pixel is all him


def dominance(rgb: np.ndarray) -> np.ndarray:
    a = rgb.astype(np.float32)
    return a[..., 1] - np.maximum(a[..., 0], a[..., 2])


def screen_report(frames: list[np.ndarray]) -> dict:
    """How clean the green screen is: the share of the frame's edge that is screen, and its colour.
    The top edge and the upper half of the sides only: he runs off the BOTTOM of every waist-up take, and
    his elbows can reach the sides low down, so those are him, not a dirty screen."""
    shares, cols = [], []
    for f in frames:
        h, w = f.shape[:2]
        m = max(4, int(min(h, w) * 0.04))
        half = h // 2
        border = np.concatenate([f[:m].reshape(-1, 3), f[:half, :m].reshape(-1, 3), f[:half, -m:].reshape(-1, 3)])
        d = dominance(border)
        shares.append(float((d >= SCREEN_DOM).mean()))
        cols.append(np.median(border[d >= SCREEN_DOM], axis=0) if (d >= SCREEN_DOM).any() else np.zeros(3))
    col = np.median(np.array(cols), axis=0)
    return {"border_green": round(float(np.median(shares)), 3), "screen_rgb": [int(x) for x in col]}


def matte(rgb: np.ndarray) -> np.ndarray:
    """Alpha 0..1 (float32) of the subject."""
    return np.clip((SCREEN_DOM - dominance(rgb)) / (SCREEN_DOM - SUBJECT_DOM), 0.0, 1.0)


def key(rgb: np.ndarray, soften: float = 0.8) -> Image.Image:
    """RGBA of the subject, spill removed. `rgb` is HxWx3 uint8 (a crop around him is faster)."""
    a = rgb.astype(np.float32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx = np.maximum(r, b)
    alpha = np.clip((SCREEN_DOM - (g - mx)) / (SCREEN_DOM - SUBJECT_DOM), 0.0, 1.0)
    # spill: any green lead is pulled back; at the soft edge (alpha < 1) pull it all the way to max(r, b)
    lead = np.clip(g - mx, 0.0, None)
    edge = 1.0 - alpha
    g2 = g - lead * (0.85 + 0.15 * edge)
    out = np.dstack([r, g2, b]).clip(0, 255).astype(np.uint8)
    al = Image.fromarray((alpha * 255).astype(np.uint8), "L")
    if soften:
        # a hair of blur, then a small choke, so the edge is soft but no screen halo is left outside him
        al = al.filter(ImageFilter.GaussianBlur(soften))
        al = al.point(lambda v: max(0, min(255, int((v - 28) * 255 / 227))))
    im = Image.fromarray(out, "RGB")
    im.putalpha(al)
    return im


def subject_box(frames: list[np.ndarray], thr: float = 0.5) -> list[int]:
    """The box (x0, y0, x1, y1) he occupies across the sampled frames: the union of where he is solid."""
    x0 = y0 = 10 ** 9
    x1 = y1 = -1
    for f in frames:
        m = matte(f) >= thr
        ys = np.where(m.any(axis=1))[0]
        xs = np.where(m.any(axis=0))[0]
        if len(ys) and len(xs):
            y0, y1 = min(y0, int(ys[0])), max(y1, int(ys[-1]) + 1)
            x0, x1 = min(x0, int(xs[0])), max(x1, int(xs[-1]) + 1)
    if x1 < 0:
        return []
    h, w = frames[0].shape[:2]
    pad = int(0.02 * h)
    return [max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad)]
