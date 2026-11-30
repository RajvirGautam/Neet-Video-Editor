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
  edited_at      timestamptz                       -- last change made on the page (the Mac pulls these)
);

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
  source   text not null default 'page' check (source in ('page','mac'))
);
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
      new.timeline, new.shots, new.media, new.created_at)
     is distinct from
     (old.id, old.kind, old.subject, old.error, old.track, old.drop_at, old.duration, old.loudness,
      old.timeline, old.shots, old.media, old.created_at) then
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
      if coalesce(new.media->>'video', '') = '' then
        raise exception 'Render it first.';
      end if;
      if new.needs_render then
        raise exception 'The on-screen text changed: re-render first, then pass it.';
      end if;
      if btrim(new.title) = '' or btrim(new.caption) = '' or cardinality(new.hashtags) = 0 then
        raise exception 'Fill in the title, caption and hashtags first.';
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
       ('uploads', 'uploads', false, 52428800, array['audio/*'])
on conflict (id) do update set public = excluded.public, file_size_limit = excluded.file_size_limit,
                               allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "page uploads music" on storage.objects;
create policy "page uploads music" on storage.objects for insert to anon, authenticated
  with check (bucket_id = 'uploads' and (storage.foldername(name))[1] = 'music');
