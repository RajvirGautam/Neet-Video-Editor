"""Step 9 · queue — gives each video a page and a posting slot, and keeps each page's mix varied.

One file per slot: DATA/queue/<page>_<YYYYMMDD>_<HHMM>.json, so several machines can render
different slots of the same week without colliding (each slot is claimed while it renders).

Rules (settings: repeat_days, track_gap_posts):
  * kind     the page's weekly_mix is the target; each slot takes the kind furthest behind
             over the last 7 slots, never the same kind twice running
  * moment   the best-scoring moment of that kind from the page's teacher, never one posted
             or planned (any page) in the last 30 days, never an overlapping cut of the same
             footage, never one a reviewer rejected
  * template the page's own set, least recently used, never the same twice running
  * track    from the page's music category for the kind, not used in the page's last 8 posts

Status of a slot:
  planned → rendered → review → approved → posted        (held: a check failed;
                       ↘ changes (note, maybe a new hook) → planned again → rendered …
                       ↘ rejected → the slot is filled with another moment at the next build
  waiting: a check could not run (no licence info, no channel list) — says why
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, pages, templates
from .util import StepError, log, now_iso, read_json, write_json

QDIR = config.DATA / "queue"
OPEN = ("planned", "rendered", "review", "approved", "held", "waiting", "changes")


def items(page: str | None = None, status: str | tuple | None = None) -> list[dict]:
    if not QDIR.exists():
        return []
    out = []
    for f in QDIR.glob("*.json"):
        it = read_json(f) or {}
        if page and it.get("page") != page:
            continue
        if status and it.get("status") not in ((status,) if isinstance(status, str) else status):
            continue
        out.append(it)
    return sorted(out, key=lambda i: (i.get("when", ""), i.get("page", "")))


def get(slot_id: str) -> dict:
    it = read_json(QDIR / f"{slot_id}.json")
    if not it:
        raise StepError(f"no queue slot {slot_id}")
    return it


def save(it: dict, event: str | None = None, **extra) -> dict:
    if event:
        it.setdefault("history", []).append({"at": now_iso(), "machine": config.machine(), "event": event, **extra})
    write_json(QDIR / f"{it['slot_id']}.json", it)
    return it


def moments() -> list[dict]:
    return (read_json(config.MOMENTS_INDEX) or {}).get("moments", [])


def _blocked(m: dict, used: list[dict]) -> bool:
    for u in used:
        if u.get("moment_id") == m["id"]:
            return True
        if u.get("source_id") == m["source_id"] and min(u.get("e", 0), m["e"]) - max(u.get("s", 0), m["s"]) > 3:
            return True
    return False


def _rejected_moments() -> set[str]:
    out = set()
    for it in items():
        for h in it.get("history", []):
            if h.get("event") == "rejected" and h.get("moment_id"):
                out.add(h["moment_id"])
    return out


def build(days: int = 7, start: dt.date | None = None, only_page: str | None = None) -> list[dict]:
    """Fills every open slot from start for `days` days. Slots already planned are kept."""
    QDIR.mkdir(parents=True, exist_ok=True)
    rep = float(config.settings().get("repeat_days", 30))
    made = []
    all_m = moments()
    rejected = _rejected_moments()
    for page in pages.all_pages():
        if only_page and page["id"] != only_page:
            continue
        tz = ZoneInfo(page.get("timezone", "Asia/Kolkata"))
        day0 = start or dt.datetime.now(tz).date()
        mix = page.get("weekly_mix") or ["motivation", "funny", "savage", "relatable", "insight", "motivation", "insight"]
        tset = page.get("templates") or templates.names()
        for d in range(days):
            day = day0 + dt.timedelta(days=d)
            for hm in page.get("post_times", ["18:30"]):
                hh, mm = (int(x) for x in hm.split(":"))
                when = dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)
                if when < dt.datetime.now(tz):
                    continue
                sid = f"{page['id']}_{when:%Y%m%d_%H%M}"
                cur = read_json(QDIR / f"{sid}.json")
                if cur and cur.get("status") != "rejected":
                    continue
                history = [i for i in items(page["id"]) if i["slot_id"] != sid and i.get("when", "") < when.isoformat()
                           and i.get("status") != "rejected"]
                history = pages.posts(page["id"]) + history
                recent = history[-6:]
                # kind: furthest behind the weekly target, not the previous one
                counts = {k: sum(1 for h in recent if h.get("kind") == k) for k in set(mix)}
                target = {k: mix.count(k) * len(recent) / 7 for k in set(mix)}
                prev_kind = history[-1].get("kind") if history else None
                order = sorted(set(mix), key=lambda k: (counts[k] - target[k], mix.index(k)))
                used = [p for p in pages.posts(days=rep)] + [i for i in items(status=OPEN) if i["slot_id"] != sid]
                chosen, kind = None, None
                for k in [k for k in order if k != prev_kind] + ([prev_kind] if prev_kind in order else []):
                    cands = [m for m in all_m if m["kind"] == k and m["id"] not in rejected and not _blocked(m, used)
                             and (page.get("teacher") in ("*", None) or m.get("teacher") == page.get("teacher"))]
                    if cands:
                        last_src = history[-1].get("source_id") if history else None
                        cands.sort(key=lambda m: (-m["score"], m["source_id"] == last_src, m["id"]))
                        chosen, kind = cands[0], k
                        break
                if not chosen:
                    log(f"queue: {sid}: no unused moment for {page['id']} (teacher {page.get('teacher')}); left empty")
                    continue
                prev_t = history[-1].get("template") if history else None
                fits = [x for x in tset if x in templates.names()
                        and (not templates.load(x)["kinds"] or kind in templates.load(x)["kinds"])] or \
                       [x for x in tset if x in templates.names()]
                if not fits:
                    raise StepError(f"page {page['id']}: none of its templates exist ({', '.join(tset)})")
                last_use = {x: max([i for i, h in enumerate(history) if h.get("template") == x], default=-1) for x in fits}
                pick_t = sorted([x for x in fits if x != prev_t] or fits, key=lambda x: (last_use[x], x))[0]
                it = {"slot_id": sid, "page": page["id"], "when": when.isoformat(), "kind": kind,
                      "moment_id": chosen["id"], "source_id": chosen["source_id"], "s": chosen["s"], "e": chosen["e"],
                      "score": chosen["score"], "teacher": chosen.get("teacher"), "template": pick_t,
                      "track": None, "hook": chosen.get("hook", ""), "status": "planned",
                      "history": (cur or {}).get("history", [])}
                save(it, "planned", moment_id=chosen["id"], template=pick_t)
                made.append(it)
                log(f"queue: {sid} → {kind} {chosen['id']} ({chosen['score']}/10) with {pick_t}")
    return made


def render_slot(it: dict, force: bool = False, heartbeat=lambda: None) -> dict:
    """Renders one slot (plan → render → checks) and moves it to review / held / waiting."""
    from .render import engine
    m = next((m for m in moments() if m["id"] == it["moment_id"]), None)
    if not m:
        raise StepError(f"{it['slot_id']}: moment {it['moment_id']} no longer exists")
    page = pages.get(it["page"])
    p = engine.plan(m, it["template"], page=page, track=it.get("track") or None, hook=it.get("hook"),
                    trim=tuple(it.get("trim") or (0.0, 0.0)))
    rec = engine.render(p, force=force, heartbeat=heartbeat)
    c = rec["checks"]
    status = "review" if c["passed"] else ("held" if c["failed"] else "waiting")
    if status == "review" and it.pop("auto_approve", False):
        status = "approved"                          # approved at review with an edited hook, now re-rendered
    it.update({"render_id": rec["render_id"], "track": rec.get("track"), "status": status,
               "checks": {k: v["result"] for k, v in c["gates"].items()},
               "problems": {k: c["gates"][k]["why"] for k in c["failed"] + c["waiting"]}})
    save(it, f"rendered → {status}", render_id=rec["render_id"])
    return it


def decide(slot_id: str, decision: str, note: str = "", hook: str | None = None, who: str = "") -> dict:
    """A reviewer's decision: approve, changes (with a note, maybe a new hook), or reject."""
    it = get(slot_id)
    if decision not in ("approve", "changes", "reject"):
        raise StepError(f"unknown decision {decision}")
    rec = {"by": who, "note": note}
    if hook is not None and hook.strip() and hook.strip() != it.get("hook"):
        rec["hook_before"], it["hook"] = it.get("hook"), hook.strip()
    if decision == "approve":
        if "hook_before" in rec:                     # an edited hook needs a new render before it can go
            it["status"] = "planned"
            it["auto_approve"] = True
            return save(it, "approved with a new hook; re-render queued", **rec)
        it["status"] = "approved"
        return save(it, "approved", **rec)
    if decision == "changes":
        it["status"] = "planned" if "hook_before" in rec else "changes"
        it.setdefault("notes", []).append({"at": now_iso(), "by": who, "note": note})
        return save(it, "changes", **rec)
    it["status"] = "rejected"
    return save(it, "rejected", moment_id=it["moment_id"], **rec)
