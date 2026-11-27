"""Step 4 · moments — AI reads the transcript and marks moments of 8–60 s, each with a kind and why.

  * The transcript goes in as numbered lines with times. The model answers with line ids,
    never with timestamps, and the code turns ids into cut times from the word clock, so a
    cut can never land at a time the model made up.
  * Long footage is read in windows (window_s, default 12 min) that overlap (90 s) so a
    moment on a boundary is seen whole by one of them. Overlapping picks are merged.
  * Every pick is checked: line ids inside the window, length inside moment_min_s–moment_max_s,
    score 5+. Anything that fails goes to "rejected" with the reason, so nothing vanishes.
  * Each window's answer is saved under llm/, keyed by the config hash: an interrupted run
    resumes where it stopped, and changing kinds.json or the prompt invalidates old answers.

Writes data/sources/<id>/moments.json.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from .. import catalog, config, llm
from ..util import StepError, log, now_iso, read_json, ts, write_json
from .speech import make_lines

MIN_SCORE = 5


def schema() -> dict:
    kinds = config.kind_names()
    moment = {
        "type": "object",
        "properties": {
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"},
            "kind": {"type": "string", "enum": kinds},
            "also": {"type": "array", "items": {"type": "string", "enum": kinds}},
            "score": {"type": "integer"},
            "hook": {"type": "string"},
            "caption": {"type": "string"},
            "quote": {"type": "string"},
            "reason": {"type": "string"},
            "topic": {"type": "string"},
            "subject": {"type": "string", "enum": ["physics", "chemistry", "biology", "general"]},
            "standalone": {"type": "boolean"},
            "visual_dependency": {"type": "string", "enum": ["none", "some", "high"]},
            "transcript_quality": {"type": "string", "enum": ["good", "rough", "bad"]},
        },
        "required": ["start_line", "end_line", "kind", "also", "score", "hook", "caption", "quote", "reason",
                     "topic", "subject", "standalone", "visual_dependency", "transcript_quality"],
        "additionalProperties": False,
    }
    return {"type": "object",
            "properties": {"window_notes": {"type": "string"}, "moments": {"type": "array", "items": moment}},
            "required": ["window_notes", "moments"], "additionalProperties": False}


def system_prompt() -> str:
    kinds = "\n".join(f"- **{k['name']}**: {k['description']} Signals: {k['signals']}" for k in config.kinds())
    return (config.moments_prompt()
            .replace("{kinds}", kinds)
            .replace("{min_s}", str(config.get("moment_min_s")))
            .replace("{max_s}", str(config.get("moment_max_s"))))


def windows(lines: list[dict], duration: float) -> list[tuple[int, int]]:
    """Line-index ranges [a, b) covering the transcript, window_s long, overlapping."""
    if not lines:
        return []
    size, overlap = float(config.get("window_s")), float(config.get("window_overlap_s"))
    out, start = [], 0.0
    while True:
        end = start + size
        if duration - end < size / 4:                     # don't leave a short tail window
            end = duration + 1
        a = next((l["i"] for l in lines if l["s"] >= start), None)
        b = next((l["i"] for l in lines if l["s"] >= end), len(lines))
        if a is not None and b > a:
            out.append((a, b))
        if end >= duration:
            return out
        start = end - overlap


def user_message(src: dict, tr: dict, lines: list[dict], k: int, n: int) -> str:
    a, b = lines[0], lines[-1]
    head = (f"Source video: {src['name']}\nTeacher: {src.get('teacher') or 'unknown'}\n"
            f"Full length: {ts(tr['duration'], ms=False)}\n"
            f"This stretch: {ts(a['s'], ms=False)} – {ts(b['e'], ms=False)} (part {k + 1} of {n}). "
            f"Use only line ids L{a['i']} to L{b['i']}.\n\nTranscript:\n")
    return head + "\n".join(f"L{l['i']} [{ts(l['s'])}–{ts(l['e'])}] {l['text']}" for l in lines)


def to_moment(raw: dict, src: dict, tr: dict, win: tuple[int, int], k: int) -> tuple[dict | None, str | None]:
    lines = tr["lines"]
    a, b = raw["start_line"], raw["end_line"]
    if not (win[0] <= a <= b < win[1]):
        return None, f"line ids L{a}–L{b} outside this window (L{win[0]}–L{win[1] - 1}) or reversed"
    s0, e0 = lines[a]["s"], lines[b]["e"]
    dur = e0 - s0
    lo, hi = config.get("moment_min_s"), config.get("moment_max_s")
    if dur < lo:
        return None, f"{dur:.1f} s is shorter than {lo} s"
    if dur > hi:
        return None, f"{dur:.1f} s is longer than {hi} s"
    if raw["score"] < MIN_SCORE:
        return None, f"score {raw['score']} below {MIN_SCORE}"
    prev_e = lines[a - 1]["e"] if a > 0 else 0.0
    next_s = lines[b + 1]["s"] if b + 1 < len(lines) else tr["duration"]
    s = round(max(prev_e, s0 - 0.25, 0.0), 2)              # a breath of lead-in, never into the line before
    e = round(min(next_s - 0.05, e0 + 0.5, tr["duration"]), 2)
    m = {
        "id": f"{src['id']}-{int(round(s * 10)):06d}",
        "source_id": src["id"], "source_name": src["name"], "teacher": src.get("teacher"),
        "s": s, "e": e, "duration": round(e - s, 2), "at": ts(s, ms=False),
        "start_line": a, "end_line": b,
        **{key: raw[key] for key in ("kind", "also", "score", "hook", "caption", "quote", "reason", "topic",
                                     "subject", "standalone", "visual_dependency", "transcript_quality")},
        "text": " ".join(l["text"] for l in lines[a: b + 1]),
        "window": k, "status": "picked",
    }
    m["also"] = [x for x in m["also"] if x != m["kind"]]
    return m, None


def merge(moments: list[dict]) -> tuple[list[dict], list[dict]]:
    """Overlapping picks from overlapping windows: keep the stronger one."""
    kept, dropped = [], []
    for m in sorted(moments, key=lambda m: -m["score"]):
        clash = next((x for x in kept if min(x["e"], m["e"]) - max(x["s"], m["s"])
                      > 0.5 * min(x["duration"], m["duration"])), None)
        if clash:
            dropped.append({**m, "status": "rejected", "problem": f"overlaps {clash['id']}, which scored higher"})
        else:
            kept.append(m)
    return sorted(kept, key=lambda m: m["s"]), dropped


def run_moments(src: dict, force: bool = False) -> dict:
    sid = src["id"]
    d = config.source_dir(sid)
    out = d / "moments.json"
    h = config.moments_config_hash()
    prev = read_json(out)
    if prev and prev.get("config_hash") == h and not force:
        log(f"moments {sid}: up to date ({len(prev['moments'])} moments)")
        return prev
    tr = read_json(d / "transcript.json")
    if not tr:
        raise StepError(f"no transcript yet for {sid}; run the speech step first")
    # Lines are the cut points the picker can choose from. Rebuild them from the word clock with the
    # current line settings, so older transcripts get finer lines without being transcribed again.
    lines = make_lines(tr["words"])
    if [(l["s"], l["e"]) for l in lines] != [(l["s"], l["e"]) for l in tr["lines"]]:
        tr["lines"] = lines
        tr["line_settings"] = {"gap_s": config.get("line_gap_s"), "max_s": config.get("line_max_s")}
        write_json(d / "transcript.json", tr)
        (d / "transcript.txt").write_text(
            f"# {tr['name']}  ({sid})  teacher: {tr.get('teacher')}  {ts(tr['duration'])}  speech: {tr['speech']}\n\n"
            + "\n".join(f"L{l['i']:<5} [{ts(l['s'])} – {ts(l['e'])}]  {l['text']}" for l in lines) + "\n",
            encoding="utf-8")

    result = {"source_id": sid, "name": src["name"], "teacher": src.get("teacher"), "config_hash": h,
              "created": now_iso(), "backend": config.get("llm_backend"), "model": config.get("llm_model"),
              "speech": tr["speech"], "windows": [], "moments": [], "rejected": []}
    if tr["speech"] == "none":
        result["note"] = "no usable speech in this video; nothing for the transcript to pick from"
        write_json(out, result)
        catalog.mark_step(sid, "moments", ok=True, moments=0, note=result["note"], config_hash=h)
        log(f"moments {sid}: no usable speech, skipped")
        return result

    wins = windows(tr["lines"], tr["duration"])
    sysp, sch = system_prompt(), schema()
    (d / "llm").mkdir(exist_ok=True)
    log(f"moments {sid}: {len(wins)} window(s) → {config.get('llm_backend')} / {config.get('llm_model')}")

    def one(k: int) -> dict:
        a, b = wins[k]
        cache = d / "llm" / f"moments_w{k:02d}.json"
        c = read_json(cache)
        if c and c.get("config_hash") == h and c.get("lines") == [a, b] and not force:
            return c
        user = user_message(src, tr, tr["lines"][a:b], k, len(wins))
        data, meta = llm.complete_json(sysp, user, sch)
        rec = {"config_hash": h, "lines": [a, b], "meta": meta, "answer": data, "user_message": user}
        write_json(cache, rec)
        log(f"moments {sid}: window {k + 1}/{len(wins)} → {len(data['moments'])} picks"
            + (f" (${meta['cost_usd']:.3f})" if meta.get("cost_usd") else ""))
        return rec

    with ThreadPoolExecutor(max_workers=max(1, int(config.get("llm_parallel")))) as pool:
        recs = list(pool.map(one, range(len(wins))))

    picked = []
    for k, rec in enumerate(recs):
        a, b = wins[k]
        result["windows"].append({"k": k, "lines": [a, b], "s": tr["lines"][a]["s"], "e": tr["lines"][b - 1]["e"],
                                  "notes": rec["answer"]["window_notes"], **rec["meta"]})
        for raw in rec["answer"]["moments"]:
            m, problem = to_moment(raw, src, tr, wins[k], k)
            if m:
                picked.append(m)
            else:
                result["rejected"].append({**raw, "window": k, "status": "rejected", "problem": problem})
    result["moments"], dup = merge(picked)
    result["rejected"] += dup
    write_json(out, result)
    by_kind = {}
    for m in result["moments"]:
        by_kind[m["kind"]] = by_kind.get(m["kind"], 0) + 1
    catalog.mark_step(sid, "moments", ok=True, moments=len(result["moments"]), rejected=len(result["rejected"]),
                      by_kind=by_kind, config_hash=h)
    log(f"moments {sid}: {len(result['moments'])} kept, {len(result['rejected'])} rejected  {json.dumps(by_kind)}")
    return result
