# Fan-Page Factory: working notes for Claude

> **Making an avatar reel** (a teacher's HeyGen avatar speaking a script the team wrote)? That's the
> avatar kit: read `avatar/CLAUDE.md` and follow the `avatar-reel` skill. The rest of this file is the
> fan-page factory and the render Mac, which an avatar reel never touches.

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
| 10b | Studio: the manager reviews reels, edits title/caption/hashtags, passes for upload, uploads to YouTube | in the cloud: https://arivihan-reels-studio-cn9.pages.dev, worker `fp cloud run` (`scripts/cloud.sh start`); locally `fp studio` | `cloud.py`, `cloud/`, `studio.py` |
| — | Avatar reels: the team's own Claude Code makes them from HeyGen takes and delivers them into To review | `avatar/av …` (the `avatar-reel` skill) | `avatar/`, `supabase/functions/avatar/` |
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
  - **Check the faces before a fan edit renders** (the user's call, 7 Dec 2026: names on screen must match
    the face). Face matching alone gets fooled by the printed faculty banner, Ritesh Sir's stage poster,
    and people who look alike.
    1. `fp reels check --ids <id>` writes `data/reels/<id>/faces.jpg`: the reference photo, then a crop of
       the matched face and the whole frame for every teacher shot. Look at it.
    2. Wrong shots go in `config/footage/face_fixes.json`: `not` lists them per teacher, `everyone` lists
       banner or poster clips.
    3. `fp reels fix --ids <id>` swaps only those shots and keeps the rest; check the sheet again.
    - The sheet shows every teacher shot, even clips Drive is refusing (it reads the local proxies).
      A red "NOT SHOWN" tile means that shot has to be checked by hand. Count the tiles against the
      teacher shots. Before 8 Dec, sheets silently skipped blocked clips, and when Drive refuses 3
      clips of one folder, the whole folder counts as blocked for 12 h.
    - Montages name no one, so they don't need it. Ritesh Sir (his poster) and Mahesh Kumar (looks like
      the students) get no fan edits.
  - **The music's vibe must match the video's** (the user's call, 7 Dec 2026):
    - `config/music_vibes.json` tags each track: aura, hype, feelgood, emotional or chill.
    - `reels.video_vibe` reads the shots: a teacher performing on stage = aura; crowds and phones up = hype;
      selfies, smiles, fan art and kids = feelgood; hotel, backstage and office = chill.
    - `create` swaps to music that fits when its first pick doesn't. `music_for(rid)` lists tracks that
      fit, same tempo shape first, so shots and face checks stay.
    - A teacher never gets the same song twice.
    - The words prompt never names the song.
  - The manager edits them on the studio page and passes the reel for upload. `fp publish`
    posts passed reels, but only with `--live` and a page set up in `config/pages.json`.
- **Music for reels:**
  - The kits' music folders, `assets/_local/music/` (the team's own audios), and uploads on
    the studio page.
  - `assets/_local/music/Team Drive - edit audio/`: 13 phonk/edit tracks the user shared on Drive
    (folder `1VNONEptGbOMk-Y7PM3wEQWI8OxhoNFPY`, copied read-only with the `arivihan` rclone
    remote). They are released songs: the page flags them ("add it in the Instagram app, or be
    sure you have the rights").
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

**YouTube** (the dashboard's Upload button is the main way now; see "Uploading from the dashboard")
1. Google Cloud project `arivihan-reels-neet`: YouTube Data API v3 on, consent screen **In production**
   (in Testing, logins expire after 7 days), unverified (people click past "Google hasn't verified
   this app"; up to 100 Google accounts). Scopes: `youtube.upload`, `youtube.readonly`.
2. Its **Web** OAuth client is in `<tools folder>/credentials/youtube_client_secret.json`. The CLI
   (`fp auth youtube --page <id>`) reads the same file.
3. Limits (checked Dec 2026): uploads have their own bucket, **100 a day per project** (all channels
   together, resets 1:30 pm IST). Since 2 Nov 2026 unaudited projects can upload public videos. An
   audit (support.google.com/youtube/contact/yt_api_form) is only for more than 100 a day.

**Instagram**
1. The account must be Business or Creator, linked to a Facebook Page, with a Meta app that
   has `instagram_content_publish`.
2. Run `fp auth instagram --page <id> --token <long-lived> --ig-user-id <id>`.
3. Tokens last about 60 days.

## Hosting the studio (free, always on)

Since 30 Nov 2026 the studio is in the cloud; since 7 Dec 2026 its link is
**https://arivihan-reels-studio-cn9.pages.dev**, and it doesn't change. The code is `fanpages/cloud.py`, `cloud/` and `scripts/cloud.sh`.
- `scripts/cloud.sh deploy` publishes to the Pages project `arivihan-reels-studio` in the Cloudflare
  account videogen60@gmail.com, which Cloudflare serves at **`-cn9`**.pages.dev (the plain name was
  taken). `https://arivihan-reels-studio.pages.dev` is a *separate* project in another account: it
  doesn't get deploys, has no Upload button, and Google only accepts sign-ins from `-cn9`. Use `-cn9`.

- **The page** (`cloud/web/index.html`) is a static page on Cloudflare Pages (free, commercial use
  allowed).
  - Since 9 Dec 2026 it is laid out like YouTube Studio, so the team finds it familiar (the user's
    request; the approved design is the canvas "Reels Studio redesign"). Pages are hash routes:
    `#/dashboard`, `#/content` (tabs by kind, chips by status), `#/reel/<id>`, `#/avatars`, `#/uploads`
    (with the channels), `#/music`, `#/activity`; Vedansh's `#accounts` return from `connect.html` opens
    the channels. Light and dark mode: a toggle in the top bar, kept in localStorage, defaulting to the
    system's setting. On a phone the menu is a drawer.
  - Since 7 Dec 2026 it lives in a separate Cloudflare account the user made for it, so teammates
    can be invited as members. That account's workers.dev subdomain is `arivihan-reels`.
  - The first link, `arivihan-reels-studio.pages.dev`, and the first keep-alive are in the user's
    old personal account. Cloudflare added "-cn9" because the old account still holds the name.
  - Don't share the Wrangler login or the Supabase secret key: invite people as members, or give
    them a token limited to Pages.
- **Supabase** (the user's own org "Tomar606's Org", free plan, project `arivihan-reels-studio`,
  ref `qdubmzmkrlfgmkfumjji`, Mumbai). It holds:
  - the reels, their history (`events`), the job queue (`jobs`) and the page's options (`meta`);
  - the videos, in bucket `reels`: the upload-quality MP4, a 720p preview for watching, the
    thumbnail, and 18 s music previews around each drop.
- **The page talks to Supabase directly** with the publishable key. It edits the words and the
  decisions, and queues jobs. `cloud/schema.sql` holds the guards (RLS plus triggers). The page
  can't:
  - change what the Mac owns (video, timeline, music);
  - pass a reel without a video, title, caption and hashtags;
  - add or delete reels;
  - queue more than one job per reel, or more than 20 in all.
- **Avatar reels** are made on the **avatar PC** (a team Windows PC), never on this Mac. Since 9 Dec 2026
  (the user's decision) the team uses only the dashboard: Avatar studio → New avatar reel (script, the
  HeyGen take uploaded to bucket `uploads/avatar/`), then Go or Change on the frames. Each request is a row
  in `avatar_jobs` (guarded by `avatar_jobs_guard`); the PC's worker (`avatar/kit/worker.py`, started at
  login by `avatar/windows/install-worker.bat`) takes them, calls Claude Code headless for the judgment
  (`avatar/kit/editor.py`), posts the review frames to `avatar-<slug>/frames/v<N>/`, moves
  `extra.avatar.stage` (take → take_failed | planning → frames → rendering → delivered; needs_take when a
  note changes the words), and picks up reels sent back from review (status `changes`) by itself. Its
  heartbeat is meta `avatar_worker` ("Avatar PC on"). The worker, like the kit, calls the Edge Function
  `supabase/functions/avatar` with a **delivery token** (secret `AVATAR_TOKEN`, kept here as `avatar_token`
  in `config/settings.local.json`); the token can add and update avatar reels and nothing else, so no
  team machine holds the project's keys. `scripts/cloud.sh functions` deploys it and sets the token;
  `scripts/cloud.sh kit-settings` prints what a teammate puts in `avatar/settings.local.json`.
  - The row is `kind='avatar'`, `subject` = the teacher, in `review`; its maker, script, version and every
    check (the face at 0.90 first) are in the jsonb column `extra.avatar`. Files go to
    `avatar-<slug>/v<N>/`; a new version deletes the old one and keeps the title, caption and
    hashtags the team edited on the page.
  - The page can't queue Mac jobs for them (`jobs_guard`), and the worker skips them: it has no copy.
    `prune` still removes their cloud video after the usual days; the maker keeps the original.
  - **The AI label:** `supabase/functions/uploads` sets YouTube's `containsSyntheticMedia` on every
    avatar reel it uploads. Never make that optional.
  - The page's Avatar studio lists the teachers from `meta` key `avatars`, which `publish_options`
    builds from `avatar/characters/*.json` (photo in the bucket at `_avatars/<id>.jpg`).
- **This Mac is the worker.** `scripts/cloud.sh start` runs `fp cloud run` in a restart loop.
  - It polls the queue every 5 s and runs each job: new reel, re-render, other shots, music,
    words, add music. Then it uploads the result.
  - It pulls the page's edits into data/reels/, so `fp publish` and the CLI see them.
  - It sends a heartbeat every 30 s; the page shows "The Mac is on/off".
  - When the Mac sleeps, the page still works (watch, edit, pass, download). Jobs wait for it.
  - **After a reboot, run `scripts/cloud.sh start` again.** The log is `data/cloud/worker.log`.
- **Keys:** `cloud_url`, `cloud_publishable_key`, `cloud_secret_key`, `cloud_ref` and
  `cloud_db_password` are in `config/settings.local.json` (not in git). `cloud/web/config.js` is
  made by `deploy` and isn't in git. `supabase login` and `wrangler login` are done on this Mac.
- **Stay inside the free plan** (the user, 9 Dec 2026: until it's truly impossible; then a paid plan is
  their call, not ours). The limits: 1 GB of files, a 500 MB database, 5 GB of egress a month (plus 5 GB
  served from Supabase's cache), and the project pausing after a week with no activity (the keep-alive
  stops that).
  - The database is about 15 MB; files are the tight one. A fan edit is about 21 MB of full video plus a
    3 MB preview and a thumbnail.
  - **The studio PC keeps every video; the cloud keeps the latest 10** (the user's call, 9 Dec 2026; the spec is
    `docs/STORAGE.md`). The PC's service (`studio_pc/`) mirrors every video into `D:\ReelsStudio`, serves them on
    the office network (port 8770), and takes older videos out of the cloud through the Edge Function
    `supabase/functions/storage` (token `STORAGE_TOKEN`, kept here as `storage_token`; `scripts/cloud.sh
    pc-settings` prints the PC's settings). Such a reel keeps its row with `media.removed` and `media.on_pc`;
    "Bring it back" on the page is a `storage_jobs` request the PC answers. Never removed from the cloud: reels in
    review, changes, approved, planned or rendering, with a YouTube upload waiting, or brought back in the last day.
  - **While the PC's heartbeat (meta `storage_worker`) is under 15 minutes old, the Mac's `prune()` stands down**
    and only reports the storage use; when the PC is off, it works as below.
  - The Mac's `prune()` (every 10 minutes) keeps files under `STORAGE_BUDGET_MB` = 450, or
    `cloud_storage_budget_mb` in the settings. It measures with `rpc/storage_usage`.
    - Always: rejected reels after 1 day, posted reels 3 days after their uploads finish.
    - Over budget, in this order: the 720p previews of ready and posted reels (the page plays the full
      video instead); old videos of reels being made again; posted reels; rejected reels.
    - Never touched: reels in review or ready to upload.
    - Still over: the Mac bar on the page asks the team to upload or reject ready reels. The Render Mac
      card shows "Cloud storage: X of 450 MB".
  - Avatar reels: the takes are deleted from `uploads/` when their request finishes, the review frames
    when the reel is delivered, and an older version's files when a new one arrives. The video is
    capped at 6 Mbit/s.
  - Everything uploaded carries a year-long cache header, so repeat views come from Supabase's cache.
- **Updating everything from this Mac** (the user's rule: they update the team's dashboard from here):
  - `scripts/cloud.sh release` applies the schema, deploys both functions and the page, and reloads the
    Mac worker.
  - The page shows its version (commit, `+` if uncommitted changes went out) in the name menu,
    from `cloud/web/version.js`, which is written at deploy.
  - A deploy from a copy that is behind `origin` is refused (`FORCE=1` to override), so nobody puts an
    older page over a teammate's newer one.
  - The avatar PC pulls pushed code by itself when idle and restarts on it.
- **The dashboard must be up all the time; reels are still made on this Mac** (the user's call,
  7 Dec 2026). The page and data never depend on the Mac:
  - `cloud/keepalive/` is a Cloudflare Worker (free cron, 08:47 and 20:47 IST) that reads one row
    from Supabase, so the free project never pauses for inactivity while the Mac is off.
    Redeploy with `scripts/cloud.sh keepalive`.
  - The worker recovers by itself after sleep or a network drop (`cloud.recover`, every 10 min
    and at start): cut-off jobs go back in the queue, and a cut-off "new" job whose reel exists
    becomes a render of that reel (no duplicates). Half-made reels get a render queued.
- **Open by the user's choice:** no password. Anyone with the link can edit and pass reels.
- **Changing things:**
  - The page: edit `cloud/web/index.html`, then run `scripts/cloud.sh deploy`.
  - The database: edit `cloud/schema.sql`, then run `scripts/cloud.sh schema` (safe to repeat).
  - **Switching Cloudflare accounts:**
    - Wrangler caches the old account ID in `.wrangler/cache/` and `cloud/keepalive/.wrangler/cache/`.
      Delete those after `wrangler login`, or every call fails with "Authentication error [code: 10000]".
    - A brand-new account also needs a workers.dev subdomain before the keep-alive's cron can be
      set (code 10063). Opening Workers & Pages in the dashboard makes one, or use
      `PUT /accounts/<id>/workers/subdomain`.
  - The project was made on classic Pages (`--force` the first time). Newer Wrangler otherwise
    tries to move it to Workers, which fails for a plain folder.
- **Retired:** `scripts/host_studio.sh` (a quick tunnel from this Mac). Its link changed on every
  network drop or sleep. `fp studio` still runs locally, but its edits don't reach the cloud.

## Uploading from the dashboard (YouTube, since 8 Dec 2026)

- **For the team:** 👤 Accounts → Connect a YouTube channel (sign in as the channel's owner or Brand
  Account manager; YouTube Studio "Editor" access isn't enough). On a reel in Ready to upload:
  ⬆ Upload → tick channels → title, description, Now (public/unlisted/private) or a time it goes
  public → each channel shows waiting → uploading → live, with a link and Retry.
- **Open by the user's choice** (8 Dec 2026): anyone with the link can connect, upload and
  disconnect. Logins are never readable by the page.
- **How it works:** the page calls the Edge Function `uploads` (`supabase/functions/uploads/index.ts`,
  deployed with `--no-verify-jwt`). It connects to Postgres directly (`SUPABASE_DB_URL`):
  - `public.accounts` and `public.uploads`: the page reads them, only the function writes.
  - `private.account_tokens` and `private.upload_sessions`: the refresh tokens and YouTube's resumable
    sessions; schema `private` isn't exposed to the API at all.
  - Uploads read the MP4 from bucket `reels` (the Mac needn't be on) and send it in 8 MB pieces,
    saving the place after each, so a function cut off at its time limit continues on the next run.
  - The pg_cron job `uploads-tick` wakes the function every minute **only while there's work**.
  - "At a set time" uploads at once as private with YouTube's `publishAt`; YouTube publishes it.
  - On success the reel becomes `posted` (first link in `posted_url`, `edited_at` set so
    `cloud.pull` brings it to the Mac) and the history gets "uploaded to YouTube · <channel>".
  - `cloud.prune` keeps a reel's cloud video while an upload of it is waiting.
- **Pages:** `cloud/web/connect.html` is Google's return address
  (`https://arivihan-reels-studio-cn9.pages.dev/connect.html`; Cloudflare serves it at `/connect`, so
  the page always sends `/connect.html`). `cloud/web/privacy.html` is the consent screen's privacy
  link.
- **Changing it:** `scripts/cloud.sh functions` deploys the function and sets its secrets
  (`YT_CLIENT_ID`, `YT_CLIENT_SECRET` from the credentials file, `OAUTH_REDIRECTS`). Setting
  secrets needs the Supabase **Administrator** role; Developer can only deploy. New tables: the
  "uploads" section at the end of `cloud/schema.sql` (it ran on its own; `scripts/cloud.sh schema`
  runs the whole file and is safe).
- **Instagram:** not built yet. The tables and screens are made for it (`platform`, holding uploads
  until `publish_at`, since Instagram's API can't schedule).

## Gates: nothing ships without passing (since 9 Dec 2026)

Every finished video is measured by the **gates** before it can reach To review, be passed, or go to
YouTube (the user's call: robust, like the PYQ kit's gates). The spec is `docs/GATES.md`; the engine is
`gates/`, the flows `config/gates/`.
- **One command, two flows:** `python -m gates check <video> --flow marketing|pyq …` (or `fp gates …`).
  `marketing`: avatar reels, fan edits, mahol reels, moment renders. `pyq`: PYQ videos the team uploads on
  the dashboard (over 3 minutes: split into parts; only the last part ends on the answer page).
  `python -m gates doctor` says whether a machine can run every gate.
- **Where they run:** the avatar worker after its final checks and `av check`; `av deliver` refuses without a
  passing report for the exact file (SHA-256) and sends it as `extra.gates`; `fp reels` renders (a failure
  sets status `failed` and the video isn't uploaded); the tenth check of `fp render`; the PYQ worker on the
  studio PC.
- **Never waived:** machine, face, integrity, format, answer page, AI label, hook. Other gates only when the
  flow marks them waivable, with a reason that travels to the dashboard. Never lower a pass mark to get a
  video out.
- **The face checker lives in `.venv-face`** (`setup-face.bat` / `./setup-face.sh`), never in `.venv`:
  torch and facenet-pytorch pin numpy < 2 and Pillow < 10.3. The gates and the avatar kit find it by
  themselves.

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
