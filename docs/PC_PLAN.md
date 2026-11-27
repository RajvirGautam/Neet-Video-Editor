# Footage PC: the Kota event harvest

Part A is the one-time setup of the PC. Parts B–D describe what the Claude Code session on the PC
builds and runs, and the rules it follows. Claude: read this file, `CLAUDE.md` and
`docs/TARGET_LOOK.md` before you start.

## The goal

The raw footage is in three Google Drive links, mostly a multi-camera event held in Kota. It is
too big for the Mac. A dedicated PC will:

1. Download the footage one file at a time.
2. Analyse everything:
   - what is said;
   - how the crowd sounds;
   - every shot, and who or what is in frame.
3. Keep the usable material at full quality:
   - the moments;
   - the crowd's reactions to them;
   - a filler library: audience shots, close-up reactions, crowd cheers, entries, the venue.
4. Keep a small 540p copy (a "proxy"), the transcript and the labels of everything else.
5. Delete the local raw copies.

**Google Drive is never changed.** It stays the master copy, so anything deleted locally can be
fetched again by its Drive file id.

## What the footage turned out to be (checked 27 Nov 2026)

- **The event:** Arivihan's NEETGPT batch launch night in Kota. It was outdoors, with a big LED
  wall, faculty on stage, and a huge crowd.
- **The three Drive links hold iPhone clips, not long pro-camera recordings.**
  - Link 1: 53 clips plus 9 photos. 4K HEVC, **HDR (HLG)**, 30–630 MB each.
  - Link 2: about 160 clips, 1080p vertical, standard colour (SDR), 5–63 MB each.
  - Link 3: four subfolders, one per phone (Pritesh, Atul, iPhone 12, iPhone 13 office).
  - Most clips are 3–40 s long: crowd wides, stage, faculty with the mic, faculty at the
    barricade taking selfies with students, and some behind-the-scenes footage from before the
    event.
- **What this means for the plan:**
  - Camera sync (C7) matters less: clips are short and come from phones, not cameras
    recording all evening.
  - The atmosphere reels and the filler library matter more.
  - HDR clips must be converted to standard colour (`SDR_FROM_HDR` in `fanpages/montage.py`).
- **The links are shared as "anyone with the link".** rclone (A4) is still the way to go on the
  PC. The Mac draft read clips straight from Drive through their download links, fetching only
  the needed seconds.
- **The first draft** used `fp montage` (`fanpages/montage.py`) with the plan in
  `config/montage/kota-mahol-01.json`. The user approved it.
- **The full inventory is `config/footage/kota_inventory.json`:**
  - 390 clips, 387 of them unique, 37.9 GB, about 1.5 hours of footage;
  - every clip's Drive id, size and duplicate flag;
  - probe details for the clips checked so far.
  Build the analysis from it rather than listing Drive again.

## Where the analysis runs (decided 27 Nov 2026)

The PC is busy with other work, so **the full analysis runs on the Mac, but only when the user
says to start.**

**How to run it on the Mac:**
- Stream the clips: download one (about 2 MB/s from Drive), analyse it, keep a 540p proxy, frames
  and labels, then delete the raw file. The disk is tight, with about 4 GB free.
- Measured on the Mac (M2): downloading takes 4.5–6.5 hours. Frames, faces, audio and proxies take
  0.3–1× the footage length and overlap with the downloads. Expect 6–8 hours in all, mostly
  unattended.
- Full-quality clips for reels are cut later, from Drive, only for what is kept.

On the PC the same work would take about 1.5–2 hours.

## What you end up with

| Folder (on the big disk) | What | How long it stays |
|---|---|---|
| `data/library/` | Full-quality clips (moments, reactions, filler). Each has a record: what it shows, where it came from, scores. There is a page to browse them. | Kept |
| `data/proxies/` | A 540p copy of every file, about 0.7 GB per hour of footage | Kept |
| `data/sources/` | Per file: transcript, crowd sound events, shot labels, moments | Kept |
| `data/events/` | Per event day: the camera sync, moments on the event timeline, the keep list | Kept |
| `footage/` | Raw downloads | Only while a file is being analysed |

