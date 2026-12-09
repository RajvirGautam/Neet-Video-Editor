"""The gate runner: loads a flow, runs every gate on the finished file, writes the report beside it.

The rules (docs/GATES.md, learnt in the PYQ kit's tools/gates.py from videos that shipped wrong):
  * every gate runs, so the report lists every problem at once;
  * a missing target or input FAILS, never a quiet pass;
  * a skip is printed with its reason and counted apart from passes;
  * a required gate that can't run on this machine FAILS ("can't check faces here");
  * the report records the file's SHA-256, and verify() trusts a report only for those exact bytes.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import platform
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "gates"
VERSION = 1
NEVER_WAIVE = {"machine", "integrity", "format", "face", "answer_page", "ai_label", "hook"}
MAX_REPORT = 8000                     # bytes: it travels in the reel's jsonb column


class GateError(Exception):
    """A gate run that can't produce a verdict at all (no such flow, no such file)."""


# ── flows ─────────────────────────────────────────────────────────────────────
def flows() -> list[str]:
    return sorted(p.stem for p in CONFIG.glob("*.json"))


def load_flow(name: str) -> dict:
    f = CONFIG / f"{name}.json"
    if not f.exists():
        raise GateError(f"no gate flow {name!r} (have: {', '.join(flows()) or 'none'})")
    flow = json.loads(f.read_text(encoding="utf-8"))
    for g in flow["gates"]:
        if g.get("waivable") and g["gate"] in NEVER_WAIVE:
            raise GateError(f"{f.name}: the {g['gate']} gate can never be waivable")
    return flow


# ── the run ───────────────────────────────────────────────────────────────────
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _code_version() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10)
        if r.returncode:
            return ""
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no", "--", "gates", "config/gates"],
                               cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        return r.stdout.strip() + ("+" if dirty else "")
    except Exception:                                    # noqa: BLE001
        return ""


def report_path(video: Path) -> Path:
    return video.with_name(video.name + ".gates.json")


class Ctx:
    """What a gate may read: the video, the flow, the facts the maker passed in, and the shared analysis."""

    def __init__(self, video: Path, flow: dict, facts: dict):
        self.video, self.flow, self.facts = video, flow, facts
        self.kind = facts.get("kind") or flow["flow"]
        self.part, self.parts = int(facts.get("part") or 1), int(facts.get("parts") or 1)
        self.last = self.part >= self.parts
        self._cache: dict = {}

    def once(self, key: str, fn):
        """Shared, computed once: the probe and the single decoding pass several gates read."""
        if key not in self._cache:
            try:
                self._cache[key] = (True, fn())
            except Exception as e:                       # noqa: BLE001
                self._cache[key] = (False, e)
        ok, val = self._cache[key]
        if not ok:
            raise val
        return val

    def by_kind(self, table: dict, default=None):
        """A per-kind setting; 'last' means the last part of a multi-part video."""
        if self.last and "last" in table:
            return table["last"]
        return table.get(self.kind, table.get("default", default))


def _result(name: str, label: str, res: str, **kw) -> dict:
    out = {"name": name, "result": res, "label": label}
    out.update({k: v for k, v in kw.items() if v not in (None, "")})
    return out


def run_flow(flow_name: str, video, *, kind: str | None = None, waive: dict | None = None,
             write: bool = True, quiet: bool = False, **facts) -> dict:
    """Runs every gate of the flow on `video`. Returns the report (and writes <video>.gates.json).

    facts: kind, teacher (avatar), presenter (pyq), part/parts, presenter_times [[t, below], ...],
    producer_checks [{name, ok, label, value, need, waived?}], drawn_here (THIS machine drew text that needs
    shaping: pass needs_shaping(*texts); default True)."""
    from . import checks as G
    flow = load_flow(flow_name)
    video = Path(video)
    waive = dict(waive or {})
    facts = {**facts, "kind": kind or facts.get("kind") or flow_name}
    ctx = Ctx(video, flow, facts)
    say = (lambda *_: None) if quiet else print
    say(f"gates · {flow_name} · {facts['kind']}"
        + (f" · part {ctx.part} of {ctx.parts}" if ctx.parts > 1 else "") + f" · {video.name}")
    rows: list[dict] = []
    t0 = time.time()
    for spec in flow["gates"]:
        name = spec["gate"]
        fn = getattr(G, "gate_" + name, None)
        label = G.LABELS.get(name, name)
        if fn is None:
            row = _result(name, label, "fail", why=f"the flow names a gate the engine doesn't have ({name})")
        elif spec.get("kinds") and ctx.kind not in spec["kinds"]:
            row = _result(name, label, "skip", why=spec.get("skip_why") or f"not a gate for {ctx.kind} videos")
        elif not video.exists() and name != "machine":
            row = _result(name, label, "fail", why=f"the video isn't there: {video}")
        else:
            try:
                row = fn(ctx, spec)
                row = {"name": name, "label": label, **row}
            except G.CantCheck as e:                    # a required gate that can't run is a failure
                row = _result(name, label, "fail", why=f"can't check on this machine: {e}", fix=getattr(e, "fix", ""))
            except Exception as e:                       # noqa: BLE001  a broken gate never passes
                row = _result(name, label, "fail", why=f"the gate itself failed: {type(e).__name__}: {e}"[:400])
        if row["result"] == "fail" and name in waive:
            if spec.get("waivable") and str(waive[name]).strip():
                row["result"], row["waived"] = "pass", str(waive[name]).strip()[:300]
            else:
                row["why"] = (row.get("why", "") + " · this gate can't be waived").strip(" ·")
        rows.append(row)
        if not quiet:
            mark = {"pass": "ok  ", "fail": "FAIL", "skip": "SKIP"}[row["result"]]
            detail = row.get("value") or row.get("why") or ""
            if row["result"] == "fail" and row.get("value") and row.get("need"):
                detail = f"{row['value']} (needs {row['need']})"
            if row.get("waived"):
                detail += f"  [waived: {row['waived']}]"
            say(f"  {mark}  {label:<30} {detail}"[:200])
            if row["result"] == "fail" and row.get("why") and row.get("value"):
                say(f"        {row['why']}"[:200])
            if row["result"] == "fail" and row.get("fix"):
                say(f"        fix: {row['fix']}"[:200])
    n = {k: sum(1 for r in rows if r["result"] == k) for k in ("pass", "fail", "skip")}
    info = ctx._cache.get("probe", (False, None))
    dur = info[1].get("duration") if info[0] and isinstance(info[1], dict) else None
    rep = {
        "v": VERSION, "flow": flow_name, "kind": facts["kind"], "ok": n["fail"] == 0,
        "summary": f"{n['pass']} passed · {n['fail']} failed · {n['skip']} skipped",
        "synthetic": any(r["name"] == "ai_label" and r["result"] == "pass" for r in rows),
        "file": {"name": video.name, "sha256": sha256(video) if video.exists() else "",
                 "bytes": video.stat().st_size if video.exists() else 0,
                 "duration": round(dur, 2) if isinstance(dur, (int, float)) else None},
        "facts": {k: facts[k] for k in ("teacher", "presenter", "part", "parts") if facts.get(k) not in (None, "")},
        "at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "machine": platform.node(), "code": _code_version(), "seconds": round(time.time() - t0, 1),
        "gates": rows,
    }
    rep = _fit(rep)
    say(f"  {rep['summary']}" + ("" if rep["ok"] else "  → NOT PASSED"))
    if write and video.exists():
        report_path(video).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


