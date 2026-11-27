"""Step 5 · cut — everything the render needs to know about the moment's footage.

For each moment this finds where the speaking teacher is, a few times a second, so the
vertical crop can follow them and the "Face in frame" check has evidence:

  * frames are sampled at `cut_sample_fps` (default 3) from just the moment's stretch,
    downscaled to 480 px wide (cheap: a short decode at low priority);
  * faces are found with OpenCV's YuNet detector (a 230 KB model fetched by setup), or the
    Haar cascade bundled with OpenCV when the model is not there;
  * the speaker is the largest face, kept continuous: a face near the last one wins over a
    bigger face far away (a student walking past).

The camera path itself (dead zone, glide, clamping, zoom) is worked out per template at
render time from these samples (fanpages/render/reframe.py), so one cut serves every template.

Writes DATA/sources/<id>/cuts/<moment id>.json.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from .. import catalog, config, tools
from ..util import StepError, log, low_priority, now_iso, read_json, write_json

YUNET = "face_detection_yunet_2023mar.onnx"
YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
             "face_detection_yunet_2023mar.onnx")
SAMPLE_W = 480


def yunet_path(download: bool = True) -> Path | None:
    p = config.MODELS / YUNET
    if p.exists() and p.stat().st_size > 100_000:
        return p
    if not download:
        return None
    try:
        tools.download(YUNET_URL, p, "face model")
        return p
    except StepError as e:
        log(f"cut: face model unavailable ({e}); using OpenCV's Haar cascade")
        return None


class FaceFinder:
    def __init__(self, w: int, h: int):
        import cv2
        self.cv2 = cv2
        model = yunet_path()
        self.kind = "yunet" if model else "haar"
        if model:
            self.det = cv2.FaceDetectorYN.create(str(model), "", (w, h), 0.6, 0.3, 50)
        else:
            self.det = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"))

    def faces(self, img: np.ndarray) -> list[list[float]]:
        """[[x, y, w, h, score], ...] in pixels of the sample frame."""
        if self.kind == "yunet":
            _, found = self.det.detect(img)
            return [] if found is None else [[float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[14])]
                                             for f in found]
        gray = self.cv2.cvtColor(img, self.cv2.COLOR_BGR2GRAY)
        found = self.det.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(24, 24))
        return [[float(x), float(y), float(w), float(h), 0.8] for (x, y, w, h) in found]


def frames(video: Path, s: float, dur: float, w: int, h: int, fps: float):
    """Yields (t, BGR frame) for the stretch [s, s+dur], sampled at fps."""
    cmd = [tools.find("ffmpeg"), "-v", "error", "-ss", f"{s:.3f}", "-t", f"{dur:.3f}", "-i", str(video),
           "-an", "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **low_priority())
    size = w * h * 3
    k = 0
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield k / fps, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            k += 1
    finally:
        p.stdout.close()
        p.wait()


def choose(faces: list, prev: list | None) -> list | None:
    """The speaker: biggest face, but staying with the previous one unless something much bigger appears."""
    if not faces:
        return None
    def score(f):
        area = f[2] * f[3]
        if prev is None:
            return area
        d = abs((f[0] + f[2] / 2) - (prev[0] + prev[2] / 2)) + abs((f[1] + f[3] / 2) - (prev[1] + prev[3] / 2))
        return area / (1 + 4 * d)
    return max(faces, key=score)


def cut_path(moment: dict) -> Path:
    return config.SOURCES / moment["source_id"] / "cuts" / f"{moment['id']}.json"


def run_cut(moment: dict, force: bool = False) -> dict:
    out = cut_path(moment)
    prev = read_json(out)
    if prev and not force and prev.get("s") == moment["s"] and prev.get("e") == moment["e"]:
        return prev
    src = catalog.get(moment["source_id"])
    video = catalog.video_path(src)
    W, H = src["width"], src["height"]
    if not W or not H:
        raise StepError(f"{src['name']}: unknown frame size")
    w = SAMPLE_W if W > SAMPLE_W else W - W % 2
    h = int(round(w * H / W / 2)) * 2
    fps = float(config.settings().get("cut_sample_fps", 3))
    finder = FaceFinder(w, h)
    samples, last = [], None
    for t, img in frames(video, moment["s"], moment["e"] - moment["s"], w, h, fps):
        fs = finder.faces(img)
        main = choose(fs, last)
        if main:
            last = main
        samples.append({"t": round(t, 3),
                        "face": None if not main else [round(main[0] / w, 4), round(main[1] / h, 4),
                                                       round(main[2] / w, 4), round(main[3] / h, 4)],
                        "n": len(fs)})
    if not samples:
        raise StepError(f"could not read frames of {src['name']} at {moment['s']:.1f}s")
    seen = [x for x in samples if x["face"]]
    data = {"moment_id": moment["id"], "source_id": src["id"], "s": moment["s"], "e": moment["e"],
            "source_w": W, "source_h": H, "sample_fps": fps, "detector": finder.kind,
            "face_ratio": round(len(seen) / len(samples), 3),
            "crowd_ratio": round(sum(1 for x in samples if x["n"] > 1) / len(samples), 3),
            "samples": samples, "created": now_iso(), "machine": config.machine()}
    write_json(out, data)
    log(f"cut {moment['id']}: face in {data['face_ratio'] * 100:.0f}% of {len(samples)} samples ({finder.kind})")
    return data
