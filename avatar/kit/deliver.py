"""`av deliver <slug>`: send the finished reel to the Reels Studio dashboard, into To review.

It talks to the studio's `avatar` function (supabase/functions/avatar) with a DELIVERY TOKEN: a key that
can only add or update avatar reels, nothing else. This machine never holds the database's own keys.
avatar/settings.local.json (not in git) holds:
    "studio_url":     "https://<project>.supabase.co/functions/v1/avatar"
    "delivery_token": "<from the person who runs the studio>"
    "your_name":      "<shown on the dashboard as who made it>"

Steps: the checks must pass (or be waived with a reason) → the gates (docs/GATES.md) must have passed on
these exact bytes, or they run now → `start` returns upload addresses for this version → the MP4, the 720p
preview and the thumbnail are uploaded → `finish` puts the reel in To review with its title, caption,
hashtags, script, check results and the gates' report (extra.gates). Sending the same slug again (after Ask for
changes) makes a new version of the same reel; the dashboard keeps one row per reel.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from .common import STUDIO_PAGE, KitError, character, log, read_json, settings
from .plan import no_emoji


def _cfg() -> tuple[str, str]:
    s = settings()
    url, tok = s.get("studio_url"), s.get("delivery_token")
    if not url or not tok:
        raise KitError("delivery isn't set up on this machine: put \"studio_url\" and \"delivery_token\" in "
                       "avatar/settings.local.json (ask whoever runs the studio for them; see avatar/README.md)")
    return url, tok


def call(body: dict) -> dict:
    url, tok = _cfg()
    req = urllib.request.Request(url, data=json.dumps({**body, "token": tok}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error")
        except Exception:
            msg = None
        raise KitError(f"the studio said: {msg or e}") from None
    except urllib.error.URLError as e:
        raise KitError(f"can't reach the studio ({e.reason}); check the internet connection") from None


def _put(url: str, f: Path, ctype: str) -> None:
    req = urllib.request.Request(url, data=f.read_bytes(), method="PUT", headers={"Content-Type": ctype, "x-upsert": "true", "cache-control": "max-age=31536000"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            r.read()
    except urllib.error.HTTPError as e:
        raise KitError(f"uploading {f.name} failed: {e.code} {e.read().decode()[:300]}") from None


def deliver(rdir: Path, slug: str, waive: dict[str, str]) -> dict:
    meta = read_json(rdir / "meta.json") or {}
    cj = read_json(rdir / "checks.json") or {}
    if not cj.get("final"):
        raise KitError(f"run `av check {slug}` first")
    if waive.get("face"):
        raise KitError("the face check is never waived: a reel under 0.90 is the wrong avatar or a HeyGen glitch")
    failed = [c for c in cj["final"] if not c["ok"] and c["name"] not in waive]
    if failed:
        raise KitError("these checks failed: " + "; ".join(f"{c['label']} {c['value']} (needs {c['need']})" for c in failed)
                       + ". Fix them, or waive one with --waive name=\"why\" if the person accepted it.")
    title, caption = (meta.get("title") or "").strip(), (meta.get("caption") or "").strip()
    tags = [t.lower().lstrip("#") for t in meta.get("hashtags") or [] if t.strip("# ")]
    if not title or not caption or not tags:
        raise KitError("fill in title, caption and hashtags in meta.json first (the dashboard needs them to pass it)")
    if len(title) > 100:
        raise KitError(f"the title is {len(title)} characters; YouTube takes 100")
    ch = character(meta["teacher"])
    out = rdir / "out"
    files = {"video": (out / f"{slug}.mp4", "video/mp4"), "preview": (out / "preview.mp4", "video/mp4"),
             "thumb": (out / "thumb.jpg", "image/jpeg")}
    for k, (f, _) in files.items():
        if not f.exists():
            raise KitError(f"{f} is missing: run `av render {slug}` again")
    # the gates: a passing report for THESE bytes (a re-render or a waiver given now means they run again)
    import gates
    from .checks import run_gates
    rep = None if waive else gates.verify(files["video"][0], "marketing")
    if rep is None:
        log("deliver: running the gates…")
        run_gates(rdir, slug, waive)
    try:
        rep = gates.verify_or_raise(files["video"][0], "marketing")
    except gates.GateError as e:
        raise KitError(f"not delivered: {e}") from None
    rid = f"avatar-{slug}"
    st = call({"action": "start", "id": rid, "sizes": {k: f.stat().st_size for k, (f, _) in files.items()}})
    for k, (f, ctype) in files.items():
        log(f"deliver: uploading {k} ({f.stat().st_size / 1e6:.1f} MB)…")
        _put(st["uploads"][k], f, ctype)
    plan = read_json(rdir / "plan.json") or {}
    take = read_json(rdir / "take.json") or {}
    script = (rdir / "script.txt").read_text(encoding="utf-8").strip()
    checks = [{**c, **({"waived": waive[c["name"]]} if c["name"] in waive else {})} for c in cj["final"]]
    who = (settings().get("your_name") or meta.get("made_by") or "").strip()[:40]
    from .checks import loudness
    from .common import ffprobe
    lufs, _ = loudness(files["video"][0])
    res = call({"action": "finish", "id": rid, "v": st["v"], "subject": ch["display"], "title": title, "caption": caption,
                "hashtags": tags[:30], "on_screen_text": no_emoji((plan.get("title") or {}).get("text", ""))[:120],
                "duration": round(ffprobe(files["video"][0])["duration"], 2), "loudness": round(lufs, 1), "who": who,
                "extra": {"avatar": {"teacher": ch["id"], "format": meta.get("format", "other"), "made_by": who,
                                     "approved_by": meta.get("approved_by", ""), "script": script[:6000], "version": st["v"],
                                     "brief": meta.get("brief", ""), "stage": "delivered", "message": "",
                                     "checks": checks},
                          "gates": gates.compact(rep)}})
    res["link"] = f"{STUDIO_PAGE}/#/reel/{rid}"
    return res


def status(slug: str | None = None) -> list[dict]:
    return call({"action": "status", **({"id": f"avatar-{slug}"} if slug else {})}).get("reels", [])
