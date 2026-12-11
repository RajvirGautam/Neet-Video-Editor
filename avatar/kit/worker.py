"""The avatar PC's worker: `avatar/av worker`, left running. On Windows avatar/windows/install-worker.bat starts
it at every login and keeps the PC awake while it runs.

The team works only on the Reels Studio dashboard. Every request they make there (New avatar reel, Go,
Change, a new take) is a row in avatar_jobs; this worker takes them one at a time through the studio's
`avatar` function, with the delivery token (never the database keys), and moves the reel along:

    new     → fetch the HeyGen take → the take's checks (face 0.90, green screen, script) → stage 'take_failed'
              with the reasons, or → the editor plans it (Claude Code, headless) → the review frames are posted
              → stage 'frames': the team presses Go or writes a change
    change  → the editor applies the note → new frames → 'frames' again
    go      → render → the final checks and the gates (docs/GATES.md) → delivered into To review, or back to
              the frames with every reason
    retake  → a new HeyGen take (and maybe a newly approved script) → the take's checks again → …
    review  → a reel the team sends back from To review ("Ask for changes") is picked up every minute: the note
              is applied and the frames come back for a Go. A note that changes the words → 'needs_take'.

It sends a heartbeat every 30 s (meta 'avatar_worker'), which the page shows as "Avatar PC on".
Its log is avatar/work/_worker.log.

UPDATES COME FROM THE STUDIO MAC, NOT FROM HERE (the user's rule: "I can update their dashboard anytime from
here"). Whenever it is idle, every 10 minutes, the worker fetches its branch; pushed code is pulled
(fast-forward only), the Python packages are reinstalled if a requirements file changed, and the worker
exits with code 3 so avatar/windows/worker.bat starts it again on the new code. A PC with local edits to
tracked files is never pulled over; the heartbeat says so. "auto_update": false in the settings turns it off.
It also restarts when the code changed under it (another worker on this PC sharing the copy pulled first).
avatar/requirements.txt (torch, facenet-pytorch) goes into the face checker's own environment (.venv-face),
never into .venv: they pin numpy < 2 and Pillow < 10.3, which would break the rest.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

from . import checks as C
from . import deliver as D
from . import editor as E
from . import render as R
from . import take as T
from .common import AV, WORK, KitError, character, read_json, reel_dir, write_json
from .deliver import call

INBOX = AV / "inbox"
STATE = WORK / "_worker.json"
LOGF = WORK / "_worker.log"
NOW = {"busy": "", "note": ""}
STARTED_ON = {"head": ""}                          # the commit this worker's code came from


def wlog(msg: str) -> None:
    line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        LOGF.parent.mkdir(parents=True, exist_ok=True)
        with LOGF.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def stay_awake() -> None:
    """The PC must not sleep while the worker runs (the team's requests would wait)."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    elif sys.platform == "darwin":
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])


