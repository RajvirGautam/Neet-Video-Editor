"""Reels from the sorted footage: planned on the music, rendered with `fanpages.montage`, reviewed
and passed for upload on the studio page (`fp studio`).

**The plan.** A reel is a list of roles, each a whole number of beats:

    fan edit   teaser · build · build · DROP (the teacher's best close-up) · teacher / crowd cuts
               on every 2 beats · a closing close-up (slow push) · aura outro
    mahol      build · build · build · DROP (the biggest crowd moment) · teachers / crowd · aura

- **The drop shot** gets a zoom punch, a white flash, a light leak, a riser that peaks on the cut
  and a boom. The music starts so its drop lands on that cut (`fanpages.music.window`).
- **Teacher shots** come from a face timeline per clip (data/library/timeline/): faculty only,
  every half second, from the proxy, with face size and position. The biggest, longest
  close-ups win; a horizontal clip is cropped around the face.
- **Crowd, build and aura shots** come from Claude's labels (shot types, best moments, scores).
- **No clip twice in a reel, and clips no other reel has used go first** (a drop shot is reused
  only when no fresh close-up is left), so a batch doesn't repeat itself.

**The store.** data/reels/<id>/reel.json holds what the studio page edits: status, the on-screen
text, title, caption, hashtags, page, music, the history; plan.json is the montage plan. Video
and thumbnail come from data/montage/<id>/.

Statuses: planned → rendering → review → approved (passed for upload) → posted;
or changes (with a note), rejected, failed.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np

from . import config, library, montage, music, tools
from .util import StepError, log, low_priority, now_iso, read_json, write_json

REELS = config.DATA / "reels"
TL = library.LIB / "timeline"
PROMPT = config.CONFIG / "prompts" / "reel_text.md"
KINDS = {"fan_edit": "Teacher fan edit", "mahol": "Event mahol montage"}
STATUSES = ["planned", "rendering", "review", "changes", "approved", "posted", "rejected", "failed"]

BUILD = {"venue_exterior", "venue_interior_wide", "led_wall_branding", "stage_wide", "crowd_wide", "night_lights",
         "kota_city", "drone", "posters_banners", "welcome", "front_row_guests"}
CROWD = {"audience_close_reaction", "crowd_peak", "crowd_dancing", "crowd_at_barricade", "phones_up", "chant",
         "standing_ovation", "crowd_medium", "selfie_moment", "gift_or_fan_art", "barricade_line"}
PEAK = {"crowd_peak", "phones_up", "standing_ovation", "chant", "crowd_dancing", "teacher_entry"}
AURA = {"phone_lights", "night_lights", "crowd_wide", "stage_wide", "standing_ovation", "phones_up"}
CLOSE = {"teacher_close", "teacher_reaction", "selfie_moment", "felicitation", "teacher_entry"}
TEASE = {"teacher_entry", "teacher_in_crowd", "barricade_line", "backstage", "teacher_medium", "welcome"}

STUDENT_FOCUS = {"gift_or_fan_art", "audience_close_reaction"}   # at most one per reel: never single out a student
FACULTY_BANNER = re.compile(r"top facult|faculty (banner|poster|standee|photos)", re.I)  # the printed faculty banner
ONE_STUDENT = re.compile(r"^(an? |the )?(student|girl|boy|fan)\b", re.I)          # a label whose subject is one student
KIT_FX = {"riser": "{neet_assets}/SFX/Riser.wav", "boom": "{neet_assets}/SFX/Boom 1.mp3",
          "leak_open": "{editing_pack}/LIGHT LEAKS/_3.mov", "leak_drop": "{editing_pack}/LIGHT LEAKS/_14.mov"}


# ── the footage ──────────────────────────────────────────────────────────────
BLOCKED = REELS / "_drive_refused.json"


def blocked() -> set[str]:
    """Clips Drive refused to serve (download quota) in the last 24 hours: left out of plans.
    Drive's quota can cover a whole shared folder: once 3 clips of one Drive link are refused
    within 12 hours, every clip of that link sits out too."""
    import datetime as dt
    data = read_json(BLOCKED, {}) or {}
    now = dt.datetime.now(dt.timezone.utc)
    out = {k for k, v in data.items() if v >= (now - dt.timedelta(hours=24)).isoformat()}
    recent = {k for k, v in data.items() if v >= (now - dt.timedelta(hours=12)).isoformat()}
    inv = (read_json(library.INVENTORY, {}) or {}).get("clips", [])
    link_of = {c["id"]: c["link"] for c in inv}
    for link, n in Counter(link_of.get(k) for k in recent).items():
        if link and n >= 3:
            out |= {c["id"] for c in inv if c["link"] == link}
    return out


def blocked_links() -> list[str]:
    inv = (read_json(library.INVENTORY, {}) or {}).get("clips", [])
    b = blocked()
    return sorted({c["link"] for c in inv if c["id"] in b and c["kind"] == "video"} - {
        c["link"] for c in inv if c["id"] not in b and c["kind"] == "video" and "duplicate_of" not in c})


def block(cid: str) -> None:
    import datetime as dt
    data = read_json(BLOCKED, {}) or {}
    data[cid] = dt.datetime.now(dt.timezone.utc).isoformat()
    write_json(BLOCKED, data)


def records(with_blocked: bool = False) -> dict[str, dict]:
    """Sorted, labelled, usable clips by id (minus clips Drive is refusing right now, unless
    `with_blocked`: checks that only read the local proxies want those too)."""
    out = {}
    skip = set() if with_blocked else blocked()
    for p in (library.LIB / "clips").glob("*.json"):
        r = read_json(p, {}) or {}
        lab = r.get("label") or {}
        if library.done(r) and lab and lab.get("usable", True) and lab.get("quality") != "bad" and r.get("id") not in skip:
            out[r["id"]] = r
    return out


def people_with_clips() -> list[dict]:
    """Faculty who appear in the footage, with how many clips each."""
    c, names = Counter(), {}
    for r in records().values():
        for pid, v in ((r.get("look") or {}).get("people") or {}).items():
            if v["seconds"] >= 2 or v["best"] >= 0.55:
                c[pid] += 1
                names[pid] = v["name"]
    roles = {p["id"]: p.get("role", "") for p in (read_json(config.CONFIG / "people.json", {}) or {}).get("people", [])}
    return [{"id": pid, "name": names[pid], "clips": n, "role": roles.get(pid, "")} for pid, n in c.most_common()]


def _pid(name: str) -> str:
    want = name.strip().lower()
    for p in people_with_clips():
        if p["name"].lower() == want or p["id"].lower() == want or want in p["name"].lower():
            return p["id"]
    raise StepError(f"nobody called {name!r} in the footage (see the studio's New reel list)")


def timeline(r: dict, eyes=None) -> list[list]:
    """[t, pid, name, face height / frame height, centre x, centre y, match] for every faculty face
    the proxy shows, every half second. Cached; other faces are never stored."""
    f = TL / f"{r['id']}.json"
    if f.exists():
        return (read_json(f, {}) or {}).get("hits", [])
    eyes = eyes or library.Eyes()
    prox = library.LIB / r["proxy"]
    w, h = r["probe"].get("display") or (library.probe(prox)["width"], library.probe(prox)["height"])
    cmd = [tools.find("ffmpeg"), "-v", "error", "-i", str(prox), "-an", "-vf", f"fps=2,scale={w}:{h}",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **low_priority())
    hits, k, size = [], 0, w * h * 3
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            img = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            t = round(k * 0.5, 2)
            for fc in sorted(eyes.detect(img), key=lambda fc: -fc[2] * fc[3])[:8]:
                if fc[3] < max(28, 0.03 * h):
                    continue
                m = eyes.who(img, fc)
                if m:
                    hits.append([t, m[0], m[1], round(float(fc[3]) / h, 3), round(float(fc[0] + fc[2] / 2) / w, 3),
                                 round(float(fc[1] + fc[3] / 2) / h, 3), round(float(m[2]), 3)])
            k += 1
    finally:
        p.stdout.close()
        p.wait()
    write_json(f, {"step": 0.5, "frame": [w, h], "hits": hits})
    return hits


def _posters(hits: list[list]) -> set[tuple]:
    """The hits (see _hkey) that are faces printed on a banner or poster, not people. Two teachers'
    faces that keep the same distance from each other (to within ~0.8% of the frame) for 2 s or
    more while the camera moves are on one flat sheet: the "Top faculties" banner behind the
    selfie spot is the common case. Real people beside each other drift apart."""
    best: dict[tuple, list] = {}
    for h in hits:                                     # the best match per person per moment
        k = (h[0], h[1])
        if k not in best or h[6] > best[k][6]:
            best[k] = h
    by_pid: dict[str, dict] = {}
    for (t, pid), h in best.items():
        by_pid.setdefault(pid, {})[t] = h
    out: set[tuple] = set()
    pids = sorted(by_pid)
    for i, a in enumerate(pids):
        for b in pids[i + 1:]:
            ts = sorted(set(by_pid[a]) & set(by_pid[b]))
            if len(ts) < 4 or ts[-1] - ts[0] < 2.0:
                continue
            dx = [by_pid[a][t][4] - by_pid[b][t][4] for t in ts]
            dy = [by_pid[a][t][5] - by_pid[b][t][5] for t in ts]
            moving = max(np.std([by_pid[a][t][4] for t in ts]), np.std([by_pid[a][t][5] for t in ts])) > 0.01
            if moving and np.std(dx) < 0.008 and np.std(dy) < 0.008:
                out |= {_hkey(by_pid[a][t]) for t in ts} | {_hkey(by_pid[b][t]) for t in ts}
    return out


def _hkey(h: list) -> tuple:
    return (h[0], h[1], round(h[4], 4), round(h[5], 4))


def _runs(hits: list[list], pid: str) -> list[dict]:
    """Stretches where one person is on screen (gaps up to 1 s bridged); faces on posters don't count."""
    fake = _posters(hits)
    pts = sorted((x for x in hits if x[1] == pid and _hkey(x) not in fake), key=lambda x: x[0])
    out, cur = [], []
    for x in pts:
        if cur and x[0] - cur[-1][0] > 1.0:
            out.append(cur)
            cur = []
        cur.append(x)
    if cur:
        out.append(cur)
    res = []
    for run in out:
        peak = max(run, key=lambda x: x[3])
        res.append({"a": max(0.0, run[0][0] - 0.25), "b": run[-1][0] + 0.25, "peak_t": peak[0], "size": peak[3],
                    "cx": peak[4], "match": round(float(np.mean([x[6] for x in run])), 3), "n": len(run)})
    return res


