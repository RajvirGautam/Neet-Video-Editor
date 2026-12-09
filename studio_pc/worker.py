"""The studio PC's service: `python -m studio_pc run`, left running (studio_pc\\windows\\worker.bat, at every login).

    every 5 s     PYQ requests (pyq.py), then restore requests (sync.run_restores)
    every 2 min   the mirror, then retention (sync.py), only after a mirror that worked
    every 30 s    heartbeats: meta 'pyq_worker' ("PYQ PC on") and 'storage_worker' ("Studio PC on", with the
                  local server's address and the archive's size)
    idle, 10 min  updates pushed from the studio Mac: fast-forward pull, packages reinstalled when a
                  requirements file changed (avatar/requirements.txt into the face checker's environment),
                  then exit 3 so worker.bat starts it on the new code. It also restarts when another process
                  (the avatar worker on the same copy) pulled new code.
The local server runs beside it the whole time. The PC is kept awake while it runs.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import archive as A
from . import pyq as P
from . import server as W
from . import sync as S
from .common import NOW, REPO, PcError, can, can_read, disk_free_gb, git, lan_url, log, root, settings, stay_awake, version

RESTART = 3


def storage_heartbeat() -> None:
    s = settings()
    from .common import call
    call("storage", {"action": "heartbeat", "busy": NOW["busy"], "note": NOW["note"], "disk_gb": disk_free_gb(),
                     "version": version(), "url": lan_url(), "archive": A.stats(),
                     "keep": int(s["cloud_keep_videos"]), "budget_mb": float(s["cloud_budget_mb"])}, timeout=30)


def _beat_forever() -> None:
    quiet = {}
    while True:
        for part, fn in (("pyq", P.heartbeat), ("storage", storage_heartbeat)):
            if not can(part):
                continue
            try:
                fn()
                quiet.pop(part, None)
            except Exception as e:                     # noqa: BLE001
                if time.time() - quiet.get(part, 0) > 600:     # say it once per 10 minutes, not every 30 s
                    log(f"heartbeat ({part}): {e}")
                    quiet[part] = time.time()
        time.sleep(30)


def _face_python() -> str:
    try:
        from gates.checks import face_python
        return face_python() or ""
    except Exception:                                  # noqa: BLE001
        return ""


def self_update(start_head: str) -> bool:
    """Pull code pushed from the studio Mac. True when the service must restart to run new code."""
    if settings().get("auto_update") is False:
        return False
    try:
        if git("rev-parse", "HEAD") != start_head:     # someone else pulled (the avatar worker shares this copy)
            log("update: the code changed under the service; restarting on it")
            return True
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        git("fetch", "-q", "origin", branch)
        if int(git("rev-list", "--count", f"HEAD..origin/{branch}") or 0) == 0:
            return False
        if git("status", "--porcelain", "--untracked-files=no"):
            NOW["note"] = "Can't take new code: someone edited files on the studio PC."
            log("update: there are local edits to tracked files; not pulling")
            return False
        before = git("rev-parse", "HEAD")
        git("pull", "--ff-only", "-q", timeout=300)
        changed = git("diff", "--name-only", before, "HEAD").splitlines()
    except (PcError, subprocess.TimeoutExpired, ValueError) as e:
        log(f"update: {e}")
        return False
    log(f"update: now on {version()} ({len(changed)} file(s) changed)")
    install_requirements(changed)
    return True


def install_requirements(changed: list[str]) -> None:
    """Reinstall the packages of every changed requirements file into the environment it belongs to. Shares the
    avatar worker's lock (<git-common-dir>/pip-install.lock), so two workers on one PC never run pip together."""
    reqs = [f for f in changed if f.endswith("requirements.txt")]
    if not reqs:
        return
    lock = None
    try:
        lock = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")) / "pip-install.lock"
        if lock.exists() and time.time() - lock.stat().st_mtime > 1800:
            lock.unlink(missing_ok=True)                # left by a worker killed mid-install
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        log("update: another worker is installing packages; leaving it to that one")
        return
    except (PcError, OSError):
        lock = None
    try:
        for f in reqs:
            # torch + facenet-pytorch pin numpy < 2 and Pillow < 10.3: they live in the face checker's environment
            py = _face_python() if f == "avatar/requirements.txt" else sys.executable
            if not py:
                log(f"update: {f} changed but there's no face checker environment (run setup-face.bat)")
                continue
            r = subprocess.run([py, "-m", "pip", "install", "-q", "-r", str(REPO / f)], capture_output=True, text=True)
            log(f"update: packages from {f}: {'ok' if r.returncode == 0 else r.stderr.strip()[-300:]}")
    finally:
        if lock is not None:
            lock.unlink(missing_ok=True)


