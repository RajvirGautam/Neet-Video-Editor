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
           "Bash(avatar/av:*)", "Bash(./avatar/av:*)", "WebSearch", "WebFetch"]

BASE = """You are the editor inside Arivihan's avatar PC. Nobody is watching: work on your own, then stop.
The reel's folder is avatar/work/{slug}. Edit files ONLY inside that folder, and never edit script.txt (the
script is the team's and is already approved).

First read avatar/CLAUDE.md, then the brand pack's NEETGPT_Asset_Pack/CLAUDE.md, PRODUCTS.md and MOTION_GUIDE.md
(`avatar/av doctor` prints where the brand kit is). `avatar/av words {slug}` prints what the teacher says,
second by second. meta.json holds the team's request; its `brief` says what the reel is for.
"""

RULES = """
The user's rules for every avatar reel (11 Dec 2026). Students must understand the concept, so:
- EVERYTHING on screen is Hinglish in Roman letters (Poppins Bold): captions, cards, topic, CTA. `av plan` writes the
  captions in Hinglish from the script; read every caption line in plan.json and fix any spelling that reads oddly
  (English words in English spelling: concept, learning, force; Hindi the way students type it: samajhte, dhyan).
  Fix ONLY the spelling, never the words, their order or their times.
- The viewer always knows the topic. Put the topic in meta.json `topic` (e.g. "Newton's Third Law", "Cell Cycle")
  before `av plan`: the hook heading then names it in the first 2 seconds, and plan.json `topic` (the chip at the very
  top, "Subject · Topic", from the hook's end to the end card) keeps it on screen. Fix the chip's text if needed.
- Explain it the way avatar/EXPLAINER_STYLE.md says: hook, the topic, each point as a card the moment he says it
  (keywords, a definition, a numbered list, a picture or diagram), the trap if any, a short recap, then the CTA.
- A gentle push-in on him on the lines that matter: plan.json `punch` [{{at, to, scale 1.06-1.12}}] at the important
  word, at most one every 3 s, never while he is moving into or out of the PiP frame. `av plan` drafts some; keep the
  ones on real emphasis and drop the rest. `emphasis`: 3-6 Hinglish words drawn in the accent colour in the captions.
- Pictures or short clips from the internet when the concept needs a real one (an apparatus, a phenomenon, a diagram):
  search (WebSearch) Wikimedia Commons first, then other public-domain or CC sources (NASA, NIH, Openverse). Take the
  direct file link (upload.wikimedia.org/...) and run
      avatar/av media {slug} <file url> --name <short-name> --page <the page it is on> --licence "<its licence>"
  then LOOK at the saved file (Read the .png, or the clip's _still images). Only if it truly shows what he says at that
  moment, record it: avatar/av media {slug} --verify <short-name> --shows "<what it shows, and the words it matches>".
  Use it as a `picture` card (image: assets/<name>.png), a `clip` card (video: assets/<name>.mp4) or a scene. Never a
  real person's face, another brand's or coaching's material, an app's screen (only our 03_Products recordings), a
  watermark, or anything that says more than the script. Not sure it is right: leave it out. `av check` fails a reel
  using an internet file without its record.
- Nothing covers anything: no card over a caption, the topic chip, another card or him; nothing cut off at an edge.
  `av preview` moves what it can by itself (cards down from the captions, up off him, stacked, a picture smaller, him
  into the PiP frame) and prints what is left; fix every line it prints. Move him into the PiP frame about 0.6 s
  before a big card arrives, and back to full size after it leaves.
- Backgrounds are not the same in every reel (the user's call, 11 Dec 2026). `av plan` picks this reel's palette
  (`theme`), two surfaces and the topic's drawings from the script, different from the last reel's. A scene's `bg`
  is "<style>/<motif>/<variant>": style blueprint, chalk, notebook, spotlight, dots or waves; motif motion, optics,
  electric, waves, gravity, thermo, atom, cell, dna or molecule; variant a, b or c (where the glow sits). Change
  the motif where the topic changes (a bus for inertia, rays for a lens), keep one palette and at most two styles
  in a reel, and keep them faint: the text and the teacher must stay the clearest things on screen. A checked
  internet photo or clip can be a scene too (`image` or `video`; it is dimmed by itself).
- Soft transitions only: scenes dissolve, cards rise, pop, drop or fade, he glides between full size and the frame.
  No flash, no hard cut. `av check` measures the biggest jump between two frames.

The user's newer rules (15 Dec 2026; they win over the older ones above where they differ). Read the sections
"The warm, light look" and "The hook" in avatar/EXPLAINER_STYLE.md first:
- Theme `warm_light` (av plan sets it). The background is the main tool: real scenes for what he says, light and calm.
  Find them with `avatar/av find {slug} "<one or two words>"` (Mixkit and Coverr clips; `--pictures` for Commons and
  Openverse), LOOK at the sheet it prints, then `avatar/av media {slug} <url> --name <n> --vertical --focus <0..1>
  --page <page> --licence "<licence>" --shows "<what it shows>"`. Never HeyGen, never Pinterest files, no close-up faces.
- THE HOOK: the first scene is a MOVING clip of the script's opening line (a bus on the road for "chalti hui bus"),
  sharp, him full size, only the "NEET 2027 | <subject>" pill on top. `av plan` sets `focus_at` on it (~2.5-3.4 s):
  there the scene blurs, he steps back (avatar mode `small`) and the heading lands. Keep that shape.
- Busy photos or clips behind him get `"soft": 0.6-0.85`. Different scenes in every reel, picked from its script.
- Where a picture matters, show it in a glass frame above him (`picture`/`clip` with `"frame": "glass"`) while he is
  `small`; where nothing needs showing, he is the focus (full, with a gentle `punch`).
- Calm walls between scenes: {{repo}}/assets/avatar_fx/wall-sun.jpg or wall-concrete.jpg (as `image` scenes, dim 0). Three or
  four light flares at big scene changes: plan.json `flares: [{{"at": t, "file": "{{repo}}/assets/avatar_fx/flare3.mp4",
  "strength": 0.45, "gain_db": -22}}]` (flare2, 3, 6, 8).
"""

