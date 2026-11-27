"""YouTube Shorts: OAuth (installed-app flow), resumable upload, scheduled publishing, stats.

Setup once (see README § Posting):
  1. A Google Cloud project with the YouTube Data API v3 enabled, and an OAuth client of type
     "Desktop app". Download its JSON to <HOME>/credentials/youtube_client_secret.json.
  2. `fp auth youtube --page <id>`: a browser opens, sign in with the channel's Google account.
     The refresh token is saved for that page on this machine.
Google caps a new project at roughly six uploads a day and keeps uploads private until the
project passes its audit; ten pages need the audit (see the overview page).

A Short = a vertical video up to 3 minutes. When the slot is in the future the video is
uploaded as private with publishAt = the slot, and YouTube makes it public at that time, so
the machine does not need to be awake at the slot.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import http.server
import json
import os
import secrets
import threading
import urllib.parse
import webbrowser
from pathlib import Path

from .. import config
from ..util import StepError, log
from . import creds

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CHUNK = 8 * 1024 * 1024


def client() -> dict:
    p = Path(os.path.expanduser(config.settings().get("youtube_client_secret") or
                                str(creds.CREDS / "youtube_client_secret.json")))
    try:
        data = json.loads(p.read_text())
    except FileNotFoundError:
        raise StepError(f"No YouTube OAuth client at {p}. Create a Desktop-app OAuth client in Google Cloud "
                        "(YouTube Data API v3 enabled) and save its JSON there.")
    c = data.get("installed") or data.get("web") or data
    return {"client_id": c["client_id"], "client_secret": c.get("client_secret", "")}


def authorize(page_id: str) -> dict:
    """Browser sign-in for one page's channel; stores the refresh token on this machine."""
    c = client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h3>Done. You can close this tab and go back to the terminal.</h3>".encode())

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = AUTH + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    log(f"youtube: opening the browser to sign in for {page_id}. If it does not open, visit:\n{url}")
    webbrowser.open(url)
    th = threading.Thread(target=srv.handle_request, daemon=True)
    th.start()
    th.join(timeout=600)
    srv.server_close()
    if got.get("state") != state or "code" not in got:
        raise StepError(f"sign-in did not complete ({got.get('error', 'no answer within 10 minutes')})")
    tok = creds.http("POST", TOKEN, form={"code": got["code"], "client_id": c["client_id"],
                                          "client_secret": c["client_secret"], "redirect_uri": redirect,
                                          "grant_type": "authorization_code", "code_verifier": verifier})
    if "refresh_token" not in tok:
        raise StepError("Google returned no refresh token; remove the app's access at myaccount.google.com and retry")
    ch = creds.http("GET", f"{API}/channels?part=id,snippet&mine=true",
                    headers={"Authorization": f"Bearer {tok['access_token']}"})
    item = (ch.get("items") or [{}])[0]
    rec = {"refresh_token": tok["refresh_token"], "channel_id": item.get("id"),
           "channel_title": (item.get("snippet") or {}).get("title"), "authorized": dt.datetime.now().isoformat()}
    creds.save(page_id, "youtube", rec)
    log(f"youtube: {page_id} connected to channel {rec['channel_title']} ({rec['channel_id']})")
    return rec


def access_token(page_id: str) -> str:
    c, saved = client(), creds.load(page_id, "youtube")
    tok = creds.http("POST", TOKEN, form={"client_id": c["client_id"], "client_secret": c["client_secret"],
                                          "refresh_token": saved["refresh_token"], "grant_type": "refresh_token"})
    return tok["access_token"]


def upload(page: dict, video: Path, title: str, description: str, tags: list[str], when: dt.datetime | None,
           privacy: str = "public") -> dict:
    """Uploads one Short. `when` in the future → private + publishAt (YouTube publishes it then)."""
    saved = creds.load(page["id"], "youtube")
    want_ch = ((page.get("platforms") or {}).get("youtube") or {}).get("channel_id")
    if want_ch and saved.get("channel_id") and want_ch != saved["channel_id"]:
        raise StepError(f"{page['id']}: signed in to channel {saved['channel_id']}, but pages.json says {want_ch}")
    token = access_token(page["id"])
    now = dt.datetime.now(dt.timezone.utc)
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False, "embeddable": True}
    if when and when.astimezone(dt.timezone.utc) > now + dt.timedelta(minutes=15):
        status = {**status, "privacyStatus": "private",
                  "publishAt": when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    meta = {"snippet": {"title": title[:100], "description": description[:4900], "tags": tags[:30],
                        "categoryId": str(page.get("youtube_category", "27")), "defaultLanguage": "hi",
                        "defaultAudioLanguage": "hi"},
            "status": status}
    size = video.stat().st_size
    _, h, _ = creds.http("POST", f"{UPLOAD}?uploadType=resumable&part=snippet,status", json_body=meta,
                         headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Type": "video/mp4",
                                  "X-Upload-Content-Length": str(size)}, want_headers=True)
    loc = h.get("Location") or h.get("location")
    if not loc:
        raise StepError("YouTube gave no upload URL")
    sent = 0
    with video.open("rb") as f:
        while sent < size:
            f.seek(sent)
            buf = f.read(CHUNK)
            end = sent + len(buf) - 1
            out, hh, code = creds.http("PUT", loc, data=buf, want_headers=True, timeout=600,
                                       headers={"Authorization": f"Bearer {token}", "Content-Type": "video/mp4",
                                                "Content-Range": f"bytes {sent}-{end}/{size}"})
            if code == 308:
                r = hh.get("Range") or hh.get("range")
                sent = int(r.split("-")[1]) + 1 if r else sent
                log(f"youtube: uploaded {sent / size * 100:.0f}%")
                continue
            vid = out.get("id")
            if not vid:
                raise StepError(f"YouTube upload finished without a video id: {str(out)[:300]}")
            return {"remote_id": vid, "url": f"https://youtube.com/shorts/{vid}",
                    "status": "scheduled" if "publishAt" in status else "published",
                    "publish_at": status.get("publishAt")}
    raise StepError("YouTube upload ended early")


def stats(page_id: str, ids: list[str]) -> dict:
    token = access_token(page_id)
    out = {}
    for i in range(0, len(ids), 50):
        r = creds.http("GET", f"{API}/videos?part=statistics,status&id={','.join(ids[i:i + 50])}",
                       headers={"Authorization": f"Bearer {token}"})
        for it in r.get("items", []):
            s = it.get("statistics", {})
            out[it["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                             "comments": int(s.get("commentCount", 0)),
                             "privacy": it.get("status", {}).get("privacyStatus")}
    return out
