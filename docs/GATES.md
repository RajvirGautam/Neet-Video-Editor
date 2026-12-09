# Gates: nothing ships without passing

Every finished video goes through **gates** before it can reach To review, be passed for upload, or go to
YouTube. A gate measures the finished file (the exact bytes that will ship), not the plan that made it.
There are two flows:

| Flow | For | Config |
|---|---|---|
| `marketing` | avatar reels (avatar kit) and fan-page reels (fan edits, mahol reels, moment renders) | `config/gates/marketing.json` |
| `pyq` | PYQ videos made with the PYQ kit (the manim-video-solution-generator repo) and uploaded on the dashboard | `config/gates/pyq.json` |

```
python -m gates check <video.mp4> --flow marketing --kind avatar --teacher gaurav
python -m gates check <video.mp4> --flow pyq --presenter ritesh --part 2 --parts 2
python -m gates verify <video.mp4> --flow pyq          # is there a passing report for THIS file?
python -m gates flows                                   # every gate of both flows, with its pass mark
python -m gates doctor                                  # can this machine run every gate?
```
(`fp gates …` is the same command.)

## The rules the engine keeps

These come from the PYQ kit's `tools/gates.py`, where each one was learnt from a video that shipped wrong.

1. **One command runs every gate.** A video made off the usual path still meets them.
2. **A missing target fails.** A gate given a file that isn't there, or an input it needs, reports FAIL,
   never a quiet pass.
3. **A skip is not a pass.** A gate that doesn't apply (the answer page on part 1 of 2) prints SKIP with
   its reason, and skips are counted apart from passes.
4. **A required gate that can't run fails.** If this machine can't check faces (no torch), the face gate
   fails with "can't check faces on this machine", because an unchecked face is how a wrong presenter ships.
5. **The report belongs to one file.** It records the file's SHA-256. `verify` and every delivery step
   compare it, so a report for an older render can never vouch for a newer one.
6. **Gates measure; they never fix.** The one exception is lossless: the PYQ worker moves the MP4's index
   to the front (`-c copy -movflags +faststart`) before gating, which changes no picture or sound.
7. **Waivers are rare, named and recorded.** Only gates marked `"waivable": true` in the flow config can be
   waived, only with a reason (`--waive name="why"`), and the reason travels with the reel to the dashboard.
   The face, integrity, format, answer-page and AI-label gates are never waivable.

## The gates

| Gate | What it measures | marketing | pyq |
|---|---|---|---|
| `machine` | ffmpeg present; the face checker runs (when the flow needs faces); Pillow shapes Devanagari (when this machine drew the text); disk room | ✅ | ✅ |
| `integrity` | the whole file decodes with no errors; it has one video and one audio stream; picture and sound end together (within 0.3 s); the MP4 index is at the front, so the dashboard can play it before it's fully downloaded | ✅ | ✅ |
| `format` | 1080 × 1920, square pixels, no rotation flag, 30 fps constant, H.264 yuv420p, AAC | ✅ | ✅ + 48 kHz |
| `length` | seconds | avatar 15–60, fan 8–180 | 20–180 per part: over 180, split it into parts |
| `size` | MB, against the dashboard's 50 MB a file (free plan) | ≤ 48 | ≤ 48 |
| `loudness` | EBU R128 integrated loudness and true peak | −14 ± 1.5 LUFS, peak ≤ −1 dBTP | −16 ± 1.5 LUFS, peak ≤ −1 dBTP |
| `black` | no black stretch (blackdetect) | ≤ 0.5 s | ≤ 0.5 s |
| `freeze` | no frozen picture, except the allowed hold at the end | ≤ 3 s; end card allowed (avatar 4 s) | ≤ 3 s; the answer page allowed on the last part |
| `silence` | no dead air, except the allowed tail | ≤ 2.5 s | ≤ 2.5 s |
| `face` | the presenter is the teacher: FaceNet against the reference photo (see "The face gate") | avatar: required; fan: skipped (several people, checked by eye on the faces sheet) | required |
| `hook` | the first 3 s move (it opens on footage, never a still title) | — | ✅ |
| `answer_page` | the last part ends on the answer page: a still, bright, paper-like frame held ≥ 6.5 s, with no presenter face | — | last part; earlier parts SKIP |
| `producer` | the maker's own checks all passed (or were waived with a reason) | avatar: its 10 checks; moment renders: their 9 checks | — |
| `ai_label` | the report marks the video as AI-made, so the YouTube upload sets "altered or synthetic content" | avatar | ✅ (HeyGen presenter) |

### The face gate

