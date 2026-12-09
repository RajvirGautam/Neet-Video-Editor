"""The studio PC: one service on the office's Windows PC (docs/STORAGE.md, docs/GATES.md).

  * PYQ checking: takes the PYQ videos the team uploads on the dashboard, runs the pyq gates on them and puts
    each one into To review, or marks it failed with every gate's result (pyq.py).
  * The archive: every video of every reel, kept on this PC (D:\\ReelsStudio), mirrored from the cloud every
    2 minutes; the cloud keeps only the latest 10 videos, so Supabase's free plan stays under 450 MB (sync.py).
  * The local server: http://<this PC>:8770 on the office network, to browse, watch and download every video
    and bring an old one back to the dashboard (server.py).

Run: `python -m studio_pc run` (studio_pc\\windows\\install-worker.bat starts it at every login).
"""
