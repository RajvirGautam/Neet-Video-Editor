"""Who is who: faculty, mentors and toppers, with their names and reference photos.

`fp people` scans the official NEET kit (the `neet_assets` entry in `kits`, or `--kit`), merges
what it finds into config/people.json, and opens a local page to check and edit it. Edits save
straight back to config/people.json.

What the scan picks up:
- `02_People/<group>/<folder>/` with `names.csv` and `people.json`. The original photo and the
  kit portrait become reference photos.
- `NEET FACULTIES/*.png` cutouts, matched to a person by name.
- `AIR 1234/*.png` topper cards, with name, rank and year taken from the file name.

People already in config/people.json keep everything they have; new photos are added to them
and new people are appended.

Every photo is checked for exactly one clear face (YuNet), because these photos are what
recognises people in footage (docs/PC_PLAN.md, C7b). Photo paths are stored relative to the kit
folder.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config
from .util import StepError, log, read_json, write_json

OUT = config.CONFIG / "people.json"
WORK = config.DATA / "people"
ROLES = ("faculty", "mentor", "leadership", "topper", "guest", "other")


def kit_root(arg: str | None = None) -> Path:
    p = arg or (read_json(OUT, {}) or {}).get("kit_root") or (config.settings().get("kits") or {}).get("neet_assets")
    if not p:
        raise StepError("where is the NEET kit? Pass --kit, or set kits.neet_assets in config/settings.local.json")
    root = Path(p).expanduser()
    if not root.exists():
        raise StepError(f"the NEET kit folder {root} doesn't exist on this machine (--kit, or kits.neet_assets)")
    return root


# ── scanning the kit ─────────────────────────────────────────────────────────
class _Faces:
    def __init__(self):
        self.det = None
        try:
            import cv2
            from .steps.cut import yunet_path
            m = yunet_path()
            if m:
                self.cv2, self.model = cv2, str(m)
        except Exception as e:                              # face counts are a check, not a requirement
            log(f"people: no face detector ({e}); photos won't be checked for a clear face")

    def count(self, path: Path) -> int:
        if not getattr(self, "model", None):
            return -1
        im = self.cv2.imread(str(path))
        if im is None:
            return -1
        h, w = im.shape[:2]
        k = min(1.0, 1024 / max(h, w))
        im = self.cv2.resize(im, (int(w * k), int(h * k)))
        det = self.cv2.FaceDetectorYN.create(self.model, "", (im.shape[1], im.shape[0]), 0.7, 0.3, 50)
        _, f = det.detect(im)
        return 0 if f is None else len(f)


def _norm(s: str) -> list[str]:
    s = s.lower().replace("ma'am", "maam").replace("’", "'")
    s = re.sub(r"\b(new|sirr+|sir|maam|ma am)\b", " ", s)
    s = re.sub(r"(.)\1+", r"\1", s)                              # princee → prince
    return re.sub(r"[^a-z]+", " ", s).split()


def _person(pid, name, role, source, **kw) -> dict:
    return {"id": pid, "caption_name": name, "full_name": kw.get("full_name", ""), "subject": kw.get("subject", ""),
            "role": role, "title": kw.get("title", ""), "aliases": [], "fan_group": "", "face_match": True,
            "reviewed": False, "notes": "", "source": source, "flags": kw.get("flags", []), "photos": []}


def scan(root: Path) -> list[dict]:
    """People and photos found in the kit (not yet merged with config/people.json)."""
    faces = _Faces()
    photo = lambda p, kind: {"file": p.relative_to(root).as_posix(), "kind": kind, "faces": faces.count(p)}
    pr = root / "NEETGPT_Asset_Pack" / "NEETGPT_Asset_Pack" / "02_People"
    names = {}
    if (pr / "Faculty" / "names.csv").exists():
        names = {r["folder"]: r for r in csv.DictReader(open(pr / "Faculty" / "names.csv", encoding="utf-8"))}
    titles = {}
    pj = pr.parent / "05_Motion" / "templates" / "_source" / "people.json"
    if pj.exists():
        for folder, group, name, title in json.loads(pj.read_text(encoding="utf-8")):
            titles[folder] = (name, title)
    people = []
    for group, role in (("Faculty", "faculty"), ("Mentor", "mentor"), ("Leadership", "leadership")):
        for d in sorted((pr / group).iterdir()) if (pr / group).exists() else []:
            if not d.is_dir() or d.name.startswith("_"):
                continue
            row, t = names.get(d.name, {}), titles.get(d.name)
            subject = row.get("subject", "")
            subject = "" if "please fill" in subject else subject
            p = _person(d.name, row.get("name") or (t[0] if t else d.name.replace("_", " ").title()), role,
                        "names.csv" if row else ("people.json" if t else "folder name"),
                        subject=subject, title=t[1] if t else "")
            for pat, kind in (("*_original_photo.*", "original photo"), ("*_portrait_black.jpg", "kit portrait (AI re-shoot)")):
                hit = next(iter(sorted(d.glob(pat))), None)
                if hit:
                    p["photos"].append(photo(hit, kind))
            people.append(p)
    for f in sorted((root / "NEET FACULTIES").glob("*.png")) if (root / "NEET FACULTIES").exists() else []:
        w = _norm(f.stem)
        hit = next((p for p in people if w and w[0] in _norm(p["caption_name"] + " " + p["id"].replace("_", " "))), None)
        if hit:
            hit["photos"].append(photo(f, "NEET FACULTIES cutout"))
        else:
            p = _person("cutout_" + "_".join(w), f.stem.title(), "faculty", "file name", flags=["Name from the file name: check it"])
            p["photos"].append(photo(f, "NEET FACULTIES cutout"))
            people.append(p)
    for f in sorted((root / "AIR 1234").glob("*.png")) if (root / "AIR 1234").exists() else []:
        m = re.match(r"(.+?)\s+AIR\s*(\d+)(?:\s+(\d{4}))?$", f.stem.strip(), re.I)
        name = m.group(1).title() if m else f.stem.title()
        rank, year = (m.group(2), m.group(3) or "") if m else ("", "")
        hit = next((p for p in people if _norm(p["caption_name"])[:2] == _norm(name)[:2]), None)
        if hit:
            hit["photos"].append(photo(f, "AIR card"))
            continue
        p = _person("topper_" + "_".join(_norm(name)), name, "topper", "file name", full_name=name,
                    title=f"AIR {rank}" + (f" · NEET {year}" if year else ""),
                    flags=["Name from the file name: check the spelling"] + ([] if year else ["Year missing"]))
        p["photos"].append(photo(f, "AIR card"))
        people.append(p)
    return people


def merge(existing: list[dict], found: list[dict]) -> tuple[list[dict], int, int]:
    """Keep every edit in `existing`; add new photos to known people and append new people."""
    by_id = {p["id"]: p for p in existing}
    new_people = new_photos = 0
    for f in found:
        cur = by_id.get(f["id"])
        if not cur:
            existing.append(f)
            by_id[f["id"]] = f
            new_people += 1
            continue
        have = {x["file"] for x in cur.get("photos", [])}
        for ph in f["photos"]:
            if ph["file"] not in have:
                cur.setdefault("photos", []).append(ph)
                new_photos += 1
    return existing, new_people, new_photos


# ── the page ─────────────────────────────────────────────────────────────────
def _thumb(root: Path, rel: str) -> str:
    from PIL import Image
    key = hashlib.sha1(rel.encode()).hexdigest()[:12] + ".jpg"
    t = WORK / "thumbs" / key
    if not t.exists():
        t.parent.mkdir(parents=True, exist_ok=True)
        im = Image.open(root / rel)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (24, 30, 34))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        im = im.convert("RGB")
        im.thumbnail((520, 520))
        im.save(t, quality=85)
    return key


def save(people: list[dict], root: Path) -> None:
    clean = []
    for p in people:
        aliases = p.get("aliases", [])
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(",") if a.strip()]
        clean.append({
            "id": p["id"], "caption_name": p.get("caption_name", "").strip(), "full_name": p.get("full_name", "").strip(),
            "subject": p.get("subject", "").strip(), "role": p.get("role", ""), "title": p.get("title", "").strip(),
            "aliases": aliases, "fan_group": p.get("fan_group", "").strip(), "face_match": bool(p.get("face_match", True)),
            "reviewed": bool(p.get("reviewed", False)), "notes": p.get("notes", "").strip(),
            "photos": [{"file": x["file"], "kind": x["kind"], "faces": x["faces"]} for x in p.get("photos", [])]})
    write_json(OUT, {"_note": "Who is who in the footage: names for captions and titles, and reference photos for recognising "
                              "faculty, mentors and toppers. Photo paths are relative to kit_root (the 'NEET Assets' folder); "
                              "set kit_root per machine. Edit with `fp people`.",
                     "kit_root": str(root), "updated": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "people": clean})


def serve(kit: str | None = None, port: int = 8791, open_browser: bool = True) -> None:
    root = kit_root(kit)
    cur = (read_json(OUT, {}) or {}).get("people", [])
    people, n_people, n_photos = merge(cur, scan(root))
    log(f"people: {len(people)} people ({n_people} new, {n_photos} new photos) from {root}")
    if n_people or n_photos or not OUT.exists():
        save(people, root)
    for p in people:
        p.setdefault("flags", [])
        for x in p.get("photos", []):
            x["thumb"] = _thumb(root, x["file"]) if (root / x["file"]).exists() else ""

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                return self.send(200, PAGE.encode(), "text/html; charset=utf-8")
            if self.path == "/data":
                return self.send(200, json.dumps({"people": people}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            m = re.fullmatch(r"/thumbs/([0-9a-f]{12}\.jpg)", self.path)
            if m and (WORK / "thumbs" / m.group(1)).exists():
                return self.send(200, (WORK / "thumbs" / m.group(1)).read_bytes(), "image/jpeg")
            self.send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path != "/save":
                return self.send(404, b"not found", "text/plain")
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                assert isinstance(data.get("people"), list) and all(isinstance(p, dict) and p.get("id") for p in data["people"])
                people[:] = data["people"]
                save(people, root)
                self.send(200, json.dumps({"ok": True, "at": time.strftime("%H:%M:%S")}).encode(), "application/json")
            except Exception as e:
                self.send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{port}/"
    log(f"people page: {url}  (edits save to {OUT}; Ctrl+C to stop)")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Who's who · Fan-Page Factory</title><style>
:root{--bg:#071E23;--s:#0A2E35;--r:#0F3A43;--l:#1D4F59;--fg:#E9FBFC;--m:#9FC3C8;--f:#6E9399;--a:#26C6DA;--w:#F2B84B;--ok:#4BD18A;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 Inter,-apple-system,system-ui,sans-serif}
header{position:sticky;top:0;z-index:5;background:rgba(7,30,35,.96);backdrop-filter:blur(6px);border-bottom:1px solid var(--l);padding:14px 22px}
.hrow{display:flex;gap:12px;align-items:center;flex-wrap:wrap;max-width:1320px;margin:0 auto}
h1{font-size:19px;margin:0 14px 0 0}.sub{color:var(--m);max-width:1320px;margin:6px auto 0;font-size:13px}
.chip{background:var(--s);border:1px solid var(--l);color:var(--fg);border-radius:999px;padding:5px 12px;cursor:pointer;font:inherit;font-size:13px}
.chip.on{background:var(--a);border-color:var(--a);color:#062026;font-weight:600}.chip b{opacity:.7;font-weight:500;margin-left:3px}
#status{margin-left:auto;color:var(--m);font-size:13px}#status.ok{color:var(--ok)}#status.err{color:#FF7A7A}
main{max-width:1320px;margin:0 auto;padding:20px 22px 80px;display:grid;grid-template-columns:repeat(auto-fill,minmax(400px,1fr));gap:16px}
.card{background:var(--s);border:1px solid var(--l);border-radius:14px;padding:14px;display:flex;flex-direction:column;gap:10px}
.card.done{border-color:rgba(75,209,138,.55)}.photos{display:flex;gap:8px;overflow-x:auto;padding-bottom:2px}
.ph{flex:0 0 auto;width:112px;display:flex;flex-direction:column;gap:4px}.ph img{width:112px;height:140px;object-fit:cover;border-radius:9px;background:#000;display:block}
.ph .k{font-size:10.5px;color:var(--f);line-height:1.25}.face{font-size:10.5px;color:var(--ok)}.face.bad{color:var(--w)}
.ph select{font-size:11px;padding:2px 4px;border-radius:6px}
.top{display:flex;gap:8px;align-items:center}.role{font-size:10.5px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:2px 8px;border-radius:5px;background:var(--r);color:var(--a)}
.src{font-size:11px;color:var(--f)}.flags{display:flex;gap:6px;flex-wrap:wrap}.flag{font-size:11.5px;color:#1d1400;background:var(--w);border-radius:5px;padding:1px 7px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px 10px}label{display:flex;flex-direction:column;gap:3px;font-size:11.5px;color:var(--m)}
label.wide{grid-column:1/-1}input,select,textarea{font:inherit;font-size:13.5px;color:var(--fg);background:var(--bg);border:1px solid var(--l);border-radius:8px;padding:6px 8px;width:100%}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--a)}input.big{font-size:16px;font-weight:600}
.checks{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--fg)}.checks label{flex-direction:row;align-items:center;gap:6px;font-size:13px;color:var(--fg)}
.checks input{width:auto}.add{grid-column:1/-1;justify-self:start;background:transparent;border:1px dashed var(--l);color:var(--m);border-radius:12px;padding:12px 18px;cursor:pointer;font:inherit}
</style></head><body>
<header><div class="hrow"><h1>Who's who</h1><span id="chips"></span><span id="status">Loading…</span></div>
<div class="sub">Names come from the kit's <code>names.csv</code> and the file names. Fix anything wrong and fill the gaps: it saves by itself to <code>config/people.json</code>. Tick <b>Looks right</b> when a card is done. Each photo shows whether a clear face was found; those photos are what recognises the person in footage.</div></header>
<main id="list"></main>
<script>
const ROLES=["faculty","mentor","leadership","topper","guest","other"];let D=null,filter="all",timer=null;const st=document.getElementById("status");
const aliasText=p=>Array.isArray(p.aliases)?p.aliases.join(", "):(p.aliases||"");
function flagsOf(p){const f=[...(p.flags||[])].filter(x=>!(x.startsWith("Subject missing")&&p.subject)&&!(x.startsWith("Year missing")&&/20\d\d/.test(p.title||"")));
 if(!p.photos.length)f.push("No photo yet");return p.reviewed?[]:f}
function save(){clearTimeout(timer);st.textContent="Saving…";st.className="";timer=setTimeout(async()=>{
 try{const r=await(await fetch("/save",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(D)})).json();
 if(r.ok){st.textContent="Saved ✓ "+r.at;st.className="ok"}else{st.textContent="Not saved: "+r.error;st.className="err"}}
 catch(e){st.textContent="Not saved: the page's server stopped";st.className="err"}},500)}
function el(t,a={},...kids){const e=document.createElement(t);for(const[k,v]of Object.entries(a)){if(k==="class")e.className=v;else if(k in e)e[k]=v;else e.setAttribute(k,v)}
 for(const c of kids)if(c!=null)e.append(c);return e}
function field(p,key,label,opts={}){const inp=opts.area?el("textarea",{rows:2}):el("input",{type:"text"});inp.value=key==="aliases"?aliasText(p):(p[key]||"");if(opts.big)inp.className="big";
 if(opts.ph)inp.placeholder=opts.ph;inp.oninput=()=>{p[key]=key==="aliases"?inp.value.split(",").map(s=>s.trim()).filter(Boolean):inp.value;save();refreshFlags(p)};return el("label",{class:opts.wide?"wide":""},label,inp)}
function refreshFlags(p){const c=document.getElementById("flags-"+p.id);if(!c)return;c.replaceChildren(...flagsOf(p).map(f=>el("span",{class:"flag"},f)));chips()}
function card(p){
 const photos=el("div",{class:"photos"},...p.photos.map((x,i)=>{const mv=el("select",{title:"Move this photo"});
  mv.append(el("option",{value:""},"Move to…"));D.people.filter(q=>q!==p).forEach(q=>mv.append(el("option",{value:q.id},q.caption_name||q.id)));
  mv.append(el("option",{value:"__drop"},"Not this person (remove)"));
  mv.onchange=()=>{const v=mv.value;if(!v)return;const [ph]=p.photos.splice(i,1);if(v!=="__drop")D.people.find(q=>q.id===v).photos.push(ph);save();draw()};
  return el("div",{class:"ph"},x.thumb?el("img",{src:"/thumbs/"+x.thumb,alt:x.kind,title:x.file}):el("div",{},"photo missing on this machine"),el("span",{class:"k"},x.kind),
   el("span",{class:"face"+(x.faces===1?"":" bad")},x.faces===1?"✓ one clear face":(x.faces===0?"no face found":(x.faces<0?"not checked":x.faces+" faces"))),mv)}));
 const role=el("select");ROLES.forEach(r=>role.append(el("option",{value:r,selected:p.role===r},r)));role.onchange=()=>{p.role=role.value;save();draw()};
 const fm=el("input",{type:"checkbox",checked:p.face_match!==false});fm.onchange=()=>{p.face_match=fm.checked;save()};
 const rv=el("input",{type:"checkbox",checked:!!p.reviewed});rv.onchange=()=>{p.reviewed=rv.checked;save();draw()};
 return el("section",{class:"card"+(p.reviewed?" done":"")},
  el("div",{class:"top"},el("span",{class:"role"},p.role),el("span",{class:"src"},"name from "+(p.source||"config/people.json"))),
  photos,el("div",{class:"flags",id:"flags-"+p.id},...flagsOf(p).map(f=>el("span",{class:"flag"},f))),
  el("div",{class:"grid"},
   field(p,"caption_name","Name on screen (captions, titles)",{big:true,wide:true}),
   field(p,"full_name","Full name",{ph:"e.g. Poonam Lakhani"}),field(p,"subject","Subject",{ph:"Physics, Chemistry, Biology…"}),
   el("label",{},"Role",role),field(p,"title","Title / rank",{ph:"e.g. AIR 1 · NEET 2025"}),
   field(p,"aliases","Students also call them",{wide:true,ph:"comma-separated, e.g. SS Ma'am, Thakur Sir"}),
   field(p,"fan_group","Fan group name",{wide:true,ph:"what their students call themselves, if anything"}),
   field(p,"notes","Notes",{wide:true,area:true})),
  el("div",{class:"checks"},el("label",{},fm,"Recognise this person in the footage"),el("label",{},rv,"Looks right")))}
function chips(){const n=r=>D.people.filter(p=>r==="all"||(r==="todo"?flagsOf(p).length||!p.reviewed:p.role===r)).length;
 const roles=["all","todo",...ROLES.filter(r=>D.people.some(p=>p.role===r))];
 document.getElementById("chips").replaceChildren(...roles.map(r=>{const b=el("button",{class:"chip"+(filter===r?" on":"")},r==="todo"?"to check":r,el("b",{},String(n(r))));
  b.onclick=()=>{filter=r;draw()};return b}))}
function draw(){chips();const show=D.people.filter(p=>filter==="all"||(filter==="todo"?flagsOf(p).length||!p.reviewed:p.role===filter));
 const add=el("button",{class:"add"},"+ Add a person (photos can come later)");
 add.onclick=()=>{const id="person_"+Date.now();D.people.push({id,caption_name:"",full_name:"",subject:"",role:"faculty",title:"",aliases:[],fan_group:"",face_match:true,reviewed:false,notes:"",source:"you",flags:[],photos:[]});filter="all";save();draw();
  setTimeout(()=>{const c=document.querySelectorAll(".card");c[c.length-1].scrollIntoView({behavior:"smooth"});c[c.length-1].querySelector("input").focus()},50)};
 document.getElementById("list").replaceChildren(...show.map(card),add)}
fetch("/data").then(r=>r.json()).then(d=>{D=d;st.textContent=D.people.length+" people";draw()}).catch(()=>{st.textContent="Could not load";st.className="err"});
</script></body></html>"""
