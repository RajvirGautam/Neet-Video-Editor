// Uploads for the Reels Studio page: connect YouTube channels and Instagram accounts, then send
// passed reels to them.
//
// The page (cloud/web) calls this with POST {action, ...}:
//   auth_url    {platform, redirect_uri, state}      → {url}: Google's or Meta's sign-in page
//   connect     {platform, code, redirect_uri, who}  → {account, accounts}: stores the login
//   create      {reel_id, account_ids, title, description, tags, privacy, publish_at, who} → {ids}
//   retry       {id}   a failed upload goes back in the queue (it continues where it stopped)
//   cancel      {id}   an upload that hasn't started
//   disconnect  {account_id}   revokes the login and forgets it
//   tick        from pg_cron every minute while there's work (see cloud/schema.sql)
//
// Open by the user's choice (anyone with the dashboard link may upload); deploy with
// --no-verify-jwt. The logins never leave this function and the `private` schema.
// Secrets: YT_CLIENT_ID, YT_CLIENT_SECRET, OAUTH_REDIRECTS (comma-separated allowed redirect URIs),
// IG_APP_ID, IG_APP_SECRET, IG_CONFIG_ID (the Meta app "Arivihan Neet Reels" and its Facebook Login
// for Business configuration). Deploy: scripts/cloud.sh functions.
//
// Instagram: Meta's login gives a system-user token that never expires and covers every Instagram
// account the person picked; each becomes an account here. Its API can't schedule, so an upload with
// a time waits in the queue until then. A post is a REELS container made from the video's public URL
// in bucket "reels" (Instagram fetches it), then published once Instagram has processed it.
import postgres from "npm:postgres@3.4.5";

const BASE = Deno.env.get("SUPABASE_URL") ?? "";
const YT_ID = Deno.env.get("YT_CLIENT_ID") ?? "";
const YT_SECRET = Deno.env.get("YT_CLIENT_SECRET") ?? "";
const REDIRECTS = (Deno.env.get("OAUTH_REDIRECTS") ?? "").split(",").map((s) => s.trim()).filter(Boolean);
const SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"];
const IG_ID = Deno.env.get("IG_APP_ID") ?? "";
const IG_SECRET = Deno.env.get("IG_APP_SECRET") ?? "";
const IG_CONFIG = Deno.env.get("IG_CONFIG_ID") ?? "";
const GRAPH = "https://graph.facebook.com/v23.0";
const IG_CAPTION = 2200;            // Instagram's caption limit (characters), and at most 30 hashtags
const IG_TAGS = 30;
const PLATFORM: Record<string, string> = { youtube: "YouTube", instagram: "Instagram" };
const NOT_READY = "Instagram is still processing the video.";
const CHUNK = 8 * 1024 * 1024;      // YouTube wants multiples of 256 KiB
const BUDGET_MS = 110_000;          // the free plan stops a function at 150 s; leave room to hand back
const MAX_TRIES = 6;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

const sql = postgres(Deno.env.get("SUPABASE_DB_URL") ?? "", { prepare: false, max: 3, idle_timeout: 20 });

class Fail extends Error {
  oauth?: string;
  meta?: number;                    // Meta's error code (190: the login is no longer valid)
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
    return reply(await route(b ?? {}));
  } catch (e) {
    console.error(b?.action, e);
    return reply({ error: e instanceof Error ? e.message : String(e) }, e instanceof Fail ? e.code : 500);
  }
});

function reply(d: unknown, status = 200) {
  return new Response(JSON.stringify(d), { status, headers: { ...CORS, "Content-Type": "application/json" } });
}

async function route(b: Any) {
  switch (b.action) {
    case "auth_url": return authUrl(b);
    case "connect": return await connect(b);
    case "create": { const r = await create(b); kick(); return r; }
    case "retry": { const r = await retry(b); kick(); return r; }
    case "cancel": return await cancel(b);
    case "disconnect": return await disconnect(b);
    case "tick": kick(); return { ok: true };
    default: throw new Fail("Unknown action.");
  }
}

/** Run the queue in the background, after the reply has gone. */
function kick() {
  const p = work().catch((e) => console.error("work", e));
  // @ts-ignore EdgeRuntime is the Supabase runtime's global
  if (typeof EdgeRuntime !== "undefined") EdgeRuntime.waitUntil(p);
}

const who = (s: unknown) => String(s ?? "").trim().slice(0, 40);
const clean = (s: unknown) => String(s ?? "").replace(/[<>]/g, "").replace(/\r\n/g, "\n").trim();
const ist = (d: Date) => d.toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) + " IST";

