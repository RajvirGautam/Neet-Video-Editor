// Avatar reels from the team's kit (avatar/ in this repo) into the Reels Studio, straight into To review.
//
// The kit (avatar/kit/deliver.py) calls this with POST {token, action, ...}:
//   start   {id, sizes: {video, preview, thumb}}  → {v, uploads: {video, preview, thumb}}
//           signed upload addresses for the next version of the reel (avatar-<slug>/v<N>/...)
//   finish  {id, v, subject, title, caption, hashtags, on_screen_text, duration, loudness, who, extra}
//           → {ok, v}: the reel is in To review with its video, script and check results; refused (409)
//           without a passing marketing gates report (extra.gates, docs/GATES.md) for the bytes that arrived
//   status  {id?}  → {reels: [{id, status, note, title, posted_url, updated_at}]}
//
// Guarded by a DELIVERY TOKEN (secret AVATAR_TOKEN), not the database keys: the token can add and
// update avatar reels (ids "avatar-...") and nothing else, so the team's machines never hold the
// project's keys. A version sent again after "Ask for changes" replaces the video and keeps the title,
// caption and hashtags the team edited on the dashboard (the page is where those are finished).
// Secrets: AVATAR_TOKEN, STORAGE_KEY (the project's secret key, for the upload addresses).
// Deploy: scripts/cloud.sh functions (--no-verify-jwt: the token is the check).
import postgres from "npm:postgres@3.4.5";

