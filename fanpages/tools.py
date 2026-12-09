"""Finding and installing the outside tools: ffmpeg, ffprobe, whisper.cpp and the whisper model.

`python -m fanpages setup` gets a fresh machine ready:
  macOS    Homebrew: `brew install ffmpeg whisper-cpp` (Metal GPU on Apple Silicon).
  Windows  downloads the pinned whisper.cpp build from GitHub (`whisper_build` in settings):
           the CUDA build when an NVIDIA GPU is present, plus the CPU (BLAS) build as a
           fallback, and ffmpeg from gyan.dev. Nothing needs admin rights.
  Linux    downloads the pinned whisper.cpp Ubuntu build; ffmpeg comes from the package manager.
  All      downloads the model from Hugging Face (resumable), unless it is already in
           ~/whisper-models or the tools folder.
Then every installed whisper build is smoke-tested and the first that runs is recorded in
<HOME>/tools.json, so a broken GPU runtime falls back to the CPU instead of failing later.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request
import wave
import zipfile
from pathlib import Path

from . import config
from .util import StepError, log, read_json, write_json

MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{name}"
RELEASE_API = "https://api.github.com/repos/ggml-org/whisper.cpp/releases/tags/{tag}"
FFMPEG_WIN = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
UA = {"User-Agent": "fanpages-setup"}
TOOLS_FILE = config.HOME / "tools.json"
EXE = ".exe" if config.IS_WIN else ""


# ── finding tools ─────────────────────────────────────────────────────────────
def _candidates(name: str) -> list[Path]:
    c = [config.BIN / "ffmpeg" / f"{name}{EXE}"]
    if config.IS_MAC:
        c += [Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name]
    return c


def find(name: str) -> str:
    """ffmpeg / ffprobe: the tools folder first, then PATH, then Homebrew's folders."""
    for p in _candidates(name)[:1]:
        if p.exists():
            return str(p)
    exe = shutil.which(name)
    if exe:
        return exe
    for p in _candidates(name)[1:]:
        if p.exists():
            return str(p)
    raise StepError(f"{name} is not installed. Run `python -m fanpages setup` (or the setup script for your OS).")


