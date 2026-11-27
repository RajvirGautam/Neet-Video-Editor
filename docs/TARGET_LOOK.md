# The target look and voice

On 27 Nov 2026 the user picked reference reels for what the pages should make. There are two
kinds:

1. **The fan edit of a moment:** "Kaddu Gang SUPREMACY". Most of this file describes it.
2. **The event-atmosphere reel ("mahol"):** "Event Night at KOTA" and "PW Aagaz Event Kota". See
   the section at the end.

More reference reels, from other brands, will follow. Their analysis goes into
`docs/VIBE_GUIDE.md`.

**The source:** a YouTube Short titled `Kaddu Gang SUPREMACY😈🔥 #pw #physicswallah #neet`, from
the channel *Competition Wallah*. It is 40.7 s long, 1080×1920 at 30 fps. The video is not in the
repo; download it again by its title if needed.

## The vibe (read this first)

- **It's a fan edit, not an educational clip.** Nobody watches it to learn vectors. The content
  is the teacher's reaction to a student who got an advanced question right. His reaction moves
  through:
  1. disbelief: "ye kon bacche hai bhai";
  2. playful suspicion: "tune cheating bilkul nahi kari hogi";
  3. respect: "ye advanced level ka sawal";
  4. a laugh.
- **The edit turns that reaction into a win for the in-group.** The students are the heroes.
- **The black-and-white skull ending with the bass drop is the meme "aura" punchline.** It says
  "they cooked". It isn't decoration.
- **The tone is playful, braggy and insider.** It assumes the viewer is in the fan community.
- **The finish is deliberately "edit page", not brand-polished:** sharpened, glowing text, loud.

## Titles: how they are written

The YouTube title has four parts:

| Part | Example | Pattern |
|---|---|---|
| Group or character | `Kaddu Gang` | Normal title case |
| Power word | `SUPREMACY` | ALL CAPS, a meme word |
| Emojis | `😈🔥` | Two, glued on with no space |
| Hashtags | `#pw #physicswallah #neet` | Three, lowercase |

- The on-screen title is the same phrase in all caps, with a ☠️ instead.
- **The title labels the moment; it doesn't describe it.** It names who won and declares
  dominance. It never says "teacher shocked by a student's answer".
- What "Kaddu Gang" refers to is still to be confirmed with the user: what the teacher calls the
  students, or the fan community's name. If each page has an in-group name like this, it belongs in
  that page's settings.

These are attempts at the voice for other kinds of moment. The user hasn't confirmed them:
- `Reels Wale Bacche EXPOSED💀🔥`
- `Sir Ka AURA😈🔥`
- `Ye Trick ILLEGAL Hai☠️🔥`

## Layout (pixels on the 1080×1920 canvas)

```
   0 ┌────────────────────┐  blurred, enlarged, slightly dimmed copy of the same video
 240 │   KADDU GANG       │  title: on screen from 0.3 s to the outro (fades 36.2–36.7 s)
 410 │   SUPREMACY ☠️     │
 460 ├────────────────────┤
     │   video card       │  1080×1000, cropped tight on the teacher; hard edges, no rounding
     │   face ≈42% down   │
1210 │ SETUP LINE (white) │  captions
1360 │ PUNCH LINE (blue)  │
1460 ├────────────────────┤
1920 └────────────────────┘  blurred copy
```

The board's on-screen toolbar is left visible; nobody hid it.

## Text

| | Style | Colour | Size |
|---|---|---|---|
| Title | 2 lines, all caps, heavy geometric sans (a close free match is Montserrat ExtraBold), plus a ☠️ emoji. Red neon glow and a dark shadow underneath. | Fill `#E60006`, glow `#720008` | Fills about 70% of the width |
| Caption line 1 (setup) | White, all caps, wide letter-spacing, soft white glow | `#FFFFFF` | About 62 px |
| Caption line 2 (punch) | Heavy *italic* (close free match: Montserrat Black Italic), all caps. Lighter at the top, with a blue glow and a dark shadow. | `#268BEF` → `#47A5FA`, glow `#163777` | About 95 px |