const BASE = Deno.env.get("SUPABASE_URL") ?? "";
const TOKEN = Deno.env.get("AVATAR_TOKEN") ?? "";
const KEY = Deno.env.get("STORAGE_KEY") ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
const BUCKET = "reels";
const MAX = 50 * 1024 * 1024;               // the bucket's per-file limit (free plan)
const ID = /^avatar-[a-z0-9][a-z0-9-]{2,70}$/;
const PARTS = ["video", "preview", "thumb"] as const;
const FILE = { video: "video.mp4", preview: "preview.mp4", thumb: "thumb.jpg" };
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
    if (!TOKEN || !same(String(b?.token ?? ""), TOKEN)) throw new Fail("That delivery token isn't right.", 401);
    switch (b.action) {
      case "start": return reply(await start(b));
      case "finish": return reply(await finish(b));
      case "status": return reply(await status(b));
      // the avatar PC's worker (avatar/kit/worker.py)
      case "reset": return reply(await resetJobs());
      case "claim": return reply(await claim());
      case "job": return reply(await jobUpdate(b));
      case "reel": return reply(await reelUpdate(b));
      case "frames": return reply(await frames(b));
      case "heartbeat": return reply(await heartbeat(b));
      case "changes": return reply(await changes());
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
const paths = (id: string, v: number) =>
  Object.fromEntries(PARTS.map((k) => [k, `${id}/v${v}/${FILE[k]}`])) as Record<(typeof PARTS)[number], string>;

function checkId(id: unknown): string {
  const s = String(id ?? "");
  if (!ID.test(s)) throw new Fail("The reel id must look like avatar-<name> (small letters, digits, dashes).");
  return s;
}

async function current(id: string) {
  const r = await sql`select id, kind, status, media, title, caption, hashtags from public.reels where id = ${id}`;
  return r[0] as Any | undefined;
}

async function storage(method: string, path: string, body?: unknown, extra: Record<string, string> = {}) {
  return await fetch(`${BASE}/storage/v1${path}`, {
    method,
    headers: { apikey: KEY, Authorization: `Bearer ${KEY}`, "Content-Type": "application/json", ...extra },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function start(b: Any) {
  const id = checkId(b.id);
  const sizes = b.sizes ?? {};
  for (const k of PARTS) {
    const n = Number(sizes[k]);
    if (!(n > 0)) throw new Fail(`Missing the ${k}'s size.`);
    if (n > MAX) throw new Fail(`The ${k} is ${(n / 1e6).toFixed(1)} MB; the studio takes 50 MB a file.`);
  }
  const cur = await current(id);
  if (cur && cur.kind !== "avatar") throw new Fail("That id belongs to a reel that isn't an avatar reel.", 409);
  if (cur && ["approved", "posted"].includes(cur.status)) {
    throw new Fail("It's already passed for upload. Move it back to review on the dashboard first.", 409);
  }
  const v = Number(cur?.media?.v ?? 0) + 1;
  const uploads: Record<string, string> = {};
  for (const [k, p] of Object.entries(paths(id, v))) {
    const r = await storage("POST", `/object/upload/sign/${BUCKET}/${p}`, {}, { "x-upsert": "true" });
    if (!r.ok) throw new Fail(`Storage wouldn't give an upload address (${r.status}): ${(await r.text()).slice(0, 200)}`, 502);
    uploads[k] = `${BASE}/storage/v1${(await r.json()).url}`;
  }
  return { v, uploads };
}

async function finish(b: Any) {
  const id = checkId(b.id);
  const v = Number(b.v);
  if (!(v >= 1)) throw new Fail("Which version?");
  const cur = await current(id);
  if (cur && cur.kind !== "avatar") throw new Fail("That id belongs to a reel that isn't an avatar reel.", 409);
  if (cur && Number(cur.media?.v ?? 0) >= v) throw new Fail(`Version ${v} was already delivered; start again.`, 409);
  const p = paths(id, v);
  let bytes = 0;
  for (const k of PARTS) {                      // the files must really be there before the reel points at them
    const r = await fetch(`${BASE}/storage/v1/object/public/${BUCKET}/${p[k]}`, { method: "HEAD" });
    if (!r.ok) throw new Fail(`The ${k} didn't arrive (${r.status}); send it again.`, 409);
    if (k === "video") bytes = Number(r.headers.get("content-length") ?? 0);
  }
  const extra = b.extra && typeof b.extra === "object" ? b.extra : {};
  if (JSON.stringify(extra).length > 20000) throw new Fail("The script and checks are too long.");
  // nothing ships without passing its gates (docs/GATES.md): a passing marketing report for the bytes that arrived
  const gates = extra.gates && typeof extra.gates === "object" ? extra.gates : null;
  if (!gates) throw new Fail("It has no gates report: update the avatar kit on that machine (git pull) and deliver again.", 409);
  if (gates.ok !== true) throw new Fail("It hasn't passed its gates, so it can't go to To review.", 409);
  if (gates.flow !== "marketing") throw new Fail(`That report is from the ${gates.flow} gates, not the marketing gates.`, 409);
  const measured = Number(gates.file?.bytes ?? 0);
  if (!measured || (bytes && measured !== bytes)) {
    throw new Fail(`The gates measured a ${measured}-byte file but ${bytes} bytes arrived; send it again.`, 409);
  }
  if (extra.avatar) extra.avatar.delivered_at = new Date().toISOString();
  const tags = (Array.isArray(b.hashtags) ? b.hashtags : []).map((t: unknown) =>
    String(t).toLowerCase().replace(/^#+/, "").replace(/[^\p{L}\p{N}_]/gu, "")).filter(Boolean).slice(0, 30);
  const keep = (old: unknown, neu: unknown) => (cur && String(old ?? "").trim() ? old : neu);
  const row = {
    id, kind: "avatar", subject: text(b.subject, 60), status: "review",
    title: keep(cur?.title, text(b.title, 200)), caption: keep(cur?.caption, text(b.caption, 2200)),
    hashtags: cur && (cur.hashtags ?? []).length ? cur.hashtags : tags,
    on_screen_text: text(b.on_screen_text, 120), duration: Number(b.duration) || null, loudness: Number(b.loudness) || null,
    media: sql.json({ v, ...p, bytes }), extra: sql.json(extra), note: "", error: "", needs_render: false,
  };
  await sql`
    insert into public.reels ${sql(row, "id", "kind", "subject", "status", "title", "caption", "hashtags", "on_screen_text",
                                   "duration", "loudness", "media", "extra", "note", "error", "needs_render")}
    on conflict (id) do update set subject = excluded.subject, status = 'review', title = excluded.title,
      caption = excluded.caption, hashtags = excluded.hashtags, on_screen_text = excluded.on_screen_text,
      duration = excluded.duration, loudness = excluded.loudness, media = excluded.media, extra = excluded.extra,
      note = '', error = '', needs_render = false
    where public.reels.kind = 'avatar'`;
  const who = text(b.who, 40);
  await sql`insert into public.events (reel_id, who, event, source)
            values (${id}, ${who}, ${v === 1 ? "delivered by the avatar kit" : `version ${v} delivered by the avatar kit`}, 'kit')`;
  if (v > 1) {                                  // the older version's files: the reel no longer points at them
    const old = Object.values(paths(id, v - 1));
    await storage("DELETE", `/object/${BUCKET}`, { prefixes: old }).catch(() => {});
  }
  await dropBackCopies(id);                     // a copy the studio PC brought back (docs/STORAGE.md)
  await dropFrames(id);                         // the review frames aren't needed once it's delivered (free plan)
  return { ok: true, v };
}

async function status(b: Any) {
  const rows = b.id
    ? await sql`select id, status, note, title, posted_url, updated_at from public.reels where id = ${checkId(b.id)}`
    : await sql`select id, status, note, title, posted_url, updated_at from public.reels
                where kind = 'avatar' order by updated_at desc limit 50`;
  return { reels: rows };
}

// ── the avatar PC's worker ───────────────────────────────────────────────────
// The team asks on the page (table avatar_jobs, guarded in cloud/schema.sql); the worker takes the
// requests here, so the PC holds only the delivery token.
//   reset      the worker starting up: anything it left running goes back in the queue
//   claim      the next queued request, marked running; a 'new'/'retake' upload comes with a download address
//   job        {id, status: running|done|failed, error?, result?, reel_id?}; a finished request's upload is deleted
//   reel       {id, fields}: make or update the avatar reel while it is being made (planned/rendering/failed,
//              the error, the words if still empty, and extra.avatar merged: stage, message, frames, checks…)
//   frames     {id, v, names}: upload addresses for the review frames (avatar-<slug>/frames/v<N>/<name>)
//   heartbeat  {busy, note, disk_gb}: meta 'avatar_worker', which the page shows as "Avatar PC on"
//   changes    avatar reels the team sent back from review ("changes", with the note)

async function resetJobs() {
  const r = await sql`update public.avatar_jobs set status = 'queued', started_at = null
                      where status = 'running' returning id`;
  return { requeued: r.length };
}

async function signDownload(bucket: string, path: string) {
  const r = await storage("POST", `/object/sign/${bucket}/${path}`, { expiresIn: 3600 });
  if (!r.ok) throw new Fail(`The upload ${path} can't be read (${r.status}): ${(await r.text()).slice(0, 160)}`, 404);
  return `${BASE}/storage/v1${(await r.json()).signedURL}`;
}

async function claim() {
  const rows = await sql`
    update public.avatar_jobs set status = 'running', started_at = now()
    where id = (select id from public.avatar_jobs where status = 'queued' order by id limit 1 for update skip locked)
    returning *`;
  const job = rows[0] as Any | undefined;
  if (!job) return { job: null };
  let take_url: string | null = null;
  if (job.args?.file) {
    try {
      take_url = await signDownload("uploads", String(job.args.file));
    } catch (e) {
      await sql`update public.avatar_jobs set status = 'failed', finished_at = now(),
                error = ${"The uploaded video is gone; upload it again."} where id = ${job.id}`;
      throw e;
    }
  }
  return { job, take_url };
}

async function jobUpdate(b: Any) {
  const id = Number(b.id);
  const st = String(b.status ?? "");
  if (!["running", "done", "failed"].includes(st)) throw new Fail("Which status?");
  const rid = b.reel_id ? checkId(b.reel_id) : null;
  const rows = await sql`
    update public.avatar_jobs set status = ${st}, error = ${text(b.error, 1500)}, result = ${text(b.result, 600)},
      reel_id = coalesce(${rid}, reel_id), finished_at = ${st === "running" ? null : new Date().toISOString()}
    where id = ${id} returning args`;
  if (!rows.length) throw new Fail("No such request.", 404);
  const file = rows[0].args?.file;
  if (st !== "running" && file) await storage("DELETE", `/object/uploads`, { prefixes: [String(file)] }).catch(() => {});
  return { ok: true };
}

async function reelUpdate(b: Any) {
  const id = checkId(b.id);
  const f = b.fields ?? {};
  const cur = await current(id);
  if (cur && cur.kind !== "avatar") throw new Fail("That id belongs to a reel that isn't an avatar reel.", 409);
  if (f.status !== undefined && !["planned", "rendering", "failed"].includes(f.status)) throw new Fail("The worker sets only planned, rendering or failed.");
  if (cur && f.status && !["planned", "rendering", "failed", "changes"].includes(cur.status)) {
    throw new Fail(`It's in ${cur.status}; the worker doesn't take it back from there.`, 409);
  }
  const patch = f.avatar && typeof f.avatar === "object" ? f.avatar : {};
  if (JSON.stringify(patch).length > 20000) throw new Fail("Too much to store.");
  const gates = f.gates && typeof f.gates === "object" && !Array.isArray(f.gates) ? f.gates : null;   // a failed report
  if (gates && JSON.stringify(gates).length > 12000) throw new Fail("The gates' report is too long.");
  const tags = Array.isArray(f.hashtags) ? f.hashtags.map((t: unknown) => String(t).toLowerCase().replace(/^#+/, "")
    .replace(/[^\p{L}\p{N}_]/gu, "")).filter(Boolean).slice(0, 30) : null;
  if (!cur) {
    await sql`insert into public.reels ${sql({
      id, kind: "avatar", subject: text(f.subject, 60), status: f.status ?? "planned", error: text(f.error, 600),
      title: text(f.title, 200), caption: text(f.caption, 2200), hashtags: tags ?? [], on_screen_text: text(f.on_screen_text, 120),
      extra: sql.json(gates ? { avatar: patch, gates } : { avatar: patch }),
    }, "id", "kind", "subject", "status", "error", "title", "caption", "hashtags", "on_screen_text", "extra")}`;
  } else {
    await sql`
      update public.reels set
        status = coalesce(${f.status ?? null}, status),
        error = case when ${f.error !== undefined} then ${text(f.error, 600)} else error end,
        subject = case when ${f.subject !== undefined} then ${text(f.subject, 60)} else subject end,
        title = case when btrim(title) = '' and ${f.title !== undefined} then ${text(f.title, 200)} else title end,
        caption = case when btrim(caption) = '' and ${f.caption !== undefined} then ${text(f.caption, 2200)} else caption end,
        hashtags = case when cardinality(hashtags) = 0 and ${tags !== null} then ${tags ?? []}::text[] else hashtags end,
        on_screen_text = case when ${f.on_screen_text !== undefined} then ${text(f.on_screen_text, 120)} else on_screen_text end,
        note = case when ${f.status === "planned"} and status = 'changes' then '' else note end,
        extra = jsonb_set(coalesce(extra, '{}'::jsonb), '{avatar}', coalesce(extra->'avatar', '{}'::jsonb) || ${sql.json(patch)})
                || case when ${gates !== null} then jsonb_build_object('gates', ${sql.json(gates ?? {})}::jsonb)
                        else '{}'::jsonb end
      where id = ${id}`;
  }
  if (b.event) {
    await sql`insert into public.events (reel_id, who, event, source)
              values (${id}, ${text(b.who, 40)}, ${text(b.event, 200)}, 'kit')`;
  }
  return { ok: true };
}

async function frames(b: Any) {
  const id = checkId(b.id);
  const v = Number(b.v);
  if (!(v >= 1)) throw new Fail("Which version of the frames?");
  const names: string[] = Array.isArray(b.names) ? b.names.map(String) : [];
  if (!names.length || names.length > 40 || names.some((n) => !/^[a-z0-9_.-]{1,60}\.jpg$/.test(n))) throw new Fail("Frame names: up to 40 .jpg files.");
  const cur = await current(id);
  if (!cur || cur.kind !== "avatar") throw new Fail("No such avatar reel.", 404);
  const uploads: Record<string, string> = {};
  for (const n of names) {
    const r = await storage("POST", `/object/upload/sign/${BUCKET}/${id}/frames/v${v}/${n}`, {}, { "x-upsert": "true" });
    if (!r.ok) throw new Fail(`Storage wouldn't give an upload address (${r.status})`, 502);
    uploads[n] = `${BASE}/storage/v1${(await r.json()).url}`;
  }
  if (v > 1) {                                  // the older frames: nothing points at them any more
    const old = await storage("POST", `/object/list/${BUCKET}`, { prefix: `${id}/frames/v${v - 1}/`, limit: 100 });
    const files = old.ok ? ((await old.json()) as Any[]).map((o) => `${id}/frames/v${v - 1}/${o.name}`) : [];
    if (files.length) await storage("DELETE", `/object/${BUCKET}`, { prefixes: files }).catch(() => {});
  }
  return { base: `${id}/frames/v${v}/`, uploads };
}

async function heartbeat(b: Any) {
  const value = { seen_at: new Date().toISOString(), busy: text(b.busy, 160), note: text(b.note, 300),
                  disk_gb: Number(b.disk_gb) || null, claude: !!b.claude, version: text(b.version, 20) };
  await sql`insert into public.meta (key, value, updated_at) values ('avatar_worker', ${sql.json(value)}, now())
            on conflict (key) do update set value = excluded.value, updated_at = now()`;
  return { ok: true };
}

async function changes() {
  const rows = await sql`select id, note, updated_at, extra->'avatar'->>'stage' as stage from public.reels
                         where kind = 'avatar' and status = 'changes' order by updated_at`;
  return { reels: rows };
}

/** The copies the studio PC brought back to the dashboard (<id>/back-<n>/): a new version replaces them. */
async function dropBackCopies(id: string) {
  const top = await storage("POST", `/object/list/${BUCKET}`, { prefix: `${id}/`, limit: 100 });
  if (!top.ok) return;
  for (const f of (await top.json()) as Any[]) {
    if (f.id || !/^back-\d+$/.test(String(f.name))) continue;
    const dir = `${id}/${f.name}/`;
    const r = await storage("POST", `/object/list/${BUCKET}`, { prefix: dir, limit: 100 });
    const files = r.ok ? ((await r.json()) as Any[]).filter((o) => o.id).map((o) => dir + o.name) : [];
    if (files.length) await storage("DELETE", `/object/${BUCKET}`, { prefixes: files }).catch(() => {});
  }
}

/** Delete every review frame of a reel (all versions): storage is the free plan's tight limit. */
async function dropFrames(id: string) {
  const vs = await storage("POST", `/object/list/${BUCKET}`, { prefix: `${id}/frames/`, limit: 100 });
  if (!vs.ok) return;
  for (const f of (await vs.json()) as Any[]) {
    const dir = `${id}/frames/${f.name}/`;
    const r = await storage("POST", `/object/list/${BUCKET}`, { prefix: dir, limit: 100 });
    const files = r.ok ? ((await r.json()) as Any[]).filter((o) => o.id).map((o) => dir + o.name) : [];
    if (files.length) await storage("DELETE", `/object/${BUCKET}`, { prefixes: files }).catch(() => {});
  }
}
