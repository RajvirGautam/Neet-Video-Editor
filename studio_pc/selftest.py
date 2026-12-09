"""python -m studio_pc.selftest — the whole studio PC service against a stand-in cloud (mockcloud.py).

Builds small videos in a temp folder and seeds the stand-in with 15 reels in every status (one with a YouTube
upload waiting, one the Mac pruned before the PC existed), then proves:
  * the mirror keeps every cloud video in the archive, verified, and a second pass changes nothing;
  * retention leaves exactly the latest 10 in the cloud, never a must-keep, and only with a verified copy;
    the cloud refuses a drop of a must-keep or of a copy with the wrong size;
  * the budget rule removes more of the others when the files are over budget (never a must-keep);
  * PYQ: a passing upload goes to To review with its report and is archived; a failing one shows failed
    with every gate and is kept as an attempt; a fixed video (replace) then passes;
  * "Bring it back" (the dashboard's request and the local server's button) puts the video back, and the
    next retention keeps it for a day;
  * the local server: the library, search, a reel page, seekable video (Range), downloads, no path tricks;
  * heartbeats; the service loop itself runs a restore and beats.
It takes 2-3 minutes (two PYQ videos go through the face gate).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, what: str, detail: str = "") -> bool:
    RESULTS.append((bool(ok), what))
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}" + (f"  [{detail}]" if detail and not ok else ""), flush=True)
    return bool(ok)


def clip(out: Path, seconds: float, seed: int) -> Path:
    """A small playable MP4 (360x640, sound) whose size differs per seed."""
    from gates import media
    ff, _ = media._tools()
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=360x640:r=30:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=f={200 + seed * 20}:d={seconds}", "-c:v", "libx264", "-preset", "ultrafast",
                    "-crf", str(30 + seed % 6), "-c:a", "aac", "-shortest", "-movflags", "+faststart", str(out)], check=True)
    return out


def get(url: str, headers: dict | None = None, method: str = "GET"):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    t0 = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="studio_pc_selftest_"))
    from .mockcloud import MockCloud
    cloud = MockCloud()
    base = cloud.start()
    settings = tmp / "settings.json"
    settings.write_text(json.dumps({"cloud_url": base, "pyq_token": "pyq-secret", "storage_token": "storage-secret",
                                    "storage_root": str(tmp / "ReelsStudio"), "cloud_keep_videos": 10,
                                    "cloud_budget_mb": 450, "server_host": "127.0.0.1", "server_port": 0,
                                    "auto_update": False, "mirror_every_s": 3}), encoding="utf-8")
    os.environ["STUDIO_PC_SETTINGS"] = str(settings)
    from . import archive as A
    from . import pyq as P
    from . import server as W
    from . import sync as S
    from .common import PcError, call

    try:
        # ── the cloud as the team left it ───────────────────────────────────
        print("seeding the stand-in cloud", flush=True)
        clips = tmp / "clips"
        clips.mkdir()
        plan = [("review", "fan_edit"), ("posted", "fan_edit"), ("posted", "mahol"), ("rejected", "fan_edit"),
                ("posted", "fan_edit"), ("approved", "fan_edit"), ("posted", "avatar"), ("failed", "fan_edit"),
                ("posted", "fan_edit"), ("changes", "fan_edit"), ("posted", "mahol"), ("posted", "fan_edit"),
                ("review", "avatar"), ("rejected", "mahol"), ("posted", "fan_edit")]
        ids = []
        for i, (status, kind) in enumerate(plan):
            rid = f"r{i:02d}-{kind.replace('_', '-')}"
            ids.append(rid)
            v = 2 if kind == "avatar" else 1765000000 + i
            vp = f"{rid}/v{v}/video.mp4" if kind == "avatar" else f"{rid}/{v}.mp4"
            tp = f"{rid}/v{v}/thumb.jpg" if kind == "avatar" else f"{rid}/{v}.jpg"
            f = clip(clips / f"{rid}.mp4", 2 + i * 0.1, i)
            cloud.files["reels"][vp] = f.read_bytes()
            cloud.files["reels"][tp] = b"\xff\xd8\xff thumb " + rid.encode()
            cloud.put_row({"id": rid, "kind": kind, "status": status, "title": f"Reel {i} — परीक्षण {kind}",
                           "subject": "Gaurav Sir" if i % 2 else "Kota night", "hashtags": ["neet", f"t{i}"],
                           "media": {"v": v, "video": vp, "thumb": tp, "bytes": f.stat().st_size}})
        cloud.uploads.append({"reel_id": ids[1], "status": "scheduled"})          # an old posted reel, still uploading
        cloud.put_row({"id": "old-pruned", "kind": "fan_edit", "status": "posted", "title": "Pruned by the Mac",
                       "media": {"removed": True, "was": {"v": 1}}})
        must = {ids[i] for i, (st, _) in enumerate(plan) if st in S.MUST_KEEP} | {ids[1]}

        # ── the mirror ──────────────────────────────────────────────────────
        print("the mirror", flush=True)
        m = S.mirror()
        check(m["kept"] == 15 and m["failed"] == 0, "mirror keeps every cloud video (15)", str(m))
        check(all(A.has_copy(r, (A.load(r) or {}).get("media", {}).get("v")) for r in ids), "every copy is verified")
        check((A.load("old-pruned") or {}).get("versions") == [], "a reel pruned before the PC has a record, no video")
        m2 = S.mirror()
        check(m2["kept"] == 0 and m2["rows"] == 0, "a second mirror changes nothing", str(m2))

        # ── retention ───────────────────────────────────────────────────────
        print("retention", flush=True)
        dry = S.retention(dry_run=True)
        n_drop = len(ids) - 10                              # 15 with a video, the latest 10 stay
        check(len(dry["dropped"]) == n_drop and not cloud.events, f"dry run names {n_drop} and touches nothing", str(dry))
        r = S.retention()
        live = cloud.live()
        check(len(live) == 10, "the cloud keeps exactly 10 videos", f"{len(live)}: {live}")
        check(must <= set(live), "every must-keep stays (review, changes, approved, upload waiting)",
              str(must - set(live)))
        dropped = set(r["dropped"])
        others = sorted((x for x in ids if x not in must), key=lambda x: cloud.reels[x]["created_at"])
        check(dropped == set(others[:n_drop]), "the oldest others went", f"{sorted(dropped)} vs {others[:n_drop]}")
        check(all(cloud.reels[x]["media"].get("removed") and cloud.reels[x]["media"].get("on_pc")
                  and not any(k.startswith(x + "/") for k in cloud.files["reels"]) for x in dropped),
              "dropped reels: files gone, row marked on the PC")
        check(all(A.has_copy(x, cloud.reels[x]["media"]["v"]) for x in dropped), "the PC still has every dropped video")
        try:
            call("storage", {"action": "drop", "id": ids[0], "v": cloud.reels[ids[0]]["media"]["v"], "have": {"video": 1}})
            check(False, "the cloud refuses to drop a reel in review")
        except PcError as e:
            check("409" in str(e), "the cloud refuses to drop a reel in review", str(e))
        keep_other = next(x for x in live if x not in must)
        try:
            call("storage", {"action": "drop", "id": keep_other, "v": cloud.reels[keep_other]["media"]["v"],
                             "have": {"video": 123}})
            check(False, "the cloud refuses a copy of the wrong size")
        except PcError as e:
            check("409" in str(e), "the cloud refuses a copy of the wrong size", str(e))
        S.mirror()
        r2 = S.retention()
        check(not r2["dropped"] and len(cloud.live()) == 10, "a second retention removes nothing more", str(r2))

        # the budget rule, on the planning function alone (bytes made up)
        now = dt.datetime.now(dt.timezone.utc)
        recs = [{"id": f"b{i}", "status": "posted" if i >= 3 else "review", "updated_at": f"2026-12-0{i + 1}",
                 "media": {"v": 1, "video": "x", "bytes": 100_000_000}} for i in range(8)]
        keep, drop, notes = S.plan(recs, set(), 10, 800_000_000, 450_000_000, now)
        check({x["id"] for x in drop} == {"b3", "b4", "b5", "b6"} and {"b0", "b1", "b2"} <= {x["id"] for x in keep},
              "over budget: the oldest others go too, never a must-keep", str([x["id"] for x in drop]))
        keep, drop, notes = S.plan(recs[:3], set(), 2, 900_000_000, 450_000_000, now)
        check(not drop and len(notes) == 2, "only must-keeps and over: nothing dropped, the team is told", str(notes))

        # ── PYQ ──────────────────────────────────────────────────────────────
        print("PYQ requests (building two videos and running the pyq gates: about a minute each)", flush=True)
        from gates import selftest as GS
        img = GS._images(tmp)
        good = GS.build(tmp / "pyq_good.mp4", tmp, [("move", 3), ("face", GS.RITESH, 13), ("still", img["page"], 8)],
                        total_lufs=-16, mute=[(16, 24)])
        # a part 2 of 2 with no answer page, and its index at the end (the worker moves it to the front)
        bad = GS.build(tmp / "pyq_bad.mp4", tmp, [("move", 3), ("face", GS.RITESH, 21)], total_lufs=-16, faststart=False)
        args_ok = {"question_id": "PHY-T1-01", "title": "तार में धारा", "subject": "Physics", "presenter": "ritesh",
                   "part": 1, "parts": 1, "yt_title": "", "caption": "", "hashtags": ["neet", "pyq"]}
        args_bad = {"question_id": "CHE-T2-05", "title": "अभिक्रिया की दर", "subject": "Chemistry", "presenter": "ritesh",
                    "part": 2, "parts": 2}
        cloud.page_pyq_request("new", args_ok, good.read_bytes(), who="Riya")
        cloud.page_pyq_request("new", args_bad, bad.read_bytes(), who="Aman")
        n = P.run_once()
        check(n == 2, "the PYQ PC took both requests", str(n))
        ok_reel = cloud.reels.get("pyq-phy-t1-01") or {}
        g = (ok_reel.get("extra") or {}).get("gates") or {}
        check(ok_reel.get("status") == "review" and g.get("ok") is True and ok_reel["media"].get("v") == 1,
              "a passing PYQ video is in To review, version 1, with its report",
              f"{ok_reel.get('status')} {g.get('summary')} {ok_reel.get('error', '')[:300]}")
        vb = cloud.files["reels"].get("pyq-phy-t1-01/v1/video.mp4", b"")
        import hashlib
        check(g.get("file", {}).get("bytes") == len(vb) and g.get("file", {}).get("sha256") == hashlib.sha256(vb).hexdigest(),
              "the report belongs to the exact bytes in the cloud")
        check(ok_reel.get("title") == "PHY-T1-01 — तार में धारा", "its title is <QUESTION ID> — <Hindi title>", ok_reel.get("title", ""))
        x = A.has_copy("pyq-phy-t1-01", 1)
        check(bool(x) and x.get("source") == "pyq" and (A.version_dir("pyq-phy-t1-01", 1) / "gates.json").exists(),
              "the archive keeps the passing file with its report")
        bad_reel = cloud.reels.get("pyq-che-t2-05-p2") or {}
        bg = (bad_reel.get("extra") or {}).get("gates") or {}
        failed = {x["name"] for x in bg.get("gates", []) if x["result"] == "fail"}
        check(bad_reel.get("status") == "failed" and "answer_page" in failed, "a part 2 of 2 with no answer page fails",
              f"{bad_reel.get('status')} {failed}")
        check("integrity" not in failed, "the worker moved the index to the front first (no integrity failure)", str(failed))
        check("answer page" in (bad_reel.get("error") or "").lower(), "the reel says what failed in plain words",
              bad_reel.get("error", "")[:200])
        jobs = {j["id"]: j for j in cloud.pyq_jobs}
        check(jobs[1]["status"] == "done" and jobs[2]["status"] == "failed" and jobs[2]["reel_id"] == "pyq-che-t2-05-p2",
              "the requests end done / failed with the reel", str([(j["status"], j.get("reel_id")) for j in jobs.values()]))
        check(not cloud.files["uploads"], "the uploads are deleted after checking (free plan)")
        check(len((A.load("pyq-che-t2-05-p2") or {}).get("attempts") or []) == 1, "the failed upload is kept as an attempt")
        fixed = GS.build(tmp / "pyq_fixed.mp4", tmp, [("move", 3), ("face", GS.RITESH, 13), ("still", img["page"], 8)],
                         total_lufs=-16, mute=[(16, 24)])
        cloud.page_pyq_request("replace", {}, fixed.read_bytes(), who="Aman", reel_id="pyq-che-t2-05-p2")
        P.run_once()
        bad_reel = cloud.reels.get("pyq-che-t2-05-p2") or {}
        check(bad_reel.get("status") == "review" and bad_reel["media"].get("v") == 1
              and (bad_reel.get("extra") or {}).get("pyq", {}).get("part") == 2,
              "a fixed video (replace) passes and keeps part 2 of 2", f"{bad_reel.get('status')} {bad_reel.get('error', '')[:200]}")
        check(bad_reel.get("title", "").endswith("(भाग 2/2)"), "a part's title says भाग 2/2", bad_reel.get("title", ""))

        # ── bring it back ─────────────────────────────────────────────────────
        print("bring it back", flush=True)
        back = sorted(dropped)[0]
        jid = cloud.page_restore(back, "Riya")
        S.run_restores()
        rm = cloud.reels[back]["media"]
        check(cloud.storage_jobs[jid - 1]["status"] == "done" and not rm.get("removed") and rm.get("restored_at")
              and cloud.files["reels"].get(rm.get("video") or "") == (A.version_dir(back, rm["v"]) / "video.mp4").read_bytes(),
              "the dashboard's request puts the same video back", str(cloud.storage_jobs[jid - 1]))
        jid2 = cloud.page_restore("old-pruned", "Riya")
        S.run_restores()
        j2 = cloud.storage_jobs[jid2 - 1]
        check(j2["status"] == "failed" and "doesn't have" in j2["error"], "a video the PC never had fails with a reason", str(j2))
        S.mirror()
        import datetime as _dt
        why = S.must_keep(A.load(back) or {}, set(), _dt.datetime.now(_dt.timezone.utc))
        check("brought back" in why, "a reel brought back is a must-keep for 24 hours", why)
        check(not S.must_keep(A.load(back) or {}, set(), _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=25)),
              "and no longer after a day")
        S.retention()
        check(back in cloud.live() and len(cloud.live()) <= 11, "the next retention keeps it",
              f"{back in cloud.live()} {len(cloud.live())}")

        # ── the local server ──────────────────────────────────────────────────
        print("the local server", flush=True)
        srv = W.serve(host="127.0.0.1", port=0)
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        st, _, body = get(url + "/")
        check(st == 200 and "परीक्षण" in body.decode() and body.decode().count('class="tile"') == 18,
              "the library lists every reel (18)", str(body.decode().count('class="tile"')))
        st, _, body = get(url + "/?q=" + urllib.request.quote("PHY-T1-01"))
        check(st == 200 and body.decode().count('class="tile"') == 1, "search finds a question ID")
        st, _, body = get(url + "/?where=pc")
        pc_only = body.decode().count('class="tile"')
        check(st == 200 and pc_only == len([r for r in A.records() if not r.get("cloud")]), "filter: only on this PC", str(pc_only))
        gone = sorted(dropped - {back})[0]
        st, _, body = get(url + f"/reel/{gone}")
        check(st == 200 and "Bring it back to the dashboard" in body.decode(), "a reel only on the PC offers Bring it back")
        st, _, body = get(url + "/reel/pyq-phy-t1-01")
        check(st == 200 and "passed" in body.decode() and "Ends on the answer page" in body.decode(),
              "a PYQ reel page shows its gates")
        vid = A.version_dir(gone, cloud.reels[gone]["media"]["v"]) / "video.mp4"
        data = vid.read_bytes()
        v = cloud.reels[gone]["media"]["v"]
        st, h, body = get(url + f"/file/{gone}/{v}/video.mp4", {"Range": "bytes=100-199"})
        check(st == 206 and body == data[100:200] and h.get("Content-Range") == f"bytes 100-199/{len(data)}",
              "video is seekable (Range 100-199)")
        st, h, body = get(url + f"/file/{gone}/{v}/video.mp4", {"Range": "bytes=-50"})
        check(st == 206 and body == data[-50:], "Range: the last 50 bytes")
        st, h, body = get(url + f"/file/{gone}/{v}/video.mp4?dl=1")
        check(st == 200 and body == data and "attachment" in h.get("Content-Disposition", ""), "download, whole file")
        st, h, _ = get(url + f"/file/{gone}/{v}/video.mp4", method="HEAD")
        check(st == 200 and int(h.get("Content-Length", 0)) == len(data), "HEAD gives the size")
        for bad_path in (f"/file/{gone}/..%2F..%2F_state.json/video.mp4", "/file/..%2F_state.json/1/video.mp4",
                         f"/file/{gone}/{v}/..%2Freel.json", f"/attempt/{gone}/..%2F..%2F/video.mp4"):
            st, _, body = get(url + bad_path)
            if not check(st in (400, 404) and b'"since"' not in body, f"no path tricks: {bad_path}", str(st)):
                break
        st, _, body = get(url + "/api/status")
        check(st == 200 and json.loads(body)["archive"]["reels"] == 18, "status JSON")
        st, _, body = get(url + f"/api/restore/{gone}", method="POST")
        check(st == 202 and not S.LOCAL_RESTORES.empty(), "the server's button queues a restore", body.decode()[:200])
        S.run_restores()
        check(gone in cloud.live(), "and the service brings it back")
        srv.shutdown()

        # ── heartbeats and the service loop ───────────────────────────────────
        print("heartbeats and the service loop", flush=True)
        from . import worker
        worker.storage_heartbeat()
        P.heartbeat()
        sw, pw = cloud.meta.get("storage_worker") or {}, cloud.meta.get("pyq_worker") or {}
        check(sw.get("archive", {}).get("reels") == 18 and sw.get("keep") == 10 and str(sw.get("url", "")).startswith("http"),
              "storage heartbeat: archive, keep, url", str(sw))
        check(pw.get("face") is True, "PYQ heartbeat: the face checker is there", str(pw))
        cloud.meta.clear()
        last = sorted(set(r["id"] for r in A.records() if not r.get("cloud") and A.versions(r)))[0]
        cloud.page_restore(last, "Riya")
        cloud.storage_jobs[-1]["status"] = "running"       # as if a restore was cut off: the service puts it back
        th = threading.Thread(target=worker.run, kwargs={"poll": 1.0}, daemon=True)
        th.start()
        for _ in range(60):
            if cloud.storage_jobs[-1]["status"] == "done" and cloud.meta.get("storage_worker"):
                break
            time.sleep(1)
        check(cloud.storage_jobs[-1]["status"] == "done", "the service loop resets, claims and runs a restore",
              str(cloud.storage_jobs[-1]))
        check(bool(cloud.meta.get("storage_worker")) and bool(cloud.meta.get("pyq_worker")), "the service loop beats")
        log = (tmp / "ReelsStudio" / "_logs" / "studio_pc.log").read_text(encoding="utf-8")
        check("Traceback" not in log and "Error:" not in log, "no crashes in the service log",
              next((ln for ln in log.splitlines() if "Error" in ln), ""))
        # ── before the storage function is deployed: a read-only mirror with the page's public key ──
        print("read-only mirror (public key only)", flush=True)
        ro = tmp / "settings_ro.json"
        ro.write_text(json.dumps({"cloud_url": base, "cloud_publishable_key": cloud.public_key,
                                  "storage_root": str(tmp / "ReadOnly"), "auto_update": False}), encoding="utf-8")
        os.environ["STUDIO_PC_SETTINGS"] = str(ro)
        from .common import can, can_read
        check(can_read() and not can("storage") and not can("pyq"), "public key: mirror on, removing and PYQ off")
        n_calls = len(cloud.calls)
        m = S.mirror()
        check(m["kept"] == len(cloud.live()) and len(A.records()) == len(cloud.reels),
              "it keeps every cloud video and every row", f"{m} live={len(cloud.live())} rows={len(cloud.reels)}")
        check(len(cloud.calls) == n_calls, "without touching the Edge Functions (nothing is removed)")
        check(S.mirror()["kept"] == 0, "a second pass changes nothing")
        os.environ["STUDIO_PC_SETTINGS"] = str(settings)
    finally:
        cloud.stop()
    bad_n = sum(1 for ok, _ in RESULTS if not ok)
    print(f"\n{len(RESULTS) - bad_n}/{len(RESULTS)} as expected · {time.time() - t0:.0f} s · work folder {tmp}")
    if not bad_n:
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if bad_n else 0


if __name__ == "__main__":
    sys.exit(main())
