"""The channel list (config/pages.json) and the posting history (DATA/posts/).

config/pages.json — one entry per fan page (see config/pages.example.json):
  id, name, teacher           teacher = the footage folder name the page draws from ("*" = any)
  handle                      shown as the watermark ("{handle}" in templates)
  post_times, timezone        daily slots, e.g. ["18:30"], "Asia/Kolkata"
  weekly_mix                  7 kinds, one per slot of the week; the queue reorders them so the
                              same kind never runs twice in a row
  templates                   this page's own set; no two pages should share a set
  music                       kind → music category, e.g. {"motivation": "music/emotional"}
  platforms.instagram         {"enabled", "ig_user_id", "account_type": "business"|"creator"}
  platforms.youtube           {"enabled", "channel_id", "privacy": "public"}

DATA/posts/<post id>.json — one file per post that went out (one writer each, so machines
sharing DATA never collide). It is the record every rule and the tracking read: page,
platform, moment, source time, kind, template, track, hook, when, the platform's id and URL,
and the stats fetched since.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import config
from .util import StepError, now_iso, read_json, write_json

PAGES_FILE = config.CONFIG / "pages.json"
POSTS = config.DATA / "posts"


def all_pages() -> list[dict]:
    data = read_json(PAGES_FILE)
    if not data:
        raise StepError("No channel list yet: copy config/pages.example.json to config/pages.json and fill it in "
                        "(teacher, handle, posting times and platform ids for each page).")
    return [p for p in data["pages"] if not p.get("disabled")]


def get(page_id: str) -> dict:
    for p in all_pages():
        if p["id"] == page_id:
            return p
    raise StepError(f"no page {page_id!r} in config/pages.json")


def platforms(page: dict) -> list[str]:
    return [k for k, v in (page.get("platforms") or {}).items() if v.get("enabled")]


# ── posting history ───────────────────────────────────────────────────────────
def posts(page: str | None = None, days: float | None = None) -> list[dict]:
    if not POSTS.exists():
        return []
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days) if days else None
    out = []
    for f in POSTS.glob("*.json"):
        p = read_json(f) or {}
        if page and p.get("page") != page:
            continue
        if cutoff:
            try:
                when = dt.datetime.fromisoformat(p.get("posted_at") or p.get("scheduled_for") or "")
            except ValueError:
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=dt.timezone.utc)
            if when < cutoff:
                continue
        out.append(p)
    return sorted(out, key=lambda p: p.get("posted_at") or p.get("scheduled_for") or "")


def record_post(rec: dict) -> Path:
    POSTS.mkdir(parents=True, exist_ok=True)
    f = POSTS / f"{rec['post_id']}.json"
    write_json(f, {**rec, "recorded": now_iso()})
    return f
