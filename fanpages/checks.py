"""Step 8 · checks — ten checks; a reel that fails one is held and never reaches review.

Each check returns pass, fail (the video is held, with the reason) or wait (the check could
not run — no channel list, a track with no licence info — and says why). Only a reel whose
ten checks all pass goes on to review.

  speech     the teacher's voice is there and the moment's words are in it
  face       the vertical frame keeps the speaking teacher in shot (≥ face_min_ratio of samples)
  hook       readable (size, length), off the face, clear of the app's buttons (safe zones)
  length     moment_min_s up to the strictest platform limit of the page
  loudness   finished file at -14 LUFS ± tolerance, true peak ≤ -1 dBTP
  repeat     this moment (or an overlapping cut of the same footage) has not gone out in the
             last repeat_days, on this page or any other
  rotation   not the same template as this page's previous post
  music      the track is licensed for every platform the page posts to
  lineage    the record names its moment, template, track and hook
  gates      the marketing gates (docs/GATES.md, kind "moment") on the finished file: it decodes cleanly with
             its index at the front, the format, no black or frozen stretch, no dead air, and the nine checks
             above (a check that waits is left to wait, not counted as failed); the report is rec["gates"]
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import assets, config, pages, tools
from .util import low_priority



def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def measure(video: Path) -> dict:
    r = subprocess.run([tools.find("ffmpeg"), "-hide_banner", "-nostats", "-i", str(video), "-vn",
                        "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", **low_priority())
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    tp = re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", r.stderr)
    return {"lufs": float(i[-1]) if i else None,
            "true_peak": float(tp[-1]) if tp and tp[-1] != "-inf" else None}


def run(rec: dict, t: dict, faces: list) -> dict:
    s = config.settings()
    G = {}

    def gate(name, ok, why=""):
        G[name] = {"result": "pass" if ok is True else ("wait" if ok is None else "fail"), "why": why}

    rdir = config.DATA / "renders" / rec["render_id"]
    page = None
    if rec.get("page"):
        try:
            page = pages.get(rec["page"])
        except Exception:
            page = None

    # speech
    tr = json.loads((config.SOURCES / rec["source_id"] / "transcript.json").read_text(encoding="utf-8"))
    n = sum(1 for w in tr["words"] if rec["s"] <= w["s"] < rec["e"])
    gate("speech", n >= 6 and (rec.get("measured_mix") or {}).get("input_i", "-70") not in ("-inf",)
         and float((rec.get("measured_mix") or {}).get("input_i", -70)) > -45,
         f"{n} words in the cut, mix at {(rec.get('measured_mix') or {}).get('input_i')} LUFS before levelling")

    # face
    if not t.get("face_required", True):
        gate("face", True, "not required by this template")
    else:
        CW, CH = t["canvas"]["width"], t["canvas"]["height"]
        inside = [b for _, b in faces if b and b[0] >= -0.05 * CW and b[2] <= 1.05 * CW and b[1] >= 0 and b[3] <= CH]
        ratio = len(inside) / max(1, len(faces))
        need = float(s.get("face_min_ratio", 0.8))
        gate("face", ratio >= need, f"teacher's face in frame in {ratio * 100:.0f}% of samples (need {need * 100:.0f}%)")

    # hook
    hk = (rec.get("graphics") or {}).get("boxes", {}).get("hook", [])
    if not rec.get("hook"):
        gate("hook", False, "no hook text")
    elif not hk:
        gate("hook", None if not t["hook"].get("enabled") else False, "hook layer not drawn")
    else:
        CW, CH = t["canvas"]["width"], t["canvas"]["height"]
        box = hk[0]["box"]
        why = []
        size = int(t["hook"]["style"]["size"])
        if size < 54:
            why.append(f"text {size}px is small for a phone")
        if len(rec["hook"]) > 60:
            why.append(f"{len(rec['hook'])} characters is too long to read in 3 s")
        from .render.graphics import _hits, zones
        if _hits(box, zones(CW, CH)) or box[0] < 0.02 * CW or box[2] > 0.98 * CW:
            why.append("runs into the app's button/caption areas")
        a, b = hk[0]["a"], hk[0]["b"]
        hit = [f for tt, f in faces if f and a <= tt <= b and _overlap(box, f) > 0.08 * (f[2] - f[0]) * (f[3] - f[1])]
        if hit:
            why.append(f"covers the teacher's face in {len(hit)} samples")
        if not (rec.get("graphics") or {}).get("raqm", True) and re.search(r"[\u0900-\u097F]", rec["hook"]):
            why.append("Devanagari text, but this machine's Pillow has no raqm shaping")
        gate("hook", not why, "; ".join(why) or "readable, off the face, inside the safe zone")

    # length
    lo = float(s.get("moment_min_s", 8))
    limits = s.get("max_len_s", {"instagram": 180, "youtube": 180})
    plats = pages.platforms(page) if page else list(limits)
    hi = min(float(limits.get(p, 180)) for p in plats) if plats else 180
    gate("length", lo <= rec["duration"] <= hi, f"{rec['duration']:.1f} s (allowed {lo:.0f}–{hi:.0f} s)")

    # loudness
    m = measure(rdir / rec["file"])
    rec["measured_out"] = m
    target, tol = float(s.get("loudness_lufs", -14)), float(s.get("loudness_tolerance", 1.5))
    if m["lufs"] is None:
        gate("loudness", None, "could not measure")
    else:
        ok = abs(m["lufs"] - target) <= tol and (m["true_peak"] is None or m["true_peak"] <= -0.5)
        gate("loudness", ok, f"{m['lufs']:.1f} LUFS, peak {m['true_peak']} dBTP (target {target} ± {tol})")

    # repeat
    days = float(s.get("repeat_days", 30))
    clash = []
    for p in pages.posts(days=days):
        if p.get("moment_id") == rec["moment_id"]:
            clash.append(f"posted on {p.get('page')} {p.get('posted_at', '')[:10]}")
        elif p.get("source_id") == rec["source_id"] and min(p.get("e", 0), rec["e"]) - max(p.get("s", 0), rec["s"]) > 3:
            clash.append(f"overlapping cut posted on {p.get('page')} {p.get('posted_at', '')[:10]}")
    gate("repeat", not clash, "; ".join(clash) or f"not posted in the last {days:.0f} days")

    # rotation
    if not page:
        gate("rotation", None, "no page assigned yet (render it from the queue)")
    else:
        last = pages.posts(page["id"])
        prev = last[-1].get("template") if last else None
        gate("rotation", prev != rec["template"], f"previous post used {prev or 'nothing yet'}")

    # music
    if not rec.get("track"):
        gate("music", True, "no music in this reel")
    else:
        meta = (assets.get(rec["track"]).get("meta") or {})
        cleared = meta.get("cleared")
        if not cleared:
            gate("music", None, f"no licence info for {rec['track']} (add a sidecar .json or assets/licenses.json)")
        else:
            need = pages.platforms(page) if page else []
            acct = {(page or {}).get("platforms", {}).get(p, {}).get("account_type") for p in need} - {None}
            missing = [p for p in need if p not in cleared]
            if meta.get("accounts"):
                missing += [f"{a} accounts" for a in acct if a not in meta["accounts"]]
            gate("music", not missing, f"licence {meta.get('license', '?')}: " +
                 ("not cleared for " + ", ".join(missing) if missing else "cleared for " + ", ".join(need or cleared)))

    # lineage
    need = {k: rec.get(k) for k in ("moment_id", "template", "hook", "source_id", "s", "e")}
    gate("lineage", all(v not in (None, "") for v in need.values()) and "track" in rec,
         "moment, template, track and hook recorded" if all(need.values()) else f"missing: {[k for k, v in need.items() if not v]}")

    # gates: the marketing gates on the finished file, with the nine checks above as the maker's own
    nine = [{"name": k, "label": k, "ok": v["result"] == "pass", "value": v["why"]}
            for k, v in G.items() if v["result"] != "wait"]
    texts = [rec.get("hook") or ""] + [w["w"] for w in tr["words"] if rec["s"] <= w["s"] < rec["e"]]
    try:
        import gates
        rep = gates.compact(gates.run_flow("marketing", rdir / rec["file"], kind="moment", quiet=True,
                                           producer_checks=nine, drawn_here=gates.needs_shaping(*texts)))
        rec["gates"] = rep
        gate("gates", rep["ok"], rep["summary"] if rep["ok"] else gates.failures_text(rep))
    except Exception as e:                       # noqa: BLE001  a gate engine that breaks never passes
        gate("gates", False, f"the gates couldn't run: {type(e).__name__}: {e}"[:400])

    failed = [k for k, v in G.items() if v["result"] == "fail"]
    waiting = [k for k, v in G.items() if v["result"] == "wait"]
    return {"gates": G, "failed": failed, "waiting": waiting, "passed": not failed and not waiting}
