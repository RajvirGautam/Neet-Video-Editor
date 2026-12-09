"""Instagram Reels through the Instagram Graph API (content publishing), resumable upload.

The usual way to post is the studio dashboard (Channels → Connect an Instagram account, then
Upload; supabase/functions/uploads). This is the command-line route for `fp publish`.

Needs, per page: the Instagram account as Business or Creator, invited as an Instagram Tester of
the Meta app "Arivihan Neet Reels" (new Meta apps only get "Unified login", Facebook Login for
Business). Its login gives a system-user token that never expires, with instagram_basic +
instagram_content_publish. Save it with:
    fp auth instagram --page <id> --token <token> [--ig-user-id <id>]
Without --ig-user-id, the token's only Instagram account is used (from
/me/assigned_instagram_accounts); with several, name one. An older long-lived user token
(about 60 days) works too; `fp doctor` warns when one is close to expiry.

Flow: create a REELS container with upload_type=resumable → send the file to the upload URL
Meta returns → wait until the container is FINISHED → publish → read the permalink.
Instagram's API has no scheduled publishing, so the post goes out when `fp publish` runs at
or after the slot (run `fp publish --live --loop` on one machine).
"""
from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

from .. import config
from ..util import StepError, log
from . import creds

GRAPH = "https://graph.facebook.com"


def version() -> str:
    return config.settings().get("instagram_graph_version", "v23.0")


def authorize(page_id: str, token: str, ig_user_id: str | None) -> dict:
    v = version()
    if not ig_user_id:                       # a system-user token lists the Instagram accounts it was given
        try:
            got = creds.http("GET", f"{GRAPH}/{v}/me/assigned_instagram_accounts?fields=id,username&access_token={token}").get("data", [])
        except StepError:
            got = []
        if len(got) != 1:
            names = ", ".join(f"{a.get('username')} ({a.get('id')})" for a in got)
            raise StepError("give --ig-user-id" + (f": this token has {names}" if got else
                            " (the token lists no Instagram account by itself)"))
        ig_user_id = str(got[0]["id"])
    me = creds.http("GET", f"{GRAPH}/{v}/{ig_user_id}?fields=id,username&access_token={token}")
    dbg = {}
    try:
        dbg = creds.http("GET", f"{GRAPH}/{v}/debug_token?input_token={token}&access_token={token}").get("data", {})
    except StepError:
        pass
    exp = dbg.get("expires_at") or dbg.get("data_access_expires_at")
    rec = {"access_token": token, "ig_user_id": ig_user_id, "username": me.get("username"),
           "expires_at": dt.datetime.fromtimestamp(exp).isoformat() if exp else None,
           "authorized": dt.datetime.now().isoformat()}
    creds.save(page_id, "instagram", rec)
    log(f"instagram: {page_id} connected to @{rec['username']}" + (f", token valid until {rec['expires_at'][:10]}" if exp else ""))
    return rec


def publish(page: dict, video: Path, caption: str) -> dict:
    c = creds.load(page["id"], "instagram")
    v, tok, uid = version(), c["access_token"], c["ig_user_id"]
    want = ((page.get("platforms") or {}).get("instagram") or {}).get("ig_user_id")
    if want and want != uid:
        raise StepError(f"{page['id']}: token is for ig user {uid}, but pages.json says {want}")
    box = creds.http("POST", f"{GRAPH}/{v}/{uid}/media", form={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
        "share_to_feed": "true", "access_token": tok})
    cid, uri = box.get("id"), box.get("uri")
    if not cid or not uri:
        raise StepError(f"Instagram did not create an upload container: {str(box)[:300]}")
    size = video.stat().st_size
    up = creds.http("POST", uri, data=video.read_bytes(), timeout=900, headers={
        "Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(size),
        "Content-Type": "application/octet-stream"})
    if not up.get("success", True):
        raise StepError(f"Instagram upload failed: {str(up)[:300]}")
    for _ in range(90):                                        # up to ~15 minutes of processing
        st = creds.http("GET", f"{GRAPH}/{v}/{cid}?fields=status_code,status&access_token={tok}")
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise StepError(f"Instagram could not process the video: {st.get('status')}")
        time.sleep(10)
    else:
        raise StepError("Instagram was still processing the video after 15 minutes; try `fp publish` again")
    pub = creds.http("POST", f"{GRAPH}/{v}/{uid}/media_publish", form={"creation_id": cid, "access_token": tok})
    mid = pub.get("id")
    if not mid:
        raise StepError(f"Instagram did not publish: {str(pub)[:300]}")
    link = creds.http("GET", f"{GRAPH}/{v}/{mid}?fields=permalink&access_token={tok}").get("permalink")
    return {"remote_id": mid, "url": link, "status": "published"}


def stats(page_id: str, ids: list[str]) -> dict:
    c = creds.load(page_id, "instagram")
    v, tok = version(), c["access_token"]
    out = {}
    for mid in ids:
        row = {}
        for metrics in ("views,reach,likes,comments,shares,saved,total_interactions",
                        "plays,reach,likes,comments,shares,saved,total_interactions"):
            try:
                r = creds.http("GET", f"{GRAPH}/{v}/{mid}/insights?metric={metrics}&access_token={tok}", retries=1)
                for m in r.get("data", []):
                    row[m["name"]] = (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value"))
                break
            except StepError:
                continue
        if "plays" in row and "views" not in row:
            row["views"] = row.pop("plays")
        out[mid] = row
    return out


def token_days_left(page_id: str) -> float | None:
    c = creds.load(page_id, "instagram")
    if not c.get("expires_at"):
        return None
    return (dt.datetime.fromisoformat(c["expires_at"]) - dt.datetime.now()).total_seconds() / 86400
