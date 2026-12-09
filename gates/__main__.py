"""python -m gates <command>   (or: fp gates <command>)

  check  VIDEO --flow marketing|pyq [--kind K] [--teacher ID] [--presenter ID] [--part N --parts M]
         [--checks FILE.json] [--waive name="why" ...] [--json]
         run every gate of the flow; writes VIDEO.gates.json; exit 1 if any gate failed
  verify VIDEO --flow F      exit 0 only if a passing report exists for THIS file's exact bytes
  flows                      every gate of every flow, with its pass mark
  doctor                     can this machine run every gate? (prints FIX lines)
"""
from __future__ import annotations

import argparse
import json
import sys

from . import core


def _waivers(items: list[str]) -> dict:
    out = {}
    for it in items or []:
        if "=" not in it:
            raise SystemExit(f'--waive takes name="why", got {it!r}')
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip().strip('"')
    return out


def cmd_check(a) -> int:
    facts = {"teacher": a.teacher, "presenter": a.presenter, "part": a.part, "parts": a.parts}
    if a.checks:
        data = json.loads(open(a.checks, encoding="utf-8").read())
        facts["producer_checks"] = data.get("final", data) if isinstance(data, dict) else data
    if a.not_drawn_here:
        facts["drawn_here"] = False
    rep = core.run_flow(a.flow, a.video, kind=a.kind, waive=_waivers(a.waive), quiet=a.json,
                        **{k: v for k, v in facts.items() if v not in (None, "")})
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    elif not rep["ok"]:
        print("\n" + core.failures_text(rep))
    return 0 if rep["ok"] else 1


def cmd_verify(a) -> int:
    try:
        rep = core.verify_or_raise(a.video, a.flow)
    except core.GateError as e:
        print(f"NOT VERIFIED: {e}")
        return 1
    print(f"verified: {rep['summary']} ({rep['flow']}, {rep['at']}, sha256 {rep['file']['sha256'][:12]}…)")
    return 0


def cmd_flows(_a) -> int:
    from .checks import LABELS
    for name in core.flows():
        f = core.load_flow(name)
        print(f"\n{name}")
        for g in f["gates"]:
            extra = {k: v for k, v in g.items() if k not in ("gate", "skip_why") and not k.startswith("why")}
            print(f"  {g['gate']:<12} {LABELS.get(g['gate'], ''):<30} {json.dumps(extra, ensure_ascii=False)[:110]}")
    return 0


def cmd_doctor(_a) -> int:
    import os
    import shutil
    import subprocess
    from . import checks, media
    rows = []
    ff, fp = media._tools()
    try:
        out = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30).stdout
        miss = [f for f in ("blackdetect", "freezedetect", "silencedetect", "ebur128") if f not in out]
        rows.append((not miss, f"ffmpeg {ff}", "missing filters: " + ", ".join(miss) if miss else ""))
    except Exception as e:                               # noqa: BLE001
        rows.append((False, "ffmpeg", f"{e}: run setup.bat / ./setup.sh"))
    rows.append((bool(shutil.which(fp) or os.path.exists(fp)), f"ffprobe {fp}", "run setup.bat / ./setup.sh"))
    py = checks.face_python()
    rows.append((bool(py), f"face checker {py or ''}".strip(), checks.FACE_FIX))
    try:
        from PIL import features
        r = features.check("raqm")
        fix = ("Windows: get fribidi-0.dll (FriBiDi, e.g. from MSYS2's mingw-w64-ucrt-x86_64-fribidi package), put it "
               "in a folder on PATH, open a new terminal. macOS: brew install libraqm fribidi")
        rows.append((r, "Hindi shaping in Pillow (raqm) - needed where marketing reels are drawn", "" if r else fix))
    except Exception as e:                               # noqa: BLE001
        rows.append((False, "Pillow", str(e)))
    utf8 = bool(sys.flags.utf8_mode) or os.environ.get("PYTHONUTF8") == "1"
    rows.append((utf8, "Python reads and writes Hindi as UTF-8 (PYTHONUTF8)",
                 "" if utf8 else "Windows: run  setx PYTHONUTF8 1  once, then open a new terminal (recommended)"))
    for name in core.flows():
        try:
            core.load_flow(name)
            rows.append((True, f"flow {name}", ""))
        except Exception as e:                           # noqa: BLE001
            rows.append((False, f"flow {name}", str(e)))
    for good, what, fix in rows:
        print(f"  {'ok ' if good else 'FIX'}  {what}" + (f"\n        {fix}" if not good and fix else ""))
    # UTF-8 is advice, not a blocker: the gates write their own files as UTF-8 explicitly
    return 0 if all(g for g, w, _ in rows if not w.startswith("Python reads")) else 1


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):                   # Hindi labels on a cp1252 console
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(prog="python -m gates", description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("video")
    c.add_argument("--flow", required=True, choices=core.flows())
    c.add_argument("--kind")
    c.add_argument("--teacher")
    c.add_argument("--presenter")
    c.add_argument("--part", type=int)
    c.add_argument("--parts", type=int)
    c.add_argument("--checks", help="the maker's checks as JSON (a list, or avatar checks.json)")
    c.add_argument("--waive", action="append", default=[])
    c.add_argument("--not-drawn-here", action="store_true", help="the text wasn't drawn on this machine (no raqm check)")
    c.add_argument("--json", action="store_true")
    v = sub.add_parser("verify")
    v.add_argument("video")
    v.add_argument("--flow", required=True, choices=core.flows())
    sub.add_parser("flows")
    sub.add_parser("doctor")
    a = ap.parse_args(argv)
    return {"check": cmd_check, "verify": cmd_verify, "flows": cmd_flows, "doctor": cmd_doctor}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
