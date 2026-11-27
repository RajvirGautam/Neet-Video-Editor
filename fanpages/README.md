# fanpages: technical spec

The package behind `python -m fanpages` (`fp`). All twelve stations of the line are built.
Stations 1–4 (scan, audio, speech, moments) are described first; stations 5–12 (cut, edit,
render, checks, queue, review, post, track) follow under "Making and posting".

## Layout

```
config/settings.json          shared defaults (in git)
config/settings.local.json    this machine's overrides (git-ignored)
config/kinds.json             the kinds of moment: edit freely, picks re-run when it changes
config/prompts/moments.md     the instructions the moment picker gets
footage/                      raw videos (git-ignored), footage/<Teacher>/...
fanpages/
  cli.py        commands; `work()` runs units under claims
  config.py     paths, settings, machine identity, config hash
  catalog.py    per-source records and claims (multi-machine safe)
  tools.py      finding/installing ffmpeg, whisper.cpp and the model; smoke tests
  llm.py        one structured-output call: claude CLI or Anthropic API
  review.py     data/moments.json index + data/review.html
  steps/scan.py · audio.py · speech.py · moments.py
```

## Where things are written

`DATA` = `data_dir` (default `<repo>/data`), shared between machines:

```
DATA/sources/<id>/
  source.json             probe + teacher; written once by the first machine to find it
  seen/<machine>.json     where each machine sees the file (paths differ per machine)
  step.audio.json         ┐ one record per step: when, on which machine, what it found,
  step.speech.json        │ or why it failed. Only the machine holding the claim writes them.
  step.moments.json       ┘
  claim.json              who is working on it right now
  transcript.json         words [{w,s,e}], lines [{i,s,e,w0,w1,text}], engine info, sound stats
  transcript.txt / .srt   readable copies
  moments.json            picks + rejects (with reasons) + the AI's notes per window
  llm/moments_wNN.json    the exact message sent and the raw answer, per window (audit, resume)
DATA/moments.json         every moment across sources (for the dashboard)
DATA/review.html          local review page
```

`HOME` is per machine, never shared: `%LOCALAPPDATA%\FanPageFactory` on Windows,
`~/Library/Application Support/FanPageFactory` on macOS, `~/.local/share/fanpagefactory`
on Linux. It holds `bin/` (downloaded tools), `models/`, `tools.json` (the whisper build
that passed its smoke test), `scan_index.json`, and `work/<id>/` (16 kHz WAV, audio pieces,
the speech resume point).

## Source identity

`id` = first 12 hex characters of SHA-1(size ‖ 1 MB at the start ‖ 1 MB in the middle ‖
1 MB at the end). It is fast on multi-GB files over a network, and stable across renames,
moves and machines. A re-scan only fingerprints files whose size or mtime changed
(`scan_index.json`).

## Speech (`steps/speech.py`)

- The audio is measured in 20 ms frames (RMS, dBFS). A noise floor (10th percentile) and a
  loud level (95th) give a sound threshold.
- It is cut into pieces of 12–28 s. Each cut is placed at the quietest point near 22 s,
  scored as smoothed level + 0.15 dB per second of distance from the target. Pieces with no
  frame above the threshold are not decoded.
- Each piece is padded with 0.2 s of silence and decoded on its own: `whisper-cli -l hi -ml 1
  -sow -oj -sns -bs/-bo <beam> -t <threads>`. Up to `whisper_batch` pieces go to one process
  as several `-f`/`-of` pairs, so the model loads once per batch. Pieces under 30 s mean
  there is no cross-window drift.
- Filtered out:
  - 3+ words sharing one start time (a phrase recited from memory);
  - times that jump backwards;
  - words longer than 2.5 s;
  - one character repeated;
  - a word looping;
  - `[संगीत]`, `(music)` and `♪` tags, which are counted as `non_speech_tags`;
  - a whole piece that is a stock hallucination ("धन्यवाद", "subscribe").
- Words are grouped into lines. A line breaks on a gap over 0.7 s, on sentence punctuation,
  or at 12 s.
- Verdict: `none` (fewer than 15 words or under 10 s of speech), `little` (speech covers
  under 15 % of the file) or `ok`. `none` sources skip the moments step.
- Resume: decoded pieces are saved to `work/<id>/speech_partial.json` after every batch, keyed
  by a hash of the piece plan, model, language and beam.

## Moments (`steps/moments.py`)

- Windows of `window_s` (720 s) that overlap by `window_overlap_s` (90 s). A short tail is
  folded into the last window.
- The model sees numbered lines (`L123 [12:03.4–12:08.9] text`) and answers with
  `start_line`/`end_line`, never timestamps. The answer is validated by a JSON schema whose
  `kind` enum comes from `kinds.json`.
- Code checks every pick:
  - its ids are inside the window;
  - its length is within 8–60 s;
  - its score is 5 or more.
