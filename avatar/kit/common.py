"""Shared pieces of the avatar kit: folders, settings, the brand kit, the reel's files, ffprobe.

Everything a reel needs lives in avatar/work/<slug>/ (git-ignored):
    meta.json     what the team decided: teacher, format, titles, caption, hashtags, media, CTA
    script.txt    the approved script, exactly as typed (the team writes it, never the kit)
    take.mp4      the HeyGen take (a copy or a link)
    take.json     what `av take` measured: size, length, green screen, where he stands, his face
    words.json    every script word on the moment he says it (whisper.cpp heard it; the script spells it)
    plan.json     the edit: beats, layouts, cutaways, punch-ins, captions, music, end card
    checks.json   every check with its number and its pass mark
    out/          the render: <slug>.mp4, preview.mp4 (720p), thumb.jpg, frames/ (the review stills)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

AV = Path(__file__).resolve().parents[1]          # avatar/
REPO = AV.parent
if str(REPO) not in sys.path:                     # the kit reuses fanpages (whisper.cpp, fonts, encoders)
    sys.path.insert(0, str(REPO))
WORK = AV / "work"
CHARACTERS = AV / "characters"
SETTINGS = AV / "settings.local.json"
STUDIO_PAGE = "https://arivihan-reels-studio-cn9.pages.dev"
W, H, FPS = 1080, 1920, 30
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{2,58}$")

# Colours and fonts come from the brand pack's MOTION_GUIDE.md (premium, calm; teal highlights;
# yellow only for money and the offer). Fonts: Bricolage Grotesque from the pack, Poppins as fallback.
TEAL_DARK = (10, 46, 53)          # #0A2E35 main dark background
TEAL = (38, 198, 218)             # #26C6DA highlights
YELLOW = (255, 224, 108)          # #FFE06C money and offer only
WHITE = (255, 255, 255)


class KitError(Exception):
    """A problem the person can act on; the message says what to do."""


def log(msg: str) -> None:
    print(msg, flush=True)


def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(p: Path, data) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def settings() -> dict:
    return read_json(SETTINGS, {}) or {}


def face_python() -> str | None:
    """The Python that runs the face check: "face_python" in the settings, else the face checker's own
    environment (.venv-face, made by setup-face.bat / setup-face.sh), found the same way the gates find it.
    torch and facenet-pytorch never go in .venv: they pin numpy < 2 and Pillow < 10.3, which breaks the rest."""
    if settings().get("face_python"):
        return settings()["face_python"]
    try:
        from gates.checks import face_python as find
        return find()
    except Exception:                              # noqa: BLE001
        return None


def reel_dir(slug: str, must_exist: bool = True) -> Path:
    if not SLUG.match(slug or ""):
        raise KitError(f"'{slug}' isn't a usable name: small letters, digits and dashes, 3-59 characters "
                       "(e.g. gaurav-kota-neet2027)")
    d = WORK / slug
    if must_exist and not d.is_dir():
        raise KitError(f"no reel called {slug} yet: start it with `av new {slug} ...`")
    return d


# ── the brand kit (the NEET Assets folder from Drive) ─────────────────────────
def brand_dir() -> Path:
    s = settings().get("brand_dir")
    cands = [Path(os.path.expanduser(s))] if s else []
    cands += [AV / "brand", Path.home() / "Downloads" / "NEET Assets"]
    for c in cands:
        if (c / "NEETGPT_Asset_Pack").is_dir():
            return c
    raise KitError("The brand kit isn't on this machine. Put the 'NEET Assets' folder from Drive at "
                   "avatar/brand/ (or set \"brand_dir\" in avatar/settings.local.json). See avatar/README.md.")


def pack_dir() -> Path:
    """The NEETGPT asset pack inside the brand kit (it has its own CLAUDE.md: facts and hard rules)."""
    p = brand_dir() / "NEETGPT_Asset_Pack" / "NEETGPT_Asset_Pack"
    return p if p.is_dir() else brand_dir() / "NEETGPT_Asset_Pack"


def resolve(p: str, base: Path | None = None) -> Path:
    """A path in meta/plan: "{brand}/...", "{pack}/...", "{repo}/...", "~/...", absolute, or relative to the reel."""
    s = str(p)
    if "{brand}" in s:
        s = s.replace("{brand}", str(brand_dir()))
    if "{pack}" in s:
        s = s.replace("{pack}", str(pack_dir()))
    s = s.replace("{repo}", str(REPO))
    q = Path(os.path.expanduser(s))
    if not q.is_absolute() and base is not None:
        q = base / q
    return q


def font_path(kind: str = "display") -> Path:
    """Bricolage Grotesque (the pack's display face) when the brand kit is here, else the repo's Poppins."""
    try:
        f = pack_dir() / "01_Brand" / "fonts" / "BricolageGrotesque-Bold.ttf"
        if f.exists():
            return f
    except KitError:
        pass
    return REPO / "assets" / "fonts" / "_default" / "Poppins-ExtraBold.ttf"


DEVANAGARI = re.compile(r"[ऀ-ॿ꣠-ꣿ᳐-᳿]")


def hindi_font_path() -> Path:
    """Hindi (Devanagari) words. The brand pack's fonts (Urbanist, Bricolage Grotesque, Caveat) have no Hindi
    letters: a Hindi word drawn in them is a row of empty boxes (10 Dec 2026). Poppins ExtraBold carries ITF's
    Devanagari in the same geometric build, and it ships in the repo, so every machine has it."""
    return REPO / "assets" / "fonts" / "_default" / "Poppins-ExtraBold.ttf"


def font_for(text: str) -> Path:
    """The font a piece of on-screen text is drawn in: Hindi words in the Hindi font, the rest (Hinglish in
    Latin letters, numbers) in the brand's display face."""
    return hindi_font_path() if DEVANAGARI.search(text or "") else font_path()


_INK: dict = {}


def missing_letters(text: str) -> list[str]:
    """The letters of `text` that its font (font_for) can't draw, which would show as empty boxes. Combining
    marks (matras, the nukta) are left out: a font that draws the letters draws those."""
    import unicodedata
    from PIL import Image, ImageDraw, ImageFont
    path = str(font_for(text))

    def ink(c: str) -> bytes:
        k = (path, c)
        if k not in _INK:
            f = _INK.get(path) or _INK.setdefault(path, ImageFont.truetype(path, 64))
            im = Image.new("L", (160, 160))
            ImageDraw.Draw(im).text((20, 20), c, font=f, fill=255)
            _INK[k] = im.tobytes()
        return _INK[k]

    blank = ink("￿")                                   # what this font draws for a letter it hasn't got
    return [c for c in dict.fromkeys(text or "") if not c.isspace()
            and not unicodedata.category(c).startswith("M") and ink(c) == blank]


def character(teacher: str) -> dict:
    f = CHARACTERS / f"{teacher}.json"
    if not f.exists():
        have = ", ".join(sorted(x.stem for x in CHARACTERS.glob("*.json"))) or "none"
        raise KitError(f"no avatar profile for '{teacher}' (have: {have}). A new teacher needs a profile and a "
                       "face reference first: see avatar/README.md, 'Adding a teacher'.")
    ch = json.loads(f.read_text(encoding="utf-8"))
    ch["id"] = teacher
    ch["face_reference_path"] = str(CHARACTERS / ch["face_reference"])
    return ch


# ── media ─────────────────────────────────────────────────────────────────────
def ffprobe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate",
                        "-of", "json", str(path)], capture_output=True, text=True)
    if r.returncode:
        raise KitError(f"can't read {path}: {r.stderr.strip()[:300]}")
    j = json.loads(r.stdout)
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    num, _, den = (v.get("r_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return {"w": int(v.get("width") or 0), "h": int(v.get("height") or 0), "fps": round(fps, 3),
            "vcodec": v.get("codec_name"), "acodec": a.get("codec_name") if a else None,
            "duration": float(j.get("format", {}).get("duration") or 0), "bytes": int(j.get("format", {}).get("size") or 0),
            "audio": a is not None}


def run(cmd: list, what: str) -> None:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        raise KitError(f"{what} failed:\n{(r.stderr or r.stdout).strip()[-1200:]}")
