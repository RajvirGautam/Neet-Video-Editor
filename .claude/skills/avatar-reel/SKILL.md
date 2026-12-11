---
name: avatar-reel
description: Make an Arivihan avatar reel with the avatar kit (avatar/): a teacher's HeyGen avatar speaks a script the team wrote, and the kit checks the take (face 0.90, green screen, script), plans and renders a NEETGPT-look marketing reel, and delivers it to the Reels Studio dashboard into To review. Use whenever someone wants an avatar reel or avatar video of a teacher (Gaurav Sir, …), has a HeyGen take or script for one, or asks about one's status or the changes asked on the dashboard.
---

# Making an avatar reel

**Normally nobody runs this by hand.** The team asks on the dashboard (Avatar studio → New avatar reel), and
the avatar PC's worker (`avatar/kit/worker.py`) runs these steps, calling Claude Code headless for the
judgment (`avatar/kit/editor.py`). Use this skill when a developer has to make or fix an avatar reel by hand,
for example when the worker reports a failure it can't get past.

Read `avatar/CLAUDE.md` first, then the brand pack's `CLAUDE.md`, `PRODUCTS.md` and `MOTION_GUIDE.md`
(`avatar/av doctor` shows where the brand kit is). The person is usually not technical: you run every
command, and you never ask them to edit a file. Commands below are `avatar/av`; on Windows they are
`avatar\av.cmd`.

## 0. The machine

`avatar/av doctor`. Fix whatever it marks FIX before anything else. `avatar/README.md` has the setup.

## 1. What the reel is

Ask only for what you don't have, all in one message:
- **The teacher.** They need a profile in `avatar/characters/` (Gaurav Sir and Prince Sir have one). No profile: see
  "Adding a teacher" in the README.
- **The format:** message, app, toppers, trick, news or other.
- **The approved script**, and who approved it.
- **What the reel is for:** the feature, the event, the message.
- **The call to action and any offer,** only as they give it. Never a price or a date you found
  yourself.

The script is theirs, word for word. If they ask you to write one, say the team writes and approves
scripts, and offer to check theirs against the brand rules (no made-up numbers, no refund, no "Beta",
warm not salesy).

```
avatar/av new <slug> --teacher <id> --format <format> --by "<their name>"
```
Use a short slug with dashes, e.g. `gaurav-short-notes-rule2`. Then:
- paste the script into `avatar/work/<slug>/script.txt` exactly as given;
- set `approved_by` in `meta.json`.

## 2. The HeyGen take

Tell them exactly what to make. Copy the settings from the teacher's profile (`heygen.settings`):
- their avatar;
- paste the script;
- background plain green;
- 9:16 portrait, 1080 × 1920;
- captions off.

Then wait for the MP4.

```
avatar/av take <slug> <path to the mp4>
```

It prints three checks:
- **Face, under 0.90:** the wrong avatar, or a HeyGen glitch. Show them the frame; never lower the
  mark.
- **Green screen under 85%:** a background that isn't plain green. Remake it in HeyGen.
- **Script match under 80%:** the take isn't the approved script (a wrong paste, a dropped paragraph).
  It lists the words it never heard.

## 3. The words on screen (meta.json)

Fill in `avatar/work/<slug>/meta.json`:
- **`title`**: the YouTube title, at most 100 characters. A short hook, then `#arivihan #neet …` if
  they like.
- **`caption`** and **`hashtags`**: the YouTube description and tags. Hinglish, warm, no made-up
  claims.
- **`on_screen_title`**: the hook at the top for the first seconds. At most about 6 words, no emoji.
  Put its key word or words in `title_hilite`; they show in brand teal.
- **`hilite`**: 3–6 words of the script that matter most. They turn teal in the captions and get a
  punch-in.
- **`cta`**: the end card's line, e.g. "Follow karo · NEETGPT app pe roz padho".
- **`offer`**: the yellow line, only facts they confirmed. Otherwise leave it empty.
- **`media`**: the cutaways, in the order they should appear, each tied to what he says at that
  moment:
  - an app feature → its recording or screen from `{pack}/03_Products/<product>/recordings|screens/`,
    as `kind` `app` or `screen` (these go in the phone frame);
  - brand scenes → `{pack}/05_Motion/*.mp4`, as `kind` `footage`;
  - the teacher at Kota → `avatar/av footage <teacher>` lists clips; use one as
    `{"drive": "<id>", "kind": "footage", "start": <s>}`;
  - a picture (topper card, photo) → `kind` `image`.

  Never the same clip twice. Never an invented app screen.

## 4. The plan

**The explainer look is the default** (`av plan`), and the rules the worker's editor follows hold by hand too: the
`RULES` text in `avatar/kit/editor.py`. In short:
- Hinglish on screen in Roman letters;
- the topic always visible (meta `topic`, then the chip);
- gentle push-ins on the lines that matter;
- internet pictures and clips only through `av media`, looked at and recorded;
- nothing covering anything (`av preview` prints what's left);
- soft transitions only.

The rest of this section is the classic look (`av plan --look classic`).


```
avatar/av plan <slug>
avatar/av words <slug>          # every word with its second
```

Read the draft against what he says. Then edit `avatar/work/<slug>/plan.json`:
- **beats:** each beat's `layout` is `full`, `card`, `cutaway` or `end`. Put each cutaway where he talks
  about that thing, starting on the word, not between sentences. Open on `full` (his face: the hook)
  and keep the end card last.
- **captions and punch-ins:** move a caption's key word with its `key` index. Add or remove `punch`
  times, at least 2.5 s apart.
- **music:** keep the drafted track or pick another from `{brand}/Music/` that fits the mood (calm for
  a message, lighter for an app feature). Never a released song.

## 5. Checkpoint: the frames (nothing renders before this)

```
avatar/av preview <slug>
```

Look at `avatar/work/<slug>/out/sheet.jpg` yourself first, against this list:
- every Kota cutaway's face is the person named;
- no caption sits on his face;
- the title and captions read clearly;
- the app screens fit their phone;
- nothing is cut off at the edges;
- the end card shows the right logo and line.

Fix the plan and preview again. Then show the person the sheet and the frames in `out/frames/`, and
wait for their go.

## 6. Render, check, deliver

```
avatar/av render <slug>        # a few minutes
avatar/av check <slug>
avatar/av deliver <slug>
```

- `check` must pass every line. Fix the cause and render again.
- A waiver (`--waive name="why"`) is only for a check the person looked at and accepted, never the
  face.
- `deliver` prints the reel's dashboard link: give it to them. It is now in To review.

## 7. After the review

```
avatar/av status <slug>
```

- **"changes":** it shows the team's note. Fix what it asks (the plan, meta.json, or a new HeyGen take
  for the words), then render, check and deliver again. It arrives as the next version of the same
  reel.
- **Title, caption or hashtags:** the team usually edits those on the dashboard itself. A new version
  keeps their edits.
- **"approved" or "posted":** done. To change it after that, ask them to move it back to review on the
  dashboard first.

Delete `avatar/work/<slug>/out/frames/` once a reel is posted, if the disk is tight.
