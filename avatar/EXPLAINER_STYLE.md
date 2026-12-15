# The explainer look: what the avatar reels should reach (reference study, 11 Dec 2026)

The user's target for every avatar reel from now on (one goes out daily). It was measured off eight reels from
Ritesh Singh's Instagram page (Arivihan's founder; UP Board explainers, 1–2.5 min). The reference copies are for
analysis only. They are not in the repo and are never published. This file is the spec; `avatar/CLAUDE.md` and the
brand pack's hard rules still apply on top of it.

## What makes them good, in one paragraph

Each reel is one exam question explained as a story. The presenter (an AI avatar, cut out of green) never leaves
the screen. He stands in a **photoreal scene made for that exact sentence**: a steam train for the Kakori case, the
Kremlin in snow for the USSR, hot springs for *Thermus aquaticus*. **Every 3–5 s something new arrives**: a card,
a diagram step, a new background or a stamp. The words on screen are never the full script. They are the
**exam-answer keywords**, built up point by point into the final answer. The sound is only a clean, close voice
with the pauses cut tight. Nothing on screen is decoration; everything is a thing to remember.

## The structure (the same in all eight)

| # | Beat | Time | What is on screen |
|---|---|---|---|
| 1 | Hook | 0–3 s | Board crest + a pill "UP Board \| कक्षा 12" over a topic scene; avatar full size |
| 2 | Proof it's asked | 3–10 s | Torn question-paper cutouts with red year tags (2017, 2020, 2023 …) falling in; a frosted "2027 ?" card; a red stamp "5 नंबर पक्के ✓" |
| 3 | The question | 10–15 s | The paper zooms in; the question is highlighted yellow; a round badge "5 अंक" |
| 4 | Explain, point by point | most of it | A numbered chapter card per point ("① शीत युद्ध की समाप्ति", "3 · तीसरी विशेषता"), a scene or diagram per idea, and the keywords added under the point |
| 5 | The trap | anywhere | A red pill "⚠ यहीं गलती होती है", a ✗ answer card and then the ✓ one ("सिर्फ 9 अगस्त ✗" → "9 अगस्त 1925 ✓") |
| 6 | Recap | ~75% | "तीन बातें याद रखो": the points stacked again, one per beat |
| 7 | Full answer | ~85% | A ruled exam-answer page written in handwriting (a pen moves), then the whole page; "Screenshot लो!" |
| 8 | Call to action | last 10–15 s | Share / Follow / Comment "PDF" (checkboxes tick one by one) → "PDF सीधे DM में" → "Save करो" |

## The layout (1080 × 1920)

- **Avatar, full mode:** cut out with a soft edge, centred, waist up. The head is at about y 1050–1150 and the body
  runs off the bottom. It uses the lower 45%, so the top half is free for cards.
- **Avatar, picture-in-picture (PiP):** when a diagram, map or answer page needs the room, he moves into a frame at the
  bottom right. The frame is a rounded rectangle about 410 × 575 at x 590–1000, y 1276–1849, or a stadium/pill
  about 400 × 650. It has a 4–5 px border in the theme accent (gold `#E6B34B`, pink `#E0457B`, blue `#3B6FD8`) and a
  dark plain backdrop behind him. He goes back to full size when he talks to the viewer again. There is no hard cut;
  the avatar stays continuous for the whole reel.
- **Captions:** a top band, one line (two at most), about 54 px bold, white with a soft shadow. The middle of the line
  sits at about y 110 (full mode) or y 240 (light themes with a card below). The word being spoken gets a **rounded
  highlight box**: `#E6B34B` gold on dark themes, `#FCD140` yellow on light ones. The highlight moves word by word
  (karaoke). The script is spelled as typed: Hindi in Devanagari, English words in Latin.
- **Cards:** in the band at y 150–1000, never over the face. The kinds:
  - label tag (a small parchment or white tab);
  - chapter card (number badge + heading + sub-line);
  - definition card ("Meaning · **Thermostable** · = stays active even at high temperature · thermo = heat");
  - list card (items arrive one by one; the current one is lit and the rest are dimmed);
  - comparison (✓/✗ pairs, "A = B" value boxes);
  - stamp ("5 नंबर पक्के ✓", rotated −4°, red);
  - big number ("1981", "1964", in a heavy condensed font).
