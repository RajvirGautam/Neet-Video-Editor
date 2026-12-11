# Avatar reels: a teacher's AI avatar speaks

A teacher's HeyGen avatar says a script the team wrote. This kit turns that HeyGen video into a finished
marketing reel in the NEETGPT look:
- the teacher cut out over the brand's dark-teal background;
- the app's real screens in a phone;
- brand scenes and Kota footage as cutaways;
- captions with one teal word;
- the NEETGPT Batch logo at the end.

**The team only uses the Reels Studio dashboard** (https://arivihan-reels-studio-cn9.pages.dev). The work
happens on the **avatar PC**: a Windows PC where this kit runs all the time. It calls Claude Code by
itself for the decisions that need judgment. Nobody on the team opens VS Code or Claude Code.

## How a reel is made (the team)

1. **Write the script** and get it approved. The kit never writes or changes the script.
2. **Make the take in HeyGen.** Use the teacher's avatar and their cloned voice, paste the script, and
   set:
   - background: plain green;
   - size: 9:16 portrait, 1080 × 1920;
   - captions: off.

   Then download the MP4.
3. **On the dashboard, click Avatar studio → New avatar reel** and fill it in:
   - the teacher, the format, the approved script and who approved it, and what the reel is for;
   - the HeyGen video, uploaded there (50 MB or less), or put in the avatar PC's **avatar\inbox** folder
     with its file name given in the form.
4. **The avatar PC checks the take:**
   - the face must be the teacher's at 0.90 or better;
   - the green screen must be clean;
   - the take must say the approved script.

   If a check fails, the reel says why and asks for a new take.
5. **The avatar PC plans the edit and posts the frames on the reel's page.** Press **Go** or write a
   change.
6. **After Go, it renders, checks and delivers the reel into To review.** From there it works like every
   reel: pass it, then upload it. YouTube gets the "altered or synthetic content" label automatically.
7. **"Ask for changes" after review works too.** The avatar PC applies the note and posts new frames for
   a Go. A change to the words needs a newly approved script and a new HeyGen take; the reel asks for
   both.

The dashboard shows **Avatar PC on/off**. When it's off, requests wait until it's back.

## Setting up the avatar PC (once, Windows)

You need git access to this repo, about 10 GB free, and to stay signed in to Windows: the worker runs in
your session.

1. **Install** Git for Windows, Python 3.12 and Claude Code (the Windows installer), then sign in to
   Claude Code once: open PowerShell, run `claude`, follow the sign-in, and quit. The worker uses that
   sign-in to call Claude Code by itself.
2. **Get the code.** Clone this repo and check out the `pc-kota-plan` branch. Double-click `setup.bat`:
   it installs Python packages, ffmpeg, whisper.cpp and its model, about 550 MB. Then double-click
   `setup-face.bat` (the face check, about 1 GB). It puts torch and facenet-pytorch in their own
   environment, `.venv-face`; never install `avatar\requirements.txt` into `.venv` (it pins numpy and
   Pillow to old versions and breaks the rest).
3. **The brand kit.** Copy the **NEET Assets** folder from the team Drive to `avatar\brand\`. It holds
   the logos, phone frame, app screens and recordings, fonts, licensed music and sound effects, and its
   own rules in `NEETGPT_Asset_Pack\CLAUDE.md`.
4. **The settings.** On the studio Mac, run `scripts/cloud.sh kit-settings`. It prints the settings,
   including the delivery token. Save them on the avatar PC as `avatar\settings.local.json`, and set
   `your_name` to "Avatar PC". The token can only add avatar reels to the dashboard, nothing else. Still,
   keep it off chats and out of git.
5. **Check it.** In PowerShell, in the repo: `.venv\Scripts\python -m avatar.kit doctor`, then
   `.venv\Scripts\python -m gates doctor` (can this PC run every gate a reel must pass, docs/GATES.md).
   Fix any line marked FIX.
6. **Start the worker for good.** Double-click `avatar\windows\install-worker.bat`. It starts now and at
   every login, in a minimised window, and keeps the PC from sleeping while it runs.
   - Its log is `avatar\work\_worker.log`.
   - To stop it starting at login, run `avatar\windows\uninstall-worker.bat`.

**Updates come from the studio Mac.** Nobody needs to touch the avatar PC after setup.
- Code pushed to `pc-kota-plan` is pulled by the worker by itself, within about 10 minutes of it being
  idle. It then restarts on the new code and reinstalls Python packages if a requirements file changed
  (`avatar/requirements.txt` into `.venv-face`). It also restarts when another worker on the PC pulled first.
  The clone's GitHub sign-in (Git Credential Manager) must stay saved.
- The dashboard, the functions and the database are updated from the Mac with `scripts/cloud.sh release`.
- If someone edits tracked files on the PC, it stops taking updates and says so on the dashboard.

## Settings (`avatar\settings.local.json`, never committed)

| Key | What |
|---|---|
| `studio_url`, `delivery_token` | where to deliver, and the token (from `scripts/cloud.sh kit-settings`) |
| `your_name` | shown on the dashboard as who made the reel ("Avatar PC") |
| `brand_dir` | where the NEET Assets folder is, if not `avatar\brand\` |
| `claude_cmd` | the Claude Code command, if `claude` isn't found on PATH |
| `no_claude` | `true` to plan with the kit's own rules only (a written change can't be applied then) |
| `auto_update` | `false` to stop the worker pulling pushed code by itself |
| `face_python`, `whisper_python` | a different Python for the face check or speech-to-text (only on a machine missing them) |

## Commands (for whoever maintains the PC; the team never needs them)

`.venv\Scripts\python -m avatar.kit <command>` on Windows, `avatar/av <command>` on a Mac:

| Command | What it does |
|---|---|
| `doctor` | is this computer ready? |
| `worker` | the always-on worker (`install-worker.bat` runs it) |
| `new / take / words / plan / preview / render / check / deliver / status / footage` | the steps by hand, for a fix: see `avatar/CLAUDE.md` |

## Adding a teacher

A teacher can be used once two things exist: their HeyGen avatar, and a profile in
`avatar/characters/<id>.json` with a face reference. Gaurav Sir's (from his source recording) and Prince Sir's (from his first HeyGen take, 10 Dec 2026) are the examples. Get a green-screen video
of the teacher, ideally the recording their HeyGen avatar was made from. Then ask Claude Code, on a
developer machine, to set up that teacher's face check "like Gaurav Sir's": it picks the reference frame,
calibrates the 0.90 pass mark against other faculty, and writes the profile.

**Ritu Ma'am:** the brand pack says her consent for public use of her AI voice and avatar is still
pending. Ask Anant before making her an avatar reel.