function tagList(v: unknown): string[] {
  const out: string[] = [];
  let len = 0;
  for (const t of Array.isArray(v) ? v : []) {
    const s = String(t).replace(/^#+/, "").replace(/[<>,"]/g, "").trim().slice(0, 60);
    if (!s || out.includes(s)) continue;
    const cost = s.length + (s.includes(" ") ? 2 : 0) + (out.length ? 1 : 0);
    if (len + cost > 480) break;                // YouTube's limit is 500 characters for all tags
    out.push(s);
    len += cost;
  }
  return out;
}

/** A Postgres text[] literal (the driver can't type an empty JS array). */
const pgArray = (xs: string[]) => "{" + xs.map((x) => '"' + x.replace(/["\\]/g, "\\$&") + '"').join(",") + "}";

// ── Google sign-in ──────────────────────────────────────────────────────────
function checkRedirect(u: unknown) {
  if (!REDIRECTS.includes(String(u))) throw new Fail("This page isn't allowed to connect accounts.");
}

function authUrl(b: Any) {
  if (b.platform === "instagram") return igAuthUrl(b);
  if (b.platform !== "youtube") throw new Fail("Pick YouTube or Instagram.");
  if (!YT_ID) throw new Fail("YouTube isn't set up on the server yet.", 500);
  checkRedirect(b.redirect_uri);
  const q = new URLSearchParams({
    client_id: YT_ID, redirect_uri: String(b.redirect_uri), response_type: "code", scope: SCOPES.join(" "),
    access_type: "offline", prompt: "consent select_account", include_granted_scopes: "false",
    state: String(b.state ?? "").slice(0, 200),
  });
  return { url: "https://accounts.google.com/o/oauth2/v2/auth?" + q };
}

async function form(url: string, data: Record<string, string>) {
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: new URLSearchParams(data),
  });
  const j: Any = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Fail(j.error_description || j.error || `Google answered ${r.status}`);
    e.oauth = j.error;
    throw e;
  }
  return j;
}

function gerr(j: Any, status: number) {
  const e = j?.error ?? {};
  const reason = e.errors?.[0]?.reason || "";
  const known: Record<string, string> = {
    quotaExceeded: "YouTube's daily upload allowance for this project is used up. It resets at 1:30 pm IST; press Retry after that.",
    uploadLimitExceeded: "This channel has reached YouTube's own daily upload limit. Press Retry tomorrow.",
    youtubeSignupRequired: "That Google account has no YouTube channel.",
    insufficientPermissions: "This channel's login doesn't allow uploading. Connect it again and keep every box ticked.",
    forbidden: "YouTube refused the upload for this channel. Connect it again; if it keeps happening, check the channel in YouTube Studio.",
    invalidPublishAt: "YouTube didn't accept the publish time. Pick a later time.",
    invalidTitle: "YouTube didn't accept the title.",
    invalidDescription: "YouTube didn't accept the description.",
    invalidTags: "YouTube didn't accept the hashtags.",
  };
  return known[reason] || `${e.message || `YouTube answered ${status}`}${reason ? ` (${reason})` : ""}`;
}

async function connect(b: Any) {
  if (b.platform === "instagram") return await igConnect(b);
  if (b.platform !== "youtube") throw new Fail("Pick YouTube or Instagram.");
  checkRedirect(b.redirect_uri);
  if (!b.code) throw new Fail("Google didn't send a sign-in code. Try connecting again.");
  const tok = await form("https://oauth2.googleapis.com/token", {
    code: String(b.code), client_id: YT_ID, client_secret: YT_SECRET, redirect_uri: String(b.redirect_uri),
    grant_type: "authorization_code",
  });
  const scope = String(tok.scope ?? "");
  if (!scope.includes("youtube.upload")) {
    throw new Fail("Google didn't give upload access. Connect again and keep the box “Manage your YouTube videos” ticked.");
  }
  if (!tok.refresh_token) {
    throw new Fail("Google didn't give a lasting login. Remove “Arivihan Reels” at myaccount.google.com/permissions, then connect again.");
  }
  const r = await fetch("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", {
    headers: { Authorization: `Bearer ${tok.access_token}` },
  });
  const j: Any = await r.json().catch(() => ({}));
  if (!r.ok) throw new Fail(gerr(j, r.status));
  const c = j.items?.[0];
  if (!c) throw new Fail("That Google account has no YouTube channel. Connect again and pick the fan page's channel when Google asks.");
  const s = c.snippet ?? {};
  const pic = s.thumbnails?.default?.url || s.thumbnails?.medium?.url || "";
  const expires = new Date(Date.now() + (Number(tok.expires_in ?? 3600) - 60) * 1000);
  const acc = await sql.begin(async (tx) => {
    const [a] = await tx`
      insert into public.accounts (platform, remote_id, name, handle, picture, status, error, connected_by, connected_at, updated_at)
      values ('youtube', ${c.id}, ${s.title ?? ""}, ${s.customUrl ?? ""}, ${pic}, 'connected', '', ${who(b.who)}, now(), now())
      on conflict (platform, remote_id) do update set name = excluded.name, handle = excluded.handle,
        picture = excluded.picture, status = 'connected', error = '', connected_by = excluded.connected_by,
        connected_at = now(), updated_at = now()
      returning id, platform, name, handle`;
    await tx`
      insert into private.account_tokens (account_id, refresh_token, access_token, expires_at, scope, updated_at)
      values (${a.id}, ${tok.refresh_token}, ${tok.access_token}, ${expires}, ${scope}, now())
      on conflict (account_id) do update set refresh_token = excluded.refresh_token, access_token = excluded.access_token,
        expires_at = excluded.expires_at, scope = excluded.scope, updated_at = now()`;
    return a;
  });
  return { account: acc, accounts: [acc] };
}

/** A fresh access token for an account (refreshing it when it's close to expiry, or when forced). */
async function token(accountId: string, force = false): Promise<string> {
  const [t] = await sql`select refresh_token, access_token, expires_at from private.account_tokens where account_id = ${accountId}`;
  if (!t) throw new Fail("This channel isn't connected any more. Connect it again on the Accounts screen.");
  if (!force && t.access_token && t.expires_at && new Date(t.expires_at).getTime() > Date.now() + 5 * 60_000) {
    return t.access_token;
  }
  try {
    const n = await form("https://oauth2.googleapis.com/token", {
      client_id: YT_ID, client_secret: YT_SECRET, refresh_token: t.refresh_token, grant_type: "refresh_token",
    });
    const expires = new Date(Date.now() + (Number(n.expires_in ?? 3600) - 60) * 1000);
    await sql`update private.account_tokens set access_token = ${n.access_token}, expires_at = ${expires}, updated_at = now()
              where account_id = ${accountId}`;
    return n.access_token;
  } catch (e) {
    if (e instanceof Fail && e.oauth === "invalid_grant") {
      await sql`update public.accounts set status = 'expired', error = 'Google ended this login. Connect the channel again.',
                updated_at = now() where id = ${accountId}`;
      throw new Fail("The channel's login has expired or was removed. Connect it again on the Accounts screen, then press Retry.");
    }
    throw e;
  }
}

// ── Instagram (Meta) sign-in ────────────────────────────────────────────────
function igAuthUrl(b: Any) {
  if (!IG_ID || !IG_SECRET || !IG_CONFIG) throw new Fail("Instagram isn't set up on the server yet.", 500);
  checkRedirect(b.redirect_uri);
  const q = new URLSearchParams({
    client_id: IG_ID, config_id: IG_CONFIG, display: "page", override_default_response_type: "true",
    redirect_uri: String(b.redirect_uri), response_type: "code", state: String(b.state ?? "").slice(0, 200), prompt: "login",
  });
  return { url: "https://www.facebook.com/dialog/oauth?" + q };
}

/** What Meta's error means for the team. Transient ones come back as plain Errors (retried by the queue). */
function igError(j: Any, status: number): Error {
  const e = j?.error ?? {};
  const code = Number(e.code ?? 0), sub = Number(e.error_subcode ?? 0);
  if (sub === 2207027) return new Error(NOT_READY);
  const known: Record<number, string> = {
    2207042: "This account has reached Instagram's limit of 100 posts a day. Press Retry tomorrow.",
    2207026: "Instagram doesn't accept this video's format. Re-render the reel, then upload again.",
    2207052: "Instagram couldn't fetch the video from the cloud. Press Retry; if it keeps failing, re-render the reel.",
    2207050: "This Instagram account is restricted or inactive. Check it in the Instagram app.",
    2207004: "The cover image is too big for Instagram. Re-render the reel, then upload again.",
  };
  let msg = known[sub] || e.error_user_msg || e.message || `Instagram answered ${status}`;
  if (code === 190) msg = "Meta ended this account's login. Connect it again on the Channels screen, then press Retry.";
  else if (code === 10 || code === 200) msg = "This account's login doesn't allow posting. Connect it again and allow everything Meta asks.";
  else if ([4, 17, 32, 613].includes(code)) msg = "Meta is limiting how fast we post. Press Retry in an hour.";
  const transient = !known[sub] && code !== 190 && (e.is_transient || status >= 500 || code === 1 || code === 2);
  const err = transient ? new Error(msg) : new Fail(msg);
  if (err instanceof Fail) err.meta = code;
  return err;
}

async function graph(method: "GET" | "POST", path: string, tok: string, params: Record<string, string> = {}) {
  const q = new URLSearchParams({ ...params, access_token: tok });
  const r = method === "GET"
    ? await fetch(`${GRAPH}/${path}?${q}`)
    : await fetch(`${GRAPH}/${path}`, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: q });
  const j: Any = await r.json().catch(() => ({}));
  if (!r.ok || j.error) throw igError(j, r.status);
  return j;
}

