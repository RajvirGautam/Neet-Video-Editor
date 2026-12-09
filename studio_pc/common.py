"""Shared pieces: settings, the log, calls to the studio's Edge Functions, file transfers, git, staying awake."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PKG = Path(__file__).resolve().parent
REPO = PKG.parent
if str(REPO) not in sys.path:                      # gates/ and fanpages/ live beside it
    sys.path.insert(0, str(REPO))
SETTINGS = PKG / "settings.local.json"
STUDIO_PAGE = "https://arivihan-reels-studio-cn9.pages.dev"
DEFAULTS = {
    "cloud_url": "",
    "pyq_token": "",
    "storage_token": "",
    "cloud_publishable_key": "",                  # the page's public key: enough to MIRROR (read-only) before the
                                                  # storage function is deployed; never enough to remove anything
    "your_name": "Studio PC",
    "storage_root": "D:/ReelsStudio",
    "cloud_keep_videos": 10,
    "cloud_budget_mb": 450,
    "server_port": 8770,
    "server_host": "0.0.0.0",                      # every network card: the office reaches it on the LAN
    "server_url": "",                             # what the dashboard links to; worked out when empty
    "mirror_every_s": 120,
    "auto_update": True,
}
NOW: dict = {"busy": "", "note": "", "started": time.time()}   # what the heartbeats and /api/status say
_LOCK = threading.Lock()


class PcError(Exception):
    """A problem with a plain-words message the team (or the log) can act on."""


# ── settings ─────────────────────────────────────────────────────────────────
def settings_file() -> Path:
    return Path(os.environ.get("STUDIO_PC_SETTINGS") or SETTINGS)


def settings() -> dict:
    s = dict(DEFAULTS)
    f = settings_file()
    if f.exists():
        try:
            s.update({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if not k.startswith("_")})
        except ValueError as e:
            raise PcError(f"{f} isn't valid JSON ({e})") from None
    s["cloud_url"] = str(s.get("cloud_url") or "").rstrip("/")
    return s


def root() -> Path:
    """The archive's folder. Refuses a drive that isn't there (a missing D: must never look like an empty archive)."""
    r = Path(settings()["storage_root"])
    anchor = Path(r.anchor or ".")
    if not anchor.exists():
        raise PcError(f"the archive's drive {r.anchor} isn't there; plug it in or change storage_root in {settings_file()}")
    r.mkdir(parents=True, exist_ok=True)
    return r


def can(part: str) -> bool:
    """Is this part set up? 'pyq' needs pyq_token, 'storage' storage_token; both need cloud_url."""
    s = settings()
    return bool(s["cloud_url"] and s.get(f"{part}_token"))


def can_read() -> bool:
    """Can the mirror read the cloud? Through the storage function, or read-only with the page's public key."""
    s = settings()
    return bool(s["cloud_url"] and (s.get("storage_token") or s.get("cloud_publishable_key")))


