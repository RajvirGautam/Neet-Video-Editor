"""The moment index (data/moments.json) and a local page to check the picks (data/review.html).

The page is a stand-in until the real dashboard: each card plays its moment straight from
the source file (or from a preview cut, if one was made), with the kind, the hook, the
reason and the transcript, so the team can judge whether the AI is picking well.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from . import catalog, config
from .util import log, now_iso, read_json, write_json, ts

BROWSER_PLAYABLE = {".mp4", ".m4v", ".mov", ".webm"}


def build_index() -> dict:
    moments, rejected, sources = [], 0, []
    for src in catalog.sources():
        m = read_json(config.SOURCES / src["id"] / "moments.json")
        if not m:
            continue
        moments += m["moments"]
        rejected += len(m["rejected"])
        sources.append({"id": src["id"], "name": src["name"], "teacher": src.get("teacher"),
                        "duration": src.get("duration"), "speech": m.get("speech"),
                        "moments": len(m["moments"]), "notes": [w["notes"] for w in m.get("windows", [])],
                        "stale": m.get("config_hash") != config.moments_config_hash()})
    moments.sort(key=lambda m: (-m["score"], m["source_id"], m["s"]))
    index = {"updated": now_iso(), "kinds": config.kind_names(), "sources": sources,
             "moments": moments, "rejected_count": rejected}
    write_json(config.MOMENTS_INDEX, index)
    return index


def _media(m: dict, src: dict) -> tuple[str, float, float, bool]:
    """(url, start, end, playable) — a preview cut if there is one, else the source at the moment's time."""
    prev = config.PREVIEWS / f"{m['id']}.mp4"
    if prev.exists():
        return prev.as_uri(), 0.0, m["e"] - m["s"], True
    try:
        p = catalog.video_path(src)
    except FileNotFoundError:
        return "", m["s"], m["e"], False
    return p.as_uri(), m["s"], m["e"], p.suffix.lower() in BROWSER_PLAYABLE


def build_page(index: dict) -> Path:
    cat = {s["id"]: s for s in catalog.sources()}
    kinds = index["kinds"]
    cards = []
    for m in index["moments"]:
        src = cat.get(m["source_id"], {})
        url, a, b, ok = _media(m, src)
        flags = []
        if m["visual_dependency"] != "none":
            flags.append(f"visual: {m['visual_dependency']}")
        if m["transcript_quality"] != "good":
            flags.append(f"transcript: {m['transcript_quality']}")
        if not m["standalone"]:
            flags.append("needs context")
        e = html.escape
        player = (f'<video preload="none" controls data-a="{a}" data-b="{b}" src="{e(url)}#t={a:.2f},{b:.2f}"></video>'
                  if ok else f'<div class="noplay">Browser can\'t play this file. '
                             f'<code>python -m fanpages preview {e(m["id"])}</code> then rebuild.</div>')
        cards.append(f"""
<article class="card" data-kind="{e(m['kind'])}" data-teacher="{e(str(m.get('teacher')))}" data-score="{m['score']}">
  {player}
  <div class="body">
    <div class="top"><span class="kind k-{e(m['kind'])}">{e(m['kind'])}</span>
      {''.join(f'<span class="also">{e(x)}</span>' for x in m['also'])}
      <span class="score">{m['score']}/10</span></div>
    <h3>{e(m['hook'])}</h3>
    <p class="reason">{e(m['reason'])}</p>
    <blockquote>{e(m['quote'])}</blockquote>
    <details><summary>Transcript · {m['duration']:.0f} s</summary><p>{e(m['text'])}</p></details>
    <p class="cap">{e(m['caption'])}</p>
    <div class="meta"><code>{e(m['id'])}</code> · {e(str(m.get('teacher')))} · {e(m['source_name'])} @ {ts(m['s'], ms=False)}
      · {e(m['subject'])}{(' · ' + e(m['topic'])) if m['topic'] else ''}</div>
    {('<div class="flags">' + ' · '.join(e(f) for f in flags) + '</div>') if flags else ''}
  </div>
</article>""")
    srcs = "".join(
        f"<li><b>{html.escape(s['name'])}</b> · {html.escape(str(s['teacher']))} · "
        f"{ts(s['duration'] or 0, ms=False)} · speech {s['speech']} · {s['moments']} moments"
        f"{' · <i>stale</i>' if s['stale'] else ''}<br><span>{html.escape(' / '.join(s['notes']))}</span></li>"
        for s in index["sources"])
    counts = {k: sum(1 for m in index["moments"] if m["kind"] == k) for k in kinds}
    buttons = "".join(f'<button data-k="{k}">{k} <b>{counts[k]}</b></button>' for k in kinds)
    page = PAGE.replace("{{cards}}", "".join(cards) or "<p>No moments yet.</p>") \
        .replace("{{sources}}", srcs).replace("{{buttons}}", buttons) \
        .replace("{{total}}", str(len(index["moments"]))).replace("{{rejected}}", str(index["rejected_count"])) \
        .replace("{{updated}}", index["updated"])
    config.REVIEW_PAGE.write_text(page, encoding="utf-8")
    return config.REVIEW_PAGE