async function igConnect(b: Any) {
  if (!IG_ID || !IG_SECRET) throw new Fail("Instagram isn't set up on the server yet.", 500);
  checkRedirect(b.redirect_uri);
  if (!b.code) throw new Fail("Meta didn't send a sign-in code. Try connecting again.");
  const q = new URLSearchParams({ client_id: IG_ID, client_secret: IG_SECRET, redirect_uri: String(b.redirect_uri), code: String(b.code) });
  const r = await fetch(`${GRAPH}/oauth/access_token?${q}`);
  const j: Any = await r.json().catch(() => ({}));
  if (!r.ok || !j.access_token) {
    throw new Fail(r.status === 400 && /code/i.test(j?.error?.message ?? "")
      ? "That sign-in was already used or is too old. Start again from the Channels screen."
      : (j?.error?.message || `Meta answered ${r.status}`));
  }
  const tok = String(j.access_token);
  const dbg: Any = (await graph("GET", "debug_token", `${IG_ID}|${IG_SECRET}`, { input_token: tok })).data ?? {};
  const scopes: string[] = dbg.scopes ?? [];
  if (!scopes.includes("instagram_content_publish")) {
    throw new Fail("Meta didn't give posting access. Connect again and allow everything Meta asks.");
  }
  const list: Any[] = (await graph("GET", "me/assigned_instagram_accounts", tok, { fields: "id,username", limit: "100" })).data ?? [];
  if (!list.length) {
    throw new Fail("That login didn't include an Instagram account. Connect again and pick the fan page's account when Meta asks. "
      + "It has to be a professional account, invited as an Instagram Tester of the Meta app.");
  }
  const expires = dbg.expires_at ? new Date(Number(dbg.expires_at) * 1000) : null;   // 0: never
  const accs = await sql.begin(async (tx) => {
    const out: Any[] = [];
    for (const ig of list) {
      const name = String(ig.username ?? ig.id);
      const [a] = await tx`
        insert into public.accounts (platform, remote_id, name, handle, picture, status, error, connected_by, connected_at, updated_at)
        values ('instagram', ${String(ig.id)}, ${name}, ${"@" + name}, '', 'connected', '', ${who(b.who)}, now(), now())
        on conflict (platform, remote_id) do update set name = excluded.name, handle = excluded.handle,
          status = 'connected', error = '', connected_by = excluded.connected_by, connected_at = now(), updated_at = now()
        returning id, platform, name, handle`;
      // a system-user token is used as it is: there's nothing to refresh, so it's kept in both columns
      await tx`
        insert into private.account_tokens (account_id, refresh_token, access_token, expires_at, scope, updated_at)
        values (${a.id}, ${tok}, ${tok}, ${expires}, ${scopes.join(" ")}, now())
        on conflict (account_id) do update set refresh_token = excluded.refresh_token, access_token = excluded.access_token,
          expires_at = excluded.expires_at, scope = excluded.scope, updated_at = now()`;
      out.push(a);
    }
    return out;
  });
  return { account: accs[0], accounts: accs };
}

