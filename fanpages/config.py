"""Paths and settings — the same code on Windows, macOS and Linux.

Settings: config/settings.json (shared, in git) → config/settings.local.json (this machine
only, git-ignored) → FANPAGES_<KEY> environment variables.

Three places on disk:
  DATA   — the shared results: one folder per source video (transcripts, moments, step
           records). Defaults to <repo>/data. Point `data_dir` at a shared folder (Google
           Drive, Dropbox, a NAS or network share) and every machine works on one library.
  HOME   — this machine's tools and scratch space, outside the repo so every clone on the
           machine shares them: whisper.cpp, ffmpeg and the model on Windows, and the
           working audio (16 kHz WAV, pieces, resume points) that should never be synced.
             Windows  %LOCALAPPDATA%\\FanPageFactory
             macOS    ~/Library/Application Support/FanPageFactory
             Linux    ~/.local/share/fanpagefactory
  footage — wherever the raw videos are; `footage_roots` (default <repo>/footage). Read in
           place, never copied.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import socket
import sys
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config"
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"

if IS_WIN:
    HOME = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "FanPageFactory"
elif IS_MAC:
    HOME = Path.home() / "Library" / "Application Support" / "FanPageFactory"
else:
    HOME = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "fanpagefactory"
HOME = Path(os.environ.get("FANPAGES_HOME", HOME))
BIN = HOME / "bin"
MODELS = HOME / "models"
LOCAL_WORK = HOME / "work"


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


@lru_cache(maxsize=1)
def settings() -> dict:
    s = _read(CONFIG / "settings.json")
    s.update(_read(CONFIG / "settings.local.json"))
    for key, val in list(s.items()):
        env = os.environ.get(f"FANPAGES_{key.upper()}")
        if env is None:
            continue
        if isinstance(val, bool):
            s[key] = env.lower() in ("1", "true", "yes")
        elif isinstance(val, int):
            s[key] = int(env)
        elif isinstance(val, float):
            s[key] = float(env)
        elif isinstance(val, list):
            s[key] = [x.strip() for x in env.split(",") if x.strip()]
        else:
            s[key] = env
    return {k: v for k, v in s.items() if not k.startswith("_")}


def get(key: str):
    return settings()[key]


def _path(p: str) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(str(p))))
    return p if p.is_absolute() else REPO / p


DATA = _path(os.environ.get("FANPAGES_DATA_DIR") or settings().get("data_dir") or "data")
SOURCES = DATA / "sources"          # one folder per source video, named by its id
PREVIEWS = DATA / "previews"
MOMENTS_INDEX = DATA / "moments.json"
REVIEW_PAGE = DATA / "review.html"


def machine() -> str:
    """This machine's name in claims and records. Override with `machine_name`."""
    name = settings().get("machine_name") or socket.gethostname().split(".")[0]
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in name) or "machine"


def platform_tag() -> str:
    return f"{platform.system()}-{platform.machine()}".lower()


def footage_roots() -> list[Path]:
    return [_path(r) for r in get("footage_roots")]


def whisper_model_path() -> Path:
    """The configured model; if it is only a file name, look in the usual places."""
    p = Path(os.path.expandvars(os.path.expanduser(str(get("whisper_model")))))
    if p.is_absolute() or p.parent != Path("."):
        return p
    for d in (MODELS, Path.home() / "whisper-models"):
        if (d / p.name).exists():
            return d / p.name
    return MODELS / p.name


def whisper_threads() -> int:
    t = int(settings().get("whisper_threads") or 0)
    return t if t > 0 else max(2, min(16, (os.cpu_count() or 4) - 1))


@lru_cache(maxsize=1)
def kinds() -> list[dict]:
    return _read(CONFIG / "kinds.json")["kinds"]


def kind_names() -> list[str]:
    return [k["name"] for k in kinds()]


def moments_prompt() -> str:
    return (CONFIG / "prompts" / "moments.md").read_text(encoding="utf-8")


def moments_config_hash() -> str:
    """Changes whenever anything that shapes the moment picks changes, so old picks show as stale."""
    s = settings()
    parts = [json.dumps(kinds(), sort_keys=True), moments_prompt()] + [
        str(s[k]) for k in ("moment_min_s", "moment_max_s", "window_s", "window_overlap_s", "llm_model",
                                "line_gap_s", "line_max_s")]
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()[:10]


def source_dir(source_id: str) -> Path:
    d = SOURCES / source_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def local_dir(source_id: str) -> Path:
    """This machine's scratch space for one source (audio, pieces, resume point). Never shared."""
    d = LOCAL_WORK / source_id
    d.mkdir(parents=True, exist_ok=True)
    return d
