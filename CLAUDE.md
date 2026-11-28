# Fan-Page Factory: working notes for Claude

The pipeline turns raw NEET-teacher footage into reels for about ten fan pages. All twelve
stations exist as code; the inputs arrive over time. The overview is
`Fan-Page Factory.html`; the technical spec is `fanpages/README.md`. Commands are run as
`./fp …` (or `fp.bat …` on Windows, or `.venv/bin/python -m fanpages …`).

## Stations and commands

| # | Station | Command | Code |
|---|---|---|---|
| 1–3 | Scan, audio, speech | `fp worker` / `fp run` | `steps/scan.py`, `audio.py`, `speech.py` |
| 4 | Moments | `fp moments` | `steps/moments.py`, `config/prompts/moments.md`, `config/kinds.json` |
| 5 | Cut (face tracking) | inside `fp render` | `steps/cut.py`, `render/reframe.py` |
| 6–7 | Edit + render | `fp render <moment> -t <template>`, `fp sample` | `render/engine.py`, `render/graphics.py`, `templates.py` |
| 8 | Checks | inside every render | `checks.py` |
| 6–7b | Montage (event-atmosphere reels) | `fp montage <plan.json>` | `montage.py`, `config/montage/` |
| — | Music: tempo, beats, drops, hype | `fp music` | `music.py` → `data/music/` |
| 6–7c | Reels from the library (teacher on the drop) | `fp reels make --kind fan_edit --person "…"`, `--kind mahol`, `fp reels faces` | `reels.py`, `config/prompts/reel_text.md` → `data/reels/` |
| 10b | Studio: the manager reviews reels, edits title/caption/hashtags, passes for upload | `fp studio` (port 8770); hosted with `scripts/host_studio.sh start` | `studio.py` |
| — | Who is who (names, reference photos) | `fp people` | `people.py`, `config/people.json` |
| — | Sort the footage (proxies, sheets, faces, labels) | `fp sort`, `fp sort --labels`, `--status`, `--page`, `--export`, `--from-drive` | `library.py` → `data/library/`, labels → `config/footage/kota_labels.json` |
| 9 | Queue | `fp queue build`, then `fp queue render` | `queue.py`, `config/pages.json` |
| 10 | Review | `fp review` | `reviewserver.py` |
| 11 | Post | `fp publish` (dry run), `fp publish --live` | `publish/` |
| 12 | Track | `fp track`, `fp track --report` | `track.py` |

## The footage PC and the Kota event

- **The footage:** three Google Drive links of iPhone clips from Arivihan's NEETGPT launch night in
  Kota. Every clip is listed in `config/footage/kota_inventory.json` (390 clips, 37.9 GB, about
  1.5 hours).
- **Where it's processed:** the PC is busy elsewhere. The full analysis runs on this Mac, but
  **only when the user says to start**. See "Where the analysis runs" in `docs/PC_PLAN.md`.
- **The sorted library** is `data/library/` (not in git). It holds a 540p proxy and a contact sheet per clip, faces,
  who is on screen, Claude's labels, the `by_category/` and `by_person/` folders, and `library.html`. Raw files
  are deleted after analysis; Drive keeps the originals. The sort ran on the Mac on 28 Nov 2026.
  - Clips too big for the free disk are read straight from Drive in one pass (no raw file).
    `fp sort --from-drive` does this for every clip.
  - **The labels are in git:** `config/footage/kota_labels.json` (from `fp sort --export`). It holds
    every clip's setting, shot types, best moments, reel fit, the faculty recognised and the loud
    moments. Read it to find shots. The library itself (proxies, sheets) stays on the Mac.
- **The approved first draft** is `config/montage/kota-mahol-01.json` (render with `fp montage`).
- **Reels from the library** (`fp reels`, `fp studio`):
  - Each reel is planned on the music: the music starts so its drop lands on the drop shot.
  - The drop shot is the teacher's biggest sustained close-up, from the face timelines in
    `data/library/timeline/`. It gets a punch, a flash, a light leak, a riser and a boom.
  - Sources are read from Drive once, into `data/montage/_segs/`. Changing the music or the text
    re-renders locally, which keeps Drive's download quota safe.
  - Claude writes the on-screen text, title, caption and hashtags (`config/prompts/reel_text.md`).
  - The manager edits them on the studio page and passes the reel for upload. `fp publish`
    posts passed reels, but only with `--live` and a page set up in `config/pages.json`.
- **Music for reels:**
  - The kits' music folders, `assets/_local/music/` (the team's own audios), and uploads on
    the studio page.
  - **Never download copyrighted songs** from YouTube or elsewhere. Trending audio is the
    team's call: they add files they have the rights to, or add the sound in the Instagram app
    when posting.
  - Tracks prefixed `ES_` are Epidemic Sound and need Arivihan's licence.
- **The kits** (`NEET Assets`, `Editing pack`) aren't in git. The `kits` setting says where they
  are, and plans use `{editing_pack}/...` paths.
- **The plan** (setup, build list, phases, rules) is in `docs/PC_PLAN.md`. On the PC, read it first.
- **The target look and voice** are in `docs/TARGET_LOOK.md`. Read it before writing prompts,
  titles or templates.