**How the captions behave:**
- **Roman-script Hinglish,** not Devanagari.
- **Split into setup and punch.** The setup line has 1–4 words and the punch line 1–3. Examples:
  - `TUNE CHEATING BILKUL / NAHI KARI HOGI`
  - `YE ADVANCED LEVEL / KA SAWAL`
  - `LEKIN MERE KO / REASON BATA DE`
  - `VECTOR / SUBSTRACTION`
- **Selective.** Only about 55% of the runtime has captions; only the punch phrases get them. There
  is speech with no caption at 9–10 s, 14–19.5 s and 22–24 s.
- **Words appear one at a time:**
  - white words grow in from small, tight lettering to full size and spacing;
  - blue words fade and glow in, about 0.1 s each.
- The whole phrase dims out when it ends.

Apple's emoji font can't be redistributed. Use Noto Color Emoji or Twemoji as images.

## Camera

- **A continuous slow zoom in and out, anchored on the face.** The face's height swings between
  about 220 px and 520 px (2.3×) in smooth cycles of about 6.5 s:
  - tight at 7, 14, 21, 27.5 and 33 s;
  - wide at 11, 17, 23.5 and 30 s.
- At every zoom level the face stays about 42% of the way down the card.
- **Hard punch-ins on emphasis** at 8.7 s (1.9×) and 32 s (1.4×), plus a zoom-out over the first
  second.

## Colour

- Punchy contrast, crushed blacks, and **heavy sharpening** (halos are visible around the hair and
  the T-shirt print). The board's colours are vivid.
- The outro keeps only about 11% of the colour: nearly black and white.

## Intro and outro

| Time | What happens |
|---|---|
| 0–0.27 s | Black fades up to white. |
| 0.27–0.5 s | White dissolves into the picture; the title is already on screen. |
| 35 s | The beat cuts out. A laugh, then the caption "SHANDAR / BAAT YAAR". |
| 36.2–36.7 s | The title fades out. |
| 37.0 s | The caption's letters scatter apart like particles. |
| 37.1 s | Diagonal whip blur. |
| 37.2 s | Black-and-white reaction shot. A skull sticker pops onto the chest. The bass drop hits. |
| 38.9 s | A second whip, into another reaction (hand on forehead, squinting), with the skull, camera shake and blur. |
| 40.3–40.55 s | Fade to black. |

## Audio

- **A beat of about 130 BPM runs under the voice from 0 to 35 s.** The beat interval measures
  exactly 0.46 s.
  - It stays at a constant level and doesn't dip when the teacher talks.
  - From 4.5 to 7.5 s the teacher is writing and the beat carries the reel alone.
- **About 2 s of silence before the drop.**
- **The outro is a heavy bass track of about 87 BPM,** roughly 20 dB louder in the low end.
- **The master is −4.5 LUFS with peaks at +2.2 dBTP: crushed and clipping. Don't copy that.**
  YouTube turns anything above about −14 LUFS down, so only the distortion would be left. Keep the
  pipeline's −14 target, perhaps a little hotter, and get the punch from compression.
- The drop track is probably a known phonk or meme song. Whatever we use has to pass the
  music-licence check.

## What the pipeline needs to produce this (status 27 Nov 2026)

| Element | Today | Needed |
|---|---|---|
| Card over a blurred copy of itself | ✅ The `card` layout | A card height and crop setting; face tracking and zoom *inside* the card |
| Breathing zoom and punch-ins | ⚠️ Template zooms scale the whole canvas | A zoom cycle anchored on the face; punch-ins on cue words |
| Title on screen all the way through | ⚠️ The hook shows for 0–3.2 s only, with a box | Persistence until the outro; glow and shadow text styles; emoji |
| Two-tier selective Roman captions | ❌ Every word, Devanagari, one line | Claude writes setup and punch phrases pinned to word timings; letter-spacing, italic, gradient and glow; per-word reveal and phrase fade |
| Colour | ⚠️ eq, LUT, vignette | Sharpening (`unsharp`/`cas`), black-crushing `curves`, desaturation for the outro |
| Intro flash | ❌ | Black → white → picture |
| Meme outro | ❌ | Black and white, sticker pop, letter scatter, whip (`dblur`), shake, fade, and picking a reaction clip |
| Beat bed, dropout, drop | ⚠️ One music track, dipped under the voice | A bed track with no dipping, planned silence, and a drop track on the outro cut |
| Fonts | Anton, Hind, Poppins | Montserrat ExtraBold and Black Italic (both OFL) |
| YouTube title | `{hook} #shorts` | `<Meme Phrase><POWER WORD><emojis> #pw #physicswallah #neet` |

