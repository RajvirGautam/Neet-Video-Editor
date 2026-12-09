"""Is the presenter in this video the teacher? A measured face similarity, the PYQ kit's face gate.

MTCNN finds the face, InceptionResnetV1 (VGGFace2) turns it into a 512-number vector, and the score is
the cosine similarity to the teacher's reference photo (avatar/characters/<teacher>_reference.jpg).
The decision is the MEDIAN over several frames, never one frame: he turns his head, a hand passes his
chin, and one such frame scores 0.70 while still being him.

Calibrated for Gaurav Sir on 8 Dec 2026 against a frame of his green-screen take:
    his own take                        median 0.939 (every 7-frame sample >= 0.920)  -> passes at 0.90
    him at Kota on a phone camera       0.85-0.89, photos 0.75-0.86                   -> below (different camera)
    Veo-made look-alikes of him         about 0.62                                     -> fails
    other faculty, Ritesh Sir           0.11-0.46                                      -> fails
So 0.90 asks "is this the man in his HeyGen source", exactly as Ritesh Sir's gate does for the PYQ reels.

This file runs on its own too (python avatar/kit/face.py <video> <reference> <t1,t2,...> [below]), and
prints JSON: a machine whose main Python has no torch points "face_python" in avatar/settings.local.json
at one that has it, and the kit calls it this way.
"""
from __future__ import annotations

import io
import json
import subprocess
import sys

import numpy as np
from PIL import Image

MIN_PROB = 0.95        # below this it isn't confidently a face (a raised hand scored 0.87)
MIN_FACE = 110         # px on the long side; smaller isn't the presenter
_M: dict = {}


def _models():
    if not _M:
        import torch
        from facenet_pytorch import MTCNN, InceptionResnetV1
        _M["torch"] = torch
        _M["mtcnn"] = MTCNN(image_size=160, margin=24, post_process=True, select_largest=True, device="cpu")
        _M["net"] = InceptionResnetV1(pretrained="vggface2").eval()
    return _M


def embed(img: Image.Image, below: float = 0.0):
    """512-vector of the largest confident face whose centre is below `below` x height, or None."""
    m = _models()
    rgb = img.convert("RGB")
    boxes, probs = m["mtcnn"].detect(rgb)
    if boxes is None or not len(boxes):
        return None, None
    best = None
    for b, pr in zip(boxes, probs):
        if pr is None or pr < MIN_PROB:
            continue
        side = max(b[2] - b[0], b[3] - b[1])
        if side < MIN_FACE or (below and (b[1] + b[3]) / 2 < below * rgb.height):
            continue
        if best is None or side > best[1]:
            best = (b, side)
    if best is None:
        return None, None
    b = best[0]
    mx = 0.15 * (b[2] - b[0])
    box = (max(0, int(b[0] - mx)), max(0, int(b[1] - mx)), min(rgb.width, int(b[2] + mx)), min(rgb.height, int(b[3] + mx)))
    arr = np.asarray(rgb.crop(box).resize((160, 160), Image.BILINEAR)).astype(np.float32)
    t = m["torch"].from_numpy(arr).permute(2, 0, 1)
    with m["torch"].no_grad():
        v = m["net"](((t - 127.5) / 128.0).unsqueeze(0))[0].numpy()
    return v / (np.linalg.norm(v) + 1e-9), [float(x) for x in b]


def grab(video: str, t: float) -> Image.Image | None:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                          "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
    return Image.open(io.BytesIO(raw)) if raw else None


def score_local(video: str, ref_path: str, times: list[float], below: float = 0.0) -> dict:
    ref, _ = embed(Image.open(ref_path))
    if ref is None:
        return {"error": f"no face found in the reference {ref_path}"}
    rows = []
    for t in times:
        im = grab(video, t)
        v, box = embed(im, below) if im is not None else (None, None)
        rows.append({"t": round(t, 2), "score": None if v is None else round(float(np.dot(ref, v)), 3), "box": box})
    return {"rows": rows}


def scores(video, ref_path, times, below: float = 0.0, python: str | None = None) -> dict:
    """Per-frame scores; uses this Python if it has torch, else `python` (settings "face_python")."""
    try:
        import facenet_pytorch  # noqa: F401
        import torch  # noqa: F401
        return score_local(str(video), str(ref_path), list(times), below)
    except ImportError:
        if not python:
            raise RuntimeError("the face check needs torch and facenet-pytorch: run setup-face.bat (Windows) or "
                               "./setup-face.sh (their own .venv-face), or set \"face_python\" in "
                               "avatar/settings.local.json to a Python that has them")
    r = subprocess.run([python, __file__, str(video), str(ref_path), ",".join(f"{t:.2f}" for t in times), str(below)],
                       capture_output=True, text=True)
    out = (r.stdout or "").strip().splitlines()
    if r.returncode or not out:
        raise RuntimeError("the face check failed: " + (r.stderr or "").strip()[-800:])
    return json.loads(out[-1])


def verdict(res: dict, face_min: float) -> dict:
    seen = [r["score"] for r in res.get("rows", []) if r.get("score") is not None]
    if res.get("error"):
        return {"ok": False, "median": None, "frames": 0, "why": res["error"]}
    if len(seen) < 3:
        return {"ok": False, "median": None, "frames": len(seen), "why": f"only {len(seen)} frames had a usable face"}
    med = float(np.median(seen))
    return {"ok": med >= face_min, "median": round(med, 3), "frames": len(seen),
            "low": round(min(seen), 3), "high": round(max(seen), 3)}


if __name__ == "__main__":
    v, ref, ts = sys.argv[1], sys.argv[2], [float(x) for x in sys.argv[3].split(",") if x]
    below = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
    import warnings
    warnings.filterwarnings("ignore")
    print(json.dumps(score_local(v, ref, ts, below)))
