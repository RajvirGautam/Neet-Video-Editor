"""The avatar kit's commands. Run them from the repo with avatar/av (Mac) or avatar\\av.cmd (Windows).

    av doctor                                   is this machine ready?
    av new <slug> --teacher gaurav [--format message] [--by NAME]
    av take <slug> <heygen.mp4>                 copy the take in; face, green screen and words checks
    av words <slug>                             every script word with the second he says it
    av plan <slug> [--force]                    draft plan.json (then edit it)
    av preview <slug>                           stills of every beat + out/sheet.jpg, for the review
    av media <slug> <url> --name N --shows "…"  a picture or clip from the internet, checked and recorded
    av media <slug> --verify N --shows "…"      record what a fetched file shows, after looking at it
    av render <slug>                            the finished reel in out/
    av check <slug>                             the checks and the gates (docs/GATES.md) on the finished reel
    av deliver <slug> [--waive name="why"]      send it to the dashboard, into To review
    av status [<slug>]                          what the dashboard says (passed, changes asked: the note)
    av footage <teacher>                        Kota clips of the teacher, for cutaways
    av worker                                   the avatar PC: takes the team's requests from the dashboard
"""
from __future__ import annotations

import argparse
import shutil
import sys

from .common import (CHARACTERS, SETTINGS, WORK, KitError, brand_dir, character, log, pack_dir, read_json, reel_dir,
                     settings, write_json)

FORMATS = ["message", "app", "toppers", "trick", "news", "other"]


def cmd_doctor(a) -> int:
    ok = True

    def line(good, what, fix=""):
        nonlocal ok
        ok &= bool(good)
        print(("  ok   " if good else "  FIX  ") + what + ("" if good else f"\n         → {fix}"))

    line(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg", "install ffmpeg (Mac: brew install ffmpeg; Windows: winget install Gyan.FFmpeg)")
    try:
        import numpy  # noqa: F401
        from PIL import features
        line(True, "numpy and Pillow")
        line(features.check("raqm") or sys.platform != "darwin", "Pillow text shaping", "brew install libraqm")
    except ImportError:
        line(False, "numpy and Pillow", "run ./setup.sh in the repo")
    from .words import _whisper_cpp_ready
    if _whisper_cpp_ready():
        line(True, "speech-to-text: whisper.cpp")
    else:
        wp = settings().get("whisper_python")
        line(bool(wp), "speech-to-text" + (f": openai-whisper via {wp}" if wp else ""),
             "run ./setup.sh in the repo (installs whisper.cpp and its model), or set whisper_python")
    from .common import face_python
    fp = face_python()
    line(bool(fp), "face check (torch + facenet-pytorch)" + (f": {fp}" if fp else ""),
         "run setup-face.bat (Windows) or ./setup-face.sh in the repo: the face checker gets its own .venv-face "
         "(never pip install torch into .venv: it breaks numpy and Pillow there)")
    try:
        b = brand_dir()
        need = [pack_dir() / "CLAUDE.md", pack_dir() / "03_Products" / "_Phone_Frame" / "phone_frame_transparent.png",
                b / "Music", b / "SFX"]
        miss = [str(p) for p in need if not p.exists()]
        line(not miss, f"brand kit at {b}", "missing: " + ", ".join(miss))
    except KitError as e:
        line(False, "brand kit", str(e))
    chars = sorted(p.stem for p in CHARACTERS.glob("*.json"))
    line(bool(chars), "avatar profiles: " + ", ".join(chars), "avatar/characters/ is empty")
    s = settings()
    line(s.get("studio_url") and s.get("delivery_token"), "delivery to the dashboard",
         f"put studio_url and delivery_token in {SETTINGS}")
    line(bool(s.get("your_name")), "your name (shown on the dashboard)", f"put \"your_name\" in {SETTINGS}")
    free = shutil.disk_usage(WORK.parent).free / 1e9
    line(free > 3, f"disk: {free:.1f} GB free", "free some space: a render needs about 2 GB while it runs")
    print("ready" if ok else "fix the lines marked FIX, then run av doctor again")
    return 0 if ok else 1


def cmd_new(a) -> int:
    d = reel_dir(a.slug, must_exist=False)
    if d.exists() and not a.force:
        raise KitError(f"{a.slug} already exists ({d}); use another name, or --force to start it again")
    ch = character(a.teacher)
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "meta.json", {
        "slug": a.slug, "teacher": ch["id"], "format": a.format, "made_by": a.by or settings().get("your_name", ""),
        "approved_by": "",
        "title": "", "on_screen_title": "", "title_hilite": [], "caption": "", "hashtags": ["arivihan", "neet", "neet2027", "neetgpt"],
        "hilite": [], "media": [], "music": "auto", "cta": "", "offer": "", "end_seconds": 2.6,
        "_help": "title/caption/hashtags go to YouTube; on_screen_title is the hook at the top (no emoji); hilite = words that "
                 "turn teal and get a punch-in; media = cutaways in order [{path|drive, kind: app|screen|image|footage, start}]; "
                 "offer = the yellow line on the end card: ONLY facts the team confirmed (price, date)",
    })
    (d / "script.txt").write_text("", encoding="utf-8")
    log(f"new: {d}\n  1. paste the approved script into {d / 'script.txt'} (exactly what {ch['display']} says)\n"
        f"  2. make the take in HeyGen ({ch.get('heygen', {}).get('settings', 'green background, 1080x1920, captions off')})\n"
        f"  3. av take {a.slug} <the downloaded mp4>")
    return 0