def scan_all() -> int:
    """Face timelines for every clip with faculty in it (planning is instant afterwards)."""
    eyes, n = library.Eyes(), 0
    for r in records().values():
        if (r.get("look") or {}).get("people") and not (TL / f"{r['id']}.json").exists():
            timeline(r, eyes)
            n += 1
    return n


# ── candidate shots ──────────────────────────────────────────────────────────
def _shot(r: dict, role: str, score: float, start_hint: float, note: str, who: str | None = None,
          focus_x: float = 0.5, center: float | None = None) -> dict:
    m = re.search(r"(\d{3,5})\.\w+$", r.get("path", ""))
    return {"clip_id": r["id"], "role": role, "score": round(score, 2), "start_hint": start_hint, "center": center,
            "rec": (r.get("link"), int(m.group(1)) if m else None),
            "dur_clip": r["probe"]["duration"], "note": note[:90], "who": who,
            "focus_x": focus_x if r["probe"].get("orientation") == "horizontal" else 0.5}


def _first_names() -> dict[str, str]:
    """pid → first name as the labels write it (Prince, Anushka, Ritesh…)."""
    return {p["id"]: p["name"].split()[0] for p in people_with_clips()}


def someone_else(summary: str, pid: str, names: dict[str, str]) -> bool:
    """The label is about another teacher: it names one of them and not this one (a face on a
    poster behind them is what the face match found)."""
    said = {n for n in names.values() if re.search(rf"\b{re.escape(n)}\b", summary or "")}
    return bool(said) and names.get(pid) not in said


def person_shots(pid: str, recs: dict[str, dict], used: Counter, eyes=None) -> list[dict]:
    out = []
    names = _first_names()
    not_them = face_fixes().get(pid, set())
    for r in recs.values():
        if pid not in ((r.get("look") or {}).get("people") or {}) or r["id"] in not_them:
            continue
        lab = r["label"]
        summ = lab.get("summary", "")
        if someone_else(summ, pid, names) or (FACULTY_BANNER.search(summ) and not re.search(rf"\b{re.escape(names.get(pid, '~'))}\b", summ)):
            continue                                      # another teacher's moment, or the faculty banner's photo of this one
        name = r["look"]["people"][pid]["name"]
        types = set(lab.get("shot_types", []))
        for run in _runs(timeline(r, eyes), pid):
            length = run["b"] - run["a"]
            if length < 0.9:
                continue
            score = (6 * min(1.0, run["size"] / 0.25) + 1.5 * min(1.0, length / 3) + 0.25 * lab.get("hero_score", 0)
                     + (1 if lab.get("quality") == "good" else 0) + (0.8 if types & CLOSE else 0)
                     + 2 * max(0.0, run["match"] - 0.45) - 2.5 * used[r["id"]])
            s = _shot(r, "teacher", score, run["a"], f"{name}: {lab.get('summary', '')}", name, run["cx"],
                      center=run["peak_t"])
            s.update({"size": run["size"], "run": [run["a"], run["b"]], "tease": bool(types & TEASE)})
            out.append(s)
    return sorted(out, key=lambda s: -s["score"])


def label_shots(role: str, recs: dict[str, dict], used: Counter, person: str | None = None) -> list[dict]:
    """Shots for a role from the labels. In a teacher's fan edit (person given), shots that are
    another teacher's moment are left out: crowd, peak and outro shots where another teacher is on
    screen longer, and build-ups with another teacher but not this one."""
    want = {"build": BUILD, "crowd": CROWD, "peak": PEAK, "aura": AURA}[role]
    names = _first_names() if person else {}
    out = []
    for r in recs.values():
        lab = r["label"]
        types = set(lab.get("shot_types", []))
        hit = types & want
        if not hit:
            continue
        on_screen = ((r.get("look") or {}).get("people") or {})
        if person:                                         # another teacher's moment, not this one's
            if someone_else(lab.get("summary", ""), person, names):
                continue
            mine = (on_screen.get(person) or {}).get("seconds", 0)
            others = [v["seconds"] for pid, v in on_screen.items() if pid != person and (v["seconds"] >= 2 or v["best"] >= 0.55)]
            absent_but_others = person not in on_screen and (lab.get("faculty_on_screen") or others)
            if role in ("crowd", "peak", "aura") and (absent_but_others or any(o > mine for o in others)):
                continue
            if role == "build" and absent_but_others:
                continue
        score = (0.6 * lab.get("filler_score", 0) + 0.4 * lab.get("hero_score", 0) + 0.7 * len(hit)
                 + (1 if lab.get("quality") == "good" else 0) - 2.5 * used[r["id"]])
        if role == "aura" and "outro_aura" in lab.get("reel_fit", []):
            score += 2
        if role in ("build",) and "establishing" in lab.get("reel_fit", []):
            score += 1.5
        if role in ("crowd", "peak") and "reaction_cutaway" in lab.get("reel_fit", []):
            score += 1
        if person and person in on_screen and role in ("crowd", "peak"):
            score += 1.5                                  # the crowd reacting to this teacher
        moments = lab.get("best_moments") or [{"from": 0, "to": min(6, r["probe"]["duration"]), "why": lab.get("summary", "")}]
        for i, m in enumerate(moments[:2]):
            out.append(_shot(r, role, score - 0.8 * i, float(m.get("from", 0)), m.get("why") or lab.get("summary", "")))
    return sorted(out, key=lambda s: -s["score"])


