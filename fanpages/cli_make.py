"""Commands for making, reviewing and posting reels (stations 5–12). Wired into cli.py.

  assets scan|list|check        take in the editors' kit; list it; find files too big for git
  templates [check]             the looks, and what each still needs from the kit
  cut MOMENT                    face tracking for one moment (render does this itself)
  render MOMENT [-t T] [-p P]   one reel: plan → cut → edit → render → checks
  sample [MOMENT]               render one moment with every template, for comparing looks
  montage PLAN.json             an event-atmosphere reel: clips cut on the beat, a label, music
  music [--refresh]             every track's tempo, drops and hype (kits, assets/_local/music, uploads)
  reels make|list|faces         plan reels on the music (teacher on the drop), words by Claude, render
  reels check|fix [--ids]       face check sheets for fan edits (look before rendering); fix swaps out marked clips
  studio [--host H]             the manager's page: review reels, edit title/caption/hashtags, pass for upload
  cloud run|push|status|options the studio in the cloud: this Mac's worker, upload reels, what's queued
  people [--kit DIR]            who is who: names and reference photos (config/people.json), on a local page
  sort [--labels|--page|--status|--export|--from-drive]  sort the footage into data/library/ (proxies, sheets, faces, labels)
  queue build|show|render       line up the week per page, then render every planned slot
  review [--host H]             the review page (Approve / Changes / Reject)
  publish [--live] [--loop]     post approved slots (dry run unless --live)
  auth youtube|instagram        connect a page to its account on this machine
  track [--report]              fetch views/likes for posts; averages by kind/template/track
"""
from __future__ import annotations

import sys
import time

from . import assets, config, pages, queue, templates
from .util import StepError, log, read_json, ts

PLAN_HELP = "moment id (see `fp list`)"


def add(sub) -> None:
    a = sub.add_parser("assets")
    a.add_argument("action", nargs="?", default="list", choices=["scan", "list", "check"])
    a.add_argument("--force", action="store_true")
    t = sub.add_parser("templates")
    t.add_argument("action", nargs="?", default="check", choices=["list", "check"])
    c = sub.add_parser("cut")
    c.add_argument("moment", help=PLAN_HELP)
    c.add_argument("--force", action="store_true")
    r = sub.add_parser("render")
    r.add_argument("moment", help=PLAN_HELP)
    r.add_argument("-t", "--template")
    r.add_argument("-p", "--page")
    r.add_argument("--track", help="asset id, or none")
    r.add_argument("--hook")
    r.add_argument("--force", action="store_true")
    s = sub.add_parser("sample")
    s.add_argument("moment", nargs="?", help=PLAN_HELP + " (default: the best-scoring one)")
    s.add_argument("-t", "--templates", nargs="*")
    so = sub.add_parser("sort", help="sort the footage: download, analyse and file every clip, then delete the raw")
    so.add_argument("--labels", action="store_true", help="have Claude label the contact sheets")
    so.add_argument("--page", action="store_true", help="rebuild the index, folders and library.html")
    so.add_argument("--status", action="store_true")
    so.add_argument("--export", action="store_true", help="write the labels to config/footage/kota_labels.json (for git)")
    so.add_argument("--limit", type=int)
    so.add_argument("--only", nargs="*", help="clip ids or path fragments (for tests)")
    so.add_argument("--batch", type=int, default=6, help="clips per labelling call")
    so.add_argument("--retry-failed", action="store_true")
    so.add_argument("--from-drive", action="store_true", help="read every clip straight from Drive (no raw files on disk)")
    pe = sub.add_parser("people", help="check and edit who is who (names + reference photos)")
    pe.add_argument("--kit", help="the NEET Assets folder (default: kits.neet_assets in settings)")
    pe.add_argument("--port", type=int, default=8791)
    pe.add_argument("--no-browser", action="store_true")
    mo = sub.add_parser("montage", help="render an event-atmosphere montage from a plan file")
    mo.add_argument("plan", help="plan JSON (see fanpages/montage.py)")
    mo.add_argument("--force", action="store_true", help="prepare every clip again")
    mu = sub.add_parser("music", help="every track's tempo, drops and hype")
    mu.add_argument("--refresh", action="store_true", help="analyse every track again")
    rl = sub.add_parser("reels", help="plan and render reels from the sorted footage")
    rl.add_argument("action", choices=["make", "list", "faces", "text", "check", "fix"])
    rl.add_argument("--kind", choices=["fan_edit", "mahol"], default="fan_edit")
    rl.add_argument("--person", nargs="*", help="teacher name(s) for fan edits")
    rl.add_argument("--track", help="a track name or file (default: the best one)")
    rl.add_argument("--ids", nargs="*", help="reel ids (for text)")
    st = sub.add_parser("studio", help="the manager's page for reels")
    st.add_argument("--host", default="127.0.0.1")
    st.add_argument("--port", type=int, default=8770)
    st.add_argument("--no-browser", action="store_true")
    cl = sub.add_parser("cloud", help="the studio in the cloud (Supabase + Cloudflare Pages): the Mac's worker")
    cl.add_argument("action", choices=["run", "push", "status", "options", "pull"])
    q = sub.add_parser("queue")
    q.add_argument("action", choices=["build", "show", "render"])
    q.add_argument("--days", type=int, default=7)
    q.add_argument("-p", "--page")
    q.add_argument("--force", action="store_true")
    v = sub.add_parser("review")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--no-browser", action="store_true")
    pb = sub.add_parser("publish")
    pb.add_argument("--live", action="store_true", help="really post (otherwise a dry run)")
    pb.add_argument("--loop", action="store_true")
    pb.add_argument("-p", "--page")
    pb.add_argument("--now", action="store_true", help="ignore slot times (testing)")
    au = sub.add_parser("auth")
    au.add_argument("platform", choices=["youtube", "instagram"])
    au.add_argument("-p", "--page", required=True)
    au.add_argument("--token")
    au.add_argument("--ig-user-id")
    tr = sub.add_parser("track")
    tr.add_argument("--days", type=float, default=30)
    tr.add_argument("--report", action="store_true")