_SHAPED = re.compile(r"[\u0600-\u06FF\u0900-\u0DFF]")     # Arabic/Urdu and the Indic scripts (Devanagari …)


def needs_shaping(*texts) -> bool:
    """True when any of the texts drawn on the video needs complex shaping (raqm): Hindi in Devanagari, Urdu.
    Text in Latin letters (Hinglish) draws right without it, so the machine gate needn't ask for raqm."""
    return any(_SHAPED.search(str(t or "")) for t in texts)


def _fit(rep: dict) -> dict:
    """Keeps the report under MAX_REPORT bytes: long reasons are cut, never whole gates."""
    for cut in (400, 200, 120, 80):
        if len(json.dumps(rep, ensure_ascii=False).encode()) <= MAX_REPORT:
            break
        for r in rep["gates"]:
            for k in ("why", "fix", "value", "need"):
                if isinstance(r.get(k), str) and len(r[k]) > cut:
                    r[k] = r[k][:cut - 1] + "…"
    return rep


def compact(rep: dict) -> dict:
    """The report as it goes to the dashboard (extra.gates): everything but the local-only facts."""
    return {k: v for k, v in rep.items() if k != "seconds"}


# ── trusting a report ─────────────────────────────────────────────────────────
def verify(video, flow_name: str | None = None) -> dict | None:
    """The report beside `video` if it passed AND belongs to these exact bytes (and this flow); else None."""
    video = Path(video)
    rp = report_path(video)
    if not (video.exists() and rp.exists()):
        return None
    try:
        rep = json.loads(rp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not rep.get("ok") or (flow_name and rep.get("flow") != flow_name):
        return None
    f = rep.get("file") or {}
    if f.get("bytes") != video.stat().st_size or f.get("sha256") != sha256(video):
        return None
    return rep


def verify_or_raise(video, flow_name: str) -> dict:
    rep = verify(video, flow_name)
    if rep:
        return rep
    rp = report_path(Path(video))
    if rp.exists():
        try:
            old = json.loads(rp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        if old.get("file", {}).get("sha256") and old.get("ok"):
            raise GateError("the gates report is for an older version of this file: run the gates again")
        bad = [g for g in old.get("gates", []) if g.get("result") == "fail"]
        if bad:
            raise GateError("it failed its gates: " + "; ".join(describe(g) for g in bad))
    raise GateError(f"no gates report for {Path(video).name}: run `python -m gates check` on it")


def describe(g: dict) -> str:
    s = g.get("label") or g.get("name")
    if g.get("value") and g.get("need"):
        s += f" {g['value']} (needs {g['need']})"
    elif g.get("why"):
        s += f": {g['why']}"
    return s


def failures_text(rep: dict) -> str:
    """One plain paragraph for the team: what failed and what to do."""
    bad = [g for g in rep.get("gates", []) if g.get("result") == "fail"]
    if not bad:
        return ""
    parts = []
    for g in bad:
        s = describe(g)
        if g.get("fix"):
            s += f". {g['fix'][0].upper()}{g['fix'][1:]}"
        parts.append(s)
    return "It failed " + ("its gate" if len(bad) == 1 else f"{len(bad)} gates") + ": " + "; ".join(parts) + "."
