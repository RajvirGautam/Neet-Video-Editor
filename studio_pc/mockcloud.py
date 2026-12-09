"""A stand-in for the studio's cloud, for studio_pc.selftest: the Edge Functions `pyq` and `storage` (with their
guards, as in supabase/functions/*/index.ts and docs/STORAGE.md), signed upload/download addresses and the public
bucket. In memory, on 127.0.0.1. Never used against anything real.
"""
from __future__ import annotations

import datetime as dt
import itertools
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX = 50 * 1024 * 1024
BUDGET = 450 * 1_000_000
MUST = {"review", "changes", "approved", "planned", "rendering"}
OPEN_UPLOADS = {"queued", "uploading", "scheduled"}


class Fail(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.code = code


class MockCloud:
    def __init__(self, pyq_token: str = "pyq-secret", storage_token: str = "storage-secret"):
        self.tokens = {"pyq": pyq_token, "storage": storage_token}
        self.public_key = "sb_publishable_test"
        self.reels: dict[str, dict] = {}
        self.events: list[dict] = []
        self.pyq_jobs: list[dict] = []
        self.storage_jobs: list[dict] = []
        self.uploads: list[dict] = []                   # YouTube uploads: {reel_id, status}
        self.meta: dict[str, dict] = {}
        self.files: dict[str, dict[str, bytes]] = {"reels": {}, "uploads": {}}
        self.calls: list[tuple[str, str]] = []
        self.lock = threading.RLock()
        self._t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
        self._ids = itertools.count(1)
        self.srv: ThreadingHTTPServer | None = None
        self.base = ""

    # ── helpers ──────────────────────────────────────────────────────────────
    def tick(self) -> str:
        """A strictly increasing updated_at on the real clock (microseconds, like Postgres)."""
        self._t = max(dt.datetime.now(dt.timezone.utc), self._t + dt.timedelta(microseconds=1))
        return self._t.isoformat()

    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)

    def put_row(self, row: dict) -> dict:
        with self.lock:
            r = {"kind": "fan_edit", "subject": "", "status": "planned", "title": "", "caption": "", "hashtags": [],
                 "media": {}, "extra": {}, "duration": None, "loudness": None, "posted_url": "", "note": "",
                 "error": "", "created_at": self.tick(), **row}
            r["updated_at"] = self.tick()
            self.reels[r["id"]] = r
            return r

    def touch(self, rid: str, **fields) -> None:
        self.reels[rid].update(fields)
        self.reels[rid]["updated_at"] = self.tick()

    def event(self, rid: str, text: str, who: str = "", source: str = "pc") -> None:
        self.events.append({"reel_id": rid, "event": text, "who": who, "source": source})

    def bucket_bytes(self) -> int:
        return sum(len(b) for bk in self.files.values() for b in bk.values())

    def live(self) -> list[str]:
        """Reels with a video in the cloud."""
        return [r["id"] for r in self.reels.values()
                if r["media"].get("video") and not r["media"].get("removed") and r["media"]["video"] in self.files["reels"]]

    # ── the server ───────────────────────────────────────────────────────────
    def start(self) -> str:
        cloud = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, code, data=b"", ctype="application/json", length=None):
                body = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(length if length is not None else len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _file(self):
                u = urllib.parse.urlsplit(self.path)
                if u.path == "/rest/v1/reels":                # PostgREST, read with the page's public key
                    if self.headers.get("apikey") != cloud.public_key:
                        return self._reply(401, {"message": "Invalid API key"})
                    with cloud.lock:
                        return self._reply(200, cloud.rest_reels(urllib.parse.parse_qsl(u.query)))
                p = urllib.parse.unquote(u.path)
                for pre in ("/storage/v1/object/public/", "/signed/"):
                    if p.startswith(pre):
                        bucket, _, path = p[len(pre):].partition("/")
                        if pre == "/storage/v1/object/public/" and bucket != "reels":
                            return self._reply(400, {"error": "not public"})
                        with cloud.lock:
                            b = cloud.files.get(bucket, {}).get(path)
                        if b is None:
                            return self._reply(404, {"error": "Object not found"})
                        return self._reply(200, b, "application/octet-stream")
                self._reply(404, {"error": "no route"})

            do_GET = do_HEAD = _file

            def do_PUT(self):
                p = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
                if not p.startswith("/upload/"):
                    return self._reply(404, {"error": "no route"})
                bucket, _, path = p[len("/upload/"):].partition("/")
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX:
                    return self._reply(413, {"error": "too big"})
                data = self.rfile.read(n)
                with cloud.lock:
                    cloud.files.setdefault(bucket, {})[path] = data
                self._reply(200, {"Key": f"{bucket}/{path}"})

            def do_POST(self):
                p = urllib.parse.urlsplit(self.path).path
                fn = p.rsplit("/", 1)[-1]
                if not p.startswith("/functions/v1/") or fn not in cloud.tokens:
                    return self._reply(404, {"error": "no route"})
                try:
                    b = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                except ValueError:
                    return self._reply(400, {"error": "Send JSON."})
                try:
                    if b.get("token") != cloud.tokens[fn]:
                        raise Fail("That token isn't right.", 401)
                    with cloud.lock:
                        cloud.calls.append((fn, str(b.get("action"))))
                        out = getattr(cloud, f"{fn}_{b.get('action')}", None)
                        if out is None:
                            raise Fail("Unknown action.")
                        res = out(b)
                    self._reply(200, res)
                except Fail as e:
                    self._reply(e.code, {"error": str(e)})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        return self.base

    def stop(self) -> None:
        if self.srv:
            self.srv.shutdown()

    def _upload_url(self, bucket: str, path: str) -> str:
        return f"{self.base}/upload/{bucket}/{urllib.parse.quote(path)}?token=x"

    def _rm_prefix(self, bucket: str, prefix: str) -> int:
        gone = [k for k in self.files[bucket] if k.startswith(prefix)]
        n = sum(len(self.files[bucket][k]) for k in gone)
        for k in gone:
            del self.files[bucket][k]
        return n

    # ── pyq (supabase/functions/pyq) ─────────────────────────────────────────
    def pyq_reset(self, b):
        n = 0
        for j in self.pyq_jobs:
            if j["status"] == "running":
                j["status"], n = "queued", n + 1
        return {"requeued": n}

    def pyq_claim(self, b):
        j = next((j for j in self.pyq_jobs if j["status"] == "queued"), None)
        if not j:
            return {"job": None}
        j["status"] = "running"
        f = j["args"].get("file")
        if f and f not in self.files["uploads"]:
            j.update(status="failed", error="The uploaded video is gone; upload it again.")
            raise Fail("gone", 404)
        return {"job": dict(j), "file_url": f"{self.base}/signed/uploads/{urllib.parse.quote(f)}" if f else None}

    def pyq_job(self, b):
        j = next((j for j in self.pyq_jobs if j["id"] == int(b["id"])), None)
        if not j:
            raise Fail("No such request.", 404)
        if b["status"] not in ("running", "done", "failed"):
            raise Fail("Which status?")
        j.update(status=b["status"], error=b.get("error") or "", result=b.get("result") or "")
        if b.get("reel_id"):
            j["reel_id"] = b["reel_id"]
        if b["status"] != "running" and j["args"].get("file"):
            self.files["uploads"].pop(j["args"]["file"], None)
        return {"ok": True}

    def _pyq_cur(self, rid):
        cur = self.reels.get(rid)
        if cur and cur["kind"] != "pyq":
            raise Fail("That id belongs to a reel that isn't a PYQ video.", 409)
        return cur

    def pyq_reel(self, b):
        rid, f = b["id"], b.get("fields") or {}
        if not rid.startswith("pyq-"):
            raise Fail("bad id")
        cur = self._pyq_cur(rid)
        if f.get("status") not in (None, "planned", "failed"):
            raise Fail("The worker sets only planned or failed.")
        if cur and cur["status"] not in ("planned", "failed", "review", "changes"):
            raise Fail(f"It's in {cur['status']}; the PYQ PC doesn't take it back from there.", 409)
        if not cur:
            extra = {"pyq": f.get("pyq") or {}}
            if f.get("gates") is not None:
                extra["gates"] = f["gates"]
            self.put_row({"id": rid, "kind": "pyq", "subject": f.get("subject", ""), "status": f.get("status") or "planned",
                          "error": f.get("error", ""), "title": f.get("title", ""), "caption": f.get("caption", ""),
                          "hashtags": f.get("hashtags") or [], "extra": extra})
        else:
            upd = {}
            for k in ("status", "error", "subject"):
                if k in f:
                    upd[k] = f[k]
            for k in ("title", "caption"):
                if k in f and not str(cur.get(k) or "").strip():
                    upd[k] = f[k]
            if "hashtags" in f and not cur.get("hashtags"):
                upd["hashtags"] = f["hashtags"]
            extra = dict(cur.get("extra") or {})
            extra["pyq"] = {**(extra.get("pyq") or {}), **(f.get("pyq") or {})}
            if f.get("gates") is not None:
                extra["gates"] = f["gates"]
            upd["extra"] = extra
            self.touch(rid, **upd)
        if b.get("event"):
            self.event(rid, b["event"], b.get("who", ""), "kit")
        return {"ok": True}

    def pyq_start(self, b):
        rid, sizes = b["id"], b.get("sizes") or {}
        for k in ("video", "thumb"):
            if not (int(sizes.get(k) or 0) > 0):
                raise Fail(f"Missing the {k}'s size.")
            if int(sizes[k]) > MAX:
                raise Fail(f"The {k} is too big.")
        cur = self._pyq_cur(rid)
        if cur and cur["status"] in ("approved", "posted"):
            raise Fail("It's already passed for upload.", 409)
        v = int((cur or {}).get("media", {}).get("v") or 0) + 1
        return {"v": v, "uploads": {"video": self._upload_url("reels", f"{rid}/v{v}/video.mp4"),
                                    "thumb": self._upload_url("reels", f"{rid}/v{v}/thumb.jpg")}}

    def pyq_finish(self, b):
        rid, v = b["id"], int(b["v"])
        gates = (b.get("extra") or {}).get("gates") or {}
        if gates.get("ok") is not True:
            raise Fail("It hasn't passed its gates, so it can't go to To review.", 409)
        if gates.get("flow") and gates["flow"] != "pyq":
            raise Fail("not the pyq gates", 409)
        cur = self._pyq_cur(rid)
        if cur and int(cur.get("media", {}).get("v") or 0) >= v:
            raise Fail(f"Version {v} was already delivered; start again.", 409)
        paths = {"video": f"{rid}/v{v}/video.mp4", "thumb": f"{rid}/v{v}/thumb.jpg"}
        for k, p in paths.items():
            if p not in self.files["reels"]:
                raise Fail(f"The {k} didn't arrive; send it again.", 409)
        size = len(self.files["reels"][paths["video"]])
        if gates.get("file", {}).get("bytes") and gates["file"]["bytes"] != size:
            raise Fail("The gates measured another file.", 409)
        extra = {**((cur or {}).get("extra") or {}), "pyq": {**(((cur or {}).get("extra") or {}).get("pyq") or {}),
                 **((b.get("extra") or {}).get("pyq") or {}), "version": v, "stage": "delivered", "message": ""},
                 "gates": gates}
        row = {"id": rid, "kind": "pyq", "subject": b.get("subject", ""), "status": "review",
               "title": (cur or {}).get("title") or b.get("title", ""), "caption": (cur or {}).get("caption") or b.get("caption", ""),
               "hashtags": (cur or {}).get("hashtags") or b.get("hashtags") or [], "duration": b.get("duration"),
               "loudness": b.get("loudness"), "media": {"v": v, **paths, "bytes": size}, "extra": extra, "error": "", "note": ""}
        if cur:
            self.touch(rid, **row)
        else:
            self.put_row(row)
        self.event(rid, "checked by the PYQ PC: passed its gates", b.get("who", ""), "kit")
        for k in list(self.files["reels"]):
            if k.startswith(f"{rid}/") and not k.startswith(f"{rid}/v{v}/"):
                del self.files["reels"][k]
        return {"ok": True, "v": v}

    def pyq_usage(self, b):
        return {"bytes": self.bucket_bytes(), "budget": BUDGET, "buckets": {k: sum(map(len, v.values())) for k, v in self.files.items()}}

    def pyq_heartbeat(self, b):
        self.meta["pyq_worker"] = {k: b.get(k) for k in ("busy", "note", "disk_gb", "version", "face")}
        return {"ok": True}

    def pyq_status(self, b):
        rows = [r for r in self.reels.values() if r["kind"] == "pyq" and (not b.get("id") or r["id"] == b["id"])]
        return {"reels": [{"id": r["id"], "status": r["status"], "note": r["note"], "title": r["title"],
                           "posted_url": r["posted_url"], "updated_at": r["updated_at"], "kind": r["kind"],
                           "media": r["media"], "pyq": (r.get("extra") or {}).get("pyq") or {}} for r in rows]}

    # ── storage (supabase/functions/storage, docs/STORAGE.md) ────────────────
    def storage_changes(self, b):
        since = b.get("since") or ""
        rows = sorted((r for r in self.reels.values() if r["updated_at"] > since), key=lambda r: r["updated_at"])[:200]
        keys = ("id", "kind", "subject", "status", "title", "caption", "hashtags", "media", "extra", "duration",
                "loudness", "posted_url", "created_at", "updated_at")
        return {"reels": [json.loads(json.dumps({k: r.get(k) for k in keys})) for r in rows], "now": self.now().isoformat()}

    def storage_keep(self, b):
        return {"upload_reels": sorted({u["reel_id"] for u in self.uploads if u["status"] in OPEN_UPLOADS})}

    def storage_usage(self, b):
        return self.pyq_usage(b)

    def _why_keep(self, r) -> str:
        if r["status"] in MUST:
            return f"it's in {r['status']}"
        if r["id"] in set(self.storage_keep({})["upload_reels"]):
            return "an upload is waiting for it"
        back = r["media"].get("restored_at")
        if back and self.now() - dt.datetime.fromisoformat(back) < dt.timedelta(hours=24):
            return "it was brought back in the last day"
        return ""

    def storage_drop(self, b):
        r = self.reels.get(b.get("id"))
        if not r:
            raise Fail("No such reel.", 404)
        why = self._why_keep(r)
        if why:
            raise Fail(f"The cloud keeps it: {why}.", 409)
        m = r["media"]
        if m.get("removed"):
            raise Fail("It's already off the cloud.", 409)
        if str(b.get("v")) != str(m.get("v")):
            raise Fail("That isn't the version the cloud has.", 409)
        have = int((b.get("have") or {}).get("video") or 0)
        size = len(self.files["reels"].get(m.get("video") or "", b""))
        if not size or have != size:
            raise Fail(f"The PC's copy ({have} B) isn't the cloud's ({size} B).", 409)
        freed = self._rm_prefix("reels", f"{r['id']}/")
        was = {k: m.get(k) for k in ("video", "preview", "thumb", "bytes")}
        self.touch(r["id"], media={**m, "video": None, "preview": None, "thumb": None, "bytes": 0, "removed": True,
                                   "removed_at": self.now().isoformat(), "on_pc": True, "was": was})
        self.event(r["id"], "moved to the studio PC (kept there; the cloud keeps the latest 10)")
        return {"ok": True, "freed": freed}

    def storage_restore_start(self, b):
        r = self.reels.get(b.get("id"))
        if not r or not r["media"].get("removed"):
            raise Fail("Only a reel whose video is off the cloud can be brought back.", 409)
        sizes = b.get("sizes") or {}
        if not int(sizes.get("video") or 0) > 0:
            raise Fail("Missing the video's size.")
        n = 1
        while any(k.startswith(f"{r['id']}/back-{n}/") for k in self.files["reels"]):
            n += 1
        paths = {"video": f"{r['id']}/back-{n}/video.mp4"}
        if sizes.get("thumb"):
            paths["thumb"] = f"{r['id']}/back-{n}/thumb.jpg"
        for k in paths:
            if int(sizes[k]) > MAX:
                raise Fail(f"The {k} is too big.")
        return {"uploads": {k: self._upload_url("reels", p) for k, p in paths.items()}, "paths": paths}

    def storage_restore_finish(self, b):
        r = self.reels.get(b.get("id"))
        if not r or not r["media"].get("removed"):
            raise Fail("Not off the cloud.", 409)
        paths = b.get("paths") or {}
        for k, p in paths.items():
            if p not in self.files["reels"]:
                raise Fail(f"The {k} didn't arrive.", 409)
        rest = {k: v for k, v in r["media"].items() if k != "was"}
        m = {**rest, "video": paths["video"], "thumb": paths.get("thumb"), "preview": None,
             "bytes": sum(len(self.files["reels"][p]) for p in paths.values()), "removed": False,
             "restored_at": self.now().isoformat()}
        self.touch(r["id"], media=m)
        self.event(r["id"], "brought back to the dashboard from the studio PC", b.get("who", ""))
        return {"ok": True}

    def storage_reset(self, b):
        n = 0
        for j in self.storage_jobs:
            if j["status"] == "running":
                j["status"], n = "queued", n + 1
        return {"requeued": n}

    def storage_claim(self, b):
        j = next((j for j in self.storage_jobs if j["status"] == "queued"), None)
        if not j:
            return {"job": None}
        j["status"] = "running"
        return {"job": dict(j)}

    def storage_job(self, b):
        j = next((j for j in self.storage_jobs if j["id"] == int(b["id"])), None)
        if not j:
            raise Fail("No such request.", 404)
        j.update(status=b["status"], error=b.get("error") or "")
        return {"ok": True}

    def storage_heartbeat(self, b):
        self.meta["storage_worker"] = {k: b.get(k) for k in ("busy", "note", "disk_gb", "version", "url", "archive",
                                                              "keep", "budget_mb")}
        return {"ok": True}

    # ── the REST API (read-only, what the page's public key can read) ────────
    def rest_reels(self, q: list[tuple[str, str]]) -> list[dict]:
        rows = list(self.reels.values())
        limit = None
        for k, v in q:
            op, _, val = v.partition(".")
            if k in ("updated_at", "id"):
                rows = [r for r in rows if (r[k] > val if op == "gt" else r[k] == val if op == "eq" else True)]
            elif k == "limit":
                limit = int(v)
        rows.sort(key=lambda r: (r["updated_at"], r["id"]))
        keys = ("id", "kind", "subject", "status", "title", "caption", "hashtags", "media", "extra", "duration",
                "loudness", "posted_url", "created_at", "updated_at")
        return [json.loads(json.dumps({k: r.get(k) for k in keys})) for r in rows[:limit]]

    # ── what the page would do ───────────────────────────────────────────────
    def page_pyq_request(self, action: str, args: dict, file_bytes: bytes, who: str = "Tester", reel_id: str | None = None) -> int:
        with self.lock:
            name = f"pyq/{next(self._ids):04d}.mp4"
            self.files["uploads"][name] = file_bytes
            jid = len(self.pyq_jobs) + 1
            self.pyq_jobs.append({"id": jid, "action": action, "reel_id": reel_id, "args": {**args, "file": name},
                                  "who": who, "status": "queued", "error": "", "result": ""})
            return jid

    def page_restore(self, rid: str, who: str = "Tester") -> int:
        with self.lock:
            r = self.reels[rid]
            if not r["media"].get("removed"):
                raise Fail("guard: not removed")
            if any(j["reel_id"] == rid and j["status"] in ("queued", "running") for j in self.storage_jobs):
                raise Fail("guard: already asked")
            jid = len(self.storage_jobs) + 1
            self.storage_jobs.append({"id": jid, "reel_id": rid, "action": "restore", "who": who, "status": "queued", "error": ""})
            return jid