# ── the plan ─────────────────────────────────────────────────────────────────
def structure(kind: str, period: float) -> list[tuple]:
    """[(role, beats, effects)] for a reel at this tempo; the drop is the first "hero"/"peak_drop"."""
    bpm = 60 / period
    n_build = 3 if bpm >= 140 else 2
    hero = 8 if bpm >= 125 else 4
    drop_fx = {"punch": True, "flash": 0.35}
    if kind == "fan_edit":
        return ([("tease", 4, {})] + [("build", 4, {})] * (n_build - 1) + [("hero", hero, drop_fx)] +
                [("teacher", 2, {}), ("crowd", 2, {}), ("teacher", 2, {}), ("crowd", 2, {}),
                 ("teacher", 4, {"punch": 0.07}), ("crowd", 2, {}), ("teacher", 2, {}), ("crowd", 2, {})] +
                [("teacher_end", 4, {"push": True}), ("aura", 8 if bpm >= 125 else 4, {})])
    return ([("build", 4, {})] * (n_build + 1) + [("peak_drop", hero, drop_fx)] +
            [("any_teacher", 2, {}), ("crowd", 2, {}), ("any_teacher", 2, {}), ("crowd", 2, {}),
             ("peak", 4, {"punch": 0.07}), ("any_teacher", 2, {}), ("crowd", 2, {}), ("any_teacher", 2, {})] +
            [("aura", 8 if bpm >= 125 else 4, {"push": True})])


def _place(shot: dict, dur: float) -> float | None:
    """Where the cut starts inside its clip, or None if the clip is too short."""
    if shot["dur_clip"] < dur + 0.15:
        return None
    if shot.get("center") is not None:
        st = shot["center"] - 0.4 * dur
        if shot.get("run"):                               # keep the face on screen as long as possible
            st = min(st, shot["run"][0]) if shot["run"][1] - shot["run"][0] >= dur else st
            st = max(st, shot["run"][0] - 0.2)
    else:
        st = shot["start_hint"]
    return round(min(max(0.0, st), shot["dur_clip"] - dur - 0.1), 2)


def _usage(skip: str | None = None) -> Counter:
    c = Counter()
    for rf in REELS.glob("*/reel.json"):
        rl = read_json(rf, {}) or {}
        if rl.get("id") == skip or rl.get("status") == "rejected":
            continue
        for cl in (read_json(rf.parent / "plan.json", {}) or {}).get("clips", []):
            if cl.get("clip_id"):
                c[cl["clip_id"]] += 1
    return c


def choose_track(kind: str, avoid: Counter | None = None) -> dict:
    """The most hype track with a usable drop, least used by other reels first."""
    tr = [t for t in music.tracks() if t["drops"] and t["hype"] >= 6.5]
    if not tr:
        tr = music.tracks()
    if not tr:
        raise StepError("no music tracks found (see `fp music`)")
    avoid = avoid or Counter()
    return sorted(tr, key=lambda t: (avoid[t["file"]], -t["hype"]))[0]


def _peak_time(file: str) -> float:
    """When a sound effect is loudest (a riser's top, a boom's hit), in seconds."""
    x = music._decode(montage._resolve(file, config.REPO))
    hop = music.SR // 50
    n = len(x) // hop
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    return float(np.argmax(rms) * hop / music.SR)


def plan(kind: str, person: str | None = None, track: str | None = None, seed: int | None = None,
         reel_id: str | None = None, avoid_clips: set[str] | None = None) -> tuple[dict, dict]:
    """(montage plan, facts about it) for one reel."""
    if kind not in KINDS:
        raise StepError(f"unknown kind {kind!r}; one of {', '.join(KINDS)}")
    if kind == "fan_edit" and not person:
        raise StepError("a fan edit needs a person")
    rng = random.Random(seed)
    recs = records()
    used = _usage(reel_id)
    for cid in avoid_clips or ():
        used[cid] += 3
    tracks_used = Counter((read_json(f, {}) or {}).get("track", {}).get("file") for f in REELS.glob("*/reel.json"))
    tr = music.find(track) if track else choose_track(kind, tracks_used)
    seq = structure(kind, tr["period"])
    drop_i = next(i for i, s in enumerate(seq) if s[0] in ("hero", "peak_drop"))
    intro_beats = sum(b for _, b, _ in seq[:drop_i])
    win = music.window(music.analyse(tr["file"]), intro_beats, sum(b for _, b, _ in seq[drop_i:]))
    period = win["period"]
    pid = _pid(person) if person else None
    eyes = library.Eyes()

    pools: dict[str, list[dict]] = {}
    if pid:
        pools["teacher"] = person_shots(pid, recs, used, eyes)
        if len(pools["teacher"]) < 4:
            raise StepError(f"{person} has only {len(pools['teacher'])} usable close shots; not enough for a fan edit")
    if kind == "mahol" or any(r == "any_teacher" for r, _, _ in seq):
        anyt = []
        for p in people_with_clips()[:9]:
            if p["role"] in ("topper", "student", "mentor"):   # mentors look like students to face matching
                continue
            anyt += person_shots(p["id"], recs, used, eyes)[:6]
        pools["any_teacher"] = sorted(anyt, key=lambda s: -s["score"])
    for role in ("build", "crowd", "peak", "aura"):
        pools[role] = label_shots(role, recs, used, pid)

    recs_taken: list[tuple] = []
    n_solo = [0]

    def near(s: dict) -> bool:                          # filmed within 2 recordings of a shot already used
        link, n = s.get("rec") or (None, None)
        return n is not None and any(l == link and m is not None and abs(m - n) <= 2 for l, m in recs_taken)

    def solo(s: dict) -> bool:                          # a shot built around one student (fan art, a close reaction)
        lab = recs[s["clip_id"]]["label"]
        return bool(set(lab.get("shot_types", [])) & STUDENT_FOCUS) or bool(ONE_STUDENT.match(lab.get("summary") or ""))

    def pick(pool: list[dict], dur: float, taken: set, pred=lambda s: True, top: int = 4) -> dict | None:
        ok = lambda s: pred(s) and not (n_solo[0] and solo(s))       # at most one such shot per reel
        return _pick(pool, dur, taken, lambda s: ok(s) and not near(s), top) or _pick(pool, dur, taken, ok, top)

    def _pick(pool: list[dict], dur: float, taken: set, pred, top: int) -> dict | None:
        ok = []
        for s in pool:
            if s["clip_id"] in taken or not pred(s):
                continue
            st = _place(s, dur)
            if st is None:
                continue
            ok.append((s, st))
            if len(ok) >= top:
                break
        if not ok:
            return None
        s, st = ok[0] if len(ok) == 1 else ok[min(len(ok) - 1, int(rng.random() ** 2 * len(ok)))]
        return {**s, "start": st}

    def fresh(s: dict) -> bool:                         # in no other reel (and not this reel's old plan)
        return not used[s["clip_id"]]

    def first_fresh(pool: list[dict], dur: float, pred=lambda s: True, top: int = 4, fresh_pred=lambda s: True):
        return pick(pool, dur, taken, lambda s: pred(s) and fresh(s) and fresh_pred(s), top) or pick(pool, dur, taken, pred, top)

    taken: set[str] = set()
    clips = []
    for role, beats, fx in seq:
        dur = beats * period
        if role == "hero":
            # the biggest sustained close-up (face at least 8% of the frame, on screen for the whole cut);
            # one no other reel has used for its drop comes first
            big = lambda s: s["size"] >= 0.08 and s["run"][1] - s["run"][0] >= min(dur, 2.0)
            got = first_fresh(pools["teacher"], dur, big, top=1) or pick(pools["teacher"], dur, taken, top=1)
        elif role == "tease":                           # the teacher on screen for most of the cut
            got = first_fresh(pools["teacher"][3:], dur, lambda s: s["tease"] and s["run"][1] - s["run"][0] >= min(0.7 * dur, 1.5)) \
                or first_fresh(pools["build"], dur)
        elif role in ("teacher", "teacher_end"):
            got = first_fresh(pools["teacher"], dur, top=5 if role == "teacher" else 2, fresh_pred=lambda s: s["size"] >= 0.05) \
                or first_fresh(pools["crowd"], dur)
        elif role == "any_teacher":
            got = first_fresh(pools["any_teacher"], dur, top=6) or first_fresh(pools["crowd"], dur)
        elif role == "peak_drop":
            got = first_fresh(pools["peak"], dur, top=2)
        else:
            got = first_fresh(pools[role], dur, top=6) or first_fresh(pools["crowd"], dur)
        if not got:
            raise StepError(f"no clip left for the {role} shot ({dur:.1f} s)")
        taken.add(got["clip_id"])
        n_solo[0] += solo(got)
        recs_taken.append(got.get("rec") or (None, None))
        r = recs[got["clip_id"]]
        clips.append({"src": library.DRIVE_DL.format(r["id"]), "start": got["start"], "beats": beats,
                      "note": f"{role}: {got['note']}", "role": role, "who": got.get("who"), "clip_id": r["id"],
                      "path": f"{r['link']}/{r['path']}", "focus_x": got["focus_x"], **fx})

    drop_at = win["drop_at"]
    riser_peak = _peak_time(KIT_FX["riser"])
    boom_peak = _peak_time(KIT_FX["boom"])
    p = {"name": reel_id or "draft",
         "label": {"text": "", "style": {"size": 80, "max_width": 0.8, "y": 0.17}},
         "music": {"file": tr["file"], "start": win["start"], "period": period, "drop_at": drop_at,
                   "gain_db": 0, "fade_out": 1.2},
         "live_gain_db": -15,
         "clips": clips,
         "overlays": [{"file": KIT_FX["leak_open"], "at": 0, "opacity": 0.6},
                      {"file": KIT_FX["leak_drop"], "at_clip": drop_i, "lead": 0.12, "opacity": 0.4}],
         "sfx": [{"file": KIT_FX["riser"], "at": round(drop_at - riser_peak, 3), "gain_db": -11},
                 {"file": KIT_FX["boom"], "at": round(drop_at - boom_peak, 3), "gain_db": -7}]}
    facts = {"kind": kind, "subject": person, "track": {"name": tr["name"], "file": tr["file"], "bpm": tr["bpm"],
                                                        "source": tr.get("source", ""), "drop_in_track": win["drop_in_track"]},
             "drop_at": drop_at, "beats": sum(b for _, b, _ in seq), "seconds": round(sum(b for _, b, _ in seq) * period, 2),
             "shots": [{"role": c["role"], "who": c["who"], "clip": c["path"], "start": c["start"]} for c in clips]}
    return p, facts