async function igToken(accountId: string): Promise<string> {
  const [t] = await sql`select access_token from private.account_tokens where account_id = ${accountId}`;
  if (!t?.access_token) throw new Fail("This account isn't connected any more. Connect it again on the Channels screen.");
  return t.access_token;
}

/** Instagram's caption: the description, held to its limits (2,200 characters, 30 hashtags). */
function igCaption(text: string): string {
  return text.slice(0, IG_CAPTION);
}

function igCheck(text: string) {
  if ([...text].length > IG_CAPTION) throw new Fail(`The description is over Instagram's limit (${IG_CAPTION} characters). Shorten it.`);
  const tags = (text.match(/#[^\s#]+/g) ?? []).length;
  if (tags > IG_TAGS) throw new Fail(`Instagram allows ${IG_TAGS} hashtags and the description has ${tags}. Remove some.`);
}

// ── the page's requests ─────────────────────────────────────────────────────
async function create(b: Any) {
  const raw: unknown[] = Array.isArray(b.account_ids) ? b.account_ids : [];
  const ids = [...new Set(raw.map((x) => String(x)))].filter((x) => UUID.test(x)).slice(0, 20);
  if (!ids.length) throw new Fail("Pick at least one account.");
  const [reel] = await sql`select id, status, media from public.reels where id = ${String(b.reel_id ?? "")}`;
  if (!reel) throw new Fail("That reel is gone.");
  if (!["approved", "posted"].includes(reel.status)) throw new Fail("Pass the reel for upload first.");
  const video = reel.media?.video;
  if (!video) {
    throw new Fail(reel.media?.removed
      ? "The cloud copy of this video was removed to save space. Re-render it first."
      : "Render it first.");
  }
  const title = clean(b.title).replace(/\s+/g, " ").slice(0, 100);
  if (!title) throw new Fail("Write a title.");
  const description = clean(b.description);
  if (new TextEncoder().encode(description).length > 5000) throw new Fail("The description is over YouTube's limit (5,000 bytes).");
  const tags = tagList(b.tags);
  let privacy = ["public", "unlisted", "private"].includes(b.privacy) ? b.privacy : "public";
  let publishAt: Date | null = null;
  if (b.publish_at) {
    publishAt = new Date(b.publish_at);
    if (isNaN(+publishAt)) throw new Fail("That publish time isn't a date.");
    if (+publishAt < Date.now() + 10 * 60_000) throw new Fail("Pick a publish time at least 10 minutes from now, or upload now.");
    if (+publishAt > Date.now() + 180 * 86_400_000) throw new Fail("Pick a publish time within the next 6 months.");
    privacy = "public";                          // a scheduled video goes public at that time
  }
  const accs = await sql`select id, platform, name, status from public.accounts where id in ${sql(ids)}`;
  if (accs.length !== ids.length) throw new Fail("One of those accounts no longer exists. Reload the page.");
  for (const a of accs) {
    if (a.status !== "connected") throw new Fail(`${a.name} needs to be connected again first (Channels).`);
    if (!["youtube", "instagram"].includes(a.platform)) throw new Fail(`${a.name}: uploads to ${a.platform} aren't built.`);
  }
  if (accs.some((a: Any) => a.platform === "instagram")) igCheck(description);
  const by = who(b.who);
  try {
    const out = await sql.begin(async (tx) => {
      const made: string[] = [];
      for (const a of accs) {
        // Instagram has no unlisted or private reels: a post there is always public
        const priv = a.platform === "instagram" ? "public" : privacy;
        const [u] = await tx`
          insert into public.uploads (reel_id, account_id, platform, title, description, tags, privacy, publish_at, video, who)
          values (${reel.id}, ${a.id}, ${a.platform}, ${title}, ${description}, ${pgArray(tags)}::text[], ${priv}, ${publishAt}, ${video}, ${by})
          returning id`;
        made.push(u.id);
      }
      await tx`insert into public.events (reel_id, who, event, note, source)
               values (${reel.id}, ${by}, ${("upload to " + accs.map((a: Any) => a.name).join(", ")).slice(0, 200)},
                       ${publishAt ? "publishes " + ist(publishAt) : ""}, 'page')`;
      return made;
    });
    return { ids: out };
  } catch (e: Any) {
    if (e?.code === "23505") throw new Fail("It's already uploading or uploaded to one of those accounts. Untick it.");
    throw e;
  }
}

async function retry(b: Any) {
  try {
    const [u] = await sql`update public.uploads set status = 'queued', error = '', claimed_at = null, attempts = 0, updated_at = now()
                          where id = ${Number(b.id) || 0} and status = 'failed' returning id`;
    if (!u) throw new Fail("Only a failed upload can be retried.");
    return { ok: true };
  } catch (e: Any) {
    if (e?.code === "23505") throw new Fail("Another upload of this reel to that account is already on its way.");
    throw e;
  }
}

async function cancel(b: Any) {
  const [u] = await sql`update public.uploads set status = 'cancelled', updated_at = now(), finished_at = now()
                        where id = ${Number(b.id) || 0} and status = 'queued' and started_at is null returning id`;
  if (!u) throw new Fail("Only an upload that hasn't started can be cancelled.");
  return { ok: true };
}

async function disconnect(b: Any) {
  const id = String(b.account_id ?? "");
  if (!UUID.test(id)) throw new Fail("Which account?");
  const [t] = await sql`select t.refresh_token, a.platform from private.account_tokens t join public.accounts a on a.id = t.account_id
                        where t.account_id = ${id}`;
  if (t && t.platform === "youtube") {             // an Instagram login is a system-user token, shared by its accounts: just forget it
    await fetch("https://oauth2.googleapis.com/revoke", {
      method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ token: t.refresh_token }),
    }).then((r) => r.body?.cancel()).catch(() => {});
  }
  const [a] = await sql.begin(async (tx) => {
    await tx`delete from private.account_tokens where account_id = ${id}`;
    await tx`update public.uploads set status = 'cancelled', error = 'The account was disconnected.', updated_at = now()
             where account_id = ${id} and status = 'queued' and started_at is null`;
    return await tx`update public.accounts set status = 'disconnected', error = '', updated_at = now() where id = ${id} returning id`;
  });
  if (!a) throw new Fail("No such account.");
  return { ok: true };
}