- **Google Drive is read-only.** Never change or delete anything there.
- **Local raw files** are deleted only through `fp prune`, after verification.

## When the user hands something over

### Raw footage

1. It goes in `footage/<TeacherName>/…`, or a path added to `footage_roots`.
2. Run `fp worker` (transcribe), then `fp moments`.
3. Check the picks in `data/review.html` and `fp list`.
4. Footage is git-ignored. Never commit it.

**Test footage: 3–4 minutes at most** (the user's rule).

### The editors' kit (music, SFX, overlays, fonts, LUTs)

1. Sort it into `assets/<kind>/<category>/`. The folder is the category (see `assets/README.md`).
   - **Music folders by mood:** `emotional`, `hype`, `funny`, `chill`, and so on. Listen to the
     tracks, or read their names and loudness, and file each one.
2. Licences go in sidecar `.json` files or `assets/licenses.json`. Without `cleared`, the
   music check waits; ask the user what each source allows.
3. Run `fp assets scan`, then `fp assets check`, for files over 95 MB, which go in `assets/_local/`.
4. Run `fp templates` to see what each template still lacks.

### Reference reels (the look the pages want)

1. Study them: hook style (font, box, colour, position, how long it stays), caption style
   (words at a time, highlight colour, position), zooms and cuts, stickers, music energy,
   colour grade, pacing.
2. Write a template per look in `assets/templates/<name>.json`. Use `"extends": "<base>"`
   for variations, so each page gets its own set (pages must not share a set).
3. Render `fp sample <moment> -t <name>` on a short moment. Pull frames with
   `ffmpeg -vf select=…,tile` and look at them before showing the user.
4. Fonts the references use: find an OFL/free equivalent, put it in `assets/fonts/`, and
   reference it by path.

### The channel list

Copy `config/pages.example.json` to `config/pages.json`. Each page needs:
- teacher, handle, post times and timezone;
- `weekly_mix`;
- its own `templates` set;
- music category per kind;
- platform ids.

Tokens are per machine: `fp auth youtube|instagram --page <id>`. Never put them in the repo.

### Account access

**YouTube**
1. Create a Google Cloud project with the YouTube Data API v3.
2. Create a Desktop OAuth client and save its JSON to `<tools folder>/credentials/youtube_client_secret.json`.
3. Run `fp auth youtube --page <id>`.
4. New projects are capped at about 6 uploads a day and stay private until Google's audit.

**Instagram**
1. The account must be Business or Creator, linked to a Facebook Page, with a Meta app that
   has `instagram_content_publish`.
2. Run `fp auth instagram --page <id> --token <long-lived> --ig-user-id <id>`.
3. Tokens last about 60 days.

## Hosting the studio (free)

`scripts/host_studio.sh start|stop|restart|url|status|password` runs three things from this Mac:
- the studio;
- a Cloudflare quick tunnel (free, no account), which gives an https `trycloudflare.com` link;
- `caffeinate`, so the Mac stays awake.

Details:
- **Password:** `studio_password` in `config/settings.local.json` (not in git), made on first
  start. Any user name works.
  - **`open` turns it off** (`"studio_open": true`): anyone with the link can approve, edit,
    upload and start reels. **`lock` turns it back on.**
  - Both restart only the studio, so the link stays the same.
  - The user chose open on 28 Nov 2026.
- **The link changes every time the tunnel restarts.** `url` prints the current one, and the
  manager needs the new link each time.
  - Quick tunnels die for good after a network drop or a sleep ("Tunnel not found").
  - The watchdog (`watch`, started by `start`) checks the link every minute. After 3 failures it
    starts a new tunnel, shows a Mac notification with the new link and copies it.
  - Every link so far is in `data/host/links.log`. `newlink` forces a new one.
- **Renders run on this Mac,** so the studio works only while it's on: plugged in, lid open.
  - On 28 Nov the battery ran down and the Mac slept, which took the studio offline.
  - `caffeinate` can't stop sleep on battery or with the lid closed.
- **No paid services:** for a fixed link later, a free Cloudflare account with a named tunnel
  works, but it needs a domain.

## Rules that are easy to break

- **Publishing is outward-facing.** `fp publish` is a dry run; only run `--live` when the
  user has said to post. Only approved slots go out.
- **Be gentle with the machine.** These laptops run other heavy sessions (arts-reels). The
  dedicated footage PC is the exception: see `docs/PC_PLAN.md`.
  - Every render and face-tracking job already runs at low priority.
  - Run tests on 8–10 s slices, one at a time.
  - Use the hardware encoder (VideoToolbox, NVENC), which `encoders.py` picks.
- **No ffmpeg text.** The Homebrew ffmpeg has no drawtext or libass. All text is drawn with
  Pillow (`render/graphics.py`), which shapes Devanagari through raqm.
- **The repo is code only.** `.githooks/pre-commit` blocks files over 95 MB and anything in
  `footage/` or `data/`.
- **Whisper:** large-v3-turbo with no temperature fallback (`-nf`), about 3× faster with the
  same text. Pieces are 12–28 s, cut at quiet points. Don't decode whole files; they drift.