# ── the store ────────────────────────────────────────────────────────────────
def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:32] or "x"


def get(rid: str) -> dict:
    r = read_json(REELS / rid / "reel.json")
    if not r:
        raise StepError(f"no reel {rid}")
    return r


def save(r: dict, event: str | None = None, who: str = "", note: str = "") -> dict:
    r["updated"] = now_iso()
    if event:
        r.setdefault("history", []).append({"at": r["updated"], "who": who, "event": event, **({"note": note} if note else {})})
    write_json(REELS / r["id"] / "reel.json", r)
    return r


def all_reels() -> list[dict]:
    out = [read_json(f, {}) for f in REELS.glob("*/reel.json")]
    return sorted([r for r in out if r], key=lambda r: r.get("created", ""), reverse=True)


def create(kind: str, person: str | None = None, track: str | None = None, who: str = "") -> dict:
    base = f"kota-{'fan-' + _slug(person) if kind == 'fan_edit' else 'mahol'}"
    n = 1 + max([int(m.group(1)) for d in REELS.glob(base + "-*") if (m := re.search(r"-(\d+)$", d.name))] or [0])
    rid = f"{base}-{n:02d}"
    seed = random.randrange(1 << 30)
    p, facts = plan(kind, person, track, seed, rid)
    (REELS / rid).mkdir(parents=True, exist_ok=True)
    write_json(REELS / rid / "plan.json", p)
    r = {"id": rid, "kind": kind, "subject": person, "status": "planned", "created": now_iso(), "seed": seed,
         "on_screen_text": "", "title": "", "caption": "", "hashtags": [], "page": "", "post_at": "",
         "track": facts["track"], "drop_at": facts["drop_at"], "facts": facts, "note": ""}
    r = save(r, "planned", who)
    if not track and fits_video(p, music.find(facts["track"]["file"])) > 1:   # the music must fit what's on screen
        better = music_for(rid)
        if better:
            r = set_music(rid, better[0]["file"], who)
    return r


def replan(rid: str, who: str = "", track: str | None = None) -> dict:
    """Other shots for the same reel (the current ones count against themselves)."""
    r = get(rid)
    old = {c.get("clip_id") for c in (read_json(REELS / rid / "plan.json", {}) or {}).get("clips", [])}
    r["seed"] = random.randrange(1 << 30)
    p, facts = plan(r["kind"], r.get("subject"), track or r["track"]["file"], r["seed"], rid, old)
    p["label"]["text"] = r.get("on_screen_text", "")
    write_json(REELS / rid / "plan.json", p)
    r.update({"track": facts["track"], "drop_at": facts["drop_at"], "facts": facts, "status": "planned"})
    return save(r, "new shots", who)


def set_music(rid: str, track_file: str, who: str = "") -> dict:
    """Another track: same shots, same beats each; the music starts so its drop hits the drop shot."""
    r = get(rid)
    p = read_json(REELS / rid / "plan.json")
    tr = music.find(track_file)
    seq_beats = [c["beats"] for c in p["clips"]]
    drop_i = next(i for i, c in enumerate(p["clips"]) if c.get("role") in ("hero", "peak_drop"))
    new_seq = structure(r["kind"], tr["period"])
    if [b for _, b, _ in new_seq] != seq_beats:                  # a different tempo band: re-plan the cuts
        return replan(rid, who, tr["file"])
    win = music.window(music.analyse(tr["file"]), sum(seq_beats[:drop_i]), sum(seq_beats[drop_i:]))
    p["music"].update({"file": tr["file"], "start": win["start"], "period": win["period"], "drop_at": win["drop_at"]})
    for fx in p.get("sfx", []):
        if fx["file"] == KIT_FX["riser"]:
            fx["at"] = round(win["drop_at"] - _peak_time(KIT_FX["riser"]), 3)
        elif fx["file"] == KIT_FX["boom"]:
            fx["at"] = round(win["drop_at"] - _peak_time(KIT_FX["boom"]), 3)
    write_json(REELS / rid / "plan.json", p)
    r["track"] = {"name": tr["name"], "file": tr["file"], "bpm": tr["bpm"], "source": tr.get("source", ""),
                  "drop_in_track": win["drop_in_track"]}
    r["drop_at"] = win["drop_at"]
    r["status"] = "planned"
    return save(r, f"music → {tr['name']}", who)


def _swap_refused(rid: str, r: dict, p: dict) -> dict:
    """Same seed, refused clips left out: only the shots that used them change."""
    p2, facts = plan(r["kind"], r.get("subject"), r["track"]["file"], r["seed"], rid)
    p2["label"], p2["name"] = p["label"], rid
    write_json(REELS / rid / "plan.json", p2)
    r.update({"facts": facts, "drop_at": facts["drop_at"]})
    save(r, "swapped shots Drive is refusing", "studio")
    return p2


