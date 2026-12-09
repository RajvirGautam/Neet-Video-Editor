# Fan-Page Factory

Raw teacher footage in, finished reels out for the NEET teacher fan pages. The overview of
the whole line (sort → make → review → post) is in [Fan-Page Factory.html](Fan-Page%20Factory.html).

**All twelve stations are built.** Scan → audio → transcribe (Hindi/Hinglish, word times) →
AI picks moments (motivation, funny, savage, relatable, insight) → cut (face-tracked 9:16)
→ edit + render from templates (hook, captions, stickers, music, SFX, grade) → ten checks →
weekly queue per page → review page → post to Instagram Reels and YouTube Shorts → track.
What they still need from you: the footage, the editors' kit (`assets/`), reference reels
for the looks, the channel list and account access. The technical spec is
[fanpages/README.md](fanpages/README.md); notes for Claude sessions are in [CLAUDE.md](CLAUDE.md).

**The Kota event footage** is processed on a dedicated PC. Setup, plan and rules are in
[docs/PC_PLAN.md](docs/PC_PLAN.md). The target look is in [docs/TARGET_LOOK.md](docs/TARGET_LOOK.md).

## Set up a machine (once)

Works on **Windows, macOS and Linux**. Clone the repo, then:

| | |
|---|---|
| **Windows** | double-click `setup.bat` |
| **macOS / Linux** | `./setup.sh` |

Setup finds or installs Python, creates `.venv`, installs ffmpeg and whisper.cpp, downloads
the model (~550 MB, resumable) and tests that whisper actually runs. On Windows with an
NVIDIA GPU it uses the CUDA build and falls back to the CPU build if CUDA won't start. On
a Mac it uses Metal. Tools go in a per-user folder outside the repo, so a fresh clone on
the same machine is ready at once.

**The face checker** (the avatar kit's face check and the face gate) needs its own environment,
`.venv-face`, because torch and facenet-pytorch pin numpy < 2 and Pillow < 10.3: double-click
`setup-face.bat` (Windows) or run `./setup-face.sh` (about 1 GB). Never `pip install` them into `.venv`.

Check a machine any time, with a speed test on real footage:

```
fp doctor --bench          (Windows)
./fp doctor --bench        (macOS / Linux)
```

## Use it

1. **Drop raw videos into `footage/`**, one folder per teacher: `footage/<Teacher>/…`. Any
   depth, any common format (mp4, mov, mkv, mts, mxf…). Folders whose names start with `_`
   are not treated as teachers. Raw footage is git-ignored and never copied.
2. **Transcribe:** double-click `worker.bat` (Windows) or `worker.command` (Mac), or run
   `fp worker --loop`. It transcribes everything new and keeps watching for more.
3. **Pick moments:** `fp moments`. This needs Claude: the `claude` CLI logged in on that
   machine (default), or `ANTHROPIC_API_KEY` with `llm_backend: "anthropic"`.
4. **Check the picks:** open `data/review.html`. Each card plays just its moment from the
   source file. Or use `fp list --kind savage --min-score 7`.

`fp run` does steps 1–4 in one go on this machine. `fp status` shows where everything stands.

## Making reels

| Step | Command |
|---|---|
| Take in the editors' kit (see [assets/README.md](assets/README.md)) | `fp assets scan` |
| See which looks are ready | `fp templates` |
| One reel from one moment | `fp render <moment id> -t bold-hook` |
| The best moment in every look, side by side | `fp sample` |
| Line up the week for every page (needs `config/pages.json`) | `fp queue build` |
| Render every planned slot, run the ten checks (the tenth is the gates) | `fp queue render` |
| Watch and decide: Approve / Changes / Reject (A C R, J K) | `fp review` |
| Show what would be posted (dry run) | `fp publish` |
| Post approved reels at their slots (one machine) | `fp publish --live --loop` |
| Pull views and likes back; averages by kind, template and track | `fp track` |

Connect each page once per posting machine:
- `fp auth youtube --page <id>` (browser sign-in);
- `fp auth instagram --page <id> --token … --ig-user-id …`.

Tokens stay in that machine's tools folder, never in git.

Renders use the machine's hardware encoder (VideoToolbox on Mac, NVENC on NVIDIA) and run
at low priority, so they don't starve other work on the machine.

## Gates: nothing ships without passing

Every finished video is measured before it can reach To review, be passed, or go to YouTube.
The spec is [docs/GATES.md](docs/GATES.md).

- **One command, two flows:** `fp gates check <video.mp4> --flow marketing --kind avatar --teacher gaurav`
  (avatar reels, fan edits, mahol reels, moment renders) or `--flow pyq --presenter ritesh --part 2 --parts 2`
  (PYQ videos uploaded on the dashboard). `fp gates doctor` says whether this machine can run every gate;
  `fp gates flows` lists every gate with its pass mark.
- **A report belongs to one file:** it is written beside the video as `<video>.gates.json` with the file's
  SHA-256, and delivery checks it (`fp gates verify <video> --flow …`).
- **Built in:** the avatar worker and `av check`/`av deliver`, fan-edit and mahol renders (`fp reels`), the
  tenth check of moment renders, and the PYQ worker on the studio PC.
- **Waivers** only for gates the flow marks waivable, always with a reason. The machine, face, integrity,
  format, answer-page, AI-label and hook gates are never waived.

## Several machines, one archive

Transcription is the heavy part, so spread it across laptops and PCs:

1. On every machine, create `config/settings.local.json` (git-ignored). Start from
   `config/settings.local.example.json`:
   ```json
   {
     "machine_name": "studio-pc-1",
     "data_dir": "G:/Shared drives/FanPages/data",
     "footage_roots": ["D:/Footage"]
   }
   ```
   - `data_dir` is the **same shared folder** on every machine: Google Drive, Dropbox, a NAS
     or a network share.
   - `footage_roots` is wherever **that** machine can read videos. It can be a shared drive,
     or each machine's own disks.
2. Start the worker on each machine.

Each video is identified by a fingerprint of its content, not its path, so the same file on
two drives counts once. A machine **claims** a video before transcribing it, and the others
skip it. If a machine crashes or sleeps, its claim expires (30 min) and another machine
takes over. Transcription saves progress every batch, so a restarted machine continues where
it stopped. Heavy scratch files (the WAV audio) stay on each machine's own disk; only
transcripts and records go to the shared folder.

On a synced folder (Drive, Dropbox), two machines can occasionally start the same video in
the seconds before a claim syncs. That wastes some time but nothing breaks: both write the
same result.

## Per-machine speed settings

In `config/settings.local.json`:

| Key | Default | When to change |
|---|---|---|
| `whisper_beam` | `5` | `1` (greedy) on a slow CPU-only machine: a little faster again |
| `whisper_fallback` | `false` | `true` re-decodes unsure stretches at higher temperature: ~4–5× slower, for the same words on Hinglish in testing |
| `whisper_threads` | `0` (auto) | pin it if the machine is shared with other work |
| `keep_audio` | `false` | `true` keeps each 16 kHz WAV after transcribing |

All machines should keep the same `whisper_model`, so transcripts stay comparable. Every
transcript records the engine, build, device and machine that produced it.

## Git

Raw footage, generated data, media files, models and `.venv` are git-ignored (see
`.gitignore`), so the repo stays code-only and far below GitHub's limits. Back up `data/`
(or the shared `data_dir`) separately: it holds the transcripts.