- **Diagrams:** drawn for the topic, built step by step in sync with the words. The references use a DNA ladder that
  splits, a thermometer that rises to 94–98 °C, a PCR cycle graph that counts copies, a Bohr atom, a row of shrinking
  ions, a meter whose needle moves, India/Europe maps with regions lighting up, and a mountain cross-section with a
  600 m line.
- **Chapter bar** (one reference): a thin top bar with the topic name, plus progress squares "■■□ 2/3" that fill as
  each point finishes.

## The look per topic (a theme per reel, not one fixed look)

| Topic | Background | Cards | Accent |
|---|---|---|---|
| Biology (PCR) | bright lab, grey/white | white, teal top border, Poppins | teal + yellow highlight |
| Biology (beverages) | warm brewery, dark brown | parchment tags | gold, deep purple headers |
| Chemistry (electrode) | cream "instrument panel" with screws, meters and knobs | skeuomorphic | per-factor knob colours |
| Chemistry (lanthanides) | dark, film-grain photo scenes | white boxes with a pink left bar | magenta `#E0457B` |
| Geography | cream with a faint topographic-line pattern | white paper with a thin border; maps | orange `#E8742B`, blue tag |
| Political science | dark, cinematic scenes | parchment/gold tags | gold `#E6B34B`, red stamp |
| History | warm sepia scenes | white cards with an orange underline | orange-red |
| Festival (Children's Day) | tricolour paper, bunting, chakra | tricolour-striped cards | saffron/green |

**Rule:** pick one theme per reel from the subject, keep it for the whole reel, and use one accent plus red for
stamps and warnings.

## Motion

- **Backgrounds:** a still photoreal image with a slow push-in (Ken Burns, about 4% over 5 s). Scenes change with a
  **0.4–0.6 s cross-dissolve**, sometimes through a soft blur. There are almost no hard cuts: scene detection found
  1–6 hard changes in 2 minutes.
- **Cards:** fade in, scale from 96% to 100% and lose a small blur, over **0.25–0.3 s**; they ease out the same way.
  Items in a list arrive one per spoken phrase.
- **Stamps and badges:** pop (scale 130% → 100% with a small overshoot) and rotate slightly.
- **Paper cutouts:** drop in with a slight rotation (±6°) and a shadow, stacking like real sheets.
- **Handwriting:** the answer page writes itself line by line with a pen icon following the text.
- **The avatar:** moves between full size and PiP with a 0.4 s scale/position ease and no cut. He gestures a lot;
  HeyGen's gesture takes matter.
- **The PiP frame** stays in place across scene changes, so the eye rests on him.

## Sound (measured)

- **Voice only.** In the pauses the level drops to −55 to −65 dB, so there is **no music bed and no SFX**. Loudness
  is ordinary for a voice reel (p90 about −12.5 dB RMS).
- **The pauses are cut tight** (0.2–0.4 s), so the pace never sags. The reels are 1–2.5 min with no dead air.
- Our version: the brand-kit music only as an optional bed, at least 24 dB under the voice. By default, follow the
  references and use none. At most a very soft UI tick when a stamp lands.

## How to explain any NEET topic this way (the method)

1. **One question per reel.** Pick the PYQ or concept. Open with why it matters: "NEET में बार-बार पूछा गया"
   (only with real years from the PYQ bank, never made up).
2. **Define it in one line**, on a definition card, with the word broken into parts if that helps (thermo = heat).
3. **Split it into 3–5 numbered points.** Each point gets:
   - a **real-life picture** that makes it obvious (a potter's wheel for contraction, a sieve for selectivity,
     a hot spring for thermostable);
   - **one diagram step**;
   - **2–6 keywords** on screen, not sentences.
4. **Name the trap:** the option or line students get wrong, as ✗ then ✓.
5. **Recap** the points as a stack.
6. **The answer:** for boards, the written answer page. For NEET (MCQ), the four options, the wrong ones crossed
   out one by one with the reason, then the right one stamped, plus a one-line memory trick.
7. **Call to action:** Share / Follow / Comment, ticked one by one.

Script language: simple Hinglish in Devanagari, the way the teacher talks ("तो चलो पहले समझते हैं कि…").
Use short sentences, one idea each, about 2.6 words a second. Every sentence must earn a visual.

## Where our kit stands (11 Dec 2026)

Built (`avatar/kit/explainer.py`, the default for `av plan`):
- themes per subject (`physics_night`, `chem_dark`, `bio_lab`);
- designed scenes with a slow push and a dissolve;
- the teacher eased between full size and the PiP frame;
- karaoke captions at the top;
- the cards: pill, tag, heading, definition, picture, stamp, numbered list, checklist and the end card's
  Follow/Save/Share;
- rise, pop and drop entries.

Every text is drawn by Chrome, so Hindi is shaped properly. The first reel in this look is `avatar-gaurav-1210`;
all of its gates passed.

Added the same day (the user's corrections for every reel from now on):
- **Hinglish on screen**, Poppins Bold: captions, cards, the topic and the CTA in Roman letters (`hinglish.py`).
  Captions are 54 px, one line each, split evenly (no lone word); the key words are drawn in the accent colour.
- **The viewer always knows the topic:** the hook heading names it, then a chip at the very top ("Physics · Newton's
  Third Law") stays from the hook's end to the end card.
- **A gentle push-in on him** on the lines that matter (`punch`), eased in over 0.5 s and out over 0.7 s, growing
  from the top of his head so it never reaches the cards above him.
- **Nothing covers anything.** `fit()` runs before every preview and render: it moves cards below the captions, up
  off him, stacks cards shown together, makes a picture smaller, or moves him into the PiP frame. What it can't fix
  is printed by `av preview` and fails `av check` (`layout`).
- **Soft transitions:** cubic ease in and out for his moves (0.6 s), 0.6 s scene dissolves, short card entries that
  stay in their own place, a fade with a slight shrink on the way out. `av check` (`smooth`) fails any frame-to-frame
  jump over 22 (a hard cut is 30-60; our moves measure about 13).
- **A different background per reel**, picked from the script: a palette (Physics: night blue, teal or indigo), two
  surfaces (blueprint, chalk, notebook, spotlight, dots, waves) and the topic's faint drawings (a bus and road for
  motion, a lens and rays, a circuit, waves, orbits, a thermometer, an atom, a cell, DNA, molecules), different from
  the last reel's (`work/_looks.json`). One palette per reel, always faint, so the look holds together.
- **Pictures and clips from the internet**, when the concept needs a real one: `av media` (Wikimedia Commons first),
  looked at, and recorded with what it shows; `av check` (`sources`) fails one without that. A `clip` card plays a
  video in a frame, and a scene can be a video.

Still to come:
- photoreal scene images per idea (they need an image generator: the user's decision);
- topic diagrams drawn step by step (the `html` card takes SVG);
- the question-paper, answer-page and handwriting templates.

## The warm, light look (the user's notes, 15 Dec 2026; first on `avatar-gaurav-1211` v2)

The user re-studied Ritesh Sir's Soviet Union reel and asked for this on every avatar reel. **The background is the
main tool**: it shows what he is saying, stays light and calm, and never distracts.
- **Theme `warm_light`:** sunlit walls (the team's `Desktop\FX\Backgrounds`) while he talks, real scenes for what
  the script names (a bus in traffic, brake lights, the inside of a bus, Newton's Principia), cream keyword tags.
- **Scenes come from the internet, never HeyGen:** `av find <slug> "<one word>"` (Mixkit and Coverr clips; `--pictures`
  for Commons and Openverse), LOOK at the sheet, then `av media … --vertical --focus <0..1>` so the subject stays in
  the 9:16 crop. Pinterest is for ideas only: its pins carry no licence, so nothing is downloaded from it.
- **A scene or picture per sentence, something new every 3–5 s**, but nothing loud. Two ways to show a picture:
  full-bleed behind him (a busy photo gets `"soft": 0.4–0.6`), or the user's screenshot style: a `picture`/`clip`
  card with `"frame": "glass"` above him at full size.
- **Big cards soften the scene behind them** (blur and a little darker, eased over 0.5 s), so the card leads.
- **Where nothing needs showing, he is the focus:** full size on the calm wall, with a smooth push-in (`punch`).
- **Captions: Helvetica Bold** in a soft dark pill (taken from the machine's fonts, else Arial Bold; never copied
  into the repo). **Key words: Poppins Bold, tracking −20**, in the accent colour; the spoken word turns accent.
- **Points** (`kind: point`, `n`, `text`, `sub`, `size`): the references' numbered keyword tags.
- **Diagrams build step by step:** an `html` card with `states: [{at, html}]` (the brake diagram: moving → STOP →
  feet stop → body leans).
- **Flares between big scene changes:** `flares: [{at, file, strength, gain_db}]`, the team's light-leak clips
  (`Desktop\FX\Transitions\Filmburns\Flare (n).mp4`, copied into `assets/fx/`), blended "screen" over everything
  but the words, with their own soft whoosh in the mix. Three or four in a reel at most.
- **Nothing overlaps anything** (unchanged: `fit()` and `av check`).

The user's second round of notes (15 Dec 2026, after seeing v2):
- **A strong hook, in motion.** The first 3 s show the opening line *happening*, as a moving clip that matches the
  script (a bus driving when he says "chalti hui bus"), never a still photo. If no clip fills the 9:16 crop, show
  the clip in a glass `clip` card above him instead of a weak crop.
- **Bold titles:** the hook heading carries a hard drop shadow under a soft one (built into `.head`), bigger and
  heavier, so it reads on any background.
- **A different background in every reel.** Never reuse one reel's walls and scenes as a template: choose them from
  each script (its places, objects and mood), and vary the walls from `Desktop\FX\Backgrounds` from reel to reel.
- **Blur busy scenes:** photos and clips behind him get `"soft"` (0.6–0.85) so they set the place without pulling
  the eye; clips that are the point of the moment (the hook) stay sharp.

The hook, as the references do it (studied 15 Dec 2026 on three riteshh_sir reels: Dgi-ET8BdUK, Dgli4IMJpGx,
DgoHqwuylhp). The draft builds this; the editor picks the scene:
- **0 to ~2.5 s: the topic's world, sharp and full screen**, him full size standing in it, a slow push-in. No title
  yet: only the audience badge (`pill` "NEET 2027 | Physics"). The scene alone says what this is about (a beaker,
  a mountain village, the Kremlin; for us a moving bus on an Indian road).
- **At ~2.5 s the focus pulls off** (`"focus_at": t` on the scene: sharp before, `soft` after, eased over 0.6 s)
  **and he steps back** (avatar mode `small`: the same framing at 74 %, lower, the screen above him free).
- **Then the title lands** above him (`heading`, bold with its drop shadow), then the topic chip and captions.
- **Proof, when it is true:** the references show a clipped exam paper with a red year stamp ("2023"). Only with a
  real PYQ (year and question); never a made-up paper.
- **No dead air:** `av take` cuts the silence before his first word and after his last (`kit/trim.py`: keeps
  0.15 s before and 0.4 s after, never cuts into a word, moves every time in words.json and plan.json with it);
  `av trim <slug>` does it to a reel that is already planned. Check the first caption words after it.

## What it needed at the start

What the kit does today: it keys the HeyGen take, draws captions with highlighted words, adds Kota-footage cutaways,
renders in the NEETGPT look, and runs the gates. To reach the references, it needs:

| Need | Plan |
|---|---|
| A photoreal scene per idea | AI images made per reel (HeyGen's or Adobe's image generator, already connected) and saved with the reel. The prompt names the scene, the light and the mood, with **no people's faces of real persons**. |
| Cards and diagrams built per topic | Draw them as HTML/CSS (the HyperFrames route) per theme, render them as transparent overlays, and composite them under the captions. |
| The avatar moving between full size and PiP | `render.py`: a per-beat `avatar: full\|pip` in `plan.json`, eased. |
| Karaoke word highlight | The caption renderer already has the word clock; it needs the moving rounded box. |
| Paper, stamp and handwriting templates | Reusable templates in the brand theme. |
| Themes | One file per theme (palette, card style, fonts, background treatment). |

## Rules that still hold (the references break some of them, and we must not)

- **No made-up proof.** The references end on an Instagram-like UI with "12K" likes, "860" comments and invented
  commenters ("rajvir_12: PDF"). The brand pack forbids made-up numbers and social proof, so our call to action uses
  only clean Share/Follow/Comment buttons, with no counts and no fake comments.
- **No emoji on screen.** The references use 📚 and ✓; ✓ and ✗ drawn as shapes are fine, emoji are not.
- **Year tags only from real PYQ data.** Never invent "asked in 2023, 2025".
- **The AI label** still goes on every upload.
- **The script:** `avatar/CLAUDE.md` says the team writes every script. The user now wants Claude to explain any
  NEET topic. Until the user changes that rule, Claude drafts and the team approves the script before the HeyGen
  take.