def git(*args: str, timeout: int = 120) -> str:
    r = subprocess.run(["git", *args], cwd=AV.parent, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise KitError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def version() -> str:
    try:
        return git("rev-parse", "--short", "HEAD")
    except Exception:                              # noqa: BLE001
        return ""


def head() -> str:
    try:
        return git("rev-parse", "HEAD")
    except Exception:                              # noqa: BLE001
        return ""


def install_requirements(changed: list[str], say=None) -> None:
    """Reinstall the packages of every requirements file in `changed` into the environment it belongs to:
    avatar/requirements.txt into the face checker's (.venv-face), the others into this Python. Two workers
    sharing this copy never run pip at the same time (a lock file in .git)."""
    say = say or wlog
    reqs = [f for f in changed if f.endswith("requirements.txt")]
    if not reqs:
        return
    lock = None
    try:
        lock = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")) / "pip-install.lock"
        if lock.exists() and time.time() - lock.stat().st_mtime > 1800:
            lock.unlink(missing_ok=True)               # left by a worker that was killed mid-install
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        say("update: another worker is installing packages; leaving it to that one")
        return
    except (KitError, OSError):
        lock = None
    try:
        for f in reqs:
            if f == "avatar/requirements.txt":
                from .common import face_python
                py = face_python()
                if not py:
                    say("update: avatar/requirements.txt changed, but this PC has no face checker environment: "
                        "run setup-face.bat")
                    continue
            else:
                py = sys.executable
            r = subprocess.run([py, "-m", "pip", "install", "-q", "-r", str(AV.parent / f)],
                               capture_output=True, text=True)
            say(f"update: packages from {f} into {Path(py).parents[1].name}: "
                f"{'ok' if r.returncode == 0 else r.stderr.strip()[-300:]}")
    finally:
        if lock is not None:
            lock.unlink(missing_ok=True)


def self_update() -> bool:
    """Pull code pushed from the studio Mac. True when the worker must restart to run new code: after its own
    pull, or when the copy's HEAD moved since it started (another worker sharing this copy pulled)."""
    from .common import settings
    if settings().get("auto_update") is False:
        return False
    now = head()
    if STARTED_ON["head"] and now and now != STARTED_ON["head"]:
        try:
            changed = git("diff", "--name-only", STARTED_ON["head"], now).splitlines()
        except KitError:
            changed = []
        wlog(f"update: the code moved to {version()} under this worker ({len(changed)} file(s) changed)")
        install_requirements(changed)
        return True
    try:
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        git("fetch", "-q", "origin", branch)
        if int(git("rev-list", "--count", f"HEAD..origin/{branch}") or 0) == 0:
            return False
        if git("status", "--porcelain", "--untracked-files=no"):
            NOW["note"] = "Can't take new code: someone edited files on the avatar PC."
            wlog("update: there are local edits to tracked files; not pulling")
            return False
        before = git("rev-parse", "HEAD")
        git("pull", "--ff-only", "-q", timeout=300)
        changed = git("diff", "--name-only", before, "HEAD").splitlines()
    except (KitError, subprocess.TimeoutExpired, ValueError) as e:
        wlog(f"update: {e}")
        return False
    NOW["note"] = ""
    wlog(f"update: now on {version()} ({len(changed)} file(s) changed)")
    install_requirements(changed)
    return head() != STARTED_ON["head"]


def heartbeat() -> None:
    try:
        call({"action": "heartbeat", "busy": NOW["busy"], "note": NOW["note"], "version": version(),
              "disk_gb": round(shutil.disk_usage(WORK.parent).free / 1e9, 1), "claude": bool(E.claude_cmd())})
    except KitError as e:
        wlog(f"heartbeat: {e}")


def _beat_forever() -> None:
    while True:
        heartbeat()
        time.sleep(30)


def reel(rid: str, event: str | None = None, who: str = "", **fields) -> None:
    call({"action": "reel", "id": rid, "fields": fields, **({"event": event, "who": who} if event else {})})


def make_slug(a: dict) -> str:
    words = re.findall(r"[a-z0-9]+", (a.get("on_screen_title") or a.get("brief") or a.get("script", "")).lower())
    base = "-".join([a["teacher"]] + [w for w in words if len(w) > 2][:3])[:40].strip("-") + "-" + dt.date.today().strftime("%m%d")
    s, n = base, 2
    while (WORK / s).exists() or call({"action": "status", "id": "avatar-" + s}).get("reels"):
        s, n = f"{base}-{n}", n + 1
    return s


def fetch(a: dict, take_url: str | None, dest: Path) -> None:
    if take_url:
        part = dest.with_name(dest.name + ".part")
        with urllib.request.urlopen(take_url, timeout=600) as r, part.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        part.replace(dest)
    elif a.get("inbox"):
        src = INBOX / Path(a["inbox"]).name
        if not src.exists():
            raise KitError(f"{src.name} isn't in the avatar PC's inbox folder ({INBOX})")
        shutil.copyfile(src, dest)
    else:
        raise KitError("the request has no HeyGen video")


def write_meta(d: Path, a: dict, who: str) -> None:
    meta = read_json(d / "meta.json", {}) or {}
    meta.update({"slug": d.name, "teacher": a["teacher"], "format": a.get("format") or "other", "made_by": who,
                 "approved_by": a.get("approved_by", ""), "brief": a.get("brief", ""),
                 "on_screen_title": a.get("on_screen_title", ""), "title_hilite": meta.get("title_hilite", []),
                 "title": a.get("title", ""), "caption": a.get("caption", ""),
                 "hashtags": a.get("hashtags") or [], "hilite": meta.get("hilite", []), "media": meta.get("media", []),
                 "music": meta.get("music", "auto"), "cta": a.get("cta", ""), "offer": a.get("offer", ""),
                 "end_seconds": meta.get("end_seconds", 2.6)})
    write_json(d / "meta.json", meta)
    (d / "script.txt").write_text(a["script"].strip() + "\n", encoding="utf-8")


def post_frames(d: Path, slug: str, rid: str, message: str) -> None:
    plan = read_json(d / "plan.json")
    shots = R.stills(d, plan)
    vf = d / "out" / ".frames_v"
    v = int(vf.read_text()) + 1 if vf.exists() else 1
    names = ["sheet.jpg"] + [s["file"] for s in shots]
    up = call({"action": "frames", "id": rid, "v": v, "names": names})
    for n in names:
        D._put(up["uploads"][n], d / "out" / ("sheet.jpg" if n == "sheet.jpg" else "frames/" + n), "image/jpeg")
    vf.write_text(str(v))
    meta = read_json(d / "meta.json") or {}
    reel(rid, status="planned", error="", title=meta.get("title", ""), caption=meta.get("caption", ""),
         hashtags=meta.get("hashtags") or [], on_screen_text=(plan.get("title") or {}).get("text", ""),
         avatar={"stage": "frames", "message": message,
                 "frames": {"v": v, "sheet": up["base"] + "sheet.jpg",
                            "frames": [{"t": s["t"], "layout": s["layout"], "caption": s["caption"], "file": up["base"] + s["file"]}
                                       for s in shots]}},
         event="frames ready for your go")


def plan_stage(d: Path, slug: str, rid: str, note: str | None = None) -> str:
    NOW["busy"] = f"{rid}: planning the edit"
    reel(rid, status="planned", avatar={"stage": "planning", "message": "Planning the edit…"})
    res = E.edit(d, slug, note)
    if res.get("needs_take"):
        reel(rid, status="failed", error=res["message"], avatar={"stage": "needs_take", "message": res["message"]},
             event="needs a new script and take")
        return "Needs a new take: " + res["message"]
    if res.get("failed"):
        reel(rid, status="planned", avatar={"stage": "frames", "message": res["message"]})
        raise KitError(res["message"])
    NOW["busy"] = f"{rid}: drawing the review frames"
    post_frames(d, slug, rid, res["message"])
    return "Frames ready for your go. " + res["message"]


def take_stage(a: dict, take_url: str | None, d: Path, slug: str, rid: str) -> str:
    NOW["busy"] = f"{rid}: checking the take"
    reel(rid, status="planned", error="", avatar={"stage": "take", "message": "Checking the take…"})
    inc = d / "incoming.mp4"
    fetch(a, take_url, inc)
    try:
        r = T.ingest(d, inc)
    finally:
        inc.unlink(missing_ok=True)
    checks = r["checks"]
    bad = [c for c in checks if not c["ok"]]
    if bad:
        fix = {"face": "check it's the teacher's own avatar", "green": "use a plain green background",
               "words": "paste the approved script exactly"}
        msg = ("The take failed a check: " + "; ".join(f"{c['label']} {c['value']} (needs {c['need']})" for c in bad)
               + ". In HeyGen, " + ", and ".join(fix[c["name"]] for c in bad if c["name"] in fix) + ", then upload the new take.")
        reel(rid, status="failed", error=msg, avatar={"stage": "take_failed", "message": msg, "checks": checks},
             event="the take failed its checks")
        return msg
    reel(rid, avatar={"checks": checks}, event="the take passed its checks")
    return plan_stage(d, slug, rid)


def do_new(job: dict, take_url: str | None) -> str:
    a = job["args"]
    ch = character(a["teacher"])
    slug = make_slug(a)
    rid = "avatar-" + slug
    d = reel_dir(slug, must_exist=False)
    d.mkdir(parents=True, exist_ok=True)
    reel(rid, subject=ch["display"], status="planned", title=a.get("title", ""), caption=a.get("caption", ""),
         hashtags=a.get("hashtags") or [],
         avatar={"teacher": ch["id"], "format": a.get("format") or "other", "made_by": job.get("who", ""),
                 "approved_by": a.get("approved_by", ""), "script": a["script"][:6000], "brief": a.get("brief", ""),
                 "stage": "take", "message": "Checking the take…"},
         event="taken by the avatar PC", who=job.get("who", ""))
    job["reel_id"] = rid
    call({"action": "job", "id": job["id"], "status": "running", "reel_id": rid})
    write_meta(d, a, job.get("who", ""))
    return take_stage(a, take_url, d, slug, rid)


def _local(rid: str) -> tuple[Path, str]:
    slug = rid[len("avatar-"):]
    d = WORK / slug
    if not (d / "meta.json").exists():
        raise KitError(f"{rid} wasn't made on this avatar PC, so it can't change it here")
    return d, slug


def do_go(job: dict, _url) -> str:
    rid = job["reel_id"]
    d, slug = _local(rid)
    NOW["busy"] = f"{rid}: rendering"
    reel(rid, status="rendering", avatar={"stage": "rendering", "message": "Rendering, about 5 minutes…"}, event="rendering")
    plan = read_json(d / "plan.json")
    R.render(d, plan, slug)
    # the team's own call, from its change note: no logo at the end (plan end.no_logo holds their words). The brand
    # rule is to end on the logo, so it goes through as a recorded waiver of that one check, never anything else.
    waive = {"end": str((plan.get("end") or {}).get("no_logo"))[:300]} if (plan.get("end") or {}).get("no_logo") else {}
    NOW["busy"] = f"{rid}: final checks"
    bad = [c for c in C.final(d, slug) if not c["ok"] and c["name"] not in waive]
    NOW["busy"] = f"{rid}: the gates"              # every gate runs, so the team hears every problem at once
    import gates
    rep = C.run_gates(d, slug, waive)
    wlog(f"{rid}: gates: {rep['summary']}")
    gbad = [g for g in rep["gates"] if g["result"] == "fail" and g["name"] != "producer"]   # producer = the checks above
    if bad or gbad:
        parts = []
        if bad:
            parts.append("The finished reel failed a check: "
                         + "; ".join(f"{c['label']} {c['value']} (needs {c['need']})" for c in bad) + ".")
        if gbad:
            parts.append("It failed its gates: " + "; ".join(
                gates.describe(g) + (f": {g['why']}" if g.get("why") and g.get("value") else "")
                + (f" ({g['fix']})" if g.get("fix") else "") for g in gbad) + ".")
        msg = " ".join(parts) + " Write a change, or press Go to try again."
        reel(rid, status="planned", avatar={"stage": "frames", "message": msg[:600]}, gates=gates.compact(rep))
        raise KitError(msg)
    NOW["busy"] = f"{rid}: sending it to To review"
    D.deliver(d, slug, waive)                      # sends only with the passing report for these exact bytes
    return "Delivered: it's in To review."


def do_change(job: dict, _url) -> str:
    d, slug = _local(job["reel_id"])
    return plan_stage(d, slug, job["reel_id"], note=job["args"].get("note", ""))


def do_retake(job: dict, take_url: str | None) -> str:
    rid = job["reel_id"]
    d, slug = _local(rid)
    a = job["args"]
    if (a.get("script") or "").strip():
        meta = read_json(d / "meta.json") or {}
        meta["approved_by"] = a.get("approved_by", meta.get("approved_by", ""))
        write_json(d / "meta.json", meta)
        (d / "script.txt").write_text(a["script"].strip() + "\n", encoding="utf-8")
        reel(rid, avatar={"script": a["script"][:6000], "approved_by": meta["approved_by"]}, event="new approved script")
    meta = read_json(d / "meta.json") or {}
    return take_stage({**a, "teacher": meta.get("teacher")}, take_url, d, slug, rid)


HANDLERS = {"new": do_new, "go": do_go, "change": do_change, "retake": do_retake}


def review_changes(state: dict) -> None:
    """Reels the team sent back from To review: apply the note, then the frames come back for a Go."""
    for r in call({"action": "changes"}).get("reels", []):
        if state.get(r["id"]) == r["updated_at"]:
            continue
        state[r["id"]] = r["updated_at"]
        write_json(STATE, state)
        try:
            d, slug = _local(r["id"])
        except KitError as e:
            wlog(f"review: {e}")
            continue
        wlog(f"review: {r['id']}: applying the team's note: {r['note']}")
        try:
            wlog(f"review: {r['id']}: {plan_stage(d, slug, r['id'], note=r['note'])}")
        except Exception as e:                       # noqa: BLE001
            wlog(f"review: {r['id']}: {e}")
        finally:
            NOW["busy"] = ""


def run(poll: float = 5.0) -> None:
    STARTED_ON["head"] = head()
    stay_awake()
    WORK.mkdir(parents=True, exist_ok=True)
    INBOX.mkdir(parents=True, exist_ok=True)
    wlog(f"avatar worker started (Claude Code: {'yes' if E.claude_cmd() else 'no'}; inbox {INBOX})")
    wlog(f"put back {call({'action': 'reset'}).get('requeued', 0)} request(s) left running")
    threading.Thread(target=_beat_forever, daemon=True).start()
    state = read_json(STATE, {}) or {}
    last_review = 0.0
    last_update = time.time()
    while True:
        try:
            c = call({"action": "claim"})
        except KitError as e:
            wlog(f"can't reach the studio: {e}")
            time.sleep(30)
            continue
        job = c.get("job")
        if not job:
            if time.time() - last_update > 600:
                last_update = time.time()
                if self_update():
                    wlog("restarting to run the new code")
                    sys.exit(3)
            if time.time() - last_review > 60:
                last_review = time.time()
                try:
                    review_changes(state)
                except KitError as e:
                    wlog(f"review: {e}")
            time.sleep(poll)
            continue
        wlog(f"request {job['id']}: {job['action']}" + (f" · {job['reel_id']}" if job.get("reel_id") else "")
             + (f" · by {job['who']}" if job.get("who") else ""))
        NOW["busy"] = f"request {job['id']}: {job['action']}"
        heartbeat()
        try:
            result = HANDLERS[job["action"]](job, c.get("take_url"))
            call({"action": "job", "id": job["id"], "status": "done", "result": result, "reel_id": job.get("reel_id")})
            wlog(f"request {job['id']}: done · {result}")
        except Exception as e:                        # noqa: BLE001
            msg = str(e) if isinstance(e, KitError) else f"{type(e).__name__}: {e}"
            wlog(f"request {job['id']}: failed · {msg}\n{traceback.format_exc() if not isinstance(e, KitError) else ''}")
            try:
                call({"action": "job", "id": job["id"], "status": "failed", "error": msg[:1500], "reel_id": job.get("reel_id")})
                rid = job.get("reel_id")
                if rid:                               # leave the reel where the team can act: a new take, or Go / Change
                    if job["action"] in ("new", "retake"):
                        reel(rid, status="failed", error=msg[:600], avatar={"stage": "take_failed", "message": msg[:600]})
                    else:
                        reel(rid, status="planned", avatar={"stage": "frames", "message": msg[:600]})
            except KitError:
                pass
        finally:
            NOW["busy"] = ""
            heartbeat()
