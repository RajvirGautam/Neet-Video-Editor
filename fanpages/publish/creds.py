"""Credentials and a small HTTP helper for the platform APIs (stdlib only, so it runs anywhere).

Tokens live on each machine, never in the repo: <HOME>/credentials/<page id>.<platform>.json
(<HOME> = the tools folder, see config.py). The YouTube OAuth client file downloaded from
Google Cloud goes to <HOME>/credentials/youtube_client_secret.json (or set
`youtube_client_secret` in settings.local.json). Copy the credentials folder to another
machine to let it post too, or run `fp auth` there.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .. import config
from ..util import StepError, read_json, write_json

CREDS = config.HOME / "credentials"


def path(page_id: str, platform: str) -> Path:
    return CREDS / f"{page_id}.{platform}.json"


def load(page_id: str, platform: str) -> dict:
    c = read_json(path(page_id, platform))
    if not c:
        raise StepError(f"{page_id} is not connected to {platform} on this machine. Run `fp auth {platform} --page {page_id}`.")
    return c


def save(page_id: str, platform: str, data: dict) -> None:
    CREDS.mkdir(parents=True, exist_ok=True)
    write_json(path(page_id, platform), data)
    try:
        path(page_id, platform).chmod(0o600)
    except OSError:
        pass


class HTTPError(StepError):
    def __init__(self, code: int, body: str, url: str):
        super().__init__(f"HTTP {code} from {url.split('?')[0]}: {body[:600]}")
        self.code, self.body = code, body


def http(method: str, url: str, headers: dict | None = None, data=None, form: dict | None = None,
         json_body=None, timeout: int = 120, retries: int = 3, want_headers: bool = False):
    """JSON in/out with retries on 429/5xx and connection errors. Returns parsed JSON (and headers)."""
    headers = dict(headers or {})
    headers.setdefault("User-Agent", "fanpages")
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json; charset=UTF-8"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8", "replace")
                out = json.loads(body) if body.strip().startswith(("{", "[")) else {"_raw": body}
                return (out, dict(r.headers), r.status) if want_headers else out
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 308 and want_headers:                 # YouTube: "resume incomplete"
                return {}, dict(e.headers), 308
            if (e.code == 429 or e.code >= 500) and attempt < retries:
                time.sleep(2 ** attempt * 3)
                continue
            raise HTTPError(e.code, body, url)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt < retries:
                time.sleep(2 ** attempt * 3)
                continue
            raise StepError(f"could not reach {url.split('?')[0]}: {e}")