---

# The second kind: event-atmosphere ("mahol") reels

Two reference reels from another brand (PW), about its own event in Kota. They show how reels
from a Kota event get cut. Our footage is from Arivihan's event.

| | Event Night at KOTA PhysicsWallah | PW Aagaz Event Kota 🔥 Online Famous Faculty Live 😱 Full Reality |
|---|---|---|
| Channel | Competition Wallah | Aleem Vlogs (a vlogger) |
| Length | 11.5 s, 1080×1920, 30 fps | 25.4 s, 1080×1920, 30 fps |
| Footage | **One continuous handheld phone shot from inside the crowd**, at night: coloured stage lights, fairy lights. A teacher dances among the students while phones film him. A whip pan (1.5–3.5 s) swings to the LED wall, which shows the Vidyapeeth "30% OFF" ad, then back. | **A phone montage of about 10 shots, mostly 1–4.5 s; the last is held 7 s.** In order: a person backstage talking to camera; a fan holding a pencil-sketch portrait of a teacher; a teacher in a red PW T-shirt and a Rajasthani turban (pagdi) with a garland; the same teacher high-fiving a long line of students over the barricade; the stage with board-result toppers; boys behind the barricade cheering and pointing; cake cutting on stage; garlanded toppers in the front row filming on their phones, with a huge crowd behind. |
| On-screen text | `Rupesh Sir with Students 🥹`, static for the whole reel. White bold sans with a thick red outline (Instagram's native text style), 2 lines, centred, y ≈ 230–400 | `Pw Aagaz kota Mahol 🔥🔥`, static for the whole reel. White semi-bold sans, no outline, small, one line, centred, y ≈ 1300–1360 |
| Captions, effects, grade | None. Raw phone footage. | None. Raw phone footage. Hard cuts only. |
| Audio | Continuous, reverberant music, apparently the venue's own sound rather than an added track (not confirmed by ear). −14.1 LUFS. | Changes at every cut: each clip's live sound (talk, crowd), possibly with music under it. −14.4 LUFS. |

## The vibe

- **FOMO and "you had to be there".** The point is the atmosphere, not anything anyone says.
- **The teacher is one of us:** dancing with students, high-fiving a queue, cutting a cake with
  toppers, being welcomed with a garland and a turban.
- **Wholesome or excited, not braggy:** 🥹 and 🔥, not ☠️.
- **Insider access:** backstage, front row, inside the crowd. Everything is filmed at eye level on
  a phone.
- **Nobody hid the branding** (LED-wall ad, the "CBSE Class 10th Board Result 2026" backdrop).

## Titles and labels

- **On-screen labels** say who and where, plus an emotion emoji:
  - `Rupesh Sir with Students 🥹`
  - `Pw Aagaz kota Mahol 🔥🔥`
  Casual capitalisation, as typed on a phone.
- **YouTube titles** name the event and the place (with the place sometimes in caps), then add a
  FOMO hook and emojis:
  - `Event Night at KOTA PhysicsWallah`
  - `PW Aagaz Event Kota 🔥 Online Famous Faculty Live 😱 Full Reality`

## What this means for the pipeline

- **These reels need no speech moment.** They are built entirely from the filler library:
  interactions, crowd, venue. The shot labels must catch these situations:
  - dancing;
  - high-fives and handshakes over the barricade;
  - garlanding and turban welcomes;
  - cake cutting;
  - fan art and gifts;
  - toppers being honoured;
  - the crowd behind the barricade;
  - phones up;
  - backstage talk to camera.
- **Phone footage filmed inside the crowd is the raw material.** Vertical clips need no crop. A
  single long handheld take (around 11 s) can be the whole reel.
- **Two new render modes:**
  - a montage of library clips, with a static label, the live sound or a music bed, and hard cuts
    of about 1–4 s, holding the last shot longer;
  - a single take with a static label.
- **The label style is Instagram-native:** white bold, optionally with a coloured outline. This is a
  much simpler text style than the fan edit's glow titles.
