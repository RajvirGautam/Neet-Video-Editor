"""python -m studio_pc <command>

    run                      the service (PYQ checking, the archive, the local server); worker.bat runs this
    status                   what's set up, the archive's size, the cloud's use, the last mirror
    mirror                   one mirror pass now
    retention [--dry-run]    keep the cloud at the latest N videos now (--dry-run: say what it would remove)
    restore <reel id>        bring one reel's video back to the dashboard now
    serve                    only the local server (no cloud calls)
    pyq-once                 take the queued PYQ requests now, then stop
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from .common import PcError, can, can_read, lan_url, settings, settings_file


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):                 # Hindi titles on a cp1252 console
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="python -m studio_pc", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("status")
    sub.add_parser("mirror")
    r = sub.add_parser("retention")
    r.add_argument("--dry-run", action="store_true")
    b = sub.add_parser("restore")
    b.add_argument("reel")
    sub.add_parser("serve")
    sub.add_parser("pyq-once")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "run":
            from .worker import run
            return run()
        if a.cmd == "status":
            from . import archive as A
            from .common import call, root
            s = settings()
            out = {"settings": str(settings_file()), "cloud_url": s["cloud_url"] or "(not set)",
                   "pyq": "on" if can("pyq") else "off (no pyq_token)",
                   "storage": "on" if can("storage") else ("read-only mirror (public key; nothing is removed from the cloud)"
                                                            if can_read() else "off (no storage_token)"),
                   "archive": str(root()), "kept": A.stats(max_age=0), "server": lan_url()}
            from .pyq import ready
            out["pyq_ready"] = ready() or "yes"
            if can("storage"):
                try:
                    u = call("storage", {"action": "usage"})
                    out["cloud_files_mb"] = round(int(u.get("bytes") or 0) / 1e6, 1)
                except PcError as e:
                    out["cloud_files_mb"] = f"unknown ({e})"
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if a.cmd == "mirror":
            from .sync import mirror
            print(json.dumps(mirror(), indent=1))
            return 0
        if a.cmd == "retention":
            from .sync import retention
            print(json.dumps(retention(dry_run=a.dry_run), indent=1, ensure_ascii=False))
            return 0
        if a.cmd == "restore":
            from .sync import restore
            print(restore(a.reel, "studio PC (command line)"))
            return 0
        if a.cmd == "serve":
            from .server import serve
            srv = serve()
            print(f"the library is at {lan_url()} (Ctrl+C stops it)")
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                srv.shutdown()
            return 0
        if a.cmd == "pyq-once":
            from .pyq import run_once
            print(f"{run_once()} request(s)")
            return 0
    except PcError as e:
        print(f"studio PC: {e}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