## How it flows

```
Google Drive (read-only) ──rclone──▶ footage/  (a rolling cache)

PASS 1 · ANALYSE, file by file
  probe + fingerprint ................................ exists (scan)
  540p proxy ......................................... new
  audio → transcript (whisper on the GPU) ............ exists (audio, speech)
  crowd sound: cheer, laugh, applause, chant ......... new
  shots: cut points, faces, motion, sharpness ........ new
  shot labels: Claude looks at frame sheets .......... new
  verify, then delete the raw file ................... new

DECIDE, per event day (once all its cameras are analysed)
  sync the cameras by their audio → one timeline ..... new
  moments: Claude reads the transcript + crowd markers  exists, extended
  pair each moment with reaction shots ............... new
  keep list .......................................... new

PASS 2 · HARVEST
  cut the kept clips at full quality ................. new
    (from Drive through an rclone mount, so only those byte ranges are downloaded)
  verify, write library records ...................... new
```

**Why two passes:** the PC never needs room for the whole archive at once. If it does have room
for a whole event day, set `keep_raw_until_harvest: true`. Pass 2 then cuts from the local copy
instead of the mount.

## What event footage needs that lecture footage didn't

- **Several cameras recording separately.** Line them up by their audio into one event timeline.
  A punchline on the stage camera and the crowd laughing on an audience camera then share the same
  second.
- **The crowd is the signal.** Cheers, laughs and applause mark the moments that landed. They go
  into the transcript Claude reads, as markers.
- **Reactions are the cutaways.** Audience close-ups and crowd peaks get stored as a library, so
  edits can cut to them.
- **Several teachers on one stage.** The teacher is set per time range from the event's
  run-of-show (who was on stage when), not from the folder name.
- **PA audio with echo and crowd noise.** Transcribe every camera, then use the clearest one for
  each minute.
- **High frame-rate cameras (50/60 fps).** Their clips are ready for slow motion, which the "aura"
  outro uses. Flag them.
- **Two kinds of reel come out of an event** (see `docs/TARGET_LOOK.md`):
  - the **fan edit of a moment**: a speech moment, glow title, punch captions, the aura outro;
  - the **atmosphere ("mahol") reel**: no speech moment. It's either a montage of short
    interaction and crowd shots, or one long handheld take, with a static label.
  The second kind is built entirely from the filler library, so the shot labels and keep rules
  matter as much as the moment picking.
- **Phone and handheld footage may be part of the archive.** Vertical clips filmed inside the crowd
  are exactly what the atmosphere reels use. Treat them as first-class: no crop, and expect many
  short files rather than a few long recordings.

---

# Part A: Set up the PC (you)

### A1. Hardware

| | Recommended | Why |
|---|---|---|
| OS | Windows 11 (Linux also works) | `setup.bat` handles Windows |
| GPU | NVIDIA RTX with 12 GB+ VRAM | Fast whisper (CUDA); hardware decode and encode for proxies |
| RAM | 32–64 GB | |
| Disk | A 1–2 TB NVMe for working files, plus 4 TB+ for `data/` | Phase 1 measures the real need |
| Network | Wired, 500 Mbps or more | Downloading is the slowest stage |

### A2. Install

Run these in PowerShell:

```powershell
winget install --id Git.Git -e          # Claude Code on Windows needs Git for Windows
winget install --id Rclone.Rclone -e    # Google Drive downloads
winget install --id WinFsp.WinFsp -e    # lets rclone mount Drive as a folder (pass 2)
winget install --id GitHub.cli -e       # optional
```

Then:
- install the latest NVIDIA driver;
- install **Claude Code** following the official instructions at https://code.claude.com/docs, and
  sign in.

Python, ffmpeg, whisper.cpp and the speech model are installed by `setup.bat`.

### A3. Get the code

```powershell
mkdir D:\FanPages
cd D:\FanPages
git clone -b pc-kota-plan https://github.com/RajvirGautam/Neet-Video-Editor.git
cd Neet-Video-Editor
.\setup.bat
```