// ── the queue ───────────────────────────────────────────────────────────────
async function work() {
  const t0 = Date.now();
  await sql`update public.uploads set status = 'published', updated_at = now()
            where status = 'scheduled' and publish_at <= now()`;
  while (Date.now() - t0 < BUDGET_MS - 25_000) {
    const [u] = await sql`
      update public.uploads set status = 'uploading', claimed_at = now(), started_at = coalesce(started_at, now()),
        attempts = attempts + 1, updated_at = now()
      where id = (select id from public.uploads
                  where (status = 'queued' and (platform = 'youtube' or publish_at is null or publish_at <= now() + interval '2 minutes'))
                     or (status = 'uploading' and claimed_at < now() - interval '3 minutes')
                  order by id limit 1 for update skip locked)
      returning *`;
    if (!u) break;
    try {
      await runOne(u, t0);
    } catch (e) {
      await failed(u, e);
    }
  }
}

async function failed(u: Any, e: unknown) {
  const msg = (e instanceof Error ? e.message : String(e)).slice(0, 500);
  console.error("upload", u.id, msg);
  if (e instanceof Fail && e.meta === 190) {        // Meta ended the login: the account shows "the login expired"
    await sql`update public.accounts set status = 'expired', error = 'Meta ended this login. Connect the account again.',
              updated_at = now() where id = ${u.account_id}`;
  }
  if (!(e instanceof Fail) && u.attempts < 4) {     // a network hiccup: try again on the next tick
    await sql`update public.uploads set status = 'queued', claimed_at = null, error = ${"Retrying: " + msg}, updated_at = now()
              where id = ${u.id}`;
    return;
  }
  await sql`update public.uploads set status = 'failed', claimed_at = null, error = ${msg}, updated_at = now() where id = ${u.id}`;
}