DRIVE_WAIT = "Waiting for Google Drive: its daily download limit on this footage folder was reached. It renders by itself when the limit lifts."


def _wait_for_drive(r: dict, who: str = "") -> dict:
    """A fan edit whose checked shots Drive won't serve right now: it waits (failed + drive_wait) and
    the worker queues it again once none of its clips is blocked."""
    r.update({"status": "failed", "error": DRIVE_WAIT, "drive_wait": now_iso()})
    return save(r, "waiting for Google Drive's download limit", who)


def drive_ready(rid: str) -> bool:
    """None of this reel's clips is blocked by Drive right now."""
    p = read_json(REELS / rid / "plan.json", {}) or {}
    return not ({c.get("clip_id") for c in p.get("clips", [])} & blocked())


def rendering_elsewhere(rid: str) -> bool:
    """True while another live process is rendering this reel (its pid is in .rendering)."""
    f = REELS / rid / ".rendering"
    try:
        pid = int(f.read_text().strip())
        os.kill(pid, 0)
        return pid != os.getpid()
    except (OSError, ValueError):
        return False


def render(rid: str, who: str = "") -> dict:
    lock = REELS / rid / ".rendering"
    lock.write_text(str(os.getpid()))
    try:
        return _render(rid, who)
    finally:
        lock.unlink(missing_ok=True)


def _render(rid: str, who: str = "") -> dict:
    r = get(rid)
    p = read_json(REELS / rid / "plan.json")
    if {c.get("clip_id") for c in p["clips"]} & blocked():
        if r["kind"] == "fan_edit":                     # its faces were checked by eye: wait, don't swap
            return _wait_for_drive(r, who)
        p = _swap_refused(rid, r, p)
        r = get(rid)
    p["name"] = rid
    p["label"]["text"] = r.get("on_screen_text") or p["label"].get("text") or ""
    write_json(REELS / rid / "plan.json", p)
    prev = r.get("status")
    r["status"] = "rendering"
    save(r)
    for attempt in range(6):
        try:
            rec = montage.render(REELS / rid / "plan.json")
            break
        except Exception as e:
            m = re.search(r"\[drive-refused:([\w-]+)\]", str(e))
            if m and r["kind"] == "fan_edit":              # checked faces: wait for Drive rather than swap shots
                block(m.group(1))
                return _wait_for_drive(get(rid), who)
            if m and attempt < 5:                          # Drive's quota on one clip: swap just that shot
                block(m.group(1))
                log(f"reels {rid}: Drive refused a clip ({m.group(1)}); picking another for that shot")
                p = _swap_refused(rid, get(rid), p)
                continue
            r = get(rid)
            r.update({"status": "failed", "error": str(e)[-600:]})
            return save(r, "render failed", who, str(e)[-300:])
    rep = _gates(r["kind"], rec["file"], p)
    r = get(rid)
    r.pop("error", None)
    r.update({"video": rec["file"], "duration": rec["duration"], "rendered": now_iso(),
              "timeline": rec["timeline"], "loudness": rec["measured_out"].get("lufs"), "gates": rep})
    if not rep["ok"]:                                  # never reaches review, and its video isn't uploaded
        import gates
        r.update({"status": "failed", "error": gates.failures_text(rep)[:600]})
        r.pop("keep_approved", None)
        return save(r, f"rendered ({rec['duration']:.1f} s), but it failed its gates", who, rep["summary"])
    r["status"] = "approved" if prev == "approved" and r.get("keep_approved") else "review"
    r.pop("keep_approved", None)
    return save(r, f"rendered ({rec['duration']:.1f} s) · gates: {rep['summary']}", who)


def _gates(kind: str, video: str, p: dict) -> dict:
    """The marketing gates on a finished fan edit or mahol reel (docs/GATES.md). Returns the report for the
    dashboard (extra.gates); a gate engine that breaks counts as a failure, never as a pass."""
    import gates
    try:
        return gates.compact(gates.run_flow("marketing", video, kind=kind, quiet=True,
                                            drawn_here=gates.needs_shaping((p.get("label") or {}).get("text", ""))))
    except Exception as e:                             # noqa: BLE001
        return {"v": 1, "flow": "marketing", "kind": kind, "ok": False, "summary": "the gates couldn't run",
                "gates": [{"name": "machine", "result": "fail", "label": "This machine",
                           "why": f"the gates couldn't run: {type(e).__name__}: {e}"[:400]}]}


def decide(rid: str, decision: str, who: str = "", note: str = "", url: str = "") -> dict:
    r = get(rid)
    if decision == "approve":
        if not r.get("video"):
            raise StepError("render it first")
        missing = [k for k in ("title", "caption") if not (r.get(k) or "").strip()]
        if missing or not r.get("hashtags"):
            raise StepError("fill in " + ", ".join(missing + ([] if r.get("hashtags") else ["hashtags"])) + " first")
        r["status"] = "approved"
    elif decision == "changes":
        if not note.strip():
            raise StepError("say what to change")
        r["status"], r["note"] = "changes", note
    elif decision == "reject":
        r["status"] = "rejected"
    elif decision == "posted":
        r["status"] = "posted"
        r.setdefault("posted", {})["manual"] = {"url": url, "at": now_iso(), "by": who}
    elif decision == "reopen":
        r["status"] = "review"
    else:
        raise StepError(f"unknown decision {decision!r}")
    return save(r, decision, who, note or url)


EDITABLE = ("on_screen_text", "title", "caption", "hashtags", "page", "post_at")


def edit(rid: str, fields: dict, who: str = "") -> dict:
    r = get(rid)
    changed = []
    for k in EDITABLE:
        if k not in fields:
            continue
        v = fields[k]
        if k == "hashtags":
            v = [t for t in (re.sub(r"[^\w]", "", x.lower().lstrip("#")) for x in (v if isinstance(v, list) else re.split(r"[\s,]+", v))) if t]
            v = list(dict.fromkeys(v))
        elif isinstance(v, str):
            v = v.strip()
        if r.get(k) != v:
            r[k] = v
            changed.append(k)
    if "on_screen_text" in changed and r.get("video"):
        r["needs_render"] = True
    if changed:
        save(r, "edited " + ", ".join(changed), who)
    return r


# ── words (Claude) ───────────────────────────────────────────────────────────
def _text_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["reels"],
            "properties": {"reels": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["id", "on_screen_text", "title", "caption", "hashtags"],
                "properties": {"id": {"type": "string"}, "on_screen_text": {"type": "string"}, "title": {"type": "string"},
                               "caption": {"type": "string"}, "hashtags": {"type": "array", "items": {"type": "string"}}}}}}}


