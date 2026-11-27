from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path


class StepError(RuntimeError):
    """A step could not run. The message says why, in words a person can act on."""


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def low_priority() -> dict:
    """subprocess kwargs that run a heavy job (render, face tracking) below normal priority, so the
    machine stays usable and other work (another session, a call) is not starved."""
    import os
    if os.name == "nt":
        return {"creationflags": 0x00004000}               # BELOW_NORMAL_PRIORITY_CLASS
    return {"preexec_fn": lambda: os.nice(10)}


def run(cmd: list, what: str, low: bool = False, **kw) -> subprocess.CompletedProcess:
    if low:
        kw = {**low_priority(), **kw}
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", **kw)
    if r.returncode:
        raise StepError(f"{what} failed (exit {r.returncode}):\n{(r.stderr or r.stdout)[-1500:]}")
    return r


def write_json(path: Path, data) -> None:
    """Atomic write, so a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def ts(seconds: float, ms: bool = True) -> str:
    """12:03.4 or 1:02:03.4"""
    seconds = max(0.0, seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    sec = f"{s:04.1f}" if ms else f"{int(s):02d}"
    return f"{int(h)}:{int(m):02d}:{sec}" if h >= 1 else f"{int(m):02d}:{sec}"


def srt_ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")
