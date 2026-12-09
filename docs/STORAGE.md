# Storage: everything on the studio PC, the latest 10 on the cloud dashboard

The user's call (9 Dec 2026): **every video lives on the studio PC** (`D:\ReelsStudio`, served on the office
network by the PC's local server), and **the cloud dashboard keeps only the latest 10 videos**, so Supabase's
free plan stays under the 450 MB budget. The cloud dashboard still works from anywhere; an older reel keeps
its row (title, history, gates, links) and shows "kept on the PC", with a button to bring it back.

## Who does what

| Part | Where | What |
|---|---|---|
| The archive | `D:\ReelsStudio` on the studio PC | every video version, its thumbnail, its gates report and a snapshot of its row; never deleted by any automatic step |
| The mirror | `studio_pc/sync.py` | every 2 min: rows changed since last time → download each new video version from bucket `reels` (public) into the archive, verify size and that it decodes |
| Cloud retention | `studio_pc/sync.py` | keeps at most **10** reels with a video in the cloud and the files under **450 MB**; removes the oldest others, **only after the archive holds a verified copy** |
| Bring back | `studio_pc/sync.py` | a `restore` request (from the cloud page or the local server) re-uploads the archived video into the cloud |
| The local server | `studio_pc/server.py` | `http://<PC>:8770`: browse, search, watch (seekable), download every video with its gates report; "Bring back to the dashboard" |
| PYQ checking | `studio_pc/pyq.py` | the PYQ worker (docs/GATES.md); stores every attempt, passed or failed, in the archive |
| The Mac's `prune()` | `fanpages/cloud.py` | **stands down while the studio PC is on** (meta `storage_worker` seen in the last 15 min); takes over again if the PC is off, as before |

### What the cloud always keeps (never removed by retention)

- a reel with an upload `queued`, `uploading` or `scheduled` (the YouTube uploader reads the bucket);
- a reel in `review`, `changes`, `approved`, `planned` or `rendering`;
- a reel brought back in the last 24 hours.

Then the most recently updated other reels fill the rest of the 10. If the must-keep reels alone are more than
10 or over 450 MB, they all stay and the page's storage bar says the team should upload or reject some.

## The archive layout

```
D:\ReelsStudio\
  reels\<reel id>\
    reel.json                 the row's latest snapshot (kind, subject, status, title, caption, hashtags,
                              extra, posted_url, created_at, updated_at) + "versions": [...] + "cloud": bool
    <version>\video.mp4       version = the row's media.v (an int for the Mac's reels, N for avatar/pyq)
    <version>\thumb.jpg
    <version>\gates.json      when the video went through gates on this PC (or extra.gates from the row)
    attempts\<stamp>\         PYQ uploads that failed their gates: video.mp4 + gates.json + request.json
  _state.json                 the mirror's cursor (last updated_at seen)
  _logs\studio_pc.log
```

## The Edge Function `supabase/functions/storage`

POST `{token, action, …}`; the token is the secret `STORAGE_TOKEN` (constant-time compare), deployed with
`--no-verify-jwt`. It can read reels, remove a reel's cloud files, put them back, and run `storage_jobs`.