def write_text(rids: list[str], only_empty: bool = True) -> int:
    """Claude writes the on-screen text, title, caption and hashtags (one call for the batch)."""
    todo = [get(x) for x in rids]
    if only_empty:
        todo = [r for r in todo if not (r.get("title") and r.get("on_screen_text"))]
    if not todo:
        return 0
    recs = records()
    taken = [f"- {x.get('title')} / {x.get('on_screen_text')}" for x in all_reels() if x.get("title")]
    lines = []
    for r in todo:
        p = read_json(REELS / r["id"] / "plan.json", {}) or {}
        shots = []
        for c in p.get("clips", []):
            lab = (recs.get(c.get("clip_id")) or {}).get("label") or {}
            shots.append(f"{c['role']}{' (' + c['who'] + ')' if c.get('who') else ''}: {lab.get('summary', '')[:140]}")
        lines.append(f"\n### {r['id']}\nkind: {KINDS[r['kind']]}" + (f"\nteacher: {r['subject']}" if r.get("subject") else "") +
                     f"\nmusic: {r['track']['bpm']:.0f} BPM, vibe {'/'.join(track_vibes(r['track']))}, the drop at {r['drop_at']:.1f} s"
                     f"\nvideo vibe: {'/'.join(video_vibes(p))}\nshots in order:\n  " +
                     "\n  ".join(shots[:16]))
    prompt = PROMPT.read_text(encoding="utf-8") + "\n".join(lines) + \
        ("\n\nAlready used on other reels (don't repeat):\n" + "\n".join(taken[-40:]) if taken else "")
    exe = shutil.which(os.path.expanduser(config.get("claude_cli"))) or config.get("claude_cli")
    cmd = [exe, "-p", "--model", config.get("llm_model"), "--effort", "low", "--output-format", "json",
           "--json-schema", json.dumps(_text_schema(), separators=(",", ":")), "--tools", "",
           "--strict-mcp-config", "--no-session-persistence"]
    res = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=600, cwd=str(REELS))
    try:
        out = json.loads(res.stdout)
        data = out.get("structured_output") or json.loads(out.get("result") or "{}")
    except Exception:
        raise StepError(f"writing the words failed: {(res.stderr or res.stdout)[-400:]}")
    n = 0
    for x in data.get("reels", []):
        try:
            r = get(x["id"])
        except StepError:
            continue
        tags = list(dict.fromkeys(["arivihan", "neet", "neet2027", "kota"] +
                                  [re.sub(r"[^\w]", "", t.lower().lstrip("#")) for t in x["hashtags"]]))
        tags = [t for t in tags if t and t not in ("pw", "physicswallah", "allen", "aakash", "unacademy")][:15]
        r.update({"on_screen_text": x["on_screen_text"].strip(), "title": x["title"].strip(),
                  "caption": x["caption"].strip(), "hashtags": tags})
        save(r, "words written by Claude")
        n += 1
    log(f"reels: words for {n} reel(s)" + (f" (${out.get('total_cost_usd', 0):.3f})" if out.get("total_cost_usd") else ""))
    return n


def make(specs: list[tuple[str, str | None]], who: str = "") -> list[str]:
    """Plan, write and render a batch: specs are (kind, person)."""
    ids = []
    for kind, person in specs:
        try:
            r = create(kind, person, who=who)
            ids.append(r["id"])
            log(f"reels: planned {r['id']} on {r['track']['name']} ({r['facts']['seconds']:.1f} s, drop at {r['drop_at']:.2f} s)")
        except StepError as e:
            log(f"reels: {kind} {person or ''}: {e}")
    try:
        write_text(ids)
    except StepError as e:
        log(f"reels: {e}")
    for rid in ids:
        render(rid, who)
    return ids


