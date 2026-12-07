// Keeps the studio's Supabase project awake: the free plan pauses a project after 7 days
// with no activity, which would take the dashboard down when the Mac is off for a while.
// Runs on Cloudflare's free Workers plan (a cron trigger, twice a day); deploy with
// scripts/cloud.sh keepalive.
async function ping(env) {
  const r = await fetch(`${env.SUPABASE_URL}/rest/v1/meta?select=key&limit=1`, {
    headers: { apikey: env.SUPABASE_KEY, Authorization: `Bearer ${env.SUPABASE_KEY}` },
  });
  return r.status;
}

export default {
  async scheduled(event, env, ctx) {
    console.log("supabase keep-alive:", await ping(env));
  },
  async fetch(req, env) {
    return new Response(`supabase keep-alive: ${await ping(env)}\n`);
  },
};