def rebuild() -> Path:
    p = build_page(build_index())
    log(f"review page: {p}")
    return p


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Moments · Fan-Page Factory</title>
<style>
:root{--bg:#0B0D11;--s:#14171D;--r:#1B1F27;--l:#262B35;--fg:#E9ECF2;--m:#969EAD;--f:#626A79;--a:#7C6CFF;--w:#E6A33C;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 Inter,-apple-system,system-ui,sans-serif}
.wrap{max-width:1240px;margin:0 auto;padding:28px 16px 80px}h1{margin:0 0 4px;font-size:26px}
.sub{color:var(--m);margin:0 0 18px}.bar{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:18px;align-items:center}
button{background:var(--s);color:var(--fg);border:1px solid var(--l);border-radius:999px;padding:6px 12px;cursor:pointer;font:inherit}
button.on{background:var(--a);border-color:var(--a)}button b{color:var(--m);font-weight:500}button.on b{color:#fff}
input{background:var(--s);color:var(--fg);border:1px solid var(--l);border-radius:8px;padding:6px 10px;font:inherit;width:70px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:14px}
.card{background:var(--s);border:1px solid var(--l);border-radius:14px;overflow:hidden;display:flex;flex-direction:column}
video{width:100%;aspect-ratio:16/9;background:#000;display:block}.noplay{padding:30px 14px;color:var(--m);background:#000;font-size:13px}
.body{padding:12px 14px;display:flex;flex-direction:column;gap:8px}.top{display:flex;gap:6px;align-items:center}
.kind,.also{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.05em;padding:2px 8px;border-radius:5px;background:var(--a);color:#fff}
.also{background:var(--r);color:var(--m)}.score{margin-left:auto;font-family:ui-monospace,Menlo,monospace;color:var(--m)}
h3{margin:0;font-size:17px}.reason{margin:0;color:var(--m)}blockquote{margin:0;padding-left:10px;border-left:2px solid var(--l)}
details{color:var(--m);font-size:13px}summary{cursor:pointer}.cap{margin:0;font-size:13px}.meta{font-size:12px;color:var(--f)}
.flags{font-size:12px;color:var(--w)}code{font-family:ui-monospace,Menlo,monospace;font-size:11px}
.srcs{margin:28px 0 0;color:var(--m);font-size:13px}.srcs li{margin-bottom:8px}.srcs span{color:var(--f)}
.k-motivation{background:#3FBF74}.k-funny{background:#E6A33C;color:#111}.k-savage{background:#E5484D}.k-relatable{background:#3E9BE6}.k-insight{background:#7C6CFF}
</style></head><body><div class="wrap">
<h1>Moments</h1><p class="sub">{{total}} picked · {{rejected}} rejected by the checks · updated {{updated}}. Play runs just the moment.</p>
<div class="bar"><button data-k="" class="on">all</button>{{buttons}}<span style="margin-left:8px;color:var(--m)">min score</span><input id="min" type="number" value="0" min="0" max="10"></div>
<div class="grid">{{cards}}</div>
<h2 style="margin-top:36px;font-size:18px">Sources</h2><ul class="srcs">{{sources}}</ul>
</div><script>
let kind="";const min=document.getElementById("min");
function apply(){document.querySelectorAll(".card").forEach(c=>{c.style.display=(!kind||c.dataset.kind===kind)&&(+c.dataset.score>=+min.value)?"":"none"})}
document.querySelectorAll("button[data-k]").forEach(b=>b.onclick=()=>{kind=b.dataset.k;document.querySelectorAll("button[data-k]").forEach(x=>x.classList.toggle("on",x===b));apply()});
min.oninput=apply;
document.querySelectorAll("video").forEach(v=>{const a=+v.dataset.a,b=+v.dataset.b;
v.addEventListener("play",()=>{if(v.currentTime<a-0.5||v.currentTime>=b-0.05)v.currentTime=a});
v.addEventListener("timeupdate",()=>{if(v.currentTime>=b){v.pause();v.currentTime=a}})});
</script></body></html>"""