def cmd_take(a) -> int:
    from .take import ingest
    r = ingest(reel_dir(a.slug), a.file)
    bad = [c for c in r["checks"] if not c["ok"]]
    for c in r["checks"]:
        print(f"  {'ok  ' if c['ok'] else 'FAIL'} {c['label']}: {c['value']} (needs {c['need']})" + (f" · {c['why']}" if c.get("why") else ""))
    if bad:
        print("the take failed a check: fix it in HeyGen (or the script) and run av take again")
        return 1
    print(f"next: av plan {a.slug}")
    return 0


def cmd_trim(a) -> int:
    from .trim import trim_take
    r = trim_take(reel_dir(a.slug), force=a.force)
    print(f"cut {r['cut_start']:.2f} s at the start, {r['cut_end']:.2f} s at the end; the take is {r['length']:.1f} s"
          if r else "nothing to cut")
    return 0


def cmd_words(a) -> int:
    wj = read_json(reel_dir(a.slug) / "words.json")
    if not wj:
        raise KitError("run av take first")
    for i, w in enumerate(wj["words"]):
        print(f"{i:4d}  {w['s']:6.2f}–{w['e']:6.2f}  {w['w']}" + ("  ·" if w.get("end") else ""))
    print(f"voice ends at {wj['voice_end']:.2f} s · script match {wj['match']['score'] * 100:.0f}%")
    return 0


def cmd_plan(a) -> int:
    d = reel_dir(a.slug)
    if (d / "plan.json").exists() and not a.force:
        raise KitError("plan.json exists (it may hold your edits); use --force to draft it again from scratch")
    if a.look == "explainer":                     # the default since 11 Dec 2026 (avatar/EXPLAINER_STYLE.md)
        from .explainer import draft as xdraft
        p = xdraft(d)
        write_json(d / "plan.json", p)
        print(f"explainer draft: theme {p['theme']}, {len(p['scenes'])} scenes, {len(p['captions'])} caption lines, "
              f"{p['duration']:.1f} s with the end card")
        print(f"next: add the cards and the PiP moves to {d / 'plan.json'} (avatar/kit/explainer.py lists the card kinds), "
              f"then av preview {a.slug}")
        return 0
    from .plan import draft
    p = draft(d)
    write_json(d / "plan.json", p)
    for b in p["beats"]:
        print(f"  {b['from']:6.2f}–{b['to']:6.2f}  {b['layout']:8s}" + (f" {b['media'].get('path') or b['media'].get('drive')}" if b.get("media") else "")
              + (f"  “{b.get('says', '')[:60]}”" if b.get("says") else ""))
    print(f"{len(p['captions'])} caption lines, {len(p['punch'])} punch-ins, {p['duration']:.1f} s with the end card"
          + (f"\n  ! {p['_warning']}" if p.get("_warning") else ""))
    print(f"next: edit {d / 'plan.json'} if needed, then av preview {a.slug}")
    return 0


