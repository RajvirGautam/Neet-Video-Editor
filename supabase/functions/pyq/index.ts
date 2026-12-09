// PYQ videos into the Reels Studio: the team uploads a finished PYQ video on the page, the PYQ PC's worker
// (pyq/worker.py) runs the pyq gates on it (docs/GATES.md) and comes here to put it into To review, or to
// mark it failed with every gate's result.
//
// The worker calls this with POST {token, action, ...}:
//   reset      the worker starting up: requests it left running go back in the queue → {requeued}
//   claim      the next queued request, marked running, with a 1-hour download address for its upload
//              → {job, file_url} ({job: null} when there's nothing to do)
//   job        {id, status: running|done|failed, error?, result?, reel_id?} → {ok}; a finished request's
//              upload is deleted from bucket "uploads" (free plan)
//   reel       {id, fields: {status?: planned|failed, error?, subject?, title?, caption?, hashtags?,
//              pyq?: {…merged into extra.pyq}, gates?: the report (extra.gates)}, event?, who?} → {ok}
//              makes or updates the PYQ reel while it is being checked; title, caption and hashtags only
//              fill empty ones (the team finishes those on the page)
//   start      {id, sizes: {video, thumb}} → {v, uploads: {video, thumb}}: signed upload addresses for the
//              next version (pyq-…/v<N>/video.mp4, thumb.jpg), each 50 MB at most
//   finish     {id, v, subject, title, caption, hashtags, duration, loudness, who, extra: {pyq, gates}}
//              → {ok, v}: only with a passing gates report (extra.gates.ok === true) for the file that
//              arrived; the reel goes to To review and the older versions' files are deleted
//   usage      → {bytes, budget, buckets}: the files both buckets hold, against the 450 MB budget
//   heartbeat  {busy, note, disk_gb, version, face?} → {ok}: meta 'pyq_worker', "PYQ PC on" on the page
//   status     {id?} → {reels: [{id, kind, status, note, title, posted_url, updated_at, media, pyq}]}
//
// Guarded by a token (secret PYQ_TOKEN), not the database keys: it can touch pyq_jobs and reels whose id
// starts "pyq-", nothing else, so the PYQ PC never holds the project's keys.
// Secrets: PYQ_TOKEN, STORAGE_KEY (the project's secret key, for the upload addresses).
// Deploy: scripts/cloud.sh functions (--no-verify-jwt: the token is the check).
import postgres from "npm:postgres@3.4.5";

