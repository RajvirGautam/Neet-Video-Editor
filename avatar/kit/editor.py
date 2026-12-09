"""The judgment calls the avatar PC makes with nobody at the keyboard: Claude Code, run headless.

The team never opens Claude Code for an avatar reel (the user's decision, 9 Dec 2026). When a take passes
its checks, or the team asks for a change, the worker runs `claude -p` in the repo with a fixed prompt:
pick the cutaways that match what the teacher says, the highlighted words, the hook and (only where the
team left them empty) the YouTube words; draft the plan; look at the review sheet; fix what's wrong.

It may only edit files inside avatar/work/ and run avatar/av; it reads the kit's CLAUDE.md and the brand
pack's rules first. It never touches script.txt: the script is the team's.

Without Claude Code on the PC (not installed, not signed in, or it fails), the plan is drafted by the
kit's own rules instead (media picked by format); a free-text change note then can't be applied, and
the team is told so.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from .common import REPO, KitError, log, pack_dir, read_json, settings, write_json

ALLOWED = ["Read", "Glob", "Grep", "Edit(avatar/work/**)", "Write(avatar/work/**)",
           "Bash(avatar/av:*)", "Bash(./avatar/av:*)"]

BASE = """You are the editor inside Arivihan's avatar PC. Nobody is watching: work on your own, then stop.
The reel's folder is avatar/work/{slug}. Edit files ONLY inside that folder, and never edit script.txt (the
script is the team's and is already approved).

First read avatar/CLAUDE.md, then the brand pack's NEETGPT_Asset_Pack/CLAUDE.md, PRODUCTS.md and MOTION_GUIDE.md
(`avatar/av doctor` prints where the brand kit is). `avatar/av words {slug}` prints what the teacher says,
second by second. meta.json holds the team's request; its `brief` says what the reel is for.
"""

PLAN = BASE + """
Do this:
1. In meta.json:
   - `media`: the cutaways, in order, each matching what he says at that moment. App recordings or screens
     from 03_Products for a feature he names (kind app or screen); brand scenes from 05_Motion (kind footage);
     Kota clips of the teacher (`avatar/av footage <teacher>`, kind footage with its drive id) only where he
     talks about Kota or the event. Never the same clip twice, never an invented app screen.
   - `hilite`: 3 to 6 words of the script that matter most.
   - Only where they are empty: `on_screen_title` (a hook of at most 6 words, no emoji), `title` (at most
     100 characters), `caption`, `hashtags`. Hinglish, warm, the brand rules: no made-up numbers, results or
     student counts, no refund, no "Beta". Leave `offer` and `cta` as the team gave them.
2. Run `avatar/av plan {slug} --force`. Then edit plan.json where a cutaway sits away from the words it
   belongs to.
3. Run `avatar/av preview {slug}` and look at avatar/work/{slug}/out/sheet.jpg. Fix what is wrong (a Kota
   cutaway whose face is not the teacher named, a caption on his face, cut-off text), then preview again.
   At most three previews.
4. Reply with one or two plain sentences for the team saying what the edit shows and where. No file names,
   no technical words.
"""

CHANGE = BASE + """
The reel is already planned (plan.json and meta.json). The team asked for this change:

    {note}

If the change is to what the teacher SAYS (his words), change nothing at all and reply with one line that
starts with NEEDS_NEW_TAKE: followed by one plain sentence telling the team that a newly approved script and
a new HeyGen take are needed, and why.