/** The public link of a file in bucket "reels". */
const stored = (p: string) => `${BASE}/storage/v1/object/public/reels/${String(p).split("/").map(encodeURIComponent).join("/")}`;

/** Out of time: the next tick continues from where this one stopped. */
async function later(u: Any) {
  await sql`update public.uploads set status = 'queued', claimed_at = null, attempts = greatest(attempts - 1, 0),
            updated_at = now() where id = ${u.id}`;
}

async function runOne(u: Any, t0: number) {
  if (u.attempts > MAX_TRIES) throw new Fail(`Gave up after ${MAX_TRIES} tries. Press Retry to start again.`);
  if (u.platform === "instagram") return await igRun(u, t0);
  if (u.platform !== "youtube") throw new Fail(`Uploads to ${u.platform} aren't built.`);
  const src = stored(u.video);
  let s: Any = (await sql`select session_url, total from private.upload_sessions where upload_id = ${u.id}`)[0];
  let offset = 0;
  let total = 0;
  let done: Any = null;
  if (s) {
    total = Number(s.total);
    const st = await ytStatus(s.session_url, total);
    if (st.video) done = st.video;
    else if (st.gone) s = undefined;
    else offset = st.offset;
  }
  if (!s && !done) {
    total = await sizeOf(src);
    const url = await ytStart(u, total);
    await sql`insert into private.upload_sessions (upload_id, session_url, total) values (${u.id}, ${url}, ${total})
              on conflict (upload_id) do update set session_url = excluded.session_url, total = excluded.total, created_at = now()`;
    s = { session_url: url, total };
    offset = 0;
  }
  let hiccups = 0;
  while (!done) {
    if (Date.now() - t0 > BUDGET_MS) return await later(u);   // out of time: the next tick continues from here
    const end = Math.min(offset + CHUNK, total) - 1;
    const part = await range(src, offset, end);
    const r = await fetch(s.session_url, {
      method: "PUT", redirect: "manual",
      headers: { "Content-Type": "video/mp4", "Content-Range": `bytes ${offset}-${end}/${total}` }, body: part,
    });
    if (r.status === 308) {
      offset = nextOffset(r.headers.get("range"));
      await r.body?.cancel();
      await sql`update public.uploads set progress = ${offset / total}, claimed_at = now(), updated_at = now() where id = ${u.id}`;
      continue;
    }
    const j: Any = await r.json().catch(() => ({}));
    if (r.ok) {
      done = j;
      break;
    }
    if (r.status === 404 || r.status === 410) {
      await sql`delete from private.upload_sessions where upload_id = ${u.id}`;
      throw new Fail("YouTube dropped the upload. Press Retry to start it again.");
    }
    if (r.status >= 500 && hiccups++ < 3) {          // ask YouTube how much it has, then carry on
      await new Promise((res) => setTimeout(res, 3000));
      const st = await ytStatus(s.session_url, total);
      if (st.video) { done = st.video; break; }
      if (st.gone) throw new Fail("YouTube dropped the upload. Press Retry to start it again.");
      offset = st.offset;
      continue;
    }
    throw new Fail(gerr(j, r.status));
  }
  await finish(u, done);
}