# ── posting (fp publish) ─────────────────────────────────────────────────────
def publish(live: bool = False, only_page: str | None = None, now_override: bool = False) -> list[dict]:
    """Reels passed for upload go out on their page's platforms: YouTube right away (scheduled for
    "post at" if it's later), Instagram once "post at" has come. A dry run unless `live`."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    from . import pages
    from .publish import instagram, youtube
    done = []
    now = dt.datetime.now(dt.timezone.utc)
    for r in all_reels():
        if r.get("status") != "approved":
            continue
        if not r.get("page"):
            log(f"publish: reel {r['id']} is ready but has no page; choose one on the studio page")
            continue
        if only_page and r["page"] != only_page:
            continue
        try:
            page = pages.get(r["page"])
        except StepError as e:
            log(f"publish: reel {r['id']}: {e}")
            continue
        when = now
        if r.get("post_at"):
            when = dt.datetime.fromisoformat(r["post_at"]).replace(tzinfo=ZoneInfo(page.get("timezone", "Asia/Kolkata")))
        video = Path(r.get("video") or "")
        if not video.exists():
            log(f"publish: reel {r['id']}: no rendered video")
            continue
        desc = (r["caption"].strip() + "\n\n" + " ".join("#" + t for t in r["hashtags"])).strip()
        for plat in pages.platforms(page):
            if plat in (r.get("posted") or {}):
                continue
            if plat == "instagram" and when > now + dt.timedelta(minutes=2) and not now_override:
                continue
            if not live:
                log(f"publish (dry run): reel {r['id']} → {page['id']} {plat} at {when:%a %d %b %H:%M}: “{r['title'][:70]}”")
                done.append({"reel": r["id"], "platform": plat, "dry_run": True})
                continue
            try:
                if plat == "youtube":
                    res = youtube.upload(page, video, r["title"], desc, r["hashtags"], when if when > now else None,
                                         ((page.get("platforms") or {}).get("youtube") or {}).get("privacy", "public"))
                elif plat == "instagram":
                    res = instagram.publish(page, video, (r["title"].split(" #")[0] + "\n\n" + desc).strip())
                else:
                    raise StepError(f"unknown platform {plat}")
            except StepError as e:
                log(f"publish: reel {r['id']} → {plat} FAILED: {e}")
                save(get(r["id"]), f"post to {plat} failed", note=str(e)[:300])
                continue
            post = {"post_id": f"{r['id']}.{plat}", "page": page["id"], "platform": plat, "reel_id": r["id"],
                    "kind": r["kind"], "teacher": r.get("subject"), "track": (r.get("track") or {}).get("name"),
                    "hook": r["title"], "scheduled_for": when.isoformat(), "posted_at": res.get("publish_at") or now_iso(), **res}
            pages.record_post(post)
            fresh = get(r["id"])
            fresh.setdefault("posted", {})[plat] = {k: res.get(k) for k in ("remote_id", "url", "status")}
            if all(p in fresh["posted"] for p in pages.platforms(page)):
                fresh["status"] = "posted"
            save(fresh, f"posted to {plat}", note=res.get("url") or "")
            done.append(post)
    return done


# ── identity check sheets (a person looks at these before a fan edit renders) ──
FACE_FIXES = config.CONFIG / "footage" / "face_fixes.json"


def face_fixes() -> dict[str, set[str]]:
    """pid → clip ids checked by eye where the face matched to that person is someone else (or a
    poster). person_shots leaves them out. Kept in git: config/footage/face_fixes.json."""
    d = read_json(FACE_FIXES, {}) or {}
    everyone = set(d.get("everyone") or [])               # banner / poster clips: wrong for every teacher
    out = {pid: set(ids) | everyone for pid, ids in (d.get("not") or {}).items()}
    for p in people_with_clips():
        out.setdefault(p["id"], set(everyone))
    return out


def face_sheet(rid: str, plan_override: dict | None = None, only: list[int] | None = None) -> Path:
    """data/reels/<id>/faces.jpg: the teacher's reference photo, then for every shot that should
    show them, a close crop of the face that was matched and the whole frame, from the proxy."""
    from PIL import Image, ImageDraw, ImageFont
    from . import people
    r = get(rid)
    p = plan_override or read_json(REELS / rid / "plan.json")
    recs = records(with_blocked=True)       # the sheet reads local proxies only: show every shot
    pid = _pid(r["subject"]) if r.get("subject") else None
    period = p["music"]["period"]
    W, CH, FH = 260, 260, 462
    font = ImageFont.truetype(str(config.REPO / "assets/fonts/_default/Hind-Bold.ttf"), 17)
    tiles = []
    meta = next((x for x in (read_json(people.OUT, {}) or {}).get("people", []) if x["id"] == pid), None)
    if meta and meta.get("photos"):
        ref = Image.open(people.kit_root(None) / meta["photos"][0]["file"]).convert("RGB")
        ref.thumbnail((W, CH + FH))
        t = Image.new("RGB", (W, CH + FH + 46), "#111")
        t.paste(ref, ((W - ref.width) // 2, 0))
        ImageDraw.Draw(t).text((8, CH + FH + 6), f"REFERENCE: {r['subject']}", font=font, fill="#7CFC9A")
        tiles.append(t)
    for i, c in enumerate(p["clips"]):
        if c.get("who") != r.get("subject") or c["role"] not in ("tease", "hero", "teacher", "teacher_end"):
            continue
        if only is not None and i not in only:
            continue
        rec = recs.get(c["clip_id"])
        fr = None
        t_mid = float(c["start"]) + c["beats"] * period / 2
        if rec:
            prox = library.LIB / rec["proxy"]
            out = subprocess.run([tools.find("ffmpeg"), "-v", "error", "-ss", f"{t_mid:.2f}", "-i", str(prox), "-frames:v", "1",
                                  "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
            try:
                from io import BytesIO
                fr = Image.open(BytesIO(out.stdout)).convert("RGB")
            except Exception:
                fr = None
        if fr is None:                  # never drop a shot silently: a gap on the sheet must be visible
            name = c.get("path", c["clip_id"]).split("/")[-1]
            tile = Image.new("RGB", (W, CH + FH + 46), "#3a0000")
            d = ImageDraw.Draw(tile)
            d.text((10, CH // 2), "NOT SHOWN\n(no preview frame)\ncheck this shot\nby hand", font=font, fill="#FF6B6B")
            d.text((8, CH + FH + 6), f"#{i} {c['role']} · {name}", font=font, fill="#FFFFFF")
            tiles.append(tile)
            log(f"reels: {rid}: shot #{i} ({name}) can't be shown on the face sheet: check it by hand")
            continue
        hits = [h for h in timeline(rec) if h[1] == pid and abs(h[0] - t_mid) <= 1.0]
        hit = min(hits, key=lambda h: abs(h[0] - t_mid)) if hits else None
        tile = Image.new("RGB", (W, CH + FH + 46), "#111")
        d = ImageDraw.Draw(tile)
        if hit:
            fw, fh = fr.size
            s = hit[3] * fh * 1.6
            box = (int(hit[4] * fw - s / 2), int(hit[5] * fh - s / 2), int(hit[4] * fw + s / 2), int(hit[5] * fh + s / 2))
            crop = fr.crop(box).resize((W, CH))
            tile.paste(crop, (0, 0))
            dd = ImageDraw.Draw(fr)
            dd.rectangle(box, outline="#FF3B3B", width=4)
        else:
            d.text((10, CH // 2 - 10), "no face matched\nat this moment", font=font, fill="#FF6B6B")
        th = fr.copy()
        th.thumbnail((W, FH))
        tile.paste(th, ((W - th.width) // 2, CH))
        label = f"#{i} {c['role']} · {c['path'].split('/')[-1]}" + (f" · {hit[6]:.2f}" if hit else "")
        d.text((8, CH + FH + 6), label, font=font, fill="#FFFFFF")
        tiles.append(tile)
    sheet = Image.new("RGB", (W * len(tiles) + 4 * (len(tiles) - 1), CH + FH + 46), "#000")
    for k, t in enumerate(tiles):
        sheet.paste(t, (k * (W + 4), 0))
    f = REELS / rid / "faces.jpg"
    sheet.save(f, quality=85)
    return f


def fix_shots(rid: str, who: str = "Claude") -> list[int]:
    """Replace only the shots whose clip is on the face-fixes list for this reel's teacher; every
    other shot stays exactly as it is. Returns the indexes replaced."""
    r = get(rid)
    if not r.get("subject"):
        return []
    pid = _pid(r["subject"])
    p = read_json(REELS / rid / "plan.json")
    bad_ids = face_fixes().get(pid, set())
    idx = [i for i, c in enumerate(p["clips"]) if c.get("clip_id") in bad_ids and c.get("who") == r["subject"]]
    if not idx:
        return []
    recs = records()
    period = p["music"]["period"]
    used = _usage(rid)
    taken = {c["clip_id"] for i, c in enumerate(p["clips"]) if i not in idx}
    teacher = person_shots(pid, recs, used, library.Eyes())
    crowd = label_shots("crowd", recs, used, pid)
    for i in idx:
        c = p["clips"][i]
        dur = c["beats"] * period
        need = (lambda s: s["size"] >= 0.08 and s["run"][1] - s["run"][0] >= min(dur, 2.0)) if c["role"] == "hero" else \
               (lambda s: s["run"][1] - s["run"][0] >= min(0.7 * dur, 1.5))
        got = None
        for pool, pred in ((teacher, lambda s: need(s) and not used[s["clip_id"]]), (teacher, need), (teacher, lambda s: True),
                           (crowd, lambda s: True)):
            for s in pool:
                if s["clip_id"] in taken or not pred(s):
                    continue
                st = _place(s, dur)
                if st is not None:
                    got = {**s, "start": st}
                    break
            if got:
                break
        if not got:
            raise StepError(f"{rid}: no shot left to replace #{i} ({c['role']})")
        rr = recs[got["clip_id"]]
        keep_fx = {k: v for k, v in c.items() if k in ("punch", "flash", "push")}
        p["clips"][i] = {"src": library.DRIVE_DL.format(rr["id"]), "start": got["start"], "beats": c["beats"],
                         "note": f"{c['role']}: {got['note']}", "role": c["role"], "who": got.get("who"), "clip_id": rr["id"],
                         "path": f"{rr['link']}/{rr['path']}", "focus_x": got["focus_x"], **keep_fx}
        taken.add(rr["id"])
    write_json(REELS / rid / "plan.json", p)
    r["facts"]["shots"] = [{"role": c["role"], "who": c["who"], "clip": c["path"], "start": c["start"]} for c in p["clips"]]
    save(r, f"shots {', '.join('#' + str(i) for i in idx)} replaced: wrong face (checked by eye)", who)
    return idx


def prune_segments(keep_ids: set[str] | None = None) -> float:
    """Free disk: delete cached source segments that no reel still to be rendered needs (planned,
    rendering, failed, changes asked, held, or in `keep_ids`, e.g. with a render queued). A later
    re-render reads those seconds from Drive again. Returns GB freed."""
    import hashlib
    keep = set()
    for r in all_reels():
        if r.get("status") not in ("planned", "rendering", "failed", "changes") and not r.get("hold") \
                and r["id"] not in (keep_ids or set()):
            continue
        for c in (read_json(REELS / r["id"] / "plan.json", {}) or {}).get("clips", []):
            if "src" in c:
                fx = min(1.0, max(0.0, float(c.get("focus_x", 0.5))))
                keep.add(hashlib.sha1(json.dumps([c["src"], round(float(c.get("start", 0)), 2), round(fx, 3), montage.SDR_FROM_HDR,
                                                  montage.W, montage.H, montage.FPS, "seg1"]).encode()).hexdigest()[:14])
    freed = 0
    for f in montage.SEGS.glob("*.mp4"):
        if f.stem not in keep:
            freed += f.stat().st_size
            f.unlink(missing_ok=True)
            f.with_suffix(".json").unlink(missing_ok=True)
    return freed / 1e9


# ── the music's vibe matches the video's (the user's call, 7 Dec 2026) ─────────
VIBES = config.CONFIG / "music_vibes.json"
SHOT_VIBE = {                                   # shot types that say something about the mood (not the lights or the LED wall)
    "feelgood": {"selfie_moment", "teacher_in_crowd", "gift_or_fan_art", "audience_close_reaction", "felicitation", "teacher_reaction"},
    "hype": {"crowd_peak", "phones_up", "crowd_wide", "crowd_at_barricade", "stage_wide", "teacher_entry", "drone", "phone_lights"},
    "chill": {"backstage", "backstage_talk_to_camera", "venue_interior_wide", "setup_or_empty", "venue_exterior", "kota_city",
              "welcome"},
}
FEELGOOD_WORDS = re.compile(r"selfie|smil|laugh|hug|little girl|child|kid|pose|photo|wave|cheer|dance|fun", re.I)


def track_vibes(t: dict) -> list[str]:
    """A track's vibes, main one first: from config/music_vibes.json, or guessed from its sound."""
    tags = (read_json(VIBES, {}) or {}).get("tracks", {})
    name = (t.get("name") or Path(t.get("file", "")).stem).lower()
    for part, v in tags.items():
        if part.lower() in name:
            return v
    if "slowed" in name or "reverb" in name:
        return ["emotional"]
    if t.get("hype", 0) >= 8 and t.get("bpm", 0) >= 120:
        return ["hype"]
    return ["feelgood", "chill"] if t.get("hype", 0) < 7 else ["hype", "feelgood"]