Otherwise apply it to meta.json and plan.json, run `avatar/av preview {slug}`, look at out/sheet.jpg and fix
anything wrong (at most three previews). If it asks for something the kit can't do, do the closest thing and
say so. Then reply with one or two plain sentences for the team saying what you changed.
"""


def claude_cmd() -> list[str] | None:
    c = settings().get("claude_cmd")
    if c:
        return c if isinstance(c, list) else [c]
    exe = shutil.which("claude")
    return [exe] if exe else None


def run_claude(prompt: str, timeout: int = 1800) -> str:
    cmd = claude_cmd()
    if not cmd:
        raise KitError("Claude Code isn't installed on this PC")
    extra = []
    try:                                         # the brand pack lives outside the repo: let it read there too
        from .common import brand_dir
        extra = ["--add-dir", str(brand_dir())]
    except KitError:
        pass
    r = subprocess.run(cmd + ["-p", *extra, "--allowedTools", *ALLOWED, "--max-turns", "80", "--output-format", "text"],
                       input=prompt, cwd=REPO, capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace")
    if r.returncode:
        raise KitError("Claude Code stopped: " + (r.stderr or r.stdout).strip()[-500:])
    lines = [l.strip() for l in (r.stdout or "").strip().splitlines() if l.strip()]
    return " ".join(lines[-3:])[:600] if lines else ""


def edit(d: Path, slug: str, note: str | None = None) -> dict:
    """Plan (or change) the edit. Returns {message, needs_take?, failed?}."""
    if claude_cmd() and not settings().get("no_claude"):
        try:
            out = run_claude((CHANGE if note else PLAN).format(slug=slug, note=(note or "").strip()))
            m = re.search(r"NEEDS_NEW_TAKE:\s*(.+)", out)
            if m:
                return {"message": m.group(1).strip(), "needs_take": True}
            if not (d / "plan.json").exists():
                raise KitError("Claude Code finished without a plan")
            return {"message": out or "The edit is planned."}
        except (KitError, subprocess.TimeoutExpired) as e:
            log(f"editor: Claude Code didn't finish ({e}); using the kit's own plan")
            if note:
                return {"message": f"The change couldn't be applied automatically ({e}). Try again, or write the note "
                                   "differently.", "failed": True}
    elif note:
        return {"message": "Claude Code isn't set up on the avatar PC, so a written change can't be applied "
                           "automatically. Ask whoever set the PC up.", "failed": True}
    return fallback(d, slug)


def fallback(d: Path, slug: str) -> dict:
    """The kit's own choices: brand media by format, the longest words highlighted, plain YouTube words."""
    from .plan import draft
    meta = read_json(d / "meta.json") or {}
    script = (d / "script.txt").read_text(encoding="utf-8")
    if not meta.get("media"):
        meta["media"] = default_media(meta.get("format", "other"), meta.get("brief", "") + " " + script)
    if not meta.get("hilite"):
        words = sorted({w.strip(".,!?;:।\"'") for w in script.split() if len(w.strip(".,!?;:।\"'")) >= 6},
                       key=lambda w: -len(w))
        meta["hilite"] = words[:4]
    first = re.split(r"(?<=[.?!।])\s+", script.strip())[0][:90]
    meta["on_screen_title"] = meta.get("on_screen_title") or " ".join(first.split()[:6])
    meta["title"] = meta.get("title") or first
    meta["caption"] = meta.get("caption") or (meta.get("brief") or first)
    meta["hashtags"] = meta.get("hashtags") or ["arivihan", "neet", "neet2027", "neetgpt"]
    write_json(d / "meta.json", meta)
    write_json(d / "plan.json", draft(d))
    return {"message": "Planned by the kit's own rules (Claude Code wasn't available on the avatar PC)."}


def default_media(fmt: str, text: str) -> list[dict]:
    pk = pack_dir()
    out: list[dict] = []
    t = text.lower()
    products = {"ncert": "Meri_NCERT", "physics coach": "Physics_Coach", "revision": "AI_Revision",
                "smart board": "Smart_Board", "mentorship": "Mentorship"}
    for k, folder in products.items():
        rec = pk / "03_Products" / folder / "recordings"
        if k in t and rec.is_dir():
            out += [{"path": "{pack}/03_Products/%s/recordings/%s" % (folder, f.name), "kind": "app", "start": 1}
                    for f in sorted(rec.glob("*.mp4"))[:2]]
    scenes = {"message": ["02_smart_board_class.mp4", "07_exam_hall.mp4"], "trick": ["08_exam_question.mp4"],
              "toppers": ["07_exam_hall.mp4"], "news": ["07_exam_hall.mp4"], "app": [], "other": ["02_smart_board_class.mp4"]}
    for s in scenes.get(fmt, []):
        if (pk / "05_Motion" / s).exists():
            out.append({"path": "{pack}/05_Motion/" + s, "kind": "footage", "start": 0})
    return out[:4]