PLAN = BASE + RULES + """
The look is the EXPLAINER (the user's call, 11 Dec 2026): read avatar/EXPLAINER_STYLE.md, and the card kinds at
the top of avatar/kit/explainer.py (card_html shows every kind's fields).

Do this:
1. In meta.json:
   - `topic`: what he explains, in a few Hinglish words (for a welcome or a message with no concept, what the reel is
     about, e.g. "Aaj ka learning session").
   - `hilite`: 3 to 6 words of the script that matter most.
   - Only where they are empty: `on_screen_title` (a hook of at most 6 words, Hinglish, no emoji), `title` (at most
     100 characters), `caption`, `hashtags`. Hinglish, warm, the brand rules: no made-up numbers, results or
     student counts, no refund, no "Beta". Leave `offer` and `cta` as the team gave them.
2. Run `avatar/av plan {slug} --force`. It drafts the explainer: themed scenes, the Hinglish captions, the topic chip,
   the hook (pill and heading), push-ins, and the end card (logo, Follow/Save/Share).
3. Read the captions and the topic in plan.json and fix spellings (the rules above). Set `emphasis`.
4. Edit plan.json `cards`, timed to his words (`avatar/av words {slug}`), so something new lands every 2-4 s:
   - `tag` for a label;
   - `heading` for the topic;
   - `define` for a term (word, meaning, parts);
   - `list` for numbered points, each item arriving at its `at`;
   - `checks` for steps;
   - `stamp` for the one thing to remember;
   - `picture` for a real product screen from 03_Products when he names that feature, or a checked internet picture;
   - `clip` for a checked internet clip.
   Cards carry keywords in Hinglish, never whole sentences. No emoji, and no numbers, years or results the script
   doesn't say.
   Where a card needs the room (a picture, a list of 3 or more, a definition), move him into the PiP frame (an
   `avatar` segment with mode pip), and back to full when it's gone. With him in PiP, cards fit between the captions
   (about y 230) and 1240; at full size, between the captions and 900, because his head starts near y 910.
5. Run `avatar/av preview {slug}` and look at avatar/work/{slug}/out/sheet.jpg. Fix what it prints and what you see
   (cards over anything, cut-off text, a card that arrives before its word, a spelling), then preview again. At most
   three previews.
6. Reply with one or two plain sentences for the team saying what the edit shows and where. No file names,
   no technical words.
"""

CHANGE = BASE + RULES + """
The reel is already planned (plan.json and meta.json). The team asked for this change:

    {note}

If the note asks for no logo or no end card at the end, take out the end card's cards, end the reel about 0.4 s
after his last word (`duration`, the last scene and `avatar` segment, and drop the "end" beat), remove `end.logo`,
and set plan.json `end.no_logo` to the team's own words from the note, in quotes. The brand rule is to end on the
logo, so that check is then waived on the team's word and the dashboard shows why. Only when the note asks for it.

If the change is to what the teacher SAYS (his words), change nothing at all and reply with one line that
starts with NEEDS_NEW_TAKE: followed by one plain sentence telling the team that a newly approved script and
a new HeyGen take are needed, and why.

Otherwise apply it to meta.json and plan.json (the rules above still hold), run `avatar/av preview {slug}`, look at
out/sheet.jpg and fix what it prints and anything wrong (at most three previews). If it asks for something the kit can't do, do the closest thing and
say so. Then reply with one or two plain sentences for the team saying what you changed.
"""


def claude_cmd() -> list[str] | None:
    """Claude Code: the `claude_cmd` setting when that file is still there; else `claude` on the PATH; else the newest
    copy the VS Code extension ships. The extension's folder carries its version (…claude-code-2.1.341-…), so a pinned
    path breaks at every update (11 Dec 2026: the worker lost Claude after an update and a restart)."""
    c = settings().get("claude_cmd")
    if c:
        c = c if isinstance(c, list) else [c]
        if Path(c[0]).exists() or shutil.which(c[0]):
            return c
    exe = shutil.which("claude")
    if exe:
        return [exe]
    found = sorted(Path.home().glob(".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude*.exe"),
                   key=lambda p: p.stat().st_mtime, reverse=True) or \
        sorted(Path.home().glob(".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude"),
               key=lambda p: p.stat().st_mtime, reverse=True)
    if found:
        log(f"editor: using Claude Code at {found[0]} (the claude_cmd setting points to a file that is gone)")
        return [str(found[0])]
    return None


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
    """The kit's own choices: the explainer draft, the longest words highlighted, plain YouTube words."""
    from .explainer import draft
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