Then put this in `config\settings.local.json`, changing the drive letter if needed:

```json
{
  "machine_name": "kota-pc",
  "data_dir": "D:/FanPages/data",
  "footage_roots": ["D:/FanPages/footage"]
}
```

### A3b. Copy the two kits (not in git)

Copy both folders from the Mac's `Downloads` to the PC, for example `D:\FanPages\kits\`:

| Folder | Size | What it is |
|---|---|---|
| `NEET Assets` | 2.1 GB | Arivihan's official kit: faculty photos (the people gallery's reference photos), brand music, sound effects, transitions, name tags |
| `Editing pack` | 4.1 GB | The editors' meme and edit kit: sound effects, music beds, light leaks, film overlays, transitions, emoji and skull stickers, animated letters, presets |

Then put the PC's paths in `config/settings.local.json`:

```json
{"kits": {"neet_assets": "D:/FanPages/kits/NEET Assets", "editing_pack": "D:/FanPages/kits/Editing pack"}}
```

Plans refer to kit files as `{editing_pack}/...` and `{neet_assets}/...`. Then run `fp people` once:
it reads `kits.neet_assets`, and on save it updates `kit_root` in `config/people.json`.

### A4. Google Drive access (read-only)

Run `rclone config` and answer:

| Prompt | Answer |
|---|---|
| New remote | `n`, name it `gdrive` |
| Storage | `drive` (Google Drive) |
| client_id / client_secret | Your own is recommended, so you don't share rclone's rate limit. See "Making your own client_id" in the rclone Google Drive docs. Blank also works. |
| scope | **`drive.readonly`**. This makes it impossible for anything on the PC to change or delete files on Drive. |
| root_folder_id, service_account_file | Leave blank |
| Advanced config | `n` |
| Auto config | `y`. A browser opens: sign in with the Google account that can open the three links. |
| Shared drive | `y` only if the links are inside a Shared drive |

Test each link. The folder id is the part after `/folders/` in the link.

```powershell
rclone lsf  gdrive: --drive-root-folder-id <folder id> --max-depth 1
rclone size gdrive: --drive-root-folder-id <folder id>
```

The three Kota links, their subfolders and every clip are already in
`config/footage/kota_inventory.json`. For new links, copy `config\drives.example.json` to
`config\drives.local.json` (git-ignored) and add them there.

### A5. A Claude API key for labelling images

Shot labels go through the Anthropic API. The Batches API (half price) is the right fit for this
bulk, non-urgent work.

1. Create a key in the Claude Console, with a monthly spend limit.
2. Save it in a file that only the pipeline reads:
   `%LOCALAPPDATA%\FanPageFactory\credentials\anthropic_api_key.txt`

Don't set `ANTHROPIC_API_KEY` system-wide. Claude Code would pick it up too and bill the API
instead of your subscription login.

### A6. Check the machine

```powershell
.\fp.bat doctor --bench
```

Paste the output to Claude in the next step.

### A7. Start

In the repo folder, run `claude` and say: **"Read docs/PC_PLAN.md and start Phase 1."**

### A8. What Claude will ask you for

- The three Drive links (A4).
- **Which event this is:** its name and dates.
- **What was filmed:** pro cameras only, or phone and handheld footage too?
- **The run-of-show for each event day:**
  - the date;
  - who was on stage when (rough times are fine);
  - which fan page each teacher feeds.
  Claude can draft it from the transcript for you to correct.
- The daily spend cap for image labelling.
- The reference reels from other brands (Phase 5).
- Your sign-off on the pilot (Phase 3), before anything is deleted automatically.

---

# Part B: Phases (Claude runs these and checks in at each step)