- Failures go to `rejected` with the reason.
- Cut times: start = first line start − 0.25 s (never into the previous line); end = last line
  end + 0.5 s (never into the next line).
- Overlapping picks from neighbouring windows are merged when they overlap by more than half
  the shorter one; the higher score wins.
- Moment id = `<source id>-<start in tenths of a second, 6 digits>`. It is stable, which is
  what the queue's "30 days before the same moment comes back" rule keys on.
- Per moment: `kind`, `also`, `score`, `hook` (Hinglish, at most 8 words), `caption`, `quote`,
  `reason`, `topic`, `subject`, `standalone`, `visual_dependency`, `transcript_quality`,
  `text`, `s`, `e`, `teacher`, `source_name`.
- `config_hash` covers the kinds, the prompt, the length limits, the windowing and the model.
  When it changes, old picks show as stale and `fp moments` redoes them; cached window
  answers are reused only under the same hash.

## AI backends (`llm.py`)

| `llm_backend` | How | Needs |
|---|---|---|
| `claude-cli` (default) | `claude -p --json-schema … --tools "" --strict-mcp-config --no-session-persistence`. Instructions and transcript go on stdin, so Windows' 32k command-line limit and quoting don't apply. | Claude Code logged in on that machine |
| `anthropic` | SDK, streaming, `output_config.format` json_schema, effort from settings, server-side refusal fallback | `ANTHROPIC_API_KEY` |

Model default: `claude-opus-5-5`, effort `high`.

## Claims (`catalog.claim`)

- `claim.json` is created with `O_CREAT|O_EXCL`, which is atomic on local disks and SMB/NFS.
- The holder rewrites it with a heartbeat at most every 30 s during work.
- A claim is stale when:
  - its heartbeat is older than `claim_stale_min`, or
  - it belongs to this machine and its process is gone.
- A stale claim can be taken over. A holder that finds its claim taken stops.
- On synced folders, a claim race costs duplicate work, never wrong data.

## Units of work

- **transcribe** = audio + speech under one claim (the WAV is local to the machine).
- **moments** is claimed separately, so it can run on whichever machine has Claude.
- Permanent failures (no audio stream) are never retried. Other failures are retried with
  `--retry-failed`.

## Making and posting (stations 5–12)

| Station | Module | Notes |
|---|---|---|
| 5 Cut | `steps/cut.py`, `render/reframe.py` | YuNet face detector (Haar fallback) at 3 fps over the moment only, low priority. The camera has a dead zone and glides, clamped, as a piecewise-linear crop `x(t)`. Card layouts keep the whole frame. Output: `DATA/sources/<id>/cuts/<moment>.json`. |
| 6 Edit | `templates.py`, `render/graphics.py`, `assets.py` | Templates are JSON layer stacks (`extends` for variations). All text is drawn with Pillow plus raqm, because Homebrew's ffmpeg has no drawtext or libass. Frames are written only when something changes, plus 4-frame pops, as one ffconcat stream. The hook is auto-placed off the face and out of the app zones. |
| 7 Render | `render/engine.py`, `render/encoders.py` | `plan()` → `render_id` (a hash of everything that shapes the reel). Audio is two-pass: measure the mix, then `loudnorm` linear to −14 LUFS / −1.5 dBTP. Music is levelled by LUFS and ducked with `sidechaincompress`; SFX are levelled by peak with `adelay` on cues. Hardware encoder per machine. One ffmpeg pass using `-/filter_complex graph.txt`. |
| 8 Checks | `checks.py` | speech · face · hook · length · loudness · repeat · rotation · music · lineage. Each is pass, fail (held) or wait (can't run, with the reason). |
| 9 Queue | `queue.py`, `pages.py` | One file per slot in `DATA/queue/` (conflict-free). Kind by rolling deficit against `weekly_mix`, never twice running. No moment, or overlapping cut, within `repeat_days`. Templates are least recently used, never twice running. Tracks rotate over `track_gap_posts`. |
| 10 Review | `reviewserver.py` | stdlib HTTP server, range requests for seeking, A/C/R and J/K. An edited hook triggers a re-render (and auto-approves if approved). Changes carry a note; Reject frees the slot and bans the moment. |
| 11 Post | `publish/` | YouTube: OAuth with PKCE (loopback), resumable 8 MB chunks, `publishAt` scheduling. Instagram: Graph API REELS with `upload_type=resumable`, poll until FINISHED, then publish. A claim per slot and platform. A dry run unless `--live`. Records `DATA/posts/<slot>.<platform>.json`. |
| 12 Track | `track.py` | YouTube `videos.list statistics`. Instagram media insights (`views`, falling back to `plays`). Snapshots go on the post record; the report gives averages by kind, template, track, teacher and platform. |

Render outputs go in `DATA/renders/<render id>/`:
- `video.mp4`, `thumb.jpg`;
- `plan.json`, `record.json` (lineage, encoder, measured loudness, checks);
- `faces.json`, `graph.txt`.
