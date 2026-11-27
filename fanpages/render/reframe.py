"""From face samples to a camera: where the 9:16 window sits in the source frame, over time.

The camera has a dead zone: small head movements do not move it (that is what makes
auto-reframing look jittery); when the face leaves the middle of the window the camera
glides after it. The result is clamped to the frame and reduced to a few keyframes, which
become a piecewise-linear ffmpeg expression of t.
"""
from __future__ import annotations

import numpy as np


def _fill(vals: list[float | None], default: float) -> np.ndarray:
    a = np.array([np.nan if v is None else v for v in vals], dtype=float)
    if np.all(np.isnan(a)):
        return np.full(len(a), default)
    idx = np.arange(len(a))
    good = ~np.isnan(a)
    return np.interp(idx, idx[good], a[good])              # hold the nearest known position at the ends


def _median(a: np.ndarray, k: int = 5) -> np.ndarray:
    if len(a) < k:
        return a
    pad = np.pad(a, (k // 2, k // 2), mode="edge")
    return np.array([np.median(pad[i:i + k]) for i in range(len(a))])


def _follow(a: np.ndarray, dead: float, gain: float = 0.35) -> np.ndarray:
    """Dead-zone camera: holds still until the target leaves ±dead, then eases toward it."""
    out = np.empty_like(a)
    p = a[0]
    for i, c in enumerate(a):
        off = c - p
        if abs(off) > dead:
            p += gain * (off - np.sign(off) * dead * 0.5)
        out[i] = p
    return out


def window(src_w: int, src_h: int, canvas_w: int, canvas_h: int, zoom: float = 1.0) -> tuple[int, int]:
    """The largest canvas-shaped window in the source (divided by zoom), even-sized."""
    ar = canvas_w / canvas_h
    if src_w / src_h > ar:
        ch = src_h / zoom
        cw = ch * ar
    else:
        cw = src_w / zoom
        ch = cw / ar
    return int(cw) // 2 * 2, int(ch) // 2 * 2


def camera(cut: dict, cw: int, ch: int, face_y: float = 0.38) -> list[tuple[float, float, float]]:
    """Keyframes (t, x, y) of the crop's top-left corner, in source pixels."""
    W, H = cut["source_w"], cut["source_h"]
    s = cut["samples"]
    cx = _fill([None if not x["face"] else x["face"][0] + x["face"][2] / 2 for x in s], 0.5) * W
    cy = _fill([None if not x["face"] else x["face"][1] + x["face"][3] / 2 for x in s], 0.42) * H
    cx, cy = _median(cx), _median(cy)
    cx = _follow(cx, dead=0.16 * cw)
    cy = _follow(cy, dead=0.12 * ch)
    xs = np.clip(cx - cw / 2, 0, W - cw)
    ys = np.clip(cy - face_y * ch, 0, H - ch)
    ts = [x["t"] for x in s]
    keys = [(ts[0], float(xs[0]), float(ys[0]))]
    for i in range(1, len(ts)):
        if abs(xs[i] - keys[-1][1]) > 2 or abs(ys[i] - keys[-1][2]) > 2 or i == len(ts) - 1:
            keys.append((ts[i], float(xs[i]), float(ys[i])))
    return keys


def expr(keys: list[tuple[float, float]], var: str = "t") -> str:
    """Piecewise-linear ffmpeg expression through (t, value) keyframes, held flat outside them."""
    if not keys:
        return "0"
    if len(keys) == 1 or all(abs(v - keys[0][1]) < 0.5 for _, v in keys):
        return f"{keys[0][1]:.1f}"
    out = f"{keys[-1][1]:.1f}"
    for (t0, v0), (t1, v1) in reversed(list(zip(keys, keys[1:]))):
        if t1 - t0 < 1e-3:
            continue
        seg = f"{v0:.1f}+({v1 - v0:.1f})*({var}-{t0:.3f})/{t1 - t0:.3f}"
        out = f"if(lt({var},{t1:.3f}),{seg},{out})"
    return f"if(lt({var},{keys[0][0]:.3f}),{keys[0][1]:.1f},{out})"


def zoom_expr(zooms: list[dict], resolve) -> str | None:
    """Template zooms → an expression of t for the scale factor (1 = no zoom)."""
    terms = []
    for z in zooms:
        a = resolve(z.get("at", 0))
        r = max(0.05, float(z.get("ramp", 0.25)))
        hold = float(z.get("hold", 1.5))
        b = a + r + hold + r
        terms.append(f"{float(z.get('scale', 1.1)) - 1:.3f}*min(1,max(0,(t-{a:.3f})/{r:.3f}))"
                     f"*min(1,max(0,({b:.3f}-t)/{r:.3f}))")
    return "1+" + "+".join(terms) if terms else None


def face_boxes_on_canvas(cut: dict, mode: str, keys, cw: int, ch: int, canvas: tuple[int, int],
                         card: tuple[float, float, float] | None = None) -> list[tuple[float, list[float] | None]]:
    """(t, [x0, y0, x1, y1]) of the speaker's face in canvas pixels, for the checks."""
    W, H = cut["source_w"], cut["source_h"]
    CW, CH = canvas
    out = []
    for smp in cut["samples"]:
        f = smp["face"]
        if not f:
            out.append((smp["t"], None))
            continue
        fx0, fy0, fx1, fy1 = f[0] * W, f[1] * H, (f[0] + f[2]) * W, (f[1] + f[3]) * H
        if mode == "fill":
            k = next((k for k in reversed(keys) if k[0] <= smp["t"]), keys[0])
            sx, sy = CW / cw, CH / ch
            box = [(fx0 - k[1]) * sx, (fy0 - k[2]) * sy, (fx1 - k[1]) * sx, (fy1 - k[2]) * sy]
        else:
            scale, left, top = card
            box = [left + fx0 * scale, top + fy0 * scale, left + fx1 * scale, top + fy1 * scale]
        out.append((smp["t"], [round(v, 1) for v in box]))
    return out