| Phase | What | Output | Check-in with you |
|---|---|---|---|
| **1 Inventory** | List all three links without downloading. Probe one sample file per folder. Measure download speed with a 1 GB test. | `data/drive/inventory.json` and a short report | The storage and time estimate; which event block to process first |
| **2 Build** | The new stations (Part C), each tested on a 3–4 minute slice | Code on a branch, with tests | A short demo on real footage |
| **3 Pilot** | 30–60 minutes of the event across all cameras, end to end | The library page with real clips | You review what was kept and missed; thresholds get tuned; you approve automatic deletion |
| **4 Full run** | `fp harvest --loop` until every link is done | The full library | A daily summary: progress, disk, spend, problems |
| **5 Vibe** | Analyse the reference reels you send | `docs/VIBE_GUIDE.md`, plus updates to the moment prompt, kinds and templates | You confirm the voice |
| **6 First reels** | Render from the library, with reaction cutaways | Reels on the review page | You review |

Phase 5 can happen any time, on the PC or the Mac. Reference reels are small.

**The Phase 1 report covers:**
- **Per link:** the folder tree, file count, total size and file types. Folders are probably
  cameras, memory cards or days.
- **Per sample file:** codec, resolution, frame rate, duration, bitrate, audio channels,
  timecode, creation time. Hours of footage are then estimated as size ÷ bitrate.
- **Disk:** the working cache, proxies, and a library estimate.
- **Time:** an estimate from the measured download speed.
- **Order:** one event day or time block at a time, with all cameras of that block together.

---

# Part C: What to build

Every new step follows the project's existing patterns:
- one record per step per source;
- claims, so two machines can share the work;
- atomic writes;
- resumable work;
- a config hash, so changing a prompt or a threshold re-runs only what it affects.

New settings go in `config/settings.json` with a `_note`.

### C1. Drive (`fanpages/drive.py`; `fp drive inventory|fetch|mount|status`)

- Wraps rclone and uses only read commands: `lsjson`, `size`, copying *from* the remote, and
  `mount --read-only`. The code refuses anything else.
- **`inventory`** runs `rclone lsjson -R --hash` on each link and writes
  `data/drive/inventory.json`: path, size, md5, modified time and Drive id per file.
- **`fetch`** downloads the next files in plan order to
  `footage/<event>/<link name>/<path on Drive>`. It checks size and md5, resumes after
  interruptions, and has a bandwidth-limit setting.
- **`source.json`** gains `drive {link, id, path, md5}`, `event` and `camera`, where the camera is
  the Drive folder.
- **`mount`** (pass 2) mounts each link read-only:
  `rclone mount gdrive: <dir> --read-only --vfs-cache-mode full --vfs-cache-max-size 200G --drive-root-folder-id <id>`.
  ffmpeg seeking then downloads only the byte ranges a clip needs.

### C2. Proxy (`steps/proxy.py`)

- 960×540 (or the matching size for other aspect ratios), H.264 at about 1.5 Mbps.
- Source frame rate, capped at 30.
- AAC mono at 64 kbps.
- GPU decode and encode where the ffmpeg build supports them, otherwise CPU.
- Verify the duration matches the source to within 0.5 s.

### C3. Delete raw after pass 1 (`fp prune`)

- Deletes a raw file in `footage/` only when all of these are recorded as ok:
  - proxy;
  - audio;
  - speech;
  - sound;
  - shots;
  - the Drive md5 (so it can be fetched again).
- Writes `data/sources/<id>/prune.json`: what was deleted, when, and what was kept.
- `prune_auto` stays `false` until you approve the pilot. Until then, `fp prune` lists what it
  would delete and asks first.

### C4. Crowd sound (`steps/sound.py`)

- For every camera's audio, writes events `{t0, t1, type, strength}`. Types: cheer, laugh,
  applause, chant, music, silence.
- Uses an AudioSet sound tagger on the GPU (for example PANNs CNN14), which has laughter, applause,
  cheering and crowd classes.
- Fallback: loudness bursts over a rolling baseline, plus a broadband check.
- `speech.py` currently throws whisper's non-speech tags away (`[हँसी]`, `(applause)`, …). Keep
  them as events too.

### C5. Shots (`steps/shots.py`)

- On the proxy:
  - find cut points with PySceneDetect's AdaptiveDetector;
  - split the result into segments of at most 20 s, so long static shots get split too.
