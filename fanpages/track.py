"""Step 12 · track — views, likes, shares for every post, tied back to how the video was made.

`fp track` fetches the latest numbers for posts of the last `--days` (default 30) and appends
a snapshot to each post record (DATA/posts/<id>.json → "stats"). `fp track --report` shows
the averages by kind, template, track and teacher: the feedback that tells the queue which
kinds of moment, templates and tracks are worth picking more often.
"""
from __future__ import annotations

from collections import defaultdict

from . import pages
from .publish import instagram, youtube
from .util import StepError, log, now_iso, write_json


def fetch(days: float = 30) -> int:
    by = defaultdict(list)
    for p in pages.posts(days=days):
        if p.get("remote_id"):
            by[(p["page"], p["platform"])].append(p)
    n = 0
    for (page, plat), ps in by.items():
        try:
            got = (youtube.stats if plat == "youtube" else instagram.stats)(page, [p["remote_id"] for p in ps])
        except StepError as e:
            log(f"track: {page} {plat}: {e}")
            continue
        for p in ps:
            s = got.get(p["remote_id"])
            if s is None:
                continue
            p.setdefault("stats", []).append({"at": now_iso(), **s})
            p["latest"] = s
            write_json(pages.POSTS / f"{p['post_id']}.json", p)
            n += 1
    log(f"track: updated {n} posts")
    return n


def report(days: float = 30) -> str:
    ps = [p for p in pages.posts(days=days) if p.get("latest")]
    if not ps:
        return "No stats yet (post something, then `fp track`)."
    out = []
    for field in ("kind", "template", "track", "teacher", "platform"):
        rows = defaultdict(list)
        for p in ps:
            rows[p.get(field) or "—"].append(p["latest"])
        out.append(f"\nby {field}:")
        for k, v in sorted(rows.items(), key=lambda kv: -sum(x.get("views", 0) for x in kv[1]) / len(kv[1])):
            views = sum(x.get("views", 0) for x in v) / len(v)
            likes = sum(x.get("likes", 0) for x in v) / len(v)
            out.append(f"  {str(k)[:40]:<40} {len(v):>3} posts  {views:>9.0f} avg views  {likes:>7.0f} avg likes")
    return "\n".join(out)