def whisper_cli() -> str:
    """The whisper-cli that passed setup's smoke test; else an explicit path in settings; else PATH."""
    explicit = config.settings().get("whisper_cli") or ""
    if explicit and explicit != "whisper-cli":
        p = Path(os.path.expanduser(explicit))
        if p.exists():
            return str(p)
    rec = read_json(TOOLS_FILE, {}) or {}
    if rec.get("whisper_cli") and Path(rec["whisper_cli"]).exists():
        return rec["whisper_cli"]
    for name in ("whisper-cli", "whisper-cpp"):
        exe = shutil.which(name)
        if exe:
            return exe
    for d in (Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if (d / "whisper-cli").exists():
            return str(d / "whisper-cli")
    raise StepError("whisper.cpp is not installed. Run `python -m fanpages setup`.")


def whisper_variant() -> str:
    return (read_json(TOOLS_FILE, {}) or {}).get("variant", "system")


# ── downloads ─────────────────────────────────────────────────────────────────
def download(url: str, dest: Path, what: str) -> Path:
    """Resumable download with progress, to dest (via dest.part)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={**UA, **({"Range": f"bytes={have}-"} if have else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            if have and r.status != 206:
                have = 0                                     # server ignored the range: start over
            total = have + int(r.headers.get("Content-Length") or 0)
            mode = "ab" if have else "wb"
            got, last = have, 0.0
            with part.open(mode) as f:
                while True:
                    buf = r.read(1 << 20)
                    if not buf:
                        break
                    f.write(buf)
                    got += len(buf)
                    if time.time() - last > 2:
                        last = time.time()
                        pct = f"{got / total * 100:.0f}%" if total else ""
                        log(f"{what}: {got / 1e6:.0f} MB {pct}")
    except Exception as e:
        raise StepError(f"{what} failed ({type(e).__name__}: {e}). Run setup again to resume.\nURL: {url}")
    part.replace(dest)
    return dest


def _github_assets(tag: str) -> dict:
    req = urllib.request.Request(RELEASE_API.format(tag=tag), headers={**UA, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            rel = json.loads(r.read().decode())
    except Exception as e:
        raise StepError(f"could not read whisper.cpp release {tag} from GitHub: {e}")
    return {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}


def _unpack(archive: Path, dest: Path) -> None:
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if n.endswith("/"):
                    continue
                (dest / Path(n).name).write_bytes(z.read(n))     # flat: exe and dlls side by side
    else:
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                if m.isfile():
                    f = t.extractfile(m)
                    out = dest / Path(m.name).name
                    out.write_bytes(f.read())
                    out.chmod(0o755)
    archive.unlink(missing_ok=True)


def _nvidia_cuda() -> str | None:
    """CUDA version the NVIDIA driver supports ("12.4"), or None without an NVIDIA GPU."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return None
    m = re.search(r"CUDA (?:UMD )?Version:\s*([\d.]+)", out)    # newer drivers say "CUDA UMD Version"
    return m.group(1) if m else None


# ── installers ────────────────────────────────────────────────────────────────
def _brew() -> str:
    for p in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if Path(p).exists():
            return p
    b = shutil.which("brew")
    if not b:
        raise StepError("Homebrew is needed on macOS. Install it from https://brew.sh, then run setup again.")
    return b


def install_ffmpeg() -> None:
    try:
        log(f"ffmpeg: found {find('ffmpeg')}, ffprobe: {find('ffprobe')}")
        return
    except StepError:
        pass
    if config.IS_MAC:
        log("ffmpeg: brew install ffmpeg (a few minutes the first time)")
        subprocess.run([_brew(), "install", "ffmpeg"], check=True)
    elif config.IS_WIN:
        z = download(FFMPEG_WIN, config.HOME / "downloads" / "ffmpeg.zip", "ffmpeg")
        dest = config.BIN / "ffmpeg"
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(z) as zf:
            for n in zf.namelist():
                if n.endswith(("bin/ffmpeg.exe", "bin/ffprobe.exe")):
                    (dest / Path(n).name).write_bytes(zf.read(n))
        z.unlink(missing_ok=True)
    else:
        raise StepError("Install ffmpeg with your package manager, e.g. `sudo apt install ffmpeg`.")
    log(f"ffmpeg: {find('ffmpeg')}")


def install_whisper() -> list[tuple[str, Path]]:
    """Installs whisper.cpp; returns the builds to smoke-test, best first, as (variant, whisper-cli path)."""
    if config.IS_MAC:
        if not (shutil.which("whisper-cli") or Path("/opt/homebrew/bin/whisper-cli").exists()
                or Path("/usr/local/bin/whisper-cli").exists()):
            log("whisper.cpp: brew install whisper-cpp")
            subprocess.run([_brew(), "install", "whisper-cpp"], check=True)
        exe = shutil.which("whisper-cli") or next(
            str(p) for p in (Path("/opt/homebrew/bin/whisper-cli"), Path("/usr/local/bin/whisper-cli")) if p.exists())
        return [("metal" if platform.machine() == "arm64" else "cpu", Path(exe))]

    tag = config.get("whisper_build")
    arch = platform.machine().lower()
    wanted: list[tuple[str, str]] = []
    if config.IS_WIN:
        if arch in ("arm64", "aarch64"):
            wanted = [("cpu-arm64", "whisper-bin-win-cpu-arm64.zip")]
        else:
            cuda = _nvidia_cuda()
            if cuda:
                major_minor = tuple(int(x) for x in cuda.split(".")[:2])
                wanted.append(("cuda-12.4", "whisper-bin-win-cuda-12.4.0-x64.zip") if major_minor >= (12, 4)
                              else ("cuda-11.8", "whisper-bin-win-cuda-11.8.0-x64.zip"))
                log(f"whisper.cpp: NVIDIA GPU found (driver supports CUDA {cuda})")
            wanted += [("cpu-blas", "whisper-blas-bin-x64.zip"), ("cpu", "whisper-bin-x64.zip")]
    else:
        wanted = [("cpu", "whisper-bin-ubuntu-arm64.tar.gz" if arch in ("arm64", "aarch64")
                   else "whisper-bin-ubuntu-x64.tar.gz")]
        if shutil.which("whisper-cli"):
            return [("system", Path(shutil.which("whisper-cli")))]

    assets = None
    builds = []
    for variant, asset in wanted:
        dest = config.BIN / f"whisper-{tag}-{variant}"
        exe = dest / f"whisper-cli{EXE}"
        if not exe.exists():
            assets = assets or _github_assets(tag)
            if asset not in assets:
                log(f"whisper.cpp {tag}: no {asset} in the release, skipping {variant}")
                continue
            arc = download(assets[asset], config.HOME / "downloads" / asset, f"whisper.cpp {variant}")
            _unpack(arc, dest)
        if exe.exists():
            builds.append((variant, exe))
        else:
            log(f"whisper.cpp {variant}: whisper-cli{EXE} not found in {asset}")
    if not builds:
        raise StepError(f"no whisper.cpp build could be installed for {config.platform_tag()}")
    return builds


def install_model() -> Path:
    p = config.whisper_model_path()
    if p.exists() and p.stat().st_size > 50_000_000:
        log(f"model: {p} ({p.stat().st_size / 1e6:.0f} MB)")
        return p
    name = p.name
    log(f"model: downloading {name} (~550 MB for large-v3-turbo-q5_0)")
    return download(MODEL_URL.format(name=name), config.MODELS / name, f"model {name}")


def smoke_test(exe: Path, model: Path) -> tuple[bool, str]:
    """Runs whisper-cli on 2 s of near-silence. Returns (ok, the compute device it reported)."""
    t = config.HOME / "smoke.wav"
    with wave.open(str(t), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 32000)
    try:
        r = subprocess.run([str(exe), "-m", str(model), "-f", str(t), "-l", "hi", "-np"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    except Exception as e:
        return False, str(e)
    finally:
        t.unlink(missing_ok=True)
    err = r.stderr or ""
    dev = "cpu"
    for pat, name in ((r"CUDA", "cuda"), (r"[Mm]etal|MTL", "metal"), (r"[Vv]ulkan", "vulkan")):
        if re.search(pat, err):
            dev = name
            break
    return r.returncode == 0, dev if r.returncode == 0 else err[-600:]


def setup() -> dict:
    config.HOME.mkdir(parents=True, exist_ok=True)
    log(f"setting up {config.machine()} ({config.platform_tag()}), tools in {config.HOME}")
    install_ffmpeg()
    builds = install_whisper()
    model = install_model()
    for variant, exe in builds:
        log(f"whisper.cpp: testing {variant} build ({exe})")
        ok, info = smoke_test(exe, model)
        if ok:
            rec = {**(read_json(TOOLS_FILE, {}) or {}),
                   "whisper_cli": str(exe), "variant": variant, "device": info, "model": str(model),
                   "build": config.get("whisper_build"), "machine": config.machine(),
                   "platform": config.platform_tag()}
            write_json(TOOLS_FILE, rec)
            log(f"whisper.cpp: using {variant} (device: {info})")
            setup_making()
            return read_json(TOOLS_FILE, rec)
        log(f"whisper.cpp: {variant} build failed its test:\n{info}")
    raise StepError("no whisper.cpp build ran on this machine; see the errors above")


def setup_making() -> None:
    """The parts the cut/edit/render stations need: face model, encoder, git size guard, kit index."""
    from .render import encoders
    from .steps.cut import yunet_path
    from . import assets
    p = yunet_path()
    log(f"face model: {p or 'not downloaded; the Haar cascade bundled with OpenCV will be used'}")
    log(f"render encoder: {encoders.choose(force=True)}")
    if (config.REPO / ".git").exists() and shutil.which("git"):
        subprocess.run(["git", "-C", str(config.REPO), "config", "core.hooksPath", ".githooks"], check=False)
        log("git: size guard on (.githooks/pre-commit)")
    assets.scan()