- Per segment, measure:
  - faces: count, largest size and positions (YuNet, which is already used);
  - motion: mean frame difference;
  - sharpness: Laplacian variance;
  - brightness;
  - camera movement: global shift;
  - high frame rate, from the source probe.
- Mark obvious junk without asking Claude: black, frozen, or out of focus for the whole segment.

### C6. Labels (`steps/labels.py`)

**How labelling works:**
- Per segment, one sheet of six frames in a 3×2 grid, 512 px wide each.
- Claude labels each sheet with vision and structured output, following the schema below.
- Requests go through the Message Batches API. Each request carries several segments, and the
  system prompt is cached.
- **Model:** `claude-opus-5-5`. A cheaper model (Sonnet 5.5, Haiku 5.5) is your call, and only if
  the pilot shows it gives the same labels.
- **Cost:** roughly $1–3 per camera-hour with Opus 5.5 through Batches. The pilot measures the real
  figure.
- **Spend cap:** `llm_daily_budget_usd` in settings. The step stops at the cap and says so.

**Per segment, the schema returns:**

| Field | Values |
|---|---|
| `type` | One of the taxonomy below |
| `framing` | wide, medium, close |
| `people` | none, one, few, crowd |
| `actions` | Any of: laughing, cheering, clapping, shocked, emotional, chanting, waving, phone_lights, phones_up_recording, standing_ovation, pointing, hand_on_head, facepalm, dancing, high_five, handshake, hugging, selfie, garlanding, turban_welcome, cake_cutting, gift_or_fan_art, writing, talking, talking_to_camera, walking |
| `orientation` | vertical or horizontal (from the probe, not Claude) |
| `teacher_visible` | Whether the teacher is in frame, plus their expression if it's a reaction |
| `quality` | Focus, exposure and stability, each good, ok or bad |
| `text_on_screen` | Text on banners or posters, if any |
| `filler_score`, `hero_score` | 0–10 each |
| `why` | One line |

**Shot types.** This is a starting list; Phase 5 refines it from the reference reels.

| Group | Types |
|---|---|
| Stage | teacher_close, teacher_medium, stage_wide, teacher_entry, teacher_reaction, felicitation (toppers, garlands, cake) |
| Teacher with students | teacher_in_crowd (dancing, walking through), barricade_line (high-fives, handshakes), selfie_moment, gift_or_fan_art, welcome (garland, turban) |
| Audience | crowd_wide, crowd_medium, audience_close_reaction, crowd_peak (arms up, roar), crowd_dancing, crowd_at_barricade, phones_up, phone_lights, chant, standing_ovation, posters_banners, front_row_guests |
| Venue | venue_exterior, venue_interior_wide, led_wall_branding, night_lights, drone, backstage, backstage_talk_to_camera, kota_city |
| Other | screen_slides, setup_or_empty, unusable |

### C7. Event timeline (`fanpages/event.py`; `fp event build`)

- Group sources by event and day, using folder names, creation time and timecode.
- **Sync:** cross-correlate the cameras' audio (8 kHz, from the proxies) and record a confidence
  score. Use the pro cameras' timecode where it exists and agrees.
- Writes `data/events/<event>/<day>/timeline.json`: an offset and confidence per source, plus a
  list of what didn't sync.
- **Best audio:** for each minute, pick the camera with the clearest speech, judged by voice-band
  level against the noise and words per second.
- **Run-of-show** lives in `config/events/<event>.json`: time ranges mapped to a teacher and a
  segment (talk, Q&A, entry, games…). You provide it, or Claude drafts it from the transcript for
  you to fix.

### C7b. Who is on screen (faculty recognition)

- **The gallery is `config/people.json`,** built and checked on the people page from Arivihan's
  official NEET kit (`NEET Assets/`). It holds faculty, mentors and toppers with:
  - the name to show on screen;
  - subject and title;
  - what students also call them;
  - their fan group name;
  - reference photos.
  Photo paths are relative to `kit_root`; set `kit_root` per machine. On the PC, copy the
  `NEET Assets` folder over and point `kit_root` at it.