def cmd_preview(a) -> int:
    from .render import stills
    d = reel_dir(a.slug)
    shots = stills(d, read_json(d / "plan.json"))
    print(f"{len(shots)} stills in {d / 'out' / 'frames'}; the sheet: {d / 'out' / 'sheet.jpg'}")
    probs = read_json(d / "out" / "layout.json", []) or []
    if probs:
        print(f"{len(probs)} layout problem(s) left (av check fails on them):")
        for p in probs:
            print(f"  {p['t']:5.1f}s  {p['a']} {'runs off' if p['kind'] == 'edge' else 'overlaps'} {p['b']}")
    elif (read_json(d / "plan.json") or {}).get("look") == "explainer":
        print("layout: nothing overlaps")
    return 0


def cmd_media(a) -> int:
    from .media_web import fetch, verify
    d = reel_dir(a.slug)
    if a.verify:
        if not a.shows:
            raise KitError('--verify wants --shows "what the picture shows, and that it matches the script"')
        e = verify(d, a.verify, a.shows)
        print(f"recorded: {e['file']} shows “{e['shows']}”")
        return 0
    if not a.url or not a.name:
        raise KitError("av media <slug> <url> --name <short-name> [--shows …] [--page <where it was found>] [--licence …]")
    e = fetch(d, a.url, a.name, a.shows or "", a.page or "", a.licence or "", a.start, a.seconds,
              vertical=a.vertical, focus=a.focus)
    print(f"saved {e['file']} ({e['kind']}" + (f", {e['size'][0]}x{e['size'][1]}" if e.get("size") else f", {e.get('seconds')} s") + ")")
    look = [e["file"]] if e["kind"] == "image" else e.get("stills", [])
    print("LOOK at it before you use it: " + ", ".join(str(d / x) for x in look))
    if not e.get("shows"):
        print(f'then: av media {a.slug} --verify {e["name"]} --shows "what it shows, matching the script"')
    return 0


def cmd_find(a) -> int:
    from .media_find import find
    d = reel_dir(a.slug)
    r = find(d, a.query, video=not a.pictures, n=a.n)
    print(f"{len(r['items'])} found for “{a.query}”. LOOK at the sheet: {r['sheet']}")
    for it in r["items"]:
        print(f"  {it['i']:>2}  {it['kind']:5s} {it.get('w') or '?'}x{it.get('h') or '?'}"
              + (f" {it['seconds']}s" if it.get("seconds") else "") + f"  {it['licence'][:22]:22s} {it['url']}")
    print(f"then: av media {a.slug} <url> --name <short-name> --vertical --focus 0.5 --page <page> --licence <licence>")
    return 0


def cmd_render(a) -> int:
    from .render import render
    d = reel_dir(a.slug)
    plan = read_json(d / "plan.json")
    if not plan:
        raise KitError("no plan.json: run av plan first")
    r = render(d, plan, a.slug)
    print(f"rendered: {r['video']}\nnext: av check {a.slug}")
    return 0


def cmd_check(a) -> int:
    from .checks import final, run_gates
    cs = final(reel_dir(a.slug), a.slug)
    for c in cs:
        print(f"  {'ok  ' if c['ok'] else 'FAIL'} {c['label']}: {c['value']} (needs {c['need']})" + (f" · {c['why']}" if c.get("why") else ""))
    bad = [c for c in cs if not c["ok"]]
    print("all checks passed" if not bad else f"{len(bad)} check(s) failed")
    rep = run_gates(reel_dir(a.slug), a.slug)           # every gate runs, even after a failed check
    if not bad and rep["ok"]:
        print("checks and gates passed: av deliver " + a.slug)
    return 0 if not bad and rep["ok"] else 1


def cmd_deliver(a) -> int:
    from .deliver import deliver
    waive = {}
    for w in a.waive or []:
        k, _, why = w.partition("=")
        if not why.strip():
            raise KitError('--waive wants name="why", e.g. --waive length="the team asked for 52 s"')
        waive[k.strip()] = why.strip()
    r = deliver(reel_dir(a.slug), a.slug, waive)
    print(f"delivered (version {r.get('v')}): it's in To review → {r['link']}")
    return 0


