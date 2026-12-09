// Avatar reels from the team's kit (avatar/ in this repo) into the Reels Studio, straight into To review.
//
// The kit (avatar/kit/deliver.py) calls this with POST {token, action, ...}:
//   start   {id, sizes: {video, preview, thumb}}  → {v, uploads: {video, preview, thumb}}
//           signed upload addresses for the next version of the reel (avatar-<slug>/v<N>/...)
//   finish  {id, v, subject, title, caption, hashtags, on_screen_text, duration, loudness, who, extra}
//           → {ok, v}: the reel is in To review with its video, script and check results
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
  return { ok: true, v };
}

async function status(b: Any) {
  const rows = b.id
    ? await sql`select id, status, note, title, posted_url, updated_at from public.reels where id = ${checkId(b.id)}`
    : await sql`select id, status, note, title, posted_url, updated_at from public.reels
                where kind = 'avatar' order by updated_at desc limit 50`;
  return { reels: rows };
}
