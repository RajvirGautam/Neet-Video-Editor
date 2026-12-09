// The studio PC keeps every video; the cloud dashboard keeps the latest 10 (docs/STORAGE.md).
//
// The studio PC's service (studio_pc/) mirrors every reel's video into its archive (D:\ReelsStudio), then
// takes the older ones out of the cloud so Supabase's free plan stays under the 450 MB budget, and brings one
// back when the team asks (a storage_jobs "restore" request from the page). It calls this with
// POST {token, action, ...}:
//   changes        {since} (ISO time, or "") → {reels: [{id, kind, subject, status, title, caption, hashtags,
//                  media, extra, duration, loudness, posted_url, created_at, updated_at}], now}: rows changed
//                  after `since`, oldest first, 200 at a time (times are UTC ISO with microseconds; send the
//                  last row's updated_at back as `since`)
//   keep           → {upload_reels: [ids]}: reels with a YouTube upload queued, uploading or scheduled
//   usage          → {bytes, budget, buckets}: the files both buckets hold, against the 450 MB budget
//   drop           {id, v, have: {video: bytes}} → {ok, freed}: removes every cloud file of a reel the PC holds
//                  a verified copy of. Refused (409) for a reel the cloud must keep (in review, changes,
//                  approved, planned or rendering; an upload waiting; brought back in the last 24 h), when `v`
//                  isn't the row's media.v, or when have.video isn't the cloud file's size
//   restore_start  {id, sizes: {video, thumb?}} → {uploads: {video, thumb?}, paths: {video, thumb?}}: signed
//                  upload addresses under <id>/back-<n>/ for a reel whose video is kept on the PC
//   restore_finish {id, paths: {video, thumb?}} → {ok, bytes}: the files arrived, so the reel points at them
//                  again (media.v is kept, so the Mac doesn't upload it again)
//   claim          → {job}: the next queued storage_jobs request, now running ({job: null} when none)
//   job            {id, status: done|failed, error?} → {ok}
//   reset          → {requeued}: requests left running go back in the queue (the PC's service starting up)
//   heartbeat      {busy, note, disk_gb, version, url, archive: {reels, videos, gb}, keep, budget_mb} → {ok}: meta
//                  'storage_worker', "Studio PC on" on the page; the Mac's prune() stands down while it's fresh
//
// Guarded by a token (secret STORAGE_TOKEN), not the database keys, so the studio PC never holds the
// project's keys. It can read reels and move their files between the cloud and the PC, nothing else.
// Secrets: STORAGE_TOKEN, STORAGE_KEY (the project's secret key, for the storage calls).
// Deploy: scripts/cloud.sh functions (--no-verify-jwt: the token is the check).
import postgres from "npm:postgres@3.4.5";

const BASE = Deno.env.get("SUPABASE_URL") ?? "";
const TOKEN = Deno.env.get("STORAGE_TOKEN") ?? "";
const KEY = Deno.env.get("STORAGE_KEY") ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
const BUCKET = "reels";
const MAX = 50 * 1024 * 1024;               // the bucket's per-file limit (free plan)
const BUDGET = 450 * 1_000_000;             // the files budget (docs/STORAGE.md)
const ID = /^[a-z0-9-]{3,80}$/;             // public.reels' id check
const RESERVED = new Set(["music"]);        // top folders of bucket "reels" that aren't reels
const MUST_KEEP = ["review", "changes", "approved", "planned", "rendering"];
const OPEN_UPLOADS = ["queued", "uploading", "scheduled"];
const RESTORED_KEEP_MS = 24 * 3600 * 1000;
const PAGE = 200;
const FILE = { video: "video.mp4", thumb: "thumb.jpg" };
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

const sql = postgres(Deno.env.get("SUPABASE_DB_URL") ?? "", { prepare: false, max: 2, idle_timeout: 20 });

class Fail extends Error {
  constructor(msg: string, public code = 400) {
    super(msg);
  }
}

// deno-lint-ignore no-explicit-any
type Any = any;

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: CORS });
  if (req.method !== "POST") return reply({ error: "POST only" }, 405);
  let b: Any;
  try {
    b = await req.json();
  } catch {
    return reply({ error: "Send JSON." }, 400);
  }
  try {
    if (!TOKEN || !same(String(b?.token ?? ""), TOKEN)) throw new Fail("That storage token isn't right.", 401);
    switch (b.action) {
      case "changes": return reply(await changes(b));
      case "keep": return reply(await keep());
      case "usage": return reply(await usage());
      case "drop": return reply(await drop(b));
      case "restore_start": return reply(await restoreStart(b));
      case "restore_finish": return reply(await restoreFinish(b));
      case "claim": return reply(await claim());
      case "job": return reply(await jobUpdate(b));
      case "reset": return reply(await resetJobs());
      case "heartbeat": return reply(await heartbeat(b));
      default: throw new Fail("Unknown action.");
    }
  } catch (e) {
    console.error(b?.action, e);
    return reply({ error: e instanceof Error ? e.message : String(e) }, e instanceof Fail ? e.code : 500);
  }
});