/** Size of the stored video, from a one-byte range request. */
async function sizeOf(src: string): Promise<number> {
  const r = await fetch(src, { headers: { Range: "bytes=0-0" } });
  await r.body?.cancel();
  const n = Number((r.headers.get("content-range") ?? "").split("/")[1]);
  if (!r.ok || !n) throw new Fail("The video file isn't in the cloud any more. Re-render the reel, then upload again.");
  return n;
}

async function range(src: string, a: number, b: number): Promise<ArrayBuffer> {
  const r = await fetch(src, { headers: { Range: `bytes=${a}-${b}` } });
  if (r.status !== 206) {
    await r.body?.cancel();
    throw new Error(`reading the video from storage: HTTP ${r.status}`);
  }
  const buf = await r.arrayBuffer();
  if (buf.byteLength !== b - a + 1) throw new Error(`reading the video from storage: got ${buf.byteLength} bytes, wanted ${b - a + 1}`);
  return buf;
}

function nextOffset(rangeHeader: string | null): number {
  const m = /bytes=0-(\d+)/.exec(rangeHeader ?? "");
  return m ? Number(m[1]) + 1 : 0;
}

/** Where a resumable upload stands: {offset}, {video} when it's complete, or {gone}. */
async function ytStatus(url: string, total: number): Promise<{ offset: number; video?: Any; gone?: boolean }> {
  const r = await fetch(url, { method: "PUT", redirect: "manual", headers: { "Content-Range": `bytes */${total}` } });
  if (r.status === 308) {
    await r.body?.cancel();
    return { offset: nextOffset(r.headers.get("range")) };
  }
  const j: Any = await r.json().catch(() => ({}));
  if (r.ok) return { offset: total, video: j };
  if (r.status === 404 || r.status === 410) return { offset: 0, gone: true };
  throw new Error(`checking the upload: ${gerr(j, r.status)}`);
}

async function ytStart(u: Any, total: number): Promise<string> {
  const status: Any = { privacyStatus: u.publish_at ? "private" : u.privacy, selfDeclaredMadeForKids: false, embeddable: true };
  if (u.publish_at) status.publishAt = new Date(u.publish_at).toISOString();
  // An avatar reel (a teacher's AI avatar, made with avatar/ in the repo) tells YouTube it holds synthetic
  // media, which shows as its "altered or synthetic content" label. Always on for these, never a choice.
  const kind = (await sql`select kind from public.reels where id = ${u.reel_id}`)[0]?.kind;
  if (kind === "avatar") status.containsSyntheticMedia = true;
  const meta = {
    snippet: { title: u.title, description: u.description, tags: u.tags, categoryId: "27", defaultLanguage: "hi", defaultAudioLanguage: "hi" },
    status,
  };
  for (let i = 0; i < 2; i++) {
    const tok = await token(u.account_id, i > 0);
    const r = await fetch("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${tok}`, "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": String(total),
      },
      body: JSON.stringify(meta),
    });
    if (r.ok) {
      const loc = r.headers.get("location");
      await r.body?.cancel();
      if (!loc) throw new Fail("YouTube didn't open an upload. Press Retry.");
      return loc;
    }
    const j: Any = await r.json().catch(() => ({}));
    if (r.status === 401 && i === 0) continue;     // the token went stale: refresh it once
    throw new Fail(gerr(j, r.status));
  }
  throw new Fail("YouTube refused this channel's login. Connect it again on the Accounts screen.");
}

async function finish(u: Any, v: Any) {
  const id = String(v?.id ?? "");
  if (!id) throw new Fail("YouTube took the video but didn't say its id. Check the channel in YouTube Studio.");
  const scheduled = !!u.publish_at && new Date(u.publish_at).getTime() > Date.now();
  await posted(u, id, `https://youtube.com/shorts/${id}`, scheduled);
}