const BASE = Deno.env.get("SUPABASE_URL") ?? "";
const TOKEN = Deno.env.get("PYQ_TOKEN") ?? "";
const KEY = Deno.env.get("STORAGE_KEY") ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
const BUCKET = "reels";
const MAX = 50 * 1024 * 1024;               // the bucket's per-file limit (free plan)
const BUDGET = 450 * 1_000_000;             // the files budget the Mac's prune() keeps to (fanpages/cloud.py)
const ID = /^pyq-[a-z0-9][a-z0-9-]{2,70}$/;
const PARTS = ["video", "thumb"] as const;  // no 720p preview: storage is the tight limit; the page plays the video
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
    if (!TOKEN || !same(String(b?.token ?? ""), TOKEN)) throw new Fail("That PYQ token isn't right.", 401);
    switch (b.action) {
      case "reset": return reply(await resetJobs());
      case "claim": return reply(await claim());
      case "job": return reply(await jobUpdate(b));
      case "reel": return reply(await reelUpdate(b));
      case "start": return reply(await start(b));
      case "finish": return reply(await finish(b));
      case "usage": return reply(await usage());
      case "heartbeat": return reply(await heartbeat(b));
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
const tagList = (raw: unknown) => (Array.isArray(raw) ? raw : []).map((t: unknown) =>
  String(t).toLowerCase().replace(/^#+/, "").replace(/[^\p{L}\p{N}_]/gu, "")).filter(Boolean).slice(0, 30);
const obj = (x: unknown): Any => (x && typeof x === "object" && !Array.isArray(x) ? x : {});

function checkId(id: unknown): string {
  const s = String(id ?? "");
  if (!ID.test(s)) throw new Fail("The reel id must look like pyq-<question id> (small letters, digits, dashes).");
  return s;
}

async function current(id: string) {
  const r = await sql`select id, kind, status, media, title, caption, hashtags, extra from public.reels where id = ${id}`;
  return r[0] as Any | undefined;
}

function mustBePyq(cur: Any | undefined) {
  if (cur && cur.kind !== "pyq") throw new Fail("That id belongs to a reel that isn't a PYQ video.", 409);
}

async function storage(method: string, path: string, body?: unknown, extra: Record<string, string> = {}) {
  return await fetch(`${BASE}/storage/v1${path}`, {
    method,
    headers: { apikey: KEY, Authorization: `Bearer ${KEY}`, "Content-Type": "application/json", ...extra },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function signDownload(bucket: string, path: string) {
  const r = await storage("POST", `/object/sign/${bucket}/${path}`, { expiresIn: 3600 });
  if (!r.ok) throw new Fail(`The upload ${path} can't be read (${r.status}): ${(await r.text()).slice(0, 160)}`, 404);
  return `${BASE}/storage/v1${(await r.json()).signedURL}`;
}

// ── the requests ─────────────────────────────────────────────────────────────
async function resetJobs() {
  const r = await sql`update public.pyq_jobs set status = 'queued', started_at = null
                      where status = 'running' returning id`;
  return { requeued: r.length };
}

async function claim() {
  const rows = await sql`
    update public.pyq_jobs set status = 'running', started_at = now()
    where id = (select id from public.pyq_jobs where status = 'queued' order by id limit 1 for update skip locked)
    returning *`;
  const job = rows[0] as Any | undefined;
  if (!job) return { job: null };
  let file_url: string | null = null;
  if (job.args?.file) {
    try {
      file_url = await signDownload("uploads", String(job.args.file));
    } catch (e) {
      await sql`update public.pyq_jobs set status = 'failed', finished_at = now(),
                error = ${"The uploaded video is gone; upload it again."} where id = ${job.id}`;
      throw e;
    }
  }
  return { job, file_url };
}

async function jobUpdate(b: Any) {
  const id = Number(b.id);
  const st = String(b.status ?? "");
  if (!["running", "done", "failed"].includes(st)) throw new Fail("Which status?");
  const rid = b.reel_id ? checkId(b.reel_id) : null;
  const rows = await sql`
    update public.pyq_jobs set status = ${st}, error = ${text(b.error, 1500)}, result = ${text(b.result, 600)},
      reel_id = coalesce(${rid}, reel_id), finished_at = ${st === "running" ? null : new Date().toISOString()}
    where id = ${id} returning args`;
  if (!rows.length) throw new Fail("No such request.", 404);
  const file = rows[0].args?.file;
  if (st !== "running" && file) await storage("DELETE", `/object/uploads`, { prefixes: [String(file)] }).catch(() => {});
  return { ok: true };
}

// ── the reel while it is being checked ───────────────────────────────────────
async function reelUpdate(b: Any) {
  const id = checkId(b.id);
  const f = obj(b.fields);
  const cur = await current(id);
  mustBePyq(cur);
  if (f.status !== undefined && !["planned", "failed"].includes(f.status)) throw new Fail("The worker sets only planned or failed.");
  if (cur && !["planned", "failed", "review", "changes"].includes(cur.status)) {
    throw new Fail(`It's in ${cur.status}; the PYQ PC doesn't take it back from there.`, 409);
  }
  const patch = obj(f.pyq);
  if (JSON.stringify(patch).length > 6000) throw new Fail("Too much to store.");
  const gates = f.gates === undefined ? null : obj(f.gates);
  if (gates && JSON.stringify(gates).length > 12000) throw new Fail("The gates' report is too long.");
  const tags = Array.isArray(f.hashtags) ? tagList(f.hashtags) : null;
  if (!cur) {
    const extra: Any = { pyq: patch };
    if (gates) extra.gates = gates;
    await sql`insert into public.reels ${sql({
      id, kind: "pyq", subject: text(f.subject, 60), status: f.status ?? "planned", error: text(f.error, 600),
      title: text(f.title, 100), caption: text(f.caption, 2200), hashtags: tags ?? [], extra: sql.json(extra),
    }, "id", "kind", "subject", "status", "error", "title", "caption", "hashtags", "extra")}`;
  } else {
    await sql`
      update public.reels set
        status = coalesce(${f.status ?? null}, status),
        error = case when ${f.error !== undefined} then ${text(f.error, 600)} else error end,
        subject = case when ${f.subject !== undefined} then ${text(f.subject, 60)} else subject end,
        title = case when btrim(title) = '' and ${f.title !== undefined} then ${text(f.title, 100)} else title end,
        caption = case when btrim(caption) = '' and ${f.caption !== undefined} then ${text(f.caption, 2200)} else caption end,
        hashtags = case when cardinality(hashtags) = 0 and ${tags !== null} then ${tags ?? []}::text[] else hashtags end,
        note = case when ${f.status === "planned"} and status = 'changes' then '' else note end,
        extra = jsonb_set(coalesce(extra, '{}'::jsonb), '{pyq}', coalesce(extra->'pyq', '{}'::jsonb) || ${sql.json(patch)})
                || case when ${gates !== null} then jsonb_build_object('gates', ${sql.json(gates ?? {})}::jsonb)
                        else '{}'::jsonb end
      where id = ${id} and kind = 'pyq'`;
  }
  if (b.event) {
    await sql`insert into public.events (reel_id, who, event, source)
              values (${id}, ${text(b.who, 40)}, ${text(b.event, 200)}, 'kit')`;
  }
  return { ok: true };
}

// ── delivery into To review ──────────────────────────────────────────────────
async function start(b: Any) {
  const id = checkId(b.id);
  const sizes = obj(b.sizes);
  for (const k of PARTS) {
    const n = Number(sizes[k]);
    if (!(n > 0)) throw new Fail(`Missing the ${k}'s size.`);
    if (n > MAX) throw new Fail(`The ${k} is ${(n / 1e6).toFixed(1)} MB; the studio takes 50 MB a file.`);
  }
  const cur = await current(id);
  mustBePyq(cur);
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
  const extra = obj(b.extra);
  const gates = obj(extra.gates);
  // the gates are the only check a PYQ video gets: no passing report, no To review (docs/GATES.md)
  if (gates.ok !== true) throw new Fail("It hasn't passed its gates, so it can't go to To review.", 409);
  if (gates.flow && gates.flow !== "pyq") throw new Fail(`That report is from the ${gates.flow} gates, not the pyq gates.`, 409);
  if (JSON.stringify(gates).length > 12000) throw new Fail("The gates' report is too long.");
  const cur = await current(id);
  mustBePyq(cur);
  if (cur && ["approved", "posted"].includes(cur.status)) {
    throw new Fail("It's already passed for upload. Move it back to review on the dashboard first.", 409);
  }
  if (cur && Number(cur.media?.v ?? 0) >= v) throw new Fail(`Version ${v} was already delivered; start again.`, 409);
  const p = paths(id, v);
  let bytes = 0;
  for (const k of PARTS) {                      // the files must really be there before the reel points at them
    const r = await fetch(`${BASE}/storage/v1/object/public/${BUCKET}/${p[k]}`, { method: "HEAD" });
    if (!r.ok) throw new Fail(`The ${k} didn't arrive (${r.status}); send it again.`, 409);
    if (k === "video") bytes = Number(r.headers.get("content-length") ?? 0);
  }
  // the report belongs to one file: a report measured on other bytes can't vouch for this one
  const measured = Number(gates.file?.bytes ?? 0);
  if (measured && bytes && measured !== bytes) {
    throw new Fail(`The gates measured a ${measured}-byte file but ${bytes} bytes arrived; send it again.`, 409);
  }
  const pyq = { ...obj(cur?.extra?.pyq), ...obj(extra.pyq), version: v, stage: "delivered", message: "",
                delivered_at: new Date().toISOString() };
  const ex = { ...obj(cur?.extra), pyq, gates };
  if (JSON.stringify(ex).length > 20000) throw new Fail("The details and the gates' report are too long.");
  const tags = tagList(b.hashtags);
  const keep = (old: unknown, neu: unknown) => (cur && String(old ?? "").trim() ? old : neu);
  const row = {
    id, kind: "pyq", subject: text(b.subject, 60), status: "review",
    title: keep(cur?.title, text(b.title, 100)), caption: keep(cur?.caption, text(b.caption, 2200)),
    hashtags: cur && (cur.hashtags ?? []).length ? cur.hashtags : tags,
    duration: Number(b.duration) || null, loudness: Number(b.loudness) || null,
    media: sql.json({ v, ...p, bytes }), extra: sql.json(ex), note: "", error: "", needs_render: false,
  };
  await sql`
    insert into public.reels ${sql(row, "id", "kind", "subject", "status", "title", "caption", "hashtags",
                                   "duration", "loudness", "media", "extra", "note", "error", "needs_render")}
    on conflict (id) do update set subject = excluded.subject, status = 'review', title = excluded.title,
      caption = excluded.caption, hashtags = excluded.hashtags, duration = excluded.duration,
      loudness = excluded.loudness, media = excluded.media, extra = excluded.extra,
      note = '', error = '', needs_render = false
    where public.reels.kind = 'pyq'`;
  const who = text(b.who, 40);
  await sql`insert into public.events (reel_id, who, event, note, source)
            values (${id}, ${who}, ${v === 1 ? "checked by the PYQ PC: passed its gates" : `version ${v} checked by the PYQ PC: passed its gates`},
                    ${text(gates.summary, 200)}, 'kit')`;
  await dropOtherVersions(id, v);               // the reel no longer points at them (free plan)
  return { ok: true, v };
}

/** Delete every version folder of a reel except `keep` (a start that never finished leaves one too), and the
 *  copies the studio PC brought back (back-<n>/, docs/STORAGE.md): the reel points at the new version now. */
async function dropOtherVersions(id: string, keep: number) {
  const top = await storage("POST", `/object/list/${BUCKET}`, { prefix: `${id}/`, limit: 100 });
  if (!top.ok) return;
  for (const f of (await top.json()) as Any[]) {
    if (f.id || f.name === `v${keep}` || !/^(v|back-)\d+$/.test(String(f.name))) continue;   // folders only, not this version
    const dir = `${id}/${f.name}/`;
    const r = await storage("POST", `/object/list/${BUCKET}`, { prefix: dir, limit: 100 });
    const files = r.ok ? ((await r.json()) as Any[]).filter((o) => o.id).map((o) => dir + o.name) : [];
    if (files.length) await storage("DELETE", `/object/${BUCKET}`, { prefixes: files }).catch(() => {});
  }
}

// ── the PC's view of the studio ──────────────────────────────────────────────
async function usage() {
  const [r] = await sql`select public.storage_usage() as u`;
  const buckets = obj(r?.u?.buckets);
  const bytes = Object.values(buckets).reduce((a: number, x) => a + (Number(x) || 0), 0);
  return { bytes, budget: BUDGET, buckets };
}

async function heartbeat(b: Any) {
  const value = { seen_at: new Date().toISOString(), busy: text(b.busy, 160), note: text(b.note, 300),
                  disk_gb: Number(b.disk_gb) || null, face: !!b.face, version: text(b.version, 20) };
  await sql`insert into public.meta (key, value, updated_at) values ('pyq_worker', ${sql.json(value)}, now())
            on conflict (key) do update set value = excluded.value, updated_at = now()`;
  return { ok: true };
}

async function status(b: Any) {
  // media and extra.pyq too: a replace request needs the reel's question, part and presenter
  const rows = b.id
    ? await sql`select id, kind, status, note, title, posted_url, updated_at, media, extra->'pyq' as pyq
                from public.reels where id = ${checkId(b.id)} and kind = 'pyq'`
    : await sql`select id, kind, status, note, title, posted_url, updated_at, media, extra->'pyq' as pyq
                from public.reels where kind = 'pyq' order by updated_at desc limit 50`;
  return { reels: rows };
}
