"""The catalog: every source video, keyed by its fingerprint id, one folder each under DATA/sources/.

Built for several machines sharing one DATA folder. No file is written by two machines at
once, so nothing is lost to sync conflicts:

  sources/<id>/source.json          what the video is (probe, teacher). Written by the first
                                    machine that finds it; identical from any machine.
  sources/<id>/seen/<machine>.json  where that machine sees the file. Paths differ per
                                    machine (D:\\Footage vs /Volumes/SSD), the video is the same.
  sources/<id>/step.<name>.json     the record of a step: when, where, what it found, or why it
                                    failed. Written only by the machine holding the claim.
  sources/<id>/claim.json           who is working on this source now (see claim()).
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from . import config
from .util import StepError, log, now_iso, read_json, write_json


def _dir(sid: str) -> Path:
    return config.SOURCES / sid


def exists(sid: str) -> bool:
    return (_dir(sid) / "source.json").exists()


def get(sid: str) -> dict:
    d = _dir(sid)
    src = read_json(d / "source.json")
    if not src:
        raise KeyError(f"no source with id {sid}")
    src["seen"] = {}
    for f in sorted((d / "seen").glob("*.json")) if (d / "seen").exists() else []:
        rec = read_json(f) or {}
        src["seen"][f.stem] = rec
    mine = src["seen"].get(config.machine())
    if mine:                                   # this machine's view of path and teacher wins
        src["path"] = mine["path"]
        src["teacher"] = mine.get("teacher") or src.get("teacher")
    src["steps"] = {}
    for f in d.glob("step.*.json"):
        src["steps"][f.stem.split(".", 1)[1]] = read_json(f) or {}
    return src


def sources() -> list[dict]:
    if not config.SOURCES.exists():
        return []
    out = []
    for d in config.SOURCES.iterdir():
        if (d / "source.json").exists():
            try:
                out.append(get(d.name))
            except (KeyError, json.JSONDecodeError):
                continue
    return sorted(out, key=lambda s: (str(s.get("teacher", "")), s["name"]))


def find(ref: str) -> list[dict]:
    """Sources matching an id prefix, a file name fragment or a path fragment."""
    r = ref.lower()
    return [s for s in sources() if s["id"].startswith(r) or r in s["name"].lower()
            or any(r in str(v.get("path", "")).lower() for v in s["seen"].values())]


def create(sid: str, record: dict) -> None:
    if not exists(sid):
        write_json(_dir(sid) / "source.json", record)


def see(sid: str, path: str, teacher: str, size: int) -> None:
    write_json(_dir(sid) / "seen" / f"{config.machine()}.json",
               {"path": path, "teacher": teacher, "size": size, "at": now_iso()})


def mark_step(sid: str, step: str, **info) -> None:
    write_json(_dir(sid) / f"step.{step}.json",
               {"at": now_iso(), "machine": config.machine(), **info})


def step(src: dict, name: str) -> dict | None:
    return (src.get("steps") or {}).get(name)


def video_path(src: dict) -> Path:
    """Where this machine can read the video: its own path first, then any other that exists here."""
    paths = [src.get("path")] + [v.get("path") for v in src.get("seen", {}).values()]
    for p in paths:
        if p and Path(p).exists():
            return Path(p)
    raise FileNotFoundError(f"{src['name']} ({src['id']}) is not reachable from {config.machine()}; "
                            f"seen at: {', '.join(p for p in paths if p)}")


# ── claims ────────────────────────────────────────────────────────────────────
class Busy(Exception):
    """Another machine (or another process here) is working on this source."""


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if config.IS_WIN:                    # os.kill(pid, 0) would TERMINATE the process on Windows
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259         # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def claim_info(sid: str, d: Path | None = None) -> dict | None:
    c = read_json((d or _dir(sid)) / "claim.json")
    if not c:
        return None
    age_min = (time.time() - c.get("beat", 0)) / 60
    # stale: no heartbeat for claim_stale_min, or it is ours and the process that held it is gone
    c["stale"] = age_min > float(config.get("claim_stale_min")) or (
        c.get("machine") == config.machine() and not _pid_alive(c.get("pid", 0)))
    c["age_min"] = round(age_min, 1)
    return c


def claim(sid: str, what: str):
    """Hold a source (see claim_dir)."""
    return claim_dir(_dir(sid), what, sid)


@contextmanager
def claim_dir(d: Path, what: str, label: str | None = None):
    """Hold a folder (a source, a render, a queue slot) for `what`. Yields a heartbeat() to call during long work.

    The claim file is created with O_CREAT|O_EXCL, which is atomic on local disks and SMB/NFS
    shares. On a synced folder (Google Drive, Dropbox) two machines can still both win in the
    few seconds before the file syncs; that only costs duplicate work, because every result is
    keyed by the video's fingerprint and comes out the same. A claim whose heartbeat is older
    than claim_stale_min (a machine that crashed or went to sleep) can be taken over.
    """
    sid = label or d.name
    f = d / "claim.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    me = {"machine": config.machine(), "pid": os.getpid(), "what": what, "since": now_iso()}

    def write(fd=None):
        data = json.dumps({**me, "beat": time.time()}).encode()
        if fd is None:
            tmp = f.with_name(f"claim.{config.machine()}.{os.getpid()}.tmp")
            tmp.write_bytes(data)
            tmp.replace(f)
        else:
            os.write(fd, data)
            os.close(fd)

    for attempt in range(2):
        try:
            write(os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            c = claim_info(sid, d) or {}
            if c.get("machine") == me["machine"] and c.get("pid") == me["pid"]:
                break
            if c.get("stale") and attempt == 0:
                log(f"{sid}: taking over a stale claim from {c.get('machine')} ({c.get('age_min')} min old)")
                f.unlink(missing_ok=True)
                continue
            raise Busy(f"{sid} is being worked on by {c.get('machine')} ({c.get('what')}, since {c.get('since')})")

    last = [time.time()]

    def heartbeat():
        if time.time() - last[0] > 30:
            last[0] = time.time()
            cur = read_json(f) or {}
            if cur.get("machine") != me["machine"] or cur.get("pid") != me["pid"]:
                raise StepError(f"{sid}: lost the claim to {cur.get('machine')}; stopping")
            write()

    try:
        yield heartbeat
    finally:
        cur = read_json(f) or {}
        if cur.get("machine") == me["machine"] and cur.get("pid") == me["pid"]:
            f.unlink(missing_ok=True)
