-- Reels Studio in the cloud (Supabase, free plan).
--
-- Who can do what:
--   * The page (cloud/web, publishable key = role anon) reads everything, edits the words, page,
--     post time and decisions, adds history events, queues jobs for the Mac and uploads music.
--   * The Mac worker (`fp cloud run`, secret key = role service_role) bypasses RLS: it adds reels,
--     uploads videos, and owns the status while a reel is being made.
--   * The guard triggers below hold the page to its part, so an open link can't break a reel.
--
-- Apply with: scripts/cloud.sh schema (safe to run again).

-- ── tables ──────────────────────────────────────────────────────────────────
create table if not exists public.reels (
  id             text primary key check (id ~ '^[a-z0-9-]{3,80}$'),
  kind           text not null,
  subject        text,
  status         text not null default 'planned'
                 check (status in ('planned','rendering','review','changes','approved','rejected','posted','failed')),
  on_screen_text text not null default '' check (length(on_screen_text) <= 120),
  title          text not null default '' check (length(title) <= 200),
  caption        text not null default '' check (length(caption) <= 2200),
  hashtags       text[] not null default '{}' check (cardinality(hashtags) <= 30),
  page           text not null default '' check (length(page) <= 80),
  post_at        text not null default '' check (length(post_at) <= 40),
  note           text not null default '' check (length(note) <= 2000),
  posted_url     text not null default '' check (length(posted_url) <= 500),
  needs_render   boolean not null default false,
  error          text not null default '',
  track          jsonb not null default '{}',
  drop_at        real,
  duration       real,
  loudness       real,
  timeline       jsonb not null default '[]',
  shots          jsonb not null default '[]',
  media          jsonb not null default '{}',      -- {v, video, preview, thumb, bytes} in bucket "reels"
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  edited_at      timestamptz,                      -- last change made on the page (the Mac pulls these)
  extra          jsonb not null default '{}'       -- {avatar: {…}, pyq: {…}, gates: the gates' report (docs/GATES.md)}
);
-- avatar reels (avatar/, delivered through supabase/functions/avatar) keep their maker, script and checks here
alter table public.reels add column if not exists extra jsonb not null default '{}';

create table if not exists public.jobs (
  id          bigint generated always as identity primary key,
  reel_id     text references public.reels(id) on delete cascade,
  action      text not null check (action in ('new','render','replan','music','words','track')),
  args        jsonb not null default '{}' check (pg_column_size(args) < 2000),
  who         text not null default '' check (length(who) <= 40),
  status      text not null default 'queued' check (status in ('queued','running','done','failed')),
  error       text not null default '',
  created_at  timestamptz not null default now(),
  started_at  timestamptz,
  finished_at timestamptz
);
create index if not exists jobs_open on public.jobs (status, id);

create table if not exists public.events (
  id       bigint generated always as identity primary key,
  reel_id  text not null references public.reels(id) on delete cascade,
  at       timestamptz not null default now(),
  who      text not null default '' check (length(who) <= 40),
  event    text not null check (length(event) <= 200),
  note     text not null default '' check (length(note) <= 2000),
  source   text not null default 'page' check (source in ('page','mac','kit','pc'))
);
-- 'kit': the avatar kit's and the PYQ PC's deliveries (supabase/functions/avatar, pyq);
-- 'pc': the studio PC moving a video off the cloud or bringing it back (supabase/functions/storage)
alter table public.events drop constraint if exists events_source_check;
alter table public.events add constraint events_source_check check (source in ('page','mac','kit','pc'));
create index if not exists events_reel on public.events (reel_id, at);

create table if not exists public.meta (
  key        text primary key,
  value      jsonb not null default '{}',
  updated_at timestamptz not null default now()
);

-- ── guards ──────────────────────────────────────────────────────────────────
create or replace function public.is_mac() returns boolean language sql stable
set search_path = '' as $$ select current_user in ('service_role', 'postgres', 'supabase_admin') $$;

create or replace function public.reels_guard() returns trigger language plpgsql
set search_path = '' as $$
begin
  new.updated_at := now();
  if public.is_mac() then
    return new;
  end if;
  if (new.id, new.kind, new.subject, new.error, new.track, new.drop_at, new.duration, new.loudness,
      new.timeline, new.shots, new.media, new.created_at, new.extra)
     is distinct from
     (old.id, old.kind, old.subject, old.error, old.track, old.drop_at, old.duration, old.loudness,
      old.timeline, old.shots, old.media, old.created_at, old.extra) then
    raise exception 'That part is set by the Mac.';
  end if;
  if new.status is distinct from old.status then
    if old.status in ('planned', 'rendering') then
      raise exception 'It''s being made; wait for it to finish.';
    end if;
    if new.status not in ('review', 'changes', 'approved', 'rejected', 'posted') then
      raise exception 'Only the Mac sets "%".', new.status;
    end if;
    if new.status = 'approved' then
      -- moved to the studio PC (docs/STORAGE.md): YouTube reads the cloud copy, so it has to come back first
      if new.media->>'removed' = 'true' and new.media->>'on_pc' = 'true' then
        raise exception 'This video is kept on the studio PC: bring it back to the dashboard first.';
      end if;
      if coalesce(new.media->>'video', '') = '' then
        raise exception 'Render it first.';
      end if;
      if new.needs_render then
        raise exception 'The on-screen text changed: re-render first, then pass it.';
      end if;
      if btrim(new.title) = '' or btrim(new.caption) = '' or cardinality(new.hashtags) = 0 then
        raise exception 'Fill in the title, caption and hashtags first.';
      end if;
      -- the gates (docs/GATES.md): a video that failed them never goes out, and a PYQ video goes out
      -- only with a passing report (its gates are the only check it gets here)
      if new.extra->'gates'->>'ok' = 'false' then
        raise exception 'It failed its gates: fix it and send it again.';
      end if;
      if new.kind = 'pyq' and coalesce(new.extra->'gates'->>'ok', '') <> 'true' then
        raise exception 'It hasn''t passed its gates yet.';
      end if;
    end if;
    if new.status = 'changes' and btrim(new.note) = '' then
      raise exception 'Say what to change.';
    end if;
  end if;
  new.edited_at := now();
  return new;
end $$;

drop trigger if exists reels_guard on public.reels;
create trigger reels_guard before update on public.reels for each row execute function public.reels_guard();

create or replace function public.jobs_guard() returns trigger language plpgsql
set search_path = '' as $$
begin
  if public.is_mac() then
    return new;
  end if;
  if tg_op = 'UPDATE' then
    raise exception 'Only the Mac updates jobs.';
  end if;
  new.status := 'queued';
  new.error := '';
  new.started_at := null;
  new.finished_at := null;
  new.created_at := now();
  if (select count(*) from public.jobs where status in ('queued', 'running')) >= 20 then
    raise exception 'The Mac already has 20 jobs waiting; try again when some are done.';
  end if;
  if new.action in ('render', 'replan', 'music', 'words') then
    if new.reel_id is null then
      raise exception 'Which reel?';
    end if;
    if exists (select 1 from public.jobs where reel_id = new.reel_id and status in ('queued', 'running')) then
      raise exception 'This reel already has a job waiting for the Mac.';
    end if;
    if exists (select 1 from public.reels where id = new.reel_id and status in ('posted', 'rejected')) then
      raise exception 'Move it back to review first.';
    end if;
    if exists (select 1 from public.reels where id = new.reel_id and kind = 'avatar') then
      raise exception 'Avatar reels are remade by whoever made them: Ask for changes with a note.';
    end if;
    if exists (select 1 from public.reels where id = new.reel_id and kind = 'pyq') then
      raise exception 'PYQ videos are fixed in the PYQ kit: upload a fixed video.';
    end if;
  end if;
  return new;
end $$;

drop trigger if exists jobs_guard on public.jobs;
create trigger jobs_guard before insert or update on public.jobs for each row execute function public.jobs_guard();

-- ── access ──────────────────────────────────────────────────────────────────
alter table public.reels  enable row level security;
alter table public.jobs   enable row level security;
alter table public.events enable row level security;
alter table public.meta   enable row level security;

grant usage on schema public to anon, authenticated, service_role;
grant select, update on public.reels to anon, authenticated;
grant select, insert on public.jobs, public.events to anon, authenticated;
grant select on public.meta to anon, authenticated;
grant all on public.reels, public.jobs, public.events, public.meta to service_role;
grant usage, select on all sequences in schema public to anon, authenticated, service_role;
grant execute on function public.is_mac() to anon, authenticated, service_role;

drop policy if exists reels_read on public.reels;
drop policy if exists reels_edit on public.reels;
create policy reels_read on public.reels for select to anon, authenticated using (true);
-- open by the user's choice (anyone with the link); reels_guard limits what an edit can change
create policy reels_edit on public.reels for update to anon, authenticated using (true) with check (true);

drop policy if exists jobs_read on public.jobs;
drop policy if exists jobs_queue on public.jobs;
create policy jobs_read on public.jobs for select to anon, authenticated using (true);
create policy jobs_queue on public.jobs for insert to anon, authenticated with check (status = 'queued');

drop policy if exists events_read on public.events;
drop policy if exists events_add on public.events;
create policy events_read on public.events for select to anon, authenticated using (true);
create policy events_add on public.events for insert to anon, authenticated with check (source = 'page');

drop policy if exists meta_read on public.meta;
create policy meta_read on public.meta for select to anon, authenticated using (true);

-- ── storage ─────────────────────────────────────────────────────────────────
-- reels:   public read (videos, previews, thumbnails, music previews); only the Mac writes.
-- uploads: music the team adds on the page; the Mac fetches, analyses and deletes it.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('reels', 'reels', true, 52428800, array['video/mp4', 'image/jpeg', 'audio/mpeg']),
       ('uploads', 'uploads', false, 52428800, array['audio/*', 'video/mp4'])
on conflict (id) do update set public = excluded.public, file_size_limit = excluded.file_size_limit,
                               allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "page uploads music" on storage.objects;
create policy "page uploads music" on storage.objects for insert to anon, authenticated
  with check (bucket_id = 'uploads' and (storage.foldername(name))[1] = 'music');
-- the HeyGen takes the team uploads with a New avatar reel (the avatar PC fetches them, then deletes them)
drop policy if exists "page uploads avatar takes" on storage.objects;
create policy "page uploads avatar takes" on storage.objects for insert to anon, authenticated
  with check (bucket_id = 'uploads' and (storage.foldername(name))[1] = 'avatar');
-- the finished PYQ videos the team uploads (the PYQ PC fetches them, gates them, then deletes them)
drop policy if exists "page uploads pyq videos" on storage.objects;
create policy "page uploads pyq videos" on storage.objects for insert to anon, authenticated
  with check (bucket_id = 'uploads' and (storage.foldername(name))[1] = 'pyq');

-- ── avatar reels made on the avatar PC (avatar/kit/worker.py) ────────────────
-- The team asks on the page (New avatar reel, Go, Change, a new take); the avatar PC's worker takes the
-- requests through supabase/functions/avatar with its delivery token, never the database keys.
--   new     args {teacher, format, script, approved_by, brief, on_screen_title, title, caption, hashtags,
--                 cta, offer, file ('avatar/<uuid>.mp4' in uploads) | inbox (a file in the PC's avatar/inbox)}
--   go      approve the frames: render and deliver            change  args {note}: change the frames
--   retake  args {file | inbox, script?, approved_by?}: a new HeyGen take (and maybe a new approved script)
create table if not exists public.avatar_jobs (
  id          bigint generated always as identity primary key,
  reel_id     text,
  action      text not null check (action in ('new','go','change','retake')),
  args        jsonb not null default '{}' check (pg_column_size(args) < 16000),
  who         text not null default '' check (length(who) <= 40),
  status      text not null default 'queued' check (status in ('queued','running','done','failed')),
  error       text not null default '',
  result      text not null default '',
  created_at  timestamptz not null default now(),
  started_at  timestamptz,
  finished_at timestamptz
);
create index if not exists avatar_jobs_open on public.avatar_jobs (status, id);

create or replace function public.avatar_jobs_guard() returns trigger language plpgsql
set search_path = '' as $$
declare r record;
begin
  if public.is_mac() then
    return new;
  end if;
  if tg_op = 'UPDATE' then
    raise exception 'Only the avatar PC updates its requests.';
  end if;
  new.status := 'queued'; new.error := ''; new.result := '';
  new.started_at := null; new.finished_at := null; new.created_at := now();
  if (select count(*) from public.avatar_jobs where status in ('queued', 'running')) >= 10 then
    raise exception 'The avatar PC already has 10 requests waiting; try again when some are done.';
  end if;
  if coalesce(new.args->>'file', '') <> '' and new.args->>'file' !~ '^avatar/[A-Za-z0-9._-]+\.mp4$' then
    raise exception 'That video isn''t one the page uploaded.';
  end if;
  if coalesce(new.args->>'inbox', '') <> '' and new.args->>'inbox' !~ '^[^/\\:*?"<>|]{1,120}$' then
    raise exception 'Give just the video''s file name, as it is in the avatar PC''s inbox.';
  end if;
  if new.action = 'new' then
    new.reel_id := null;
    if btrim(coalesce(new.args->>'teacher', '')) = '' then raise exception 'Pick the teacher.'; end if;
    if btrim(coalesce(new.args->>'script', '')) = '' then raise exception 'Paste the approved script.'; end if;
    if length(new.args->>'script') > 6000 then raise exception 'That script is too long for one reel.'; end if;
    if btrim(coalesce(new.args->>'approved_by', '')) = '' then raise exception 'Say who approved the script.'; end if;
    if coalesce(new.args->>'file', '') = '' and coalesce(new.args->>'inbox', '') = '' then
      raise exception 'Add the HeyGen video.';
    end if;
    return new;
  end if;
  select id, kind, status, extra into r from public.reels where id = new.reel_id;
  if not found or r.kind <> 'avatar' then
    raise exception 'That isn''t an avatar reel.';
  end if;
  if exists (select 1 from public.avatar_jobs where reel_id = new.reel_id and status in ('queued', 'running')) then
    raise exception 'The avatar PC is already working on this reel.';
  end if;
  if new.action in ('go', 'change') and not (r.status = 'planned' and r.extra->'avatar'->>'stage' = 'frames') then
    raise exception 'That reel isn''t waiting for this.';
  end if;
  if new.action = 'change' and btrim(coalesce(new.args->>'note', '')) = '' then
    raise exception 'Say what to change.';
  end if;
  if new.action = 'retake' then
    if not (r.status = 'failed' and r.extra->'avatar'->>'stage' in ('take_failed', 'needs_take')) then
      raise exception 'That reel isn''t waiting for a new take.';
    end if;
    if coalesce(new.args->>'file', '') = '' and coalesce(new.args->>'inbox', '') = '' then
      raise exception 'Add the HeyGen video.';
    end if;
    if btrim(coalesce(new.args->>'script', '')) <> '' and btrim(coalesce(new.args->>'approved_by', '')) = '' then
      raise exception 'Say who approved the new script.';
    end if;
  end if;
  return new;
end $$;

drop trigger if exists avatar_jobs_guard on public.avatar_jobs;
create trigger avatar_jobs_guard before insert or update on public.avatar_jobs
  for each row execute function public.avatar_jobs_guard();
alter table public.avatar_jobs enable row level security;
grant select, insert on public.avatar_jobs to anon, authenticated;
grant all on public.avatar_jobs to service_role;
grant usage, select on all sequences in schema public to anon, authenticated, service_role;
drop policy if exists avatar_jobs_read on public.avatar_jobs;
create policy avatar_jobs_read on public.avatar_jobs for select to anon, authenticated using (true);
drop policy if exists avatar_jobs_queue on public.avatar_jobs;
create policy avatar_jobs_queue on public.avatar_jobs for insert to anon, authenticated with check (status = 'queued');

-- ── PYQ videos, checked on the PYQ PC (pyq/worker.py; docs/GATES.md) ──────────
-- The team uploads a finished PYQ video on the page (Create → PYQ video); the PYQ PC's worker takes the
-- request through supabase/functions/pyq with its own token (never the database keys), runs the pyq gates,
-- and puts the video into To review, or marks the reel failed with every gate's result.
--   new      args {question_id, title (Hindi), subject, presenter, part, parts, file ('pyq/<uuid>.mp4' in
--                  uploads), yt_title?, caption?, hashtags?}: a part's first upload
--   replace  args {file}: a fixed video for a PYQ reel that failed its gates, or that the team sent back
-- A video over 3 minutes is split into parts in the PYQ kit; each part is its own request and its own reel.
create table if not exists public.pyq_jobs (
  id          bigint generated always as identity primary key,
  reel_id     text,
  action      text not null check (action in ('new','replace')),
  args        jsonb not null default '{}' check (pg_column_size(args) < 8000),
  who         text not null default '' check (length(who) <= 40),
  status      text not null default 'queued' check (status in ('queued','running','done','failed')),
  error       text not null default '',
  result      text not null default '',
  created_at  timestamptz not null default now(),
  started_at  timestamptz,
  finished_at timestamptz
);
create index if not exists pyq_jobs_open on public.pyq_jobs (status, id);

create or replace function public.pyq_jobs_guard() returns trigger language plpgsql
set search_path = '' as $$
declare r record; rid text;
begin
  if public.is_mac() then
    return new;
  end if;
  if tg_op = 'UPDATE' then
    raise exception 'Only the PYQ PC updates its requests.';
  end if;
  new.status := 'queued'; new.error := ''; new.result := '';
  new.started_at := null; new.finished_at := null; new.created_at := now();
  if (select count(*) from public.pyq_jobs where status in ('queued', 'running')) >= 10 then
    raise exception 'The PYQ PC already has 10 videos waiting; try again when some are done.';
  end if;
  if coalesce(new.args->>'file', '') = '' then
    raise exception 'Add the PYQ video.';
  end if;
  if new.args->>'file' !~ '^pyq/[A-Za-z0-9._-]+\.mp4$' then
    raise exception 'That video isn''t one the page uploaded.';
  end if;
  if new.action = 'new' then
    new.reel_id := null;
    if coalesce(new.args->>'question_id', '') !~ '^[A-Za-z0-9][A-Za-z0-9-]{1,39}$' then
      raise exception 'Give the question ID as it is in the sheet, e.g. HIS-C6-SA-04.';
    end if;
    if length(btrim(coalesce(new.args->>'title', ''))) not between 1 and 120 then
      raise exception 'Give the video''s Hindi title (up to 120 characters).';
    end if;
    if btrim(coalesce(new.args->>'subject', '')) = '' then raise exception 'Pick the subject.'; end if;
    if btrim(coalesce(new.args->>'presenter', '')) = '' then raise exception 'Pick the presenter.'; end if;
    if coalesce(new.args->>'part', '') !~ '^[1-9]$' or coalesce(new.args->>'parts', '') !~ '^[1-9]$' then
      raise exception 'Part and parts are whole numbers from 1 to 9.';
    end if;
    if (new.args->>'part')::int > (new.args->>'parts')::int then
      raise exception 'The part can''t be after the last part.';
    end if;
    -- the reel this part becomes (docs/GATES.md): pyq-<question id> or pyq-<question id>-p<N>
    rid := 'pyq-' || lower(new.args->>'question_id')
           || case when (new.args->>'parts')::int > 1 then '-p' || (new.args->>'part') else '' end;
    if rid !~ '^pyq-[a-z0-9][a-z0-9-]{2,70}$' then
      raise exception 'That question ID is too short.';
    end if;
    if exists (select 1 from public.reels where id = rid) then
      raise exception 'That question (and part) is already on the dashboard: open it and upload a fixed video there.';
    end if;
    if exists (select 1 from public.pyq_jobs where action = 'new' and status in ('queued', 'running')
               and lower(args->>'question_id') = lower(new.args->>'question_id')
               and args->>'part' = new.args->>'part' and args->>'parts' = new.args->>'parts') then
      raise exception 'That question (and part) is already waiting for the PYQ PC.';
    end if;
    return new;
  end if;
  -- replace: a fixed video for an existing PYQ reel
  select id, kind, status into r from public.reels where id = new.reel_id;
  if not found or r.kind <> 'pyq' then
    raise exception 'That isn''t a PYQ video.';
  end if;
  if r.status not in ('failed', 'review', 'changes') then
    raise exception 'Only a PYQ video that failed its gates, is in review, or was sent back can get a fixed video.';
  end if;
  if exists (select 1 from public.pyq_jobs where reel_id = new.reel_id and status in ('queued', 'running')) then
    raise exception 'The PYQ PC is already working on this video.';
  end if;
  return new;
end $$;

drop trigger if exists pyq_jobs_guard on public.pyq_jobs;
create trigger pyq_jobs_guard before insert or update on public.pyq_jobs
  for each row execute function public.pyq_jobs_guard();
alter table public.pyq_jobs enable row level security;
grant select, insert on public.pyq_jobs to anon, authenticated;
grant all on public.pyq_jobs to service_role;
grant usage, select on all sequences in schema public to anon, authenticated, service_role;
drop policy if exists pyq_jobs_read on public.pyq_jobs;
create policy pyq_jobs_read on public.pyq_jobs for select to anon, authenticated using (true);
drop policy if exists pyq_jobs_queue on public.pyq_jobs;
create policy pyq_jobs_queue on public.pyq_jobs for insert to anon, authenticated with check (status = 'queued');

-- ── the studio PC keeps every video; the cloud keeps the latest 10 (docs/STORAGE.md) ──────────
-- The studio PC (studio_pc/) mirrors every video into its archive and takes the older ones out of the cloud
-- through supabase/functions/storage with its own token (never the database keys); such a reel keeps its row
-- with media.removed = true and media.on_pc = true. The page asks for one back here:
--   restore   bring the reel's video back from the studio PC to the dashboard
create table if not exists public.storage_jobs (
  id          bigint generated always as identity primary key,
  reel_id     text not null references public.reels(id) on delete cascade,
  action      text not null default 'restore' check (action in ('restore')),
  who         text not null default '' check (length(who) <= 40),
  status      text not null default 'queued' check (status in ('queued','running','done','failed')),
  error       text not null default '',
  created_at  timestamptz not null default now(),
  started_at  timestamptz,
  finished_at timestamptz
);
create index if not exists storage_jobs_open on public.storage_jobs (status, id);

create or replace function public.storage_jobs_guard() returns trigger language plpgsql
set search_path = '' as $$
declare r record;
begin
  if public.is_mac() then
    return new;
  end if;
  if tg_op = 'UPDATE' then
    raise exception 'Only the studio PC updates its requests.';
  end if;
  new.status := 'queued'; new.error := '';
  new.started_at := null; new.finished_at := null; new.created_at := now();
  if (select count(*) from public.storage_jobs where status in ('queued', 'running')) >= 10 then
    raise exception 'The studio PC already has 10 videos to bring back; try again when some are done.';
  end if;
  select id, media into r from public.reels where id = new.reel_id;
  if not found then
    raise exception 'That reel is gone.';
  end if;
  if coalesce(r.media->>'removed', '') <> 'true' then
    raise exception 'Its video is already on the dashboard.';
  end if;
  if exists (select 1 from public.storage_jobs where reel_id = new.reel_id and status in ('queued', 'running')) then
    raise exception 'The studio PC is already bringing this one back.';
  end if;
  return new;
end $$;

drop trigger if exists storage_jobs_guard on public.storage_jobs;
create trigger storage_jobs_guard before insert or update on public.storage_jobs
  for each row execute function public.storage_jobs_guard();
alter table public.storage_jobs enable row level security;
grant select, insert on public.storage_jobs to anon, authenticated;
grant all on public.storage_jobs to service_role;
grant usage, select on all sequences in schema public to anon, authenticated, service_role;
drop policy if exists storage_jobs_read on public.storage_jobs;
create policy storage_jobs_read on public.storage_jobs for select to anon, authenticated using (true);
drop policy if exists storage_jobs_queue on public.storage_jobs;
create policy storage_jobs_queue on public.storage_jobs for insert to anon, authenticated with check (status = 'queued');

-- ── uploads to YouTube (Instagram later) ─────────────────────────────────────
-- The page lists the connected accounts and the uploads, read-only. Everything else goes through
-- the Edge Function `uploads` (supabase/functions/uploads), which connects as postgres: it stores
-- the logins, starts uploads, sends the video from bucket "reels" to the platform, and records
-- the result. The logins live in schema `private`, which the page's key can't reach at all.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create table if not exists public.accounts (
  id           uuid primary key default gen_random_uuid(),
  platform     text not null check (platform in ('youtube', 'instagram')),
  remote_id    text not null,                    -- the YouTube channel id / Instagram user id
  name         text not null default '',
  handle       text not null default '',
  picture      text not null default '',
  status       text not null default 'connected' check (status in ('connected', 'expired', 'disconnected')),
  error        text not null default '',
  connected_by text not null default '',
  connected_at timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  unique (platform, remote_id)
);

create table if not exists private.account_tokens (
  account_id    uuid primary key references public.accounts(id) on delete cascade,
  refresh_token text not null,
  access_token  text not null default '',
  expires_at    timestamptz,
  scope         text not null default '',
  updated_at    timestamptz not null default now()
);

create table if not exists public.uploads (
  id          bigint generated always as identity primary key,
  reel_id     text not null references public.reels(id) on delete cascade,
  account_id  uuid not null references public.accounts(id),
  platform    text not null check (platform in ('youtube', 'instagram')),
  title       text not null default '' check (length(title) <= 100),
  description text not null default '' check (length(description) <= 5000),
  tags        text[] not null default '{}',
  privacy     text not null default 'public' check (privacy in ('public', 'unlisted', 'private')),
  publish_at  timestamptz,                       -- null: now. YouTube holds the video until then.
  video       text not null default '',          -- the file in bucket "reels" when it was queued
  status      text not null default 'queued'
              check (status in ('queued', 'uploading', 'scheduled', 'published', 'failed', 'cancelled')),
  progress    real not null default 0,
  remote_id   text not null default '',
  url         text not null default '',
  error       text not null default '',
  attempts    int not null default 0,
  who         text not null default '',
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now(),
  started_at  timestamptz,
  claimed_at  timestamptz,
  finished_at timestamptz
);
create index if not exists uploads_reel on public.uploads (reel_id, id);
create index if not exists uploads_open on public.uploads (status, id) where status in ('queued', 'uploading', 'scheduled');
-- a reel goes to an account once (a failed or cancelled try doesn't count)
create unique index if not exists uploads_once on public.uploads (reel_id, account_id) where status not in ('failed', 'cancelled');

create table if not exists private.upload_sessions (
  upload_id   bigint primary key references public.uploads(id) on delete cascade,
  session_url text not null,                     -- YouTube's resumable session (lets a cut-off upload continue)
  total       bigint not null,
  created_at  timestamptz not null default now()
);

alter table public.accounts         enable row level security;
alter table public.uploads          enable row level security;
alter table private.account_tokens  enable row level security;
alter table private.upload_sessions enable row level security;
revoke all on public.accounts, public.uploads from anon, authenticated;
grant select on public.accounts, public.uploads to anon, authenticated;
grant all on public.accounts, public.uploads to service_role;
revoke all on all tables in schema private from public, anon, authenticated;
drop policy if exists accounts_read on public.accounts;
create policy accounts_read on public.accounts for select to anon, authenticated using (true);
drop policy if exists uploads_read on public.uploads;
create policy uploads_read on public.uploads for select to anon, authenticated using (true);

-- Every minute, wake the function while there's upload work (it does nothing otherwise, so a quiet
-- day costs no calls). The URL is this project's; change it if the project ever moves.
create extension if not exists pg_net with schema extensions;
create extension if not exists pg_cron;
select cron.schedule('uploads-tick', '* * * * *', $cron$
  select net.http_post(url := 'https://qdubmzmkrlfgmkfumjji.supabase.co/functions/v1/uploads',
                       headers := '{"Content-Type": "application/json"}'::jsonb,
                       body := '{"action": "tick"}'::jsonb, timeout_milliseconds := 5000)
  where exists (select 1 from public.uploads
                where (status = 'queued' and (platform = 'youtube' or publish_at is null or publish_at <= now() + interval '2 minutes'))
                   or (status = 'uploading' and claimed_at < now() - interval '3 minutes')
                   or (status = 'scheduled' and publish_at <= now()))
$cron$);

-- ── how much of the free plan is used (the studio PC keeps files under the budget, or the Mac's prune() while
--    the PC is off; the page shows it)
create or replace function public.storage_usage() returns jsonb language sql stable security definer
set search_path = '' as $$
  select jsonb_build_object(
    'db_bytes', pg_database_size(current_database()),
    'buckets', coalesce((select jsonb_object_agg(bucket_id, bytes) from (
        select bucket_id, sum((metadata->>'size')::bigint) as bytes from storage.objects group by bucket_id) x), '{}'::jsonb))
$$;
revoke all on function public.storage_usage() from public;
grant execute on function public.storage_usage() to anon, authenticated, service_role;