- **Matching.** Compute a face embedding for each reference photo of a person with
  `face_match: true` (OpenCV's SFace model, which pairs with YuNet). Compare faces in each
  segment's frames against these and record `people: [{id, confidence}]` per segment.
- **Name the teacher in Claude's prompts.** Matches go into the labelling and moment prompts, so
  Claude knows who is speaking or on screen and uses the right name in captions and titles. This
  also fills in the run-of-show automatically; the user corrects it rather than writing it.
- **Only gallery people are identified.** Audience faces are compared and then discarded: no
  embeddings or identities of students are stored.

### C8. Moments on the event timeline (extend `steps/moments.py`)

- Build the transcript on the event timeline, taking each minute from its best-audio camera.
- Interleave crowd markers between the lines, for example `[CROWD LAUGH 3.1s]` or
  `[CHEER strong 5.4s]`.
- Add to the prompt:
  - this is a live event on stage in Kota, in front of thousands of NEET students;
  - the crowd's reaction shows whether a moment landed;
  - the vibe guide from Phase 5;
  - titles in the pages' voice, per `docs/TARGET_LOOK.md`.
- Add the new kinds after Phase 5 (for example `aura` and `crowd`), keeping the existing ones.
- Each moment also gets:
  - `teacher`, from the run-of-show;
  - `title` (the meme title), as well as `hook`.

### C9. Reactions (`fanpages/reactions.py`)

- **For each moment:** find audience segments from other synced cameras that overlap its payoff
  (end − 2 s to end + 4 s), have reaction actions, and are of ok quality or better. Rank them and
  attach the top 3.
- **For crowd peaks with no picked moment:** take the 30 s of stage speech before the peak as a
  new candidate and send it back to Claude.

### C10. Keep rules and harvest (`fanpages/harvest.py`; `fp harvest`)

**What to keep.** These are starting values in settings; the pilot tunes them.

| What | Rule | Clip |
|---|---|---|
| Moments | score ≥ 6 | Every synced stage angle (close and wide), from start − 2 s to end + 2 s |
| Reactions | Attached to a kept moment | The segment, ± 1 s |
| Crowd peaks | strength ≥ threshold, visual quality ok or better | The best audience angle, from 4 s before the peak to 6 s after |
| Teacher reactions | type `teacher_reaction`, hero ≥ 6 | The segment, ± 1 s |
| Filler | filler ≥ 7 and good quality. At most N per type per event day. No two within 60 s on one camera unless their actions differ. | The segment |
| Teacher with students | Any type in that group, quality ok or better. **Keep all of them**: they are the atmosphere reels' core. | The segment, ± 1 s |
| Long handheld takes | A continuous handheld shot of 8–20 s inside the crowd or with the teacher, filler ≥ 6 | The whole take (a single-take reel) |
| Slow-motion ready | High frame rate | A bonus on top of the rules above |

**How clips are cut:**
- Stream copy, with no re-encode, from the mount (pass 2) or the local raw file.
- Keep the source's container type, except MXF and MTS, which go into `.mkv`.
- Probe each clip to verify it. If stream copy fails, re-encode at high quality (NVENC, CQ 18).
- Each clip is saved as `data/library/<event>/<kind>/<clip id>.<ext>`. Next to it, a `.json`
  record holds:
  - the source and its Drive id;
  - the source time and the event time;
  - the camera;
  - the labels and scores;
  - the linked moment, if any;
  - the transcript excerpt.
- If kept clips cover more than 50% of a file, keep the whole file instead.

### C11. Library page (`fanpages/library.py`, writes `data/library.html`)

- A grid of clips. Each plays its range from the proxy.
- Filters: kind, type, actions, teacher, camera, quality, score.
- Moments link to their reactions.
- Per-event stats.
- Buttons to mark a clip "shouldn't have kept" or a moment as "missed". These feed the tuning of
  the keep rules.

### C12. The harvest loop and status

- **`fp harvest --loop`** repeats:
  1. fetch the next file;
  2. run the pass 1 steps;
  3. delete the raw file.
  When an event day is fully analysed, it then builds the timeline, moments, reactions and keep
  list, runs the pass 2 cuts, and verifies them.
- Downloading the next file overlaps with analysing the current one.
- **`fp harvest status`** shows, per link and day:
  - downloaded, analysed, deleted and harvested counts;
  - disk use;
  - today's Claude spend;
  - time remaining.
- Add a `harvest.bat` to start it by double-clicking.

### C13. Changes to existing code

- **Render from clips.** When a moment's raw file is gone, read it from its library clip, with the
  time offset applied (`catalog.video_path` and the render engine).
- **Cutaways.** A template option to cut to reaction clips from the library while the teacher's
  audio keeps playing.
- **New render modes for atmosphere reels** (`docs/TARGET_LOOK.md`, second kind):
  - **montage:** 6–10 library clips, hard cuts of about 1–4 s, the last shot held longest, 10–25 s
    in total. Uses the clips' live sound or a music bed, with one static label.
  - **single take:** one long handheld clip with a static label.
  - Claude picks and orders the clips from the library records. It also writes the label and the
    YouTube title in that style.
  - The label style is Instagram-native: white bold, with an optional coloured outline.
- **`llm.py`:**
  - read the API key from the pipeline's credentials file (A5);
  - send images for labels;
  - submit and poll Batches.
- **`steps/cut.py`.** OpenCV 5 no longer ships the Haar face file, so the fallback detector
  crashes if the YuNet download fails. Pin `opencv-python-headless<5`, or remove the fallback.
- **Use the full machine.** Add a `low_priority` setting. Set it to `false` on this dedicated PC
  so heavy jobs use all of it; the laptops keep it `true`.
- **Review pages.** `review.py` should play from proxies once the raw file is gone.

### C14. Tests

There are none yet. Add small ones with made-up inputs:
- sync: two audio tracks with a known offset;
- keep rules: hand-made segment lists;
- prune: refuses to delete when a step is missing.

---

# Part D: Rules for Claude on the PC

1. **Drive is read-only.** The rclone remote uses scope `drive.readonly`, and `drive.py` refuses
   write commands. Never move, rename or delete anything on Drive.
2. **Raw files are deleted only from local `footage/`,** only through `fp prune`, and only after
   verification. Until the user approves the pilot, list what would go and ask first.
3. **Never delete proxies, `data/`, or library clips** without asking.
4. **Spend.** Stay under `llm_daily_budget_usd` and report spend in the daily summary. If a batch
   would go over, stop and ask.
5. **Test small first.** Use 3–4 minute slices before full runs (the user's rule), and show
   results before scaling up.
6. **Publishing stays a dry run:** `fp publish` without `--live`.
7. **The audience is identifiable students, many under 18.** Filler can show the crowd. Never pick
   a moment that mocks or singles out an identifiable student; the moment prompt already says this.
8. **Git.** Commit code to a branch, and push when the user says so. Never commit footage, `data/`,
   keys or `config/drives.local.json`. The Kota inventory (`config/footage/`) is committed on purpose:
   the repo is private.
9. **When something needs the user, stop and say so plainly.** For example: Drive access fails,
   labels look wrong, or the disk is filling up.

---

# Rough estimates (Phase 1 replaces these with measured numbers)

Per hour of 4K camera footage (about 40–60 GB):

| Step | Time |
|---|---|
| Download at 500 Mbps | 10–20 min. The slowest step; the others overlap with it. |
| Proxy (GPU) | 5–10 min |
| Transcription (GPU) | 1–3 min |
| Shots and sound | 3–5 min |
| Labels | Asynchronous; Batches usually finish within an hour |
| Kept clips | Probably 5–15 minutes of footage |

1080p footage needs about a quarter of the download time and disk.

**Disk:**
- Working cache: 3 × the biggest file, plus 200 GB for the mount cache.
- Proxies: about 0.7 GB per camera-hour.
- Library: measured in the pilot.