def _step(name: str, fn, quiet: dict) -> object:
    """One part of the loop; its failure is logged (once per 10 minutes when it repeats) and never stops the rest."""
    try:
        out = fn()
        quiet.pop(name, None)
        return out
    except PcError as e:
        if quiet.get(name, ("", 0))[0] != str(e) or time.time() - quiet[name][1] > 600:
            log(f"{name}: {e}")
            quiet[name] = (str(e), time.time())
    except Exception as e:                             # noqa: BLE001  never let one bad turn stop the service
        log(f"{name}: {type(e).__name__}: {e}\n{traceback.format_exc()[-1200:]}")
        quiet[name] = (str(e), time.time())
    return None


def run(poll: float = 5.0) -> int:
    stay_awake()
    s = settings()
    r = root()                                         # refuses a missing archive drive
    shutil.rmtree(r / "_work", ignore_errors=True)       # half-done downloads from a crash or a power cut
    start_head = ""
    try:
        start_head = git("rev-parse", "HEAD")
    except PcError:
        pass
    log(f"studio PC service started ({version() or 'no git'}; archive {r}; "
        f"PYQ {'on' if can('pyq') else 'off'}, storage {'on' if can('storage') else 'read-only mirror' if can_read() else 'off'})")
    why = P.ready()
    if can("pyq") and why:
        log(f"pyq: can't check PYQ videos yet: {why}")
        NOW["pyq_note"] = f"Can't check PYQ videos: {why}."
    try:
        W.serve()
        log(f"server: the library is at {lan_url()} (office network)")
    except OSError as e:
        log(f"server: couldn't start on port {s['server_port']} ({e}); is another copy running?")
    if can("pyq"):
        _step("pyq", lambda: log(f"pyq: put back {P.call('pyq', {'action': 'reset'}).get('requeued', 0)} request(s) left running"), {})
    if can("storage"):                                 # a restore cut off mid-way goes back in the queue
        _step("restore", lambda: log(f"restore: put back {S.call('storage', {'action': 'reset'}).get('requeued', 0)} request(s) left running"), {})
    threading.Thread(target=_beat_forever, daemon=True, name="heartbeats").start()

    quiet: dict = {}
    last_mirror, last_update = 0.0, time.time()
    while True:
        worked = False
        if can("pyq") and not P.ready():
            worked |= bool(_step("pyq", P.run_once, quiet))
        if can("storage"):
            worked |= bool(_step("restore", S.run_restores, quiet))
        if can_read() and time.time() - last_mirror > float(settings()["mirror_every_s"]):
            last_mirror = time.time()
            NOW["busy"] = "keeping the archive"
            if _step("mirror", S.mirror, quiet) is not None and can("storage"):   # retention only on fresh rows,
                _step("retention", S.retention, quiet)                          # and only with the storage token
            NOW["busy"] = ""
        if not can("storage"):
            while not S.LOCAL_RESTORES.empty():         # the server's button needs the storage token
                rid, _ = S.LOCAL_RESTORES.get_nowait()
                log(f"restore: {rid}: can't: no storage_token in the settings")
        if not worked and time.time() - last_update > 600:
            last_update = time.time()
            if self_update(start_head):
                log("restarting to run the new code")
                return RESTART
        time.sleep(poll)