// ── posting to Instagram ────────────────────────────────────────────────────
// Where a post stands is kept in private.upload_sessions.session_url: "ig:c:<container>" once Instagram
// has the video, "ig:m:<media>" once it's published (so a cut-off run never posts it twice).
async function igRun(u: Any, t0: number) {
  const tok = await igToken(u.account_id);
  const [acc] = await sql`select remote_id, name from public.accounts where id = ${u.account_id}`;
  if (!acc) throw new Fail("That account was removed. Connect it again on the Channels screen.");
  const ig = String(acc.remote_id);
  const s = String((await sql`select session_url from private.upload_sessions where upload_id = ${u.id}`)[0]?.session_url ?? "");
  const keep = (v: string) => sql`insert into private.upload_sessions (upload_id, session_url, total) values (${u.id}, ${v}, 0)
                                  on conflict (upload_id) do update set session_url = excluded.session_url, created_at = now()`;
  const step = (p: number) => sql`update public.uploads set progress = ${p}, claimed_at = now(), updated_at = now() where id = ${u.id}`;
  let media = s.startsWith("ig:m:") ? s.slice(5) : "";
  let box = s.startsWith("ig:c:") ? s.slice(5) : "";
  if (!media && !box) {
    const [reel] = await sql`select media from public.reels where id = ${u.reel_id}`;
    const p: Record<string, string> = { media_type: "REELS", video_url: stored(u.video), caption: igCaption(u.description), share_to_feed: "true" };
    if (reel?.media?.thumb) p.cover_url = stored(reel.media.thumb);
    box = String((await graph("POST", `${ig}/media`, tok, p)).id ?? "");
    if (!box) throw new Fail("Instagram didn't take the video. Press Retry.");
    await keep("ig:c:" + box);
    await step(0.2);
  }
  while (!media) {                                  // Instagram fetches and processes the video: usually under a minute
    if (Date.now() - t0 > BUDGET_MS) return await later(u);
    const st = await graph("GET", box, tok, { fields: "status_code,status" });
    const code = String(st.status_code ?? "");
    if (code === "FINISHED") {
      try {
        media = String((await graph("POST", `${ig}/media_publish`, tok, { creation_id: box })).id ?? "");
      } catch (e) {
        if (e instanceof Error && e.message === NOT_READY) { await sleep(5000); continue; }
        throw e;
      }
      if (!media) throw new Fail("Instagram didn't say whether it posted. Check the account before pressing Retry.");
      await keep("ig:m:" + media);
      break;
    }
    if (code === "ERROR" || code === "EXPIRED") {
      await sql`delete from private.upload_sessions where upload_id = ${u.id}`;
      throw new Fail(code === "EXPIRED" ? "Instagram's copy expired before it was posted. Press Retry."
        : `Instagram couldn't process the video${st.status ? ` (${st.status})` : ""}. Press Retry; if it fails again, re-render the reel.`);
    }
    if (code === "PUBLISHED") {
      throw new Fail("Instagram says this was already posted, but didn't say where. Check the account; don't press Retry.");
    }
    await step(0.5);
    await sleep(4000);
  }
  let url = "";
  try {
    url = String((await graph("GET", media, tok, { fields: "permalink" })).permalink ?? "");
  } catch { /* posted: the link is a nicety */ }
  await posted(u, media, url || `https://www.instagram.com/${encodeURIComponent(acc.name)}/`, false);
}

const sleep = (ms: number) => new Promise((res) => setTimeout(res, ms));

/** The upload is done: mark it, mark the reel posted, and add it to the reel's history. */
async function posted(u: Any, id: string, url: string, scheduled: boolean) {
  const where = PLATFORM[u.platform] ?? u.platform;
  await sql.begin(async (tx) => {
    await tx`update public.uploads set status = ${scheduled ? "scheduled" : "published"}, progress = 1, remote_id = ${id},
             url = ${url}, error = '', claimed_at = null, finished_at = now(), updated_at = now() where id = ${u.id}`;
    await tx`delete from private.upload_sessions where upload_id = ${u.id}`;
    // the reel counts as posted; edited_at makes the Mac pull it into data/reels (cloud.pull)
    await tx`update public.reels set status = 'posted', posted_url = case when posted_url = '' then ${url} else posted_url end,
             edited_at = now() where id = ${u.reel_id} and status in ('approved', 'posted')`;
    const [a] = await tx`select name from public.accounts where id = ${u.account_id}`;
    const what = (scheduled ? `scheduled on ${where} · ${a?.name ?? ""} · goes public ${ist(new Date(u.publish_at))}`
                            : `uploaded to ${where} · ${a?.name ?? ""}`).slice(0, 200);
    await tx`insert into public.events (reel_id, who, event, note, source) values (${u.reel_id}, ${u.who ?? ""}, ${what}, ${url}, 'page')`;
  });
}