Same model and calibration as `avatar/kit/face.py` (MTCNN + InceptionResnetV1/VGGFace2, cosine similarity to
the reference photo). The decision is the **median**, never one frame. Calibration (8 Dec 2026, Gaurav Sir;
the PYQ kit's for Ritesh Sir): the real man ≥ 0.92, Veo look-alikes ≈ 0.62–0.86, other faculty 0.11–0.46.

- When the maker knows where the presenter is on screen (the avatar plan's beats), the gate samples there.
- When it doesn't (a PYQ video uploaded as a finished file), it samples 15 frames between 0.5 s and the
  answer page. Faces scoring under 0.50 are a different person in a cutaway (a villager in a Veo clip), not
  a stand-in presenter, so they're counted and listed but left out of the median. A look-alike stand-in
  (0.6–0.88) stays in, so it pulls the median under the mark. Needs at least 4 frames ≥ 0.50.
- Reference photos: avatar teachers in `avatar/characters/`, PYQ presenters in `config/gates/presenters/`
  (kept apart on purpose: everything in `avatar/characters/` shows in the dashboard's Avatar studio).

The face checker needs torch and facenet-pytorch, which pin numpy < 2 and Pillow < 10.3. They live in their
own environment, `.venv-face`, never in `.venv` (installing them there breaks the fan-page pipeline). The
engine finds it by itself; `face_python` in `config/settings.local.json` points elsewhere.

## The report

Written beside the video as `<video>.gates.json`, and sent to the dashboard as `extra.gates`:

```json
{
  "v": 1, "flow": "pyq", "kind": "pyq", "ok": true,
  "summary": "13 passed · 0 failed · 1 skipped",
  "synthetic": true,
  "file": {"name": "video.mp4", "sha256": "…", "bytes": 41234567, "duration": 174.2},
  "at": "2026-12-09T17:20:00+05:30", "machine": "DESKTOP-2SBQH2K", "code": "9cfda31",
  "gates": [
    {"name": "format", "result": "pass", "label": "Picture and sound",
     "value": "1080x1920 30fps h264/aac 48kHz", "need": "1080x1920 30fps h264/aac 48kHz"},
    {"name": "answer_page", "result": "skip", "label": "Ends on the answer page",
     "why": "part 1 of 2: only the last part ends on the answer page"},
    {"name": "loudness", "result": "fail", "label": "Loudness", "value": "-19.2 LUFS, peak -3.1 dBTP",
     "need": "-16 ± 1.5 LUFS, peak ≤ -1", "fix": "raise the mix by about 3 dB in the PYQ kit and render again"}
  ]
}
```
`result` is `pass`, `fail` or `skip`; a failed gate may carry `fix` (what to do, in plain words) and a waived
one `waived` (the reason). `ok` is true only when no gate failed. The report stays under 8 KB.

## Where the gates are enforced

| Path | Where | What happens on a failure |
|---|---|---|
| Avatar reels | `avatar/kit/worker.py` after the final checks; `avatar/kit/deliver.py` refuses without a passing report for the exact file; `supabase/functions/avatar` `finish` refuses without a passing marketing report for the bytes that arrived | the reel goes back to its frames with the reasons; nothing is delivered |
| Fan edits and mahol reels | `fanpages/reels.py` after each render, on the Mac | status `failed` with the reasons; the video isn't uploaded |
| Moment renders (`fp render`) | `fanpages/checks.py` (a tenth check, `gates`) | the reel is held, like any failed check |
| PYQ videos | the studio PC's service (`studio_pc/pyq.py`) | the reel shows `failed` with every gate's result; upload a fixed video |
| Passing for upload | `cloud/schema.sql` (`reels_guard`) | a PYQ reel needs `extra.gates.ok = true`; any reel with `ok = false` can't be passed |
| YouTube | `supabase/functions/uploads` | refuses a reel whose gates failed; sets the AI label for `avatar` and `pyq` reels and whenever `extra.gates.synthetic` |

## PYQ videos on the dashboard

The team uploads the finished PYQ video on the dashboard (Create → PYQ video, `#/pyq/new`). The **PYQ
worker** (the studio PC's service, `studio_pc/`) takes it, runs the `pyq` gates and either puts it into To review or marks it failed
with every gate's result. A video over 3 minutes is split into parts in the PYQ kit; each part is uploaded
as its own reel (part 1 of 2, part 2 of 2), and only the last part must end on the answer page.

### The request table `public.pyq_jobs` (cloud/schema.sql)

| Column | |
|---|---|
| `id` | bigint identity |
| `reel_id` | text, null for `new` |
| `action` | `new` (a part's first upload) or `replace` (a fixed video for an existing PYQ reel) |
| `args` | jsonb, < 8000 bytes: `question_id`, `title` (Hindi title), `subject`, `presenter`, `part`, `parts`, `file` (`pyq/<uuid>.mp4` in bucket `uploads`), optional `yt_title`, `caption`, `hashtags` (array) |
| `who` | ≤ 40 chars |
| `status` | `queued` → `running` → `done` / `failed` |
| `error`, `result` | text |
| `created_at`, `started_at`, `finished_at` | timestamptz |

`pyq_jobs_guard` (insert from the page): at most 10 open requests; `file` must match `^pyq/[A-Za-z0-9._-]+\.mp4$`;
`question_id` must match `^[A-Za-z0-9][A-Za-z0-9-]{1,39}$`; `title` 1–120 chars; `subject` and `presenter`
non-empty; `part` and `parts` integers 1–9 with `part ≤ parts`. `new` sets `reel_id` null. `replace` needs a
reel of kind `pyq` in status `failed`, `review` or `changes` with no open request. The page can't update rows.
Storage: the page may insert into bucket `uploads` under folder `pyq/` (50 MB a file, video/mp4).

### Reel rows of kind `pyq`

- `id`: `pyq-<question id, lower case>` for a single part, `pyq-<question id>-p<N>` when `parts > 1`
  (e.g. `pyq-his-c6-sa-04-p2`); must match `^pyq-[a-z0-9][a-z0-9-]{2,70}$`.
- `subject`: `<Subject> · <QUESTION ID>` (≤ 60), `title` defaults to `yt_title` or
  `<QUESTION ID> — <Hindi title>` (+ ` (भाग N/M)` for parts), at most 100 characters (YouTube's limit).
- `status`: `planned` while the worker gates it, `failed` when a gate failed, `review` when it passed.
- `media`: `{v, video, thumb, bytes}` in bucket `reels` under `pyq-…/v<N>/` (`video.mp4`, `thumb.jpg`). No
  720p preview (storage is the free plan's limit; the page plays the video itself).
- `extra.pyq`: `{question_id, title, subject, presenter, part, parts, uploaded_by, version, stage, message}`;
  `stage` is `gating`, `failed` or `delivered`.
- `extra.gates`: the report above.

### The Edge Function `supabase/functions/pyq`

POST JSON `{token, action, …}`; the token is the secret `PYQ_TOKEN` (constant-time compare), deployed with
`--no-verify-jwt`. The token can only touch `pyq_jobs` and reels whose id starts `pyq-`.

| action | body | returns |
|---|---|---|
| `reset` | — | `{requeued}`: running requests go back to queued (the worker starting up) |
| `claim` | — | `{job, file_url}`: the next queued request, now running, with a 1-hour signed download address for its upload (`job: null` when there's none) |
| `job` | `{id, status: running\|done\|failed, error?, result?, reel_id?}` | `{ok}`; a finished request's upload is deleted from `uploads` |
| `reel` | `{id, fields: {status?: planned\|failed, error?, subject?, title?, caption?, hashtags?, pyq?: {…merged}, gates?: report}, event?, who?}` | `{ok}`: creates or updates the PYQ reel (title, caption and hashtags only fill empty ones) |
| `start` | `{id, sizes: {video, thumb}}` | `{v, uploads: {video, thumb}}`: signed upload addresses for `pyq-…/v<N>/` (each ≤ 50 MB) |
| `finish` | `{id, v, subject, title, caption, hashtags, duration, loudness, who, extra: {pyq, gates}}` | `{ok, v}`: refuses unless `extra.gates.ok === true` and the files arrived; status `review`; deletes the older version's files |
| `usage` | — | `{bytes, budget}`: storage used by both buckets (rpc `storage_usage`) and the budget (450 MB) |
| `heartbeat` | `{busy, note, disk_gb, version, face}` | `{ok}`: meta `pyq_worker`, shown on the page as "PYQ PC on" |
| `status` | `{id?}` | `{reels: [...]}` |

### The page (cloud/web/index.html)

- Content tab "PYQ" (kind `pyq`), Create → "PYQ video", the PYQ page `#/pyq` (requests, PYQ reels by
  status, how it works) and the form `#/pyq/new`: question ID, Hindi title, subject, presenter (meta
  `pyq_presenters`, fallback Ritesh Sir), part N of M, the MP4 (≤ 50 MB, uploaded to `uploads/pyq/<uuid>.mp4`),
  optional YouTube title, caption and hashtags.
- A "Gates" section on every reel that has `extra.gates`: each gate with pass/fail/skip, its value, pass
  mark, reason and fix. The Checks column shows the gates' summary.
- A failed PYQ reel offers "Upload a fixed video" (a `replace` request).
- The upload dialog shows the AI-label note for `pyq` reels as it does for avatar reels.
- The "PYQ PC on/off" pill from meta `pyq_worker`.

## Setting up the studio PC (once, Windows)

PYQ checking is one part of the studio PC's service, which also keeps every video (docs/STORAGE.md).

1. Setup as in the main README (`setup.bat`), then `setup-face.bat` (the face checker's own environment).
2. On the studio Mac: `scripts/cloud.sh pc-settings` prints this PC's settings; save them as
   `studio_pc\settings.local.json` (`cloud_url`, `pyq_token`, `storage_token`, `storage_root`, …). Never commit it.
3. `python -m gates doctor` must show no FIX lines; `python -m studio_pc status` shows what's on.
4. Double-click `studio_pc\windows\install-worker.bat` (as administrator, so it can open port 8770 to the office
   network): the service starts now and at every login.
5. `python -m studio_pc.selftest` proves the whole service against a stand-in cloud (2–3 minutes).
