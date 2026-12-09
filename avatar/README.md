# The avatar kit: reels where a teacher's AI avatar speaks

A teacher's HeyGen avatar says a script the team wrote. This kit turns that HeyGen video into a finished
marketing reel in the NEETGPT look:
- the teacher cut out over the brand's dark-teal background;
- the app's real screens in a phone;
- Kota footage and brand scenes as cutaways;
- captions with one teal word;
- the NEETGPT Batch logo at the end.

It checks the reel, then sends it to the Reels Studio dashboard, into **To review**. From there it is
passed and uploaded like every other reel.

You don't need to know how it works. Open Claude Code **in this repo's main folder** and say what you
want, for example:

> "I want a Gaurav Sir avatar reel about short notes. Here's the approved script."

Claude follows the `avatar-reel` skill. It tells you when to make the HeyGen video, shows you a sheet of
frames to approve, and sends the reel to the dashboard.

## How a reel is made

1. **You write the script** and someone approves it. The kit never writes or changes the script.
2. **You make the take in HeyGen.** Use the teacher's avatar, paste the script, and set:
   - background: plain green;
   - size: 9:16 portrait, 1080 × 1920;
   - captions: off.

   Then download the MP4.
3. **Claude checks the take:**
   - the face must be the teacher's at 0.90 or better;
   - the green screen must be clean;
   - the take must say the approved script.

   If a check fails, it stops and tells you why.
4. **Claude plans the edit and shows you the frames.** You say what to change, or "go".
5. **Claude renders the reel, checks it again, and delivers it** to the dashboard.
6. **On the dashboard** the team watches it, then passes it or asks for changes. A note comes back to
   Claude (`av status`), which fixes the reel and sends version 2.

## Setup, once per computer

You need git access to this repo, about 5 GB free, and Claude Code.

**Mac**
```bash
git clone https://github.com/RajvirGautam/Neet-Video-Editor.git && cd Neet-Video-Editor
git checkout pc-kota-plan
./setup.sh                                       # Python, ffmpeg, whisper.cpp and its model (~550 MB)
.venv/bin/pip install -r avatar/requirements.txt # the face check (torch, about 1 GB)
```

**Windows**
1. Clone the repo, then check out the `pc-kota-plan` branch.
2. Double-click `setup.bat`.
3. In PowerShell, run `.venv\Scripts\pip install -r avatar\requirements.txt`.
4. Use `avatar\av.cmd` wherever this page says `avatar/av`.

**Then, on either:**
1. **The brand kit.** Download the **NEET Assets** folder from the team Drive. Put it at
   `avatar/brand/`, or anywhere you like and name that place as `brand_dir` below. It holds:
   - the NEETGPT asset pack: logos, the phone frame, app screens and recordings, fonts, and its own
     rules in `NEETGPT_Asset_Pack/CLAUDE.md`;
   - the licensed music and the sound effects.
2. **Your settings.** Create `avatar/settings.local.json`. It is never committed. Ask whoever runs the
   studio for the contents: they run `scripts/cloud.sh kit-settings`, which prints them.
   ```json
   {
    "studio_url": "https://….supabase.co/functions/v1/avatar",
    "delivery_token": "…",
    "your_name": "Vedansh",
    "brand_dir": "C:/Users/you/Downloads/NEET Assets"
   }
   ```
   The delivery token can only add avatar reels to the dashboard, nothing else. Still, keep it to
   yourself: don't paste it in chats or commit it.
3. Run `avatar/av doctor` and fix any line marked FIX.

**Two optional settings:**
- `"face_python"` points the face check at another Python that has torch, instead of installing it in
  this repo's environment.
- `"whisper_python"` uses a Python with `openai-whisper` when whisper.cpp isn't installed.

## Commands (Claude runs these; listed for reference)

| Command | What it does |
|---|---|
| `avatar/av doctor` | is this computer ready? |
| `avatar/av new <name> --teacher gaurav --format message` | starts a reel in `avatar/work/<name>/` |
| `avatar/av take <name> <heygen.mp4>` | takes the HeyGen video in: face, green screen and script checks |
| `avatar/av words <name>` | every word of the script with the second he says it |
| `avatar/av plan <name>` | drafts the edit (`plan.json`) |
| `avatar/av preview <name>` | the review frames and `out/sheet.jpg` |
| `avatar/av render <name>` | the finished reel in `out/` |
| `avatar/av check <name>` | the final checks |
| `avatar/av deliver <name>` | sends it to the dashboard, into To review |
| `avatar/av status [<name>]` | what the dashboard says (passed, changes asked and the note) |
| `avatar/av footage gaurav` | Kota clips of the teacher, for cutaways |

Formats: `message` (Sir ka message), `app` (an app feature), `toppers`, `trick` (a physics trick or a
NEET trap), `news`, `other`.

## Adding a teacher

A teacher can be used once two things exist: their HeyGen avatar, and a profile in
`avatar/characters/<id>.json` with a face reference. Gaurav Sir's is the example.
1. Get a green-screen video of the teacher: the recording their HeyGen avatar was made from is best.
2. Ask Claude to set up that teacher's face check "like Gaurav Sir's". It:
   - picks the cleanest frontal frame as the reference;
   - calibrates the 0.90 pass mark against other faculty;
   - writes the profile.

**Ritu Ma'am:** the brand pack says her consent for public use of her AI voice and avatar is still
pending. Ask Anant before making her an avatar reel.