def video_vibe(p: dict, recs: dict | None = None) -> tuple[str, dict]:
    """The vibe of what's on screen, weighted by how long each shot is on screen:
    a teacher performing on stage = aura; crowds, phones up, the barricade rush = hype; selfies,
    smiles, fan art, kids = feelgood; hotel, backstage, setup = chill."""
    recs = recs or records()
    score = Counter()
    for c in p.get("clips", []):
        lab = (recs.get(c.get("clip_id")) or {}).get("label") or {}
        types, setting, summ = set(lab.get("shot_types", [])), lab.get("setting"), lab.get("summary") or ""
        hit = {v for v, st in SHOT_VIBE.items() if types & st}
        if setting == "stage" and types & {"teacher_close", "teacher_medium"} and not (types & {"selfie_moment", "gift_or_fan_art"}):
            hit.add("aura")
        if FEELGOOD_WORDS.search(summ):
            hit.add("feelgood")
        if setting in ("backstage", "indoor", "outdoor_day", "vehicle") and "aura" not in hit:
            hit.add("chill")
        for v in hit or {"hype"}:
            score[v] += c.get("beats", 2) / max(1, len(hit))
    if not score:
        return "hype", {}
    return score.most_common(1)[0][0], dict(score)


def vibe_fit(video: str, t: dict) -> int:
    """0 = the track's main vibe is the best fit for the video … 9 = doesn't fit."""
    fits = ((read_json(VIBES, {}) or {}).get("fits") or {}).get(video, [video])
    tv = track_vibes(t)
    ranks = [fits.index(v) + (0 if i == 0 else 1) for i, v in enumerate(tv) if v in fits]
    return min(ranks) if ranks else 9


def music_check(rid: str) -> dict:
    r = get(rid)
    p = read_json(REELS / rid / "plan.json")
    vv, sc = video_vibe(p)
    t = {"name": r["track"]["name"], "file": r["track"]["file"], **{k: r["track"].get(k) for k in ("bpm",)}}
    try:
        t = {**music.find(r["track"]["file"]), **t}
    except StepError:
        pass
    return {"id": rid, "video": vv, "scores": sc, "track": r["track"]["name"], "track_vibes": track_vibes(t), "fit": vibe_fit(vv, t)}


def video_vibes(p: dict, recs: dict | None = None) -> list[str]:
    """The video's vibes that count: the top one and any within 15% of it."""
    top, sc = video_vibe(p, recs)
    if not sc:
        return [top]
    m = max(sc.values())
    return [v for v, x in sorted(sc.items(), key=lambda kv: -kv[1]) if x >= 0.85 * m]


def fits_video(p: dict, t: dict, recs: dict | None = None) -> int:
    """Best fit (0 best … 9 no fit) of track t for any of the video's vibes."""
    return min(vibe_fit(v, t) for v in video_vibes(p, recs))


def _shape(bpm: float) -> tuple:
    return (3 if bpm >= 140 else 2, 8 if bpm >= 125 else 4)


def music_for(rid: str, prefer_team: bool = True, exclude: set[str] | None = None) -> list[dict]:
    """Tracks that fit this reel's video, best first: same tempo shape first (so every shot and its
    timing stays, face checks included), then fewest reels using it, then the team's own tracks."""
    r = get(rid)
    p = read_json(REELS / rid / "plan.json")
    recs = records()
    cur = music.find(r["track"]["file"])
    used = Counter((read_json(f, {}) or {}).get("track", {}).get("file") for f in REELS.glob("*/reel.json")
                   if (read_json(f, {}) or {}).get("status") != "rejected")
    same_teacher = {(read_json(f, {}) or {}).get("track", {}).get("file") for f in REELS.glob("*/reel.json")
                    if r.get("subject") and (read_json(f, {}) or {}).get("subject") == r.get("subject")}
    out = []
    for t in music.tracks():
        if not t["drops"] or t["file"] == cur["file"] or t["file"] in (exclude or set()) or t["file"] in same_teacher:
            continue                                   # never the same song twice on one teacher's page
        fit = fits_video(p, t, recs)
        if fit > 1:
            continue
        team = "Team Drive" in t["file"]
        out.append((0 if _shape(t["bpm"]) == _shape(cur["bpm"]) else 1, fit, used[t["file"]], 0 if (team or not prefer_team) else 1, -t["hype"], t))
    return [x[-1] for x in sorted(out, key=lambda x: x[:5])]


def replace_shots(rid: str, idx: list[int], who: str = "Claude", why: str = "") -> list[int]:
    """Other clips for the given shots (the team asked for changes); every other shot stays. The new
    ones follow the planner's rules (the teacher's checked shots, no other teacher's moments, no
    clip twice) and skip what this reel had before and what Drive is refusing right now."""
    r = get(rid)
    p = read_json(REELS / rid / "plan.json")
    recs = records()
    period = p["music"]["period"]
    used = _usage(rid)
    old = {p["clips"][i]["clip_id"] for i in idx} | set(r.get("replaced_clips") or [])
    taken = {c["clip_id"] for k, c in enumerate(p["clips"]) if k not in idx} | old
    skip = blocked()
    pid = _pid(r["subject"]) if r.get("subject") else None
    teacher = person_shots(pid, recs, used, library.Eyes()) if pid else []
    for i in idx:
        c = p["clips"][i]
        dur = c["beats"] * period
        role = c["role"]
        if role in ("tease", "hero", "teacher", "teacher_end") and teacher:
            need = (lambda s: s["size"] >= 0.08 and s["run"][1] - s["run"][0] >= min(dur, 2.0)) if role == "hero" else \
                   (lambda s: s["run"][1] - s["run"][0] >= min(0.7 * dur, 1.5) and (s["tease"] or role != "tease"))
            pools = [(teacher, need), (teacher, lambda s: s["run"][1] - s["run"][0] >= min(0.7 * dur, 1.5))]
        else:
            base = "build" if role in ("build", "tease") else ("crowd" if role in ("any_teacher", "peak_drop") else role)
            pools = [(label_shots(base, recs, used, pid), lambda s: True), (label_shots("crowd", recs, used, pid), lambda s: True)]
        got = None
        for pool, pred in pools:
            for fresh_only in (True, False):
                for s in pool:
                    if s["clip_id"] in taken or s["clip_id"] in skip or not pred(s) or (fresh_only and used[s["clip_id"]]):
                        continue
                    st = _place(s, dur)
                    if st is not None:
                        got = {**s, "start": st}
                        break
                if got:
                    break
            if got:
                break
        if not got:
            raise StepError(f"{rid}: no other clip for shot #{i} ({role})")
        rr = recs[got["clip_id"]]
        keep_fx = {k: v for k, v in c.items() if k in ("punch", "flash", "push")}
        p["clips"][i] = {"src": library.DRIVE_DL.format(rr["id"]), "start": got["start"], "beats": c["beats"],
                         "note": f"{role}: {got['note']}", "role": role, "who": got.get("who"), "clip_id": rr["id"],
                         "path": f"{rr['link']}/{rr['path']}", "focus_x": got["focus_x"], **keep_fx}
        taken.add(rr["id"])
    write_json(REELS / rid / "plan.json", p)
    r["replaced_clips"] = sorted(old)
    r["facts"]["shots"] = [{"role": c["role"], "who": c["who"], "clip": c["path"], "start": c["start"]} for c in p["clips"]]
    save(r, f"shots {', '.join('#' + str(i) for i in idx)} changed" + (f" ({why})" if why else ""), who)
    return idx