def moment(mid: str) -> dict:
    idx = read_json(config.MOMENTS_INDEX) or {}
    hits = [m for m in idx.get("moments", []) if m["id"] == mid or m["id"].startswith(mid)]
    if not hits:
        raise SystemExit(f"no moment {mid!r} (see `fp list`)")
    return hits[0]


def default_template(m: dict) -> str:
    names = templates.names()
    fit = [n for n in names if m["kind"] in templates.load(n)["kinds"]]
    return (fit or names or ["bold-hook"])[0]


def print_record(rec: dict) -> None:
    rdir = config.DATA / "renders" / rec["render_id"]
    print(f"\n{rec['render_id']}\n  file   {rdir / rec['file']}\n  length {rec['duration']:.1f} s · {rec['encoder']} · "
          f"rendered in {rec['render_seconds']} s · track {rec.get('track') or 'none'}")
    for k, g in rec["checks"]["gates"].items():
        mark = {"pass": "ok  ", "fail": "FAIL", "wait": "wait"}[g["result"]]
        print(f"  {mark} {k:<9} {g['why']}")


def run(a) -> bool:
    """Handles the command if it is one of these; returns False otherwise."""
    from .render import engine
    if a.cmd == "assets":
        if a.action == "scan":
            assets.scan(force=a.force)
            print(assets.summary())
        elif a.action == "list":
            print(assets.summary())
        else:
            big = assets.check_sizes()
            print("\n".join(big) if big else "Every kit file is under GitHub's 100 MB limit.")
    elif a.cmd == "templates":
        for n in templates.names():
            t = templates.load(n)
            probs = templates.problems(t)
            state = "ready" if not templates.blocking(t) else "BLOCKED"
            print(f"{n:<20} {state:<8} {t['layout']['mode']:<5} kinds: {', '.join(t['kinds']) or 'any'}  — {t['description']}")
            if a.action == "check":
                for p in probs:
                    print(f"{'':22}· {p}")
    elif a.cmd == "cut":
        from .steps.cut import run_cut
        d = run_cut(moment(a.moment), force=a.force)
        print(f"face in {d['face_ratio'] * 100:.0f}% of {len(d['samples'])} samples ({d['detector']})")
    elif a.cmd == "render":
        m = moment(a.moment)
        page = pages.get(a.page) if a.page else None
        p = engine.plan(m, a.template or default_template(m), page=page, track=a.track, hook=a.hook)
        print_record(engine.render(p, force=a.force))
    elif a.cmd == "sample":
        idx = read_json(config.MOMENTS_INDEX) or {}
        m = moment(a.moment) if a.moment else max(idx.get("moments", []), key=lambda m: m["score"], default=None)
        if not m:
            raise SystemExit("no moments yet")
        for n in a.templates or templates.names():
            try:
                print_record(engine.render(engine.plan(m, n)))
            except StepError as e:
                log(f"sample {n}: {e}")
    elif a.cmd == "sort":
        from . import library
        if a.status:
            print(library.status())
        elif a.export:
            d = library.export()
            print(f"{d['clips_sorted']} clips ({d['labelled']} labelled) in {library.LABELS_OUT}")
        elif a.labels:
            print(library.label(a.batch, a.limit))
            library.index()
        elif a.page:
            print(f"{len(library.index())} clips in {library.LIB / 'library.html'}")
        else:
            print(library.run(a.limit, a.retry_failed, a.only, a.from_drive))
            library.index()
            print(library.status())
    elif a.cmd == "people":
        from . import people
        people.serve(a.kit, a.port, not a.no_browser)
    elif a.cmd == "montage":
        from pathlib import Path
        from . import montage
        rec = montage.render(Path(a.plan), force=a.force)
        print(f"\n{rec['file']}\n  {rec['duration']:.1f} s · {len(rec['timeline'])} clips · "
              f"{rec['measured_out']['lufs']} LUFS · {rec['encoder']}"
              + (f" · cuts on the beat at {rec['beat']['bpm']} BPM" if rec.get("beat") else ""))
    elif a.cmd == "music":
        from . import music
        if a.refresh:
            music.tracks(force=True)
        print(music.summary())
    elif a.cmd == "reels":
        from . import reels
        if a.action == "faces":
            print(f"{reels.scan_all()} clips scanned for faces")
        elif a.action == "list":
            for r in reels.all_reels():
                print(f"{r['status']:<10} {r['id']:<28} {r.get('duration') or 0:5.1f} s  ♪ {(r.get('track') or {}).get('name', '')[:28]:<28} {r.get('title', '')}")
        elif a.action == "text":
            print(f"words for {reels.write_text(a.ids or [r['id'] for r in reels.all_reels()], only_empty=not a.ids)} reel(s)")
        elif a.action in ("check", "fix"):
            ids = a.ids or [r["id"] for r in reels.all_reels() if r["kind"] == "fan_edit" and r["status"] != "rejected"]
            for rid in ids:
                if a.action == "fix":
                    print(f"{rid}: replaced {reels.fix_shots(rid) or 'nothing'}")
                print(f"{rid}: {reels.face_sheet(rid)}")
        else:
            specs = [(a.kind, p) for p in a.person] if a.kind == "fan_edit" and a.person else [(a.kind, None)]
            if a.kind == "fan_edit" and not a.person:
                raise SystemExit("give --person for a fan edit")
            for rid in reels.make(specs):
                r = reels.get(rid)
                print(f"{rid}: {r['status']} · {r.get('duration') or 0:.1f} s · {r.get('title', '')}")
    elif a.cmd == "studio":
        from . import studio
        studio.serve(a.host, a.port, not a.no_browser)
    elif a.cmd == "cloud":
        from . import cloud
        if a.action == "run":
            cloud.run()
        elif a.action == "push":
            cloud.pull()
            cloud.push_all()
            cloud.publish_options()
        elif a.action == "pull":
            print(f"{cloud.pull()} reel(s) updated from the page")
        elif a.action == "options":
            cloud.publish_options()
        else:
            import json as _json
            print(_json.dumps(cloud.status(), indent=1, ensure_ascii=False))
    elif a.cmd == "queue":
        if a.action == "build":
            made = queue.build(days=a.days, only_page=a.page)
            print(f"{len(made)} slots planned")
        elif a.action == "show":
            for it in queue.items(page=a.page):
                prob = "; ".join(f"{k}: {v}" for k, v in (it.get("problems") or {}).items())
                print(f"{it['when'][:16].replace('T', ' ')}  {it['page']:<14} {it['status']:<9} {it.get('kind', ''):<10} "
                      f"{it.get('template', ''):<16} {it.get('moment_id', '')}  {it.get('hook', '')[:40]}"
                      + (f"\n{'':18}↳ {prob}" if prob else ""))
        else:
            n = 0
            for it in queue.items(page=a.page, status=("planned",)):
                try:
                    with __import__("fanpages.catalog", fromlist=["claim_dir"]).claim_dir(
                            queue.QDIR / ".claims" / it["slot_id"], "render", it["slot_id"]) as beat:
                        it = queue.get(it["slot_id"])
                        if it["status"] != "planned":
                            continue
                        it = queue.render_slot(it, force=a.force, heartbeat=beat)
                        n += 1
                        log(f"queue: {it['slot_id']} → {it['status']}")
                except StepError as e:
                    log(f"queue: {it['slot_id']} FAILED: {e}")
                    queue.save(queue.get(it["slot_id"]), "render failed", problem=str(e)[:400])
                except Exception as e:                  # Busy, and anything unexpected in one slot
                    log(f"queue: {it['slot_id']}: {e}")
            print(f"{n} slots rendered")
    elif a.cmd == "review":
        from . import reviewserver
        reviewserver.serve(a.host, a.port, not a.no_browser)
    elif a.cmd == "publish":
        from . import publish
        if a.live:
            log("publish: LIVE — approved slots will be posted")
        while True:
            publish.run(live=a.live, only_page=a.page, now_override=a.now)
            if not a.loop:
                break
            time.sleep(float(config.settings().get("publish_every_min", 5)) * 60)
    elif a.cmd == "auth":
        from .publish import instagram, youtube
        pages.get(a.page)
        if a.platform == "youtube":
            youtube.authorize(a.page)
        else:
            if not a.token:
                raise SystemExit("give --token (the system-user token from the Meta login; see publish/instagram.py)")
            instagram.authorize(a.page, a.token, a.ig_user_id)
    elif a.cmd == "track":
        from . import track
        if not a.report:
            track.fetch(a.days)
        print(track.report(a.days))
    else:
        return False
    return True
