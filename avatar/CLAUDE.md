# The avatar kit: context for Claude

Read this before making an avatar reel. The rest of this repo (`fanpages/`, the root `CLAUDE.md`) is the
fan-page factory and the render Mac. You don't need it, and you never touch the cloud worker,
`config/settings.local.json` or the Supabase keys from here.

## What this is

A teacher's HeyGen avatar speaks a script the team wrote. The kit turns that take into a marketing reel in
the NEETGPT look, checks it, and delivers it to the Reels Studio dashboard into **To review**
(https://arivihan-reels-studio-cn9.pages.dev). There the team passes it and uploads it to YouTube.

**The team never talks to you.** It works only on the dashboard (Avatar studio → New avatar reel, then Go
or Change on the frames). The **avatar PC** (Windows) runs `avatar.kit worker` all the time
(`avatar/kit/worker.py`, started at login by `avatar/windows/install-worker.bat`). The worker takes each
request from the dashboard, checks the take, and calls you **headless** (`claude -p`, `avatar/kit/editor.py`)
for the judgment:
- picking the cutaways and the highlighted words;
- writing the hook and the YouTube words where the team left them empty;
- applying a change note.

It then posts the frames back to the reel's page, renders on Go, and delivers.

When you run headless, you may only edit files inside `avatar/work/<slug>/` and run `avatar/av`. Nobody
reads your reasoning: your last one or two sentences are shown to the team, so make them plain. A
developer may also open you by hand on a machine to fix something; the order of work is then the
`avatar-reel` skill (`.claude/skills/avatar-reel/`). Setup is in `avatar/README.md`.

## Read first, every time

The brand pack has its own rules. Read them before you plan anything:
- `{brand}/NEETGPT_Asset_Pack/NEETGPT_Asset_Pack/CLAUDE.md`: facts, people and **hard rules**;
- `PRODUCTS.md`: what each product does and which recording shows it;
- `MOTION_GUIDE.md`: the look.

- **`avatar/EXPLAINER_STYLE.md`**: the look every avatar reel should reach (the user's reference study,
  11 Dec 2026): the structure, layout, themes, motion, sound, and how to explain a topic.

`av doctor` prints where `{brand}` is. Where the brand pack and this file disagree on a fact, the brand
pack wins. If a fact there has a date that has passed, ask the person, never guess.

## The load-bearing ideas

**The script is the team's.** You never write it, shorten it, translate it or "improve" it.
- It goes into `script.txt` exactly as given.
- The captions show the script's own words. Whisper only tells the kit *when* each word is said; it hears
  Hindi badly (Devanagari one moment, Urdu script the next), so its words never reach the screen.
- **On screen everything is Hinglish in Roman letters, Poppins Bold** (the user's call, 11 Dec 2026). A script typed
  in Devanagari is spelled the way students type (`kit/hinglish.py`: समझते → samajhte, कॉन्सेप्ट → concept). Only the
  spelling changes, never a word, its order or its time.
- If the person asks you to write a script, say the team writes and approves scripts, and offer to
  check theirs against the brand rules instead.

**The face is measured, not judged.** `av take` and `av check` compare the presenter with the teacher's
reference photo (FaceNet, the PYQ kit's face gate) and need a median of **0.90**. Gaurav Sir's own
recording scores 0.94; other faculty score 0.46 or less. A take under 0.90 is the wrong avatar or a
HeyGen glitch. Never lower the pass mark to get a reel out. If an honest HeyGen take of the right
teacher scores just under, say so; the reference is re-picked from a HeyGen take with a calibration,
as `characters/gaurav.json` explains.

**The take's voice is the clock.** Every caption, cut and punch-in is timed to the second he says a
word. `av words` prints them. Edit `plan.json` in those seconds, never by guessing from the script.

**`plan.json` is the source of truth.** `av plan` drafts it. After that you edit it, and `av preview` /
`av render` draw it. Never hand-edit renders or frames.

**Checks, then delivery, and nothing else.** `av deliver` refuses a reel whose checks failed. A waiver
(`--waive name="why"`) is the person's decision, it is recorded on the dashboard, and it is never for
the face check.

**AI is labelled.** Every avatar reel is an AI avatar of a real teacher. When the team uploads it from
the dashboard, YouTube gets its "altered or synthetic content" flag automatically. Never describe an
avatar reel as real footage, and never put the avatar into real event footage as if he was filmed there.

## The brand pack's hard rules, as they apply here

- **No made-up numbers or proof.** No student counts, results, ratings or "X students joined". The
  end-card `offer` line (yellow) holds only a price or date the person confirmed.
- **Never generate or draw app UI.** Use only the real recordings and screens in `03_Products/`.
- **No emoji on screen** (`av check` refuses them). The YouTube title and caption may have them.
- **The logo:** the right NEETGPT Batch logo for the background, never recoloured or stretched. The end
  card does this.
- **Tone:** warm, confident and simple, like a good teacher. Not salesy, no fear.
- **No refund mention. Never call anything "Beta".**
- **Ritu Ma'am's AI voice and avatar:** her consent for public content is pending. Don't make her an
  avatar reel unless the person says Anant approved it.

## Gotchas

- **HeyGen settings:**
  - plain green background, so the kit can cut him out;
  - 9:16 portrait, 1080 × 1920;
  - captions off, because the kit draws its own.

  A take on a picture background can't be cut out.
- **Music comes only from the brand kit** (its Music folder: licensed Epidemic tracks). Never a released
  song, never a trending audio.
- **Kota footage:**
  - `av footage <teacher>` lists clips where the face matcher found the teacher. The matcher can be
    fooled by banners, posters and standees, so check every cutaway's face on the review sheet yourself:
    the person on screen must be the person named.
  - Drive sometimes refuses a clip ("Quota exceeded"). Pick another one; never work around it.
- **No clip twice in one reel.** Each cutaway is used once.
- **Disk:** a render needs about 2 GB while it runs. `av doctor` shows what's free.
- **Never commit** `avatar/work/`, `avatar/brand/` or `avatar/settings.local.json`; `.gitignore` covers
  them. The delivery token in the settings file is a secret.

## Files

| Path | What |
|---|---|
| `avatar/kit/` | the tools: `worker.py` (the avatar PC's always-on worker), `editor.py` (headless Claude Code, with its prompts), `take.py` (checks the take), `words.py` (word clock + script match), `face.py` (the face check), `key.py` (green-screen cut-out), `plan.py` (drafts the edit), `render.py` (draws it), `checks.py`, `deliver.py`, `footage.py` |
| `avatar/kit/explainer.py` | the explainer look (the default since 11 Dec 2026): themes, scenes, cards, clips, PiP, push-ins, the topic chip and top captions, all drawn as HTML by the PC's Chrome; `fit()` moves whatever overlaps and `problems()` is the layout check; `av plan` drafts it, `--look classic` gives the old look |
| `avatar/kit/hinglish.py` | the script's words in Roman letters for the screen (a word list, then the Hindi schwa rules) |
| `avatar/kit/media_web.py` | `av media`: a picture or clip from the internet (Wikimedia Commons first), checked, with its source, licence and what it shows recorded in the reel's `assets/sources.json`; `av check` fails an unrecorded one |
| `avatar/characters/` | one profile per teacher with a face reference and its pass mark |
| `avatar/work/<slug>/` | one reel: `meta.json`, `script.txt`, `take.mp4`, `words.json`, `plan.json`, `checks.json`, `out/` |
| `supabase/functions/avatar/` | the dashboard's side: delivery (start, finish, status) and the worker's requests (claim, job, reel, frames, heartbeat, changes) |
| `avatar/windows/` | `install-worker.bat` (start at login), `worker.bat` (the restart loop), `uninstall-worker.bat` |
| `avatar/inbox/` | HeyGen takes over 50 MB, dropped on the avatar PC and named in the request |