function reply(d: unknown, status = 200) {
  return new Response(JSON.stringify(d), { status, headers: { ...CORS, "Content-Type": "application/json" } });
}

/** Compares in constant time, so the token can't be guessed a character at a time. */
function same(a: string, b: string) {
  const x = new TextEncoder().encode(a), y = new TextEncoder().encode(b);
  let d = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i++) d |= (x[i] ?? 0) ^ (y[i] ?? 0);
  return d === 0;
}

const text = (s: unknown, n: number) => String(s ?? "").replace(/[<>]/g, "").replace(/\r\n/g, "\n").trim().slice(0, n);
const obj = (x: unknown): Any => (x && typeof x === "object" && !Array.isArray(x) ? x : {});
const publicUrl = (p: string) => `${BASE}/storage/v1/object/public/${BUCKET}/${p.split("/").map(encodeURIComponent).join("/")}`;
const PC_EVENT = "moved to the studio PC (kept there; the cloud keeps the latest 10)";
const BACK_EVENT = "brought back to the dashboard from the studio PC";

function checkId(id: unknown): string {
  const s = String(id ?? "");
  if (!ID.test(s) || RESERVED.has(s)) throw new Fail("That isn't a reel id.");
  return s;
}

async function storage(method: string, path: string, body?: unknown, extra: Record<string, string> = {}) {
  return await fetch(`${BASE}/storage/v1${path}`, {
    method,
    headers: { apikey: KEY, Authorization: `Bearer ${KEY}`, "Content-Type": "application/json", ...extra },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

/** Every file under `prefix` ("<id>/"), folders included (the storage API lists one level at a time). */
async function listAll(prefix: string, depth = 0): Promise<{ name: string; size: number }[]> {
  const r = await storage("POST", `/object/list/${BUCKET}`, { prefix, limit: 1000 });
  if (!r.ok) throw new Fail(`Storage wouldn't list ${prefix} (${r.status}): ${(await r.text()).slice(0, 160)}`, 502);
  const out: { name: string; size: number }[] = [];
  for (const o of (await r.json()) as Any[]) {
    if (o.id) out.push({ name: prefix + o.name, size: Number(o.metadata?.size ?? 0) });
    else if (depth < 4) out.push(...(await listAll(`${prefix}${o.name}/`, depth + 1)));
  }
  return out;
}

async function removeFiles(names: string[]) {
  for (let i = 0; i < names.length; i += 500) {
    const r = await storage("DELETE", `/object/${BUCKET}`, { prefixes: names.slice(i, i + 500) });
    if (!r.ok) throw new Fail(`Storage wouldn't delete the files (${r.status}): ${(await r.text()).slice(0, 160)}`, 502);
    await r.body?.cancel();
  }
}

/** The size of a public file in bucket "reels", or 0 when it isn't there. */
async function sizeOf(path: string): Promise<number> {
  const r = await fetch(publicUrl(path), { method: "HEAD" });
  await r.body?.cancel();
  return r.ok ? Number(r.headers.get("content-length") ?? 0) : 0;
}

// ── the mirror ───────────────────────────────────────────────────────────────
// Times leave as UTC ISO with microseconds: a millisecond time sent back as `since` would match its own row again.
const COLS = () => sql`id, kind, subject, status, title, caption, hashtags, media, extra, duration, loudness, posted_url,
  to_char(created_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') as created_at,
  to_char(updated_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') as updated_at`;

async function changes(b: Any) {
  const since = String(b.since ?? "").trim();
  if (since && isNaN(Date.parse(since))) throw new Fail("`since` isn't a time.");
  const [{ now }] = await sql`select to_char(now() at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') as now`;
  const rows = since
    ? await sql`select ${COLS()} from public.reels where updated_at > ${since}::timestamptz
                order by updated_at, id limit ${PAGE}`
    : await sql`select ${COLS()} from public.reels order by updated_at, id limit ${PAGE}`;
  if (rows.length === PAGE) {                   // a full page: take the rest of the last moment too, so a cursor
    const last = rows[rows.length - 1];         // at its updated_at never skips a row that shares it
    const more = await sql`select ${COLS()} from public.reels where updated_at = ${last.updated_at}::timestamptz
                           and id > ${last.id} order by id`;
    rows.push(...more);
  }
  return { reels: rows, now };
}

async function keep() {
  const rows = await sql`select distinct reel_id from public.uploads where status in ${sql(OPEN_UPLOADS)}`;
  return { upload_reels: rows.map((r: Any) => r.reel_id) };
}

async function usage() {
  const [r] = await sql`select public.storage_usage() as u`;
  const buckets = obj(r?.u?.buckets);
  const bytes = Object.values(buckets).reduce((a: number, x) => a + (Number(x) || 0), 0);
  return { bytes, budget: BUDGET, buckets };
}

// ── off the cloud, onto the PC ───────────────────────────────────────────────
async function drop(b: Any) {
  const id = checkId(b.id);
  const have = Number(obj(b.have).video);
  if (!(have > 0)) throw new Fail("Say how big the studio PC's copy of the video is (have.video).");
  return await sql.begin(async (tx: Any) => {
    // the row stays locked until the files are gone, so the page can't pass it for upload half-way
    const [cur] = await tx`select id, kind, status, media from public.reels where id = ${id} for update`;
    if (!cur) throw new Fail("No such reel.", 404);
    const m = obj(cur.media);
    if (m.removed) throw new Fail("Its video is already off the dashboard.", 409);
    if (!m.video) throw new Fail("It has no video in the cloud.", 409);
    if (String(m.v ?? "") !== String(b.v ?? "")) {
      throw new Fail(`The cloud holds version ${m.v ?? "?"}, not ${b.v ?? "?"}: mirror the new one first.`, 409);
    }
    if (MUST_KEEP.includes(cur.status)) throw new Fail(`It's in ${cur.status}, so the dashboard keeps it.`, 409);
    const up = await tx`select 1 from public.uploads where reel_id = ${id} and status in ${tx(OPEN_UPLOADS)} limit 1`;
    if (up.length) throw new Fail("A YouTube upload of it is waiting, so the dashboard keeps it.", 409);
    const back = Date.parse(String(m.restored_at ?? ""));
    if (back && Date.now() - back < RESTORED_KEEP_MS) {
      throw new Fail("It was brought back to the dashboard less than a day ago, so the dashboard keeps it.", 409);
    }
    // the PC's copy must be the very file the cloud holds before the cloud's copy goes
    const size = await sizeOf(String(m.video));
    if (!size) throw new Fail("The cloud's video can't be read, so the PC's copy can't be checked against it.", 409);
    if (size !== have) {
      throw new Fail(`The studio PC holds ${have} bytes but the cloud's video is ${size}: download it again.`, 409);
    }
    const files = await listAll(`${id}/`);
    const freed = files.reduce((a, f) => a + f.size, 0);
    const now = new Date().toISOString();
    // the paths go (nothing may read a file that's gone: the page, the uploads, passing it); v stays, so the
    // Mac knows it already sent this version
    const media = {
      ...m, video: null, preview: null, thumb: null, bytes: 0, removed: true, removed_at: now, on_pc: true,
      was: { video: m.video ?? null, preview: m.preview ?? null, thumb: m.thumb ?? null, bytes: m.bytes ?? null },
    };
    // the database first (a failure here changes nothing), then the files; a storage failure rolls it back
    await tx`update public.reels set media = ${sql.json(media)} where id = ${id}`;
    await tx`insert into public.events (reel_id, who, event, note, source)
             values (${id}, 'Studio PC', ${PC_EVENT}, ${`${(freed / 1e6).toFixed(1)} MB freed in the cloud`}, 'pc')`;
    await removeFiles(files.map((f) => f.name));
    return { ok: true, freed };
  });
}

// ── back onto the dashboard ──────────────────────────────────────────────────
async function restoreStart(b: Any) {
  const id = checkId(b.id);
  const sizes = obj(b.sizes);
  const parts = (["video", "thumb"] as const).filter((k) => k === "video" || sizes[k] !== undefined);
  for (const k of parts) {
    const n = Number(sizes[k]);
    if (!(n > 0)) throw new Fail(`Missing the ${k}'s size.`);
    if (n > MAX) throw new Fail(`The ${k} is ${(n / 1e6).toFixed(1)} MB; the studio takes 50 MB a file.`);
  }
  const [cur] = await sql`select id, media from public.reels where id = ${id}`;
  if (!cur) throw new Fail("No such reel.", 404);
  if (!obj(cur.media).removed) throw new Fail("Its video is already on the dashboard.", 409);
  // the next free back-<n> (a start that never finished leaves its folder; it's cleared at the finish)
  const top = await storage("POST", `/object/list/${BUCKET}`, { prefix: `${id}/`, limit: 1000 });
  let n = 1;
  if (top.ok) {
    for (const f of (await top.json()) as Any[]) {
      const m = /^back-(\d+)$/.exec(String(f.name));
      if (!f.id && m) n = Math.max(n, Number(m[1]) + 1);
    }
  }
  const uploads: Record<string, string> = {}, paths: Record<string, string> = {};
  for (const k of parts) {
    const p = `${id}/back-${n}/${FILE[k]}`;
    const r = await storage("POST", `/object/upload/sign/${BUCKET}/${p}`, {}, { "x-upsert": "true" });
    if (!r.ok) throw new Fail(`Storage wouldn't give an upload address (${r.status}): ${(await r.text()).slice(0, 200)}`, 502);
    uploads[k] = `${BASE}/storage/v1${(await r.json()).url}`;
    paths[k] = p;
  }
  return { uploads, paths };
}

async function restoreFinish(b: Any) {
  const id = checkId(b.id);
  const p = obj(b.paths);
  const video = String(p.video ?? ""), thumb = p.thumb ? String(p.thumb) : null;
  const m = new RegExp(`^${id}/(back-\\d+)/video\\.mp4$`).exec(video);
  if (!m) throw new Fail("That isn't a path restore_start gave.");
  if (thumb !== null && thumb !== `${id}/${m[1]}/thumb.jpg`) throw new Fail("That thumbnail isn't a path restore_start gave.");
  const vb = await sizeOf(video);                // the files must really be there before the reel points at them
  if (!vb) throw new Fail("The video didn't arrive; send it again.", 409);
  const tb = thumb ? await sizeOf(thumb) : 0;
  if (thumb && !tb) throw new Fail("The thumbnail didn't arrive; send it again.", 409);
  await sql.begin(async (tx: Any) => {
    const [cur] = await tx`select id, media from public.reels where id = ${id} for update`;
    if (!cur) throw new Fail("No such reel.", 404);
    const old = obj(cur.media);
    if (!old.removed) throw new Fail("Its video is already on the dashboard.", 409);
    const { was: _was, ...rest } = old;
    const media = { ...rest, video, thumb, preview: null, bytes: vb + tb, removed: false,
                    restored_at: new Date().toISOString() };
    await tx`update public.reels set media = ${sql.json(media)} where id = ${id}`;
    await tx`insert into public.events (reel_id, who, event, source)
             values (${id}, 'Studio PC', ${BACK_EVENT}, 'pc')`;
  });
  // copies from starts that never finished: nothing points at them
  const top = await storage("POST", `/object/list/${BUCKET}`, { prefix: `${id}/`, limit: 1000 });
  if (top.ok) {
    const stale: string[] = [];
    for (const f of (await top.json()) as Any[]) {
      if (!f.id && /^back-\d+$/.test(String(f.name)) && f.name !== m[1]) {
        stale.push(...(await listAll(`${id}/${f.name}/`).catch(() => [])).map((x) => x.name));
      }
    }
    if (stale.length) await removeFiles(stale).catch(() => {});
  }
  return { ok: true, bytes: vb + tb };
}

// ── the page's requests (public.storage_jobs) ────────────────────────────────
async function claim() {
  const rows = await sql`
    update public.storage_jobs set status = 'running', started_at = now()
    where id = (select id from public.storage_jobs where status = 'queued' order by id limit 1 for update skip locked)
    returning *`;
  return { job: rows[0] ?? null };
}

async function jobUpdate(b: Any) {
  const st = String(b.status ?? "");
  if (!["done", "failed"].includes(st)) throw new Fail("Which status: done or failed?");
  const rows = await sql`update public.storage_jobs set status = ${st}, error = ${text(b.error, 1500)}, finished_at = now()
                         where id = ${Number(b.id) || 0} returning id`;
  if (!rows.length) throw new Fail("No such request.", 404);
  return { ok: true };
}

async function resetJobs() {
  const r = await sql`update public.storage_jobs set status = 'queued', started_at = null
                      where status = 'running' returning id`;
  return { requeued: r.length };
}

async function heartbeat(b: Any) {
  let url = "";
  if (b.url) {                                  // the page links it ("Open on the studio PC"): http(s) only
    try {
      const u = new URL(String(b.url));
      if (["http:", "https:"].includes(u.protocol)) url = u.origin;
    } catch {
      url = "";
    }
  }
  const a = obj(b.archive);
  const value = {
    seen_at: new Date().toISOString(), busy: text(b.busy, 160), note: text(b.note, 300),
    disk_gb: Number(b.disk_gb) || null, version: text(b.version, 20), url,
    archive: { reels: Number(a.reels) || 0, videos: Number(a.videos) || 0, gb: Number(a.gb) || 0 },
    // the PC's own settings (cloud_keep_videos, cloud_budget_mb), so the page shows the real numbers
    keep: Math.max(0, Math.round(Number(b.keep) || 0)) || null, budget_mb: Number(b.budget_mb) > 0 ? Number(b.budget_mb) : null,
  };
  await sql`insert into public.meta (key, value, updated_at) values ('storage_worker', ${sql.json(value)}, now())
            on conflict (key) do update set value = excluded.value, updated_at = now()`;
  return { ok: true };
}
