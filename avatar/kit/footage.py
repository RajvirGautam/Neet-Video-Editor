"""Real Kota footage of a teacher, for cutaways: `av footage <teacher>` lists it, a beat names a clip by its
Drive id ({"drive": "<id>", "kind": "footage", "start": 3.0}) and the kit fetches that one clip.

The list comes from config/footage/kota_labels.json (every clip of the Kota launch night, labelled, with
the faculty the face matcher recognised in it). THE MATCHER CAN BE FOOLED by banners, standees and
posters (it once "recognised" Mahesh Kumar in a printed standee), so every cutaway of a teacher is
checked by eye on the review sheet before the render: the face on screen must be the person named.

Drive is the read-only master copy. A clip Drive refuses ("Quota exceeded": it was downloaded a lot
recently) is not worked around: pick another clip, or try again the next day.
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from .common import REPO, WORK, KitError, character, log

LABELS = REPO / "config" / "footage" / "kota_labels.json"
CACHE = WORK / "_footage"


def clips_of(teacher: str) -> list[dict]:
    ch = character(teacher)
    name = ch.get("footage_name") or ch["display"]
    data = json.loads(LABELS.read_text(encoding="utf-8"))
    out = []
    for c in data.get("clips", []):
        hit = next((f for f in c.get("faculty") or [] if f.get("name") == name), None)
        lab = c.get("label") or {}
        if not hit or not lab.get("usable", True):
            continue
        out.append({"drive": c["id"], "file": c.get("path"), "seconds": c.get("duration"), "orientation": c.get("orientation"),
                    "face_score": hit.get("best"), "on_screen": f"{hit.get('first')}–{hit.get('last')} s",
                    "setting": lab.get("setting"), "summary": lab.get("summary", "")[:200],
                    "best": [f"{m['from']}–{m['to']} s: {m['why']}" for m in lab.get("best_moments") or []][:2]})
    out.sort(key=lambda x: -(x["face_score"] or 0))
    return out


def local_copy(drive_id: str) -> Path:
    from fanpages.library import DRIVE_DL, drive_refusal
    CACHE.mkdir(parents=True, exist_ok=True)
    have = sorted(CACHE.glob(f"{drive_id}.*"))
    have = [p for p in have if not p.name.endswith(".part")]
    if have:
        return have[0]
    why = drive_refusal(drive_id)
    if why:
        raise KitError(f"Google Drive won't serve clip {drive_id} right now ({why}). Don't work around it: "
                       "pick another clip, or try again tomorrow.")
    dest = CACHE / f"{drive_id}.mov"
    part = dest.with_name(dest.name + ".part")
    log(f"footage: downloading {drive_id} from Drive…")
    req = urllib.request.Request(DRIVE_DL.format(drive_id), headers={"User-Agent": "arivihan-avatar-kit"})
    with urllib.request.urlopen(req, timeout=300) as r, part.open("wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    part.replace(dest)
    return dest