def rest_get(path: str, timeout: int = 60):
    """A read through Supabase's REST API with the page's public key (what the dashboard itself can read)."""
    s = settings()
    key = s.get("cloud_publishable_key")
    if not s["cloud_url"] or not key:
        raise PcError("no cloud_publishable_key in the settings")
    req = urllib.request.Request(f"{s['cloud_url']}/rest/v1/{path}",
                                 headers={"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        raise PcError(f"the cloud said ({e.code}): {e.read().decode(errors='replace')[:200]}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise PcError(f"can't reach the studio ({getattr(e, 'reason', e)}); check the internet connection") from None


# ── the log ──────────────────────────────────────────────────────────────────
def log(msg: str) -> None:
    line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    with _LOCK:
        try:
            print(line, flush=True)
        except UnicodeEncodeError:                 # a cp1252 console without PYTHONUTF8
            print(line.encode("ascii", "replace").decode(), flush=True)
        try:
            d = root() / "_logs"
            d.mkdir(parents=True, exist_ok=True)
            f = d / "studio_pc.log"
            if f.exists() and f.stat().st_size > 5_000_000:
                f.replace(d / "studio_pc.1.log")
            with f.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except (OSError, PcError):
            pass


# ── JSON files ───────────────────────────────────────────────────────────────
def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def write_json(p: Path, data) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def parse_time(s) -> dt.datetime | None:
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


# ── the studio's Edge Functions ──────────────────────────────────────────────
def call(fn: str, body: dict, timeout: int = 120) -> dict:
    """POST {token, action, …} to supabase/functions/<fn> ('pyq' or 'storage')."""
    s = settings()
    tok = s.get(f"{fn}_token")
    if not s["cloud_url"] or not tok:
        raise PcError(f"the {fn} part isn't set up: put cloud_url and {fn}_token in {settings_file()} "
                      "(scripts/cloud.sh pc-settings on the studio Mac prints them)")
    req = urllib.request.Request(f"{s['cloud_url']}/functions/v1/{fn}", method="POST",
                                 data=json.dumps({**body, "token": tok}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error")
        except Exception:                          # noqa: BLE001
            msg = None
        err = PcError(f"the studio said ({e.code}): {msg or e.reason}")
        err.code = e.code                          # type: ignore[attr-defined]
        raise err from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise PcError(f"can't reach the studio ({getattr(e, 'reason', e)}); check the internet connection") from None


def public_url(path: str, bucket: str = "reels") -> str:
    return f"{settings()['cloud_url']}/storage/v1/object/public/{bucket}/{urllib.parse.quote(path)}"


def head_size(url: str) -> int | None:
    """The file's size as the bucket serves it (None when it isn't there)."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as r:
            n = r.headers.get("Content-Length")
            return int(n) if n is not None else None
    except urllib.error.HTTPError:
        return None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise PcError(f"can't reach the studio's files ({getattr(e, 'reason', e)})") from None


def download(url: str, dest: Path, max_bytes: int = 2_000_000_000, tries: int = 3) -> int:
    """Stream `url` to `dest` (through dest.part). The size must match Content-Length. Returns the bytes."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                want = r.headers.get("Content-Length")
                want = int(want) if want is not None else None
                if want and want > max_bytes:
                    raise PcError(f"{dest.name} is {want / 1e6:.0f} MB, more than expected")
                n = 0
                with part.open("wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        n += len(chunk)
                        if n > max_bytes:
                            raise PcError(f"{dest.name} is bigger than expected")
                        f.write(chunk)
            if want is not None and n != want:
                raise PcError(f"{dest.name}: got {n} of {want} bytes")
            os.replace(part, dest)
            return n
        except urllib.error.HTTPError as e:
            part.unlink(missing_ok=True)
            raise PcError(f"downloading {dest.name}: {e.code} {e.reason}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, PcError, OSError) as e:
            part.unlink(missing_ok=True)
            last = e
            time.sleep(2 + 3 * attempt)
    raise PcError(f"downloading {dest.name} failed: {getattr(last, 'reason', last)}")


def put(url: str, f: Path, ctype: str) -> None:
    """Upload a file to a signed upload address (streamed, never read whole into memory)."""
    size = f.stat().st_size
    with f.open("rb") as fh:
        req = urllib.request.Request(url, data=fh, method="PUT", headers={
            "Content-Type": ctype, "Content-Length": str(size), "x-upsert": "true",
            "cache-control": "max-age=31536000"})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                r.read()
        except urllib.error.HTTPError as e:
            raise PcError(f"uploading {f.name} failed: {e.code} {e.read().decode(errors='replace')[:300]}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise PcError(f"uploading {f.name} failed: {getattr(e, 'reason', e)}") from None


# ── this machine ─────────────────────────────────────────────────────────────
def disk_free_gb(p: Path | None = None) -> float:
    try:
        return round(shutil.disk_usage(p or root()).free / 1e9, 1)
    except (OSError, PcError):
        return 0.0


def lan_url() -> str:
    """The address the office reaches the local server at (server_url in the settings wins)."""
    s = settings()
    if s.get("server_url"):
        return str(s["server_url"]).rstrip("/")
    ip = "127.0.0.1"
    try:                                           # the card that would carry traffic out (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.connect(("10.255.255.255", 1))
            ip = u.getsockname()[0]
    except OSError:
        pass
    return f"http://{ip}:{int(NOW.get('port') or s['server_port'])}"


def stay_awake() -> None:
    """The PC must not sleep while the service runs (requests would wait, the office would lose the server)."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    elif sys.platform == "darwin":
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])


def git(*args: str, timeout: int = 120) -> str:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise PcError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def version() -> str:
    try:
        return git("rev-parse", "--short", "HEAD")
    except Exception:                              # noqa: BLE001
        return ""
