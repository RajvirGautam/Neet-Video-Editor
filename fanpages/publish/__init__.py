"""Step 11 · post — approved videos go out on Instagram Reels and YouTube Shorts at their slot.

`fp publish` is a dry run: it lists what would go out and when. `fp publish --live` posts.
It posts approved queue slots and reels passed for upload on the studio page (`fp studio`).
`fp publish --live --loop` keeps doing that every few minutes (run it on ONE machine; a claim
per slot stops two machines from posting the same slot, but one poster is simpler).

  YouTube    uploaded as soon as the slot is approved: private with publishAt = the slot, so
             YouTube publishes it on time even if this machine is asleep
  Instagram  posted when the slot's time has come (the API cannot schedule)

Each successful post writes DATA/posts/<slot>.<platform>.json — the lineage record (teacher,
source @ time, kind, template, track, hook) that the repeat rules and the tracking use.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from .. import catalog, config, pages, queue
from ..util import StepError, log, now_iso, read_json
from . import instagram, youtube

LEAD_MIN = 2                    # post Instagram up to 2 minutes early


def _text(page: dict, it: dict, rec: dict) -> tuple[str, str, list[str]]:
    m = next((m for m in queue.moments() if m["id"] == it["moment_id"]), {})
    tags = page.get("hashtags") or ["NEET", "NEET2027", "neetmotivation", "neetpreparation"]
    hashtags = " ".join("#" + t.lstrip("#") for t in tags)
    caption = (it.get("caption") or m.get("caption") or it.get("hook") or "").strip()
    title = (page.get("title_format") or "{hook} #shorts").format(hook=it.get("hook", ""), caption=caption)
    desc = (page.get("description_format") or "{caption}\n\n{hashtags}").format(caption=caption, hashtags=hashtags,
                                                                                handle=page.get("handle", ""))
    return title, desc, [t.lstrip("#") for t in tags]


def due(it: dict, platform: str, now: dt.datetime) -> bool:
    when = dt.datetime.fromisoformat(it["when"])
    if platform == "youtube":
        return True                                            # scheduled upload, any time before the slot
    return when <= now + dt.timedelta(minutes=LEAD_MIN)


def run(live: bool = False, only_page: str | None = None, now_override: bool = False) -> list[dict]:
    from .. import reels
    now = dt.datetime.now(dt.timezone.utc)
    done = reels.publish(live, only_page, now_override)       # reels passed on the studio page
    for it in queue.items(status=("approved",)):
        if only_page and it["page"] != only_page:
            continue
        page = pages.get(it["page"])
        rdir = config.DATA / "renders" / it["render_id"]
        rec = read_json(rdir / "record.json") or {}
        video = rdir / rec.get("file", "video.mp4")
        posted = it.get("posted") or {}
        for plat in pages.platforms(page):
            if plat in posted:
                continue
            if not (now_override or due(it, plat, now)):
                continue
            title, desc, tags = _text(page, it, rec)
            when = dt.datetime.fromisoformat(it["when"])
            if not live:
                log(f"publish (dry run): {it['slot_id']} → {plat} at {when:%a %d %b %H:%M}: “{title[:70]}”")
                done.append({"slot": it["slot_id"], "platform": plat, "dry_run": True})
                continue
            claim_dir = config.DATA / "queue" / ".claims" / f"{it['slot_id']}.{plat}"
            try:
                with catalog.claim_dir(claim_dir, f"post {plat}", it["slot_id"]):
                    fresh = queue.get(it["slot_id"])
                    if plat in (fresh.get("posted") or {}):
                        continue
                    log(f"publish: {it['slot_id']} → {plat}")
                    if plat == "youtube":
                        res = youtube.upload(page, video, title, desc, tags, None if now_override else when,
                                             ((page.get("platforms") or {}).get("youtube") or {}).get("privacy", "public"))
                    elif plat == "instagram":
                        res = instagram.publish(page, video, desc)
                    else:
                        raise StepError(f"unknown platform {plat}")
                    post = {"post_id": f"{it['slot_id']}.{plat}", "page": page["id"], "platform": plat,
                            "slot_id": it["slot_id"], "moment_id": it["moment_id"], "source_id": it["source_id"],
                            "s": it["s"], "e": it["e"], "kind": it["kind"], "teacher": it.get("teacher"),
                            "template": it["template"], "track": rec.get("track"), "hook": it.get("hook"),
                            "overlays_key": ",".join(o["asset"] for o in rec.get("overlays", [])),
                            "render_id": it["render_id"], "scheduled_for": it["when"],
                            "posted_at": res.get("publish_at") or now_iso(), **res}
                    pages.record_post(post)
                    fresh.setdefault("posted", {})[plat] = {k: res.get(k) for k in ("remote_id", "url", "status")}
                    if all(p in fresh["posted"] for p in pages.platforms(page)):
                        fresh["status"] = "posted"
                    queue.save(fresh, f"posted to {plat}", url=res.get("url"))
                    log(f"publish: {it['slot_id']} on {plat}: {res.get('url')} ({res.get('status')})")
                    done.append(post)
            except catalog.Busy as e:
                log(str(e))
            except StepError as e:
                log(f"publish: {it['slot_id']} → {plat} FAILED: {e}")
                fresh = queue.get(it["slot_id"])
                queue.save(fresh, f"post to {plat} failed", problem=str(e)[:400])
    return done