def cmd_status(a) -> int:
    from .deliver import status
    rows = status(a.slug)
    if not rows:
        print("no avatar reels on the dashboard yet")
    for r in rows:
        print(f"  {r['id']:40s} {r['status']:10s} {r.get('updated_at', '')[:16]}" + (f"\n      changes asked: {r['note']}" if r.get("note") and r["status"] == "changes" else "")
              + (f"\n      posted: {r['posted_url']}" if r.get("posted_url") else ""))
    return 0


def cmd_footage(a) -> int:
    from .footage import clips_of
    cs = clips_of(a.teacher)
    for c in cs[: a.n]:
        print(f"  {c['drive']}  {c['seconds']:5.1f}s {c['orientation']:9s} face {c['face_score']:.2f} at {c['on_screen']} · {c['setting']}\n"
              f"      {c['summary']}" + "".join(f"\n      best: {b}" for b in c["best"]))
    print(f"{len(cs)} clips; use one as media: {{\"drive\": \"<id>\", \"kind\": \"footage\", \"start\": <s>}}. "
          "Check the face on the review sheet: the matcher can be fooled by posters and standees.")
    return 0


def cmd_worker(a) -> int:
    from .worker import run
    run()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="av", description="The avatar-reel kit. Start with: av doctor")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("doctor").set_defaults(f=cmd_doctor)
    p = sp.add_parser("new"); p.add_argument("slug"); p.add_argument("--teacher", required=True)
    p.add_argument("--format", choices=FORMATS, default="message"); p.add_argument("--by", default="")
    p.add_argument("--force", action="store_true"); p.set_defaults(f=cmd_new)
    p = sp.add_parser("take"); p.add_argument("slug"); p.add_argument("file"); p.set_defaults(f=cmd_take)
    p = sp.add_parser("words"); p.add_argument("slug"); p.set_defaults(f=cmd_words)
    p = sp.add_parser("trim", help="cut the silence before his first word and after his last"); p.add_argument("slug"); p.add_argument("--force", action="store_true"); p.set_defaults(f=cmd_trim)
    p = sp.add_parser("plan"); p.add_argument("slug"); p.add_argument("--force", action="store_true")
    p.add_argument("--look", choices=["explainer", "classic"], default="explainer"); p.set_defaults(f=cmd_plan)
    p = sp.add_parser("preview"); p.add_argument("slug"); p.set_defaults(f=cmd_preview)
    p = sp.add_parser("media"); p.add_argument("slug"); p.add_argument("url", nargs="?"); p.add_argument("--name")
    p.add_argument("--shows"); p.add_argument("--page"); p.add_argument("--licence"); p.add_argument("--verify")
    p.add_argument("--start", type=float, default=0.0); p.add_argument("--seconds", type=float, default=8.0)
    p.add_argument("--vertical", action="store_true", help="a scene: cut to 9:16 around --focus and make it 1080x1920")
    p.add_argument("--focus", type=float, default=0.5, help="where the subject is, 0 = left edge .. 1 = right edge")
    p.set_defaults(f=cmd_media)
    p = sp.add_parser("find", help="search free clips (Mixkit, Coverr) or pictures (Commons, Openverse) and make a sheet to look at")
    p.add_argument("slug"); p.add_argument("query"); p.add_argument("--pictures", action="store_true")
    p.add_argument("-n", type=int, default=15); p.set_defaults(f=cmd_find)
    p = sp.add_parser("render"); p.add_argument("slug"); p.set_defaults(f=cmd_render)
    p = sp.add_parser("check"); p.add_argument("slug"); p.set_defaults(f=cmd_check)
    p = sp.add_parser("deliver"); p.add_argument("slug"); p.add_argument("--waive", action="append"); p.set_defaults(f=cmd_deliver)
    p = sp.add_parser("status"); p.add_argument("slug", nargs="?"); p.set_defaults(f=cmd_status)
    p = sp.add_parser("footage"); p.add_argument("teacher"); p.add_argument("-n", type=int, default=15); p.set_defaults(f=cmd_footage)
    sp.add_parser("worker", help="the avatar PC's worker: takes the team's requests from the dashboard").set_defaults(f=cmd_worker)
    a = ap.parse_args(argv)
    try:
        return a.f(a)
    except KitError as e:
        print(f"av: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