| action | body | returns |
|---|---|---|
| `changes` | `{since}` (ISO time, or "") | `{reels: [{id, kind, subject, status, title, caption, hashtags, media, extra, duration, loudness, posted_url, created_at, updated_at}], now}`: rows with `updated_at > since`, oldest first, at most 200 |
| `keep` | — | `{upload_reels: [ids with an upload queued/uploading/scheduled]}` |
| `usage` | — | `{bytes, budget, buckets}` (rpc `storage_usage`; budget 450 MB) |
| `drop` | `{id, v, have: {video: bytes}}` | `{ok, freed}`: refuses (409) a reel the cloud must keep (list above), a `v` that isn't the row's current `media.v`, or `have.video` ≠ the bucket file's size. In one transaction: `media = {…media, video: null, preview: null, thumb: null, bytes: 0, removed: true, removed_at, on_pc: true, was: {video, preview, thumb, bytes}}` (`v` stays: the mirror and a restore key on it), the event "moved to the studio PC (kept there; the cloud keeps the latest 10)", then every file under `<id>/` is deleted (a failed delete rolls it all back) |
| `restore_start` | `{id, sizes: {video, thumb?}}` | `{uploads: {video, thumb?}, paths: {video, thumb?}}`: signed upload addresses under `<id>/back-<n>/` (≤ 50 MB each); only for a reel whose media is removed |
| `restore_finish` | `{id, paths}` | `{ok, bytes}`: both paths from the same `back-<n>/`, HEAD-checked; sets `media = {…media without was, video, thumb, preview: null, bytes, removed: false, restored_at}` (keeps `media.v` and `on_pc`, so the Mac doesn't upload it again), event "brought back to the dashboard from the studio PC" |
| `reset` | — | `{requeued}`: restore requests left running go back in the queue (the service starting up) |
| `claim` | — | `{job}`: the next queued `storage_jobs` row, now running (`job: null` when none) |
| `job` | `{id, status: done\|failed, error?}` | `{ok}` |
| `heartbeat` | `{busy, note, disk_gb, version, url, archive: {reels, videos, gb}, keep, budget_mb}` | `{ok}`: meta `storage_worker` (`url` cut to its http(s) origin) |

## The request table `public.storage_jobs` (cloud/schema.sql)

`id` bigint identity · `reel_id` text not null references reels · `action` text check in (`restore`) · `who` ≤ 40 ·
`status` `queued` → `running` → `done`/`failed` · `error` · `created_at`, `started_at`, `finished_at`.
`storage_jobs_guard` (insert from the page): the reel exists and its `media->>'removed' = 'true'`; no other open
request for it; at most 10 open in all; the page can't update rows.

## The page

- A reel whose `media.removed` is true: "Kept on the studio PC" with **Bring it back to the dashboard** (inserts a
  `storage_jobs` restore; shows waiting/running/failed) and **Open on the studio PC** (a link to
  `meta.storage_worker.url + "/reel/" + id`, opened in a new tab: it works on the office network only).
- Upload to YouTube and Pass for upload are disabled for such a reel: "Bring it back first" (`reels_guard` and the
  `uploads` function refuse it too).
- The dashboard's storage line: "Cloud: X of 450 MB · N of 10 videos · the studio PC keeps all M (G GB)", from
  `storage_usage` and meta `storage_worker.archive`; "Studio PC on/off" from meta `storage_worker`.

## Settings on the studio PC (`studio_pc\settings.local.json`, never committed)

| Key | |
|---|---|
| `cloud_url` | `https://<ref>.supabase.co` |
| `pyq_token`, `storage_token` | from `scripts/cloud.sh pc-settings` on the studio Mac |
| `your_name` | "Studio PC" |
| `storage_root` | `D:/ReelsStudio` |
| `cloud_keep_videos` | 10 |
| `cloud_budget_mb` | 450 |
| `server_port` | 8770 |
| `auto_update` | true (pulls pushed code when idle, like the avatar worker) |

## Setting up and checking the studio PC

1. `setup.bat`, then `setup-face.bat` (the face checker, for PYQ videos).
2. `scripts/cloud.sh pc-settings` on the studio Mac → save as `studio_pc\settings.local.json`.
3. `python -m studio_pc status`: the settings, the archive's drive, the cloud's use.
4. `studio_pc\windows\install-worker.bat` (as administrator: it opens port 8770 on private networks only).
5. The office opens the library at the address `status` prints (`http://<PC's address>:8770`); the dashboard's
   "Open on the studio PC" links there.

`python -m studio_pc mirror | retention --dry-run | restore <id> | serve` run one part by hand.
`python -m studio_pc.selftest` runs the whole service against a stand-in cloud (`studio_pc/mockcloud.py`).
**Turning the PC off for long is safe:** the Mac's `prune()` takes over after 15 minutes without a heartbeat (it
removes posted and rejected videos as before, so those are then only on the Mac or the PC); the archive is never
touched by either.
