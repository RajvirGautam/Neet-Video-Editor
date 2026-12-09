"""python -m fanpages <command>        (or ./fp on macOS/Linux, fp.bat on Windows)

  setup                   install ffmpeg, whisper.cpp and the model on this machine, then test them
  doctor [--bench [FILE]] check everything; --bench times a 2-minute transcription on this machine
  worker [--loop] [--with-moments]
                          the plug-and-play transcriber: scan this machine's footage, then
                          transcribe every source nobody has done or claimed. Run one on each
                          laptop/PC pointed at the same data_dir. --loop keeps watching for new footage.
  run [REF...]            this machine, everything: scan → transcribe → moments → review page
  scan [PATH...]          find videos under the footage roots (and any extra paths given)
  transcribe [REF...]     audio + speech for sources not transcribed yet
  moments [REF...]        pick moments from transcripts (needs Claude: claude CLI or API key)
  status                  what is done, claimed, stale or failed, per source
  list                    moments across all sources (--kind, --teacher, --min-score)
  show REF                a moment (by id) or where a source's transcript is
  preview ID...           cut quick 720p previews of moments into data/previews/
  report                  rebuild data/moments.json and data/review.html
  gates check|verify|flows|doctor ...
                          the gates every finished video must pass (python -m gates; docs/GATES.md)

Making and posting (see fanpages/cli_make.py):
  assets scan|list|check · templates · cut · render · sample · queue build|show|render
  review · publish [--live] · auth youtube|instagram · track

REF is a source id (or its first few characters), part of a file name, or part of a path.
--force redoes a step even if its output exists. --retry-failed retries sources whose last attempt failed.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import catalog, config, review, tools
from .steps.audio import run_audio, wav_path
from .steps.moments import run_moments
from .steps.scan import list_files, run_scan
from .steps.speech import run_speech
from .util import StepError, log, read_json, ts

PERMANENT = ("no audio stream",)          # failures a retry cannot fix


def pick(refs: list[str]) -> list[dict]:
    if not refs:
        return catalog.sources()
    out, seen = [], set()
    for r in refs:
        hits = catalog.find(r)
        if not hits:
            raise SystemExit(f"no source matches {r!r} (see `python -m fanpages status`)")
        for h in hits:
            if h["id"] not in seen:
                seen.add(h["id"])
                out.append(h)
    return out


def needs(src: dict, unit: str, retry_failed: bool = False) -> bool:
    if unit == "transcribe":
        if (config.SOURCES / src["id"] / "transcript.json").exists():
            return False
        rec = catalog.step(src, "speech") or catalog.step(src, "audio")
        if rec and not rec.get("ok"):
            if any(p in rec.get("problem", "") for p in PERMANENT):
                return False
            return retry_failed
        return True
    if unit == "moments":
        if not (config.SOURCES / src["id"] / "transcript.json").exists():
            return False
        rec = catalog.step(src, "moments")
        if rec and not rec.get("ok"):
            return retry_failed
        return not rec or rec.get("config_hash") != config.moments_config_hash()
    raise ValueError(unit)


def do_unit(src: dict, unit: str, force: bool) -> str:
    """Runs one unit of work under a claim. Returns done | busy | failed | unreachable."""
    sid = src["id"]
    if unit == "transcribe":
        try:
            catalog.video_path(src)
        except FileNotFoundError:
            if not wav_path(sid).exists():
                return "unreachable"
    try:
        with catalog.claim(sid, unit) as beat:
            src = catalog.get(sid)
            if unit == "transcribe":
                if force or not wav_path(sid).exists():
                    run_audio(src, force=force, heartbeat=beat)
                else:
                    run_audio(src, heartbeat=beat)
                run_speech(catalog.get(sid), force=force, heartbeat=beat)
            else:
                run_moments(src, force=force)
        return "done"
    except catalog.Busy as e:
        log(str(e))
        return "busy"
    except (StepError, FileNotFoundError) as e:
        step = "moments" if unit == "moments" else ("speech" if wav_path(sid).exists() else "audio")
        catalog.mark_step(sid, step, ok=False, problem=str(e)[:500])
        log(f"{unit} {sid} FAILED: {e}")
        return "failed"


def work(srcs: list[dict], units: list[str], force=False, retry_failed=False) -> dict:
    tally: dict[str, int] = {}
    for unit in units:
        for src in srcs:
            src = catalog.get(src["id"])
            if not force and not needs(src, unit, retry_failed):
                continue
            r = do_unit(src, unit, force)
            tally[r] = tally.get(r, 0) + 1
    return tally


# ── commands ──────────────────────────────────────────────────────────────────
def cmd_status(_a=None) -> None:
    srcs = catalog.sources()
    if not srcs:
        print("No sources yet. Drop videos into footage/ and run `python -m fanpages run` (or `worker`).")
        return
    h = config.moments_config_hash()
    print(f"{'id':<13}{'teacher':<14}{'length':>9}  {'transcript':<20}{'moments':<24}name")
    totals = {"sources": 0, "hours": 0.0, "transcribed_h": 0.0, "moments": 0}
    for s in srcs:
        st = s.get("steps", {})
        sp, mo = st.get("speech"), st.get("moments")
        c = catalog.claim_info(s["id"])
        totals["sources"] += 1
        totals["hours"] += (s.get("duration") or 0) / 3600
        if c and not c["stale"]:
            sp_s = f"… {c['machine']}"[:19]
        elif sp and sp.get("ok"):
            sp_s = f"{sp['speech']} {sp['words']}w"
            totals["transcribed_h"] += (s.get("duration") or 0) / 3600
        elif (st.get("audio") and not st["audio"].get("ok")) or (sp and not sp.get("ok")):
            sp_s = "FAILED"
        else:
            sp_s = "—"
        if not mo:
            mo_s = "—"
        elif not mo.get("ok"):
            mo_s = "FAILED"
        else:
            totals["moments"] += mo.get("moments", 0)
            mo_s = f"{mo.get('moments', 0)}" + (" stale" if mo.get("config_hash") != h else "")
            if mo.get("by_kind"):
                mo_s += " " + ",".join(f"{k[:3]}{v}" for k, v in mo["by_kind"].items())
        print(f"{s['id']:<13}{str(s.get('teacher'))[:13]:<14}{ts(s.get('duration') or 0, ms=False):>9}  "
              f"{sp_s:<20}{mo_s[:23]:<24}{s['name']}")
        for step in ("audio", "speech", "moments"):
            if st.get(step) and not st[step].get("ok"):
                print(f"{'':13}└ {step} on {st[step].get('machine')}: {st[step].get('problem', '')[:150]}")
    print(f"\n{totals['sources']} sources · {totals['hours']:.1f} h of footage · "
          f"{totals['transcribed_h']:.1f} h transcribed · {totals['moments']} moments")


def cmd_list(a) -> None:
    idx = read_json(config.MOMENTS_INDEX) or review.build_index()
    ms = [m for m in idx["moments"]
          if (not a.kind or m["kind"] == a.kind) and (not a.teacher or a.teacher.lower() in str(m["teacher"]).lower())
          and m["score"] >= a.min_score]
    for m in ms:
        print(f"{m['score']:>2}  {m['kind']:<10} {m['duration']:>4.0f}s  {m['id']}  {m['teacher']}  "
              f"@{ts(m['s'], ms=False)}  {m['hook']}")
    print(f"\n{len(ms)} moments")


def cmd_show(a) -> None:
    idx = read_json(config.MOMENTS_INDEX) or review.build_index()
    m = next((m for m in idx["moments"] if m["id"] == a.ref), None)
    if m:
        for k in ("id", "kind", "also", "score", "teacher", "source_name", "at", "duration", "hook", "caption",
                  "quote", "reason", "topic", "subject", "standalone", "visual_dependency", "transcript_quality"):
            print(f"{k:>19}: {m[k]}")
        print(f"\n{m['text']}")
        return
    for src in pick([a.ref]):
        p = config.SOURCES / src["id"] / "transcript.txt"
        print(f"{src['name']} ({src['id']}): {p}" if p.exists() else f"{src['name']}: not transcribed yet")


def cmd_preview(a) -> None:
    idx = read_json(config.MOMENTS_INDEX) or review.build_index()
    by_id = {m["id"]: m for m in idx["moments"]}
    config.PREVIEWS.mkdir(parents=True, exist_ok=True)
    for mid in a.ids:
        m = by_id.get(mid)
        if not m:
            print(f"no moment {mid}")
            continue
        src = catalog.get(m["source_id"])
        out = config.PREVIEWS / f"{mid}.mp4"
        subprocess.run([tools.find("ffmpeg"), "-y", "-v", "error", "-ss", f"{m['s']:.2f}", "-to", f"{m['e']:.2f}",
                        "-i", str(catalog.video_path(src)), "-vf", "scale=-2:720", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart", str(out)], check=True)
        print(out)
    review.rebuild()


def bench(path: str | None) -> None:
    """Transcribes 2 minutes from the middle of a real video and reports the speed."""
    from .steps import speech as sp
    from .steps.audio import frame_db, load_wav, sound_stats
    if path:
        video = Path(path)
    else:
        files = list_files(config.footage_roots())
        if not files:
            print("  ..   bench: no footage found; pass a file: doctor --bench path/to/video.mp4")
            return
        video = max(files, key=lambda f: f[0].stat().st_size)[0]
    d = config.LOCAL_WORK / "_bench"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    dur = float(subprocess.run([tools.find("ffprobe"), "-v", "error", "-show_entries", "format=duration",
                                "-of", "csv=p=0", str(video)], capture_output=True, text=True).stdout or 0)
    start = max(0.0, dur / 2 - 60)
    wav = d / "bench.wav"
    subprocess.run([tools.find("ffmpeg"), "-y", "-v", "error", "-ss", f"{start:.1f}", "-t", "120", "-i", str(video),
                    "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], check=True)
    samples = load_wav(wav)
    db = frame_db(samples)
    pieces = sp.plan_pieces(db, sound_stats(db)["sound_threshold_db"])
    paths = []
    for k, (a, b) in enumerate(pieces):
        p = d / f"p{k:03d}.wav"
        sp.write_piece(samples, a, b, p)
        paths.append(p)
    t0 = time.time()
    sp.whisper_batch(paths)
    took = time.time() - t0
    n = sum(len(sp.clean(sp.read_words(p.with_suffix(".json")))[0]) for p in paths)
    secs = len(samples) / 16000
    shutil.rmtree(d, ignore_errors=True)
    rate = secs / took
    print(f"  ok   bench: {secs:.0f} s of {video.name} in {took:.0f} s → {rate:.1f}x realtime, {n} words "
          f"({tools.whisper_variant()}, beam {config.get('whisper_beam')}, {config.whisper_threads()} threads)")
    print(f"       ≈ {60 / rate:.0f} min of machine time per hour of footage")


def cmd_doctor(a) -> None:
    ok = True

    def check(name, fn):
        nonlocal ok
        try:
            print(f"  ok   {name}: {fn()}")
        except Exception as e:
            ok = False
            print(f"  FAIL {name}: {e}")

    def model():
        p = config.whisper_model_path()
        if not p.exists():
            raise FileNotFoundError(f"{p} (run setup)")
        return f"{p} ({p.stat().st_size / 1e6:.0f} MB)"

    def data():
        config.SOURCES.mkdir(parents=True, exist_ok=True)
        probe = config.DATA / f".write-test-{config.machine()}"
        probe.write_text("ok")
        probe.unlink()
        return f"{config.DATA} (writable)"

    print(f"  ..   machine: {config.machine()} ({config.platform_tag()}), tools folder {config.HOME}")
    check("ffmpeg", lambda: tools.find("ffmpeg"))
    check("ffprobe", lambda: tools.find("ffprobe"))
    check("whisper-cli", lambda: f"{tools.whisper_cli()} [{tools.whisper_variant()}]")
    check("whisper model", model)
    check("data folder", data)
    roots = config.footage_roots()
    print(f"  ..   footage roots: " + ", ".join(f"{r}{'' if r.exists() else ' (MISSING)'}" for r in roots))
    if config.get("llm_backend") == "claude-cli":
        exe = shutil.which(config.get("claude_cli"))
        print(f"  {'ok' if exe else '..'}   moments AI: claude CLI {exe or 'not found (only needed for the moments step)'}"
              f" / {config.get('llm_model')}")
    else:
        import os
        print(f"  ..   moments AI: Anthropic API / {config.get('llm_model')}, key "
              f"{'set' if os.environ.get('ANTHROPIC_API_KEY') else 'NOT set'}")
    print(f"  ..   kinds: {', '.join(config.kind_names())}")
    # making and posting
    from PIL import features
    from . import assets, pages as pg, templates as tp
    from .render import encoders
    from .steps.cut import yunet_path
    check("Devanagari shaping (Pillow raqm)", lambda: "yes" if features.check("raqm") else
          (_ for _ in ()).throw(RuntimeError("no raqm: Hindi captions would render broken; reinstall Pillow from a wheel")))
    check("render encoder", lambda: encoders.choose())
    print(f"  ..   face model: {yunet_path(download=False) or 'not downloaded (Haar fallback); run setup'}")
    try:
        cat = assets.catalog()
        kinds = {}
        for x in cat.values():
            kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
        print(f"  ..   kit: " + (", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) or "empty"))
        ready = [n for n in tp.names() if not tp.blocking(tp.load(n))]
        print(f"  ..   templates: {len(ready)}/{len(tp.names())} ready")
    except Exception as e:
        print(f"  ..   kit: {e}")
    try:
        from .publish import creds, instagram
        for page in pg.all_pages():
            have = [pl for pl in pg.platforms(page) if creds.path(page["id"], pl).exists()]
            miss = [pl for pl in pg.platforms(page) if pl not in have]
            extra = ""
            if "instagram" in have:
                left = instagram.token_days_left(page["id"])
                if left is not None and left < 10:
                    extra = f" · Instagram token expires in {left:.0f} days"
            print(f"  {'ok' if not miss else '..'}   page {page['id']}: posting set up for {', '.join(have) or 'nothing'}"
                  + (f"; not yet: {', '.join(miss)} (fp auth)" if miss else "") + extra)
    except StepError as e:
        print(f"  ..   channel list: {str(e)[:90]}")
    if a.bench is not None and ok:
        try:
            bench(a.bench or None)
        except Exception as e:
            ok = False
            print(f"  FAIL bench: {e}")
    sys.exit(0 if ok else 1)


def cmd_worker(a) -> None:
    units = ["transcribe"] + (["moments"] if a.with_moments else [])
    log(f"worker on {config.machine()}: {' + '.join(units)} · data {config.DATA} · "
        f"whisper {tools.whisper_variant()} · Ctrl+C to stop (the current claim is released)")
    while True:
        run_scan()
        srcs = sorted(catalog.sources(), key=lambda s: s.get("added", ""))
        tally = work(srcs, units, retry_failed=a.retry_failed)
        if any(tally.values()):
            log("worker pass: " + ", ".join(f"{k} {v}" for k, v in tally.items()))
        if "moments" in units:
            review.rebuild()
        if a.with_render:
            from . import cli_make
            import argparse as _ap
            try:
                cli_make.run(_ap.Namespace(cmd="queue", action="render", page=None, force=False, days=7))
            except StepError as e:
                log(f"worker: render pass: {e}")
        if not a.loop:
            break
        if not tally.get("done"):
            mins = float(config.get("worker_rescan_min"))
            log(f"worker: nothing to do, looking again in {mins:.0f} min")
            time.sleep(mins * 60)


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):           # Devanagari on a Windows console
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = sys.argv[1:] if argv is None else list(argv)
    if args[:1] == ["gates"]:                         # fp gates … is python -m gates … (its own options)
        from gates.__main__ import main as gates_main
        sys.exit(gates_main(args[1:]))
    p = argparse.ArgumentParser(prog="python -m fanpages", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    d = sub.add_parser("doctor")
    d.add_argument("--bench", nargs="?", const="", default=None, metavar="FILE")
    w = sub.add_parser("worker")
    w.add_argument("--loop", action="store_true")
    w.add_argument("--with-moments", action="store_true")
    w.add_argument("--with-render", action="store_true", help="also render planned queue slots")
    w.add_argument("--retry-failed", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("refs", nargs="*")
    r.add_argument("--force", action="store_true")
    r.add_argument("--retry-failed", action="store_true")
    r.add_argument("--no-moments", action="store_true")
    s = sub.add_parser("scan")
    s.add_argument("paths", nargs="*")
    for name in ("transcribe", "moments"):
        x = sub.add_parser(name)
        x.add_argument("refs", nargs="*")
        x.add_argument("--force", action="store_true")
        x.add_argument("--retry-failed", action="store_true")
    sub.add_parser("status")
    l = sub.add_parser("list")
    l.add_argument("--kind")
    l.add_argument("--teacher")
    l.add_argument("--min-score", type=int, default=0)
    sh = sub.add_parser("show")
    sh.add_argument("ref")
    pv = sub.add_parser("preview")
    pv.add_argument("ids", nargs="+")
    sub.add_parser("report")
    sub.add_parser("gates", help="the gates (python -m gates): check, verify, flows, doctor")
    from . import cli_make
    cli_make.add(sub)
    a = p.parse_args(argv)

    config.DATA.mkdir(parents=True, exist_ok=True)
    try:
        if a.cmd == "setup":
            tools.setup()
            print("\nSetup done. Checking:")
            cmd_doctor(argparse.Namespace(bench=None))
        elif a.cmd == "doctor":
            cmd_doctor(a)
        elif a.cmd == "worker":
            cmd_worker(a)
        elif a.cmd == "run":
            if not a.refs:
                run_scan()
            units = ["transcribe"] + ([] if a.no_moments else ["moments"])
            tally = work(pick(a.refs), units, a.force, a.retry_failed)
            review.rebuild()
            cmd_status()
            sys.exit(1 if tally.get("failed") else 0)
        elif a.cmd == "scan":
            run_scan(a.paths)
        elif a.cmd in ("transcribe", "moments"):
            tally = work(pick(a.refs), [a.cmd], a.force, a.retry_failed)
            if a.cmd == "moments":
                review.rebuild()
            sys.exit(1 if tally.get("failed") else 0)
        elif a.cmd == "status":
            cmd_status()
        elif a.cmd == "list":
            cmd_list(a)
        elif a.cmd == "show":
            cmd_show(a)
        elif a.cmd == "preview":
            cmd_preview(a)
        elif a.cmd == "report":
            review.rebuild()
        elif not cli_make.run(a):
            p.error(f"unknown command {a.cmd}")
    except KeyboardInterrupt:
        log("stopped")
        sys.exit(130)
    except StepError as e:
        log(f"error: {e}")
        sys.exit(1)
