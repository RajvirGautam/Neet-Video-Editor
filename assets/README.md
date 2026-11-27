# The editors' kit

Everything the templates build reels from. This folder is **tracked in git**, so every
machine that clones the repo has the same kit. A pre-commit hook blocks files over 95 MB
(GitHub's limit is 100 MB). Anything bigger goes in `assets/_local/`, which is git-ignored,
and has to be copied to each machine by hand.

## Where things go

The folder a file sits in is its category. Templates and pages pick by category, so adding
files to a folder adds variety without touching any template.

| Folder | What | Formats |
|---|---|---|
| `music/<mood>/` | Background tracks, e.g. `music/emotional/`, `music/hype/`, `music/funny/`, `music/chill/` | mp3, wav, m4a, aac, flac, ogg |
| `sfx/<type>/` | Sound effects, e.g. `sfx/whoosh/`, `sfx/pop/`, `sfx/ding/`, `sfx/boom/`, `sfx/laugh/` | wav, mp3, m4a |
| `overlays/<category>/` | Stickers and elements: still (PNG/WebP with transparency) or animated (MOV ProRes 4444 / WebM VP9 with alpha) | png, webp, gif, mov, webm |
| `backgrounds/` | Behind the video in "card" layouts | png, jpg, mp4 |
| `fonts/` | Fonts (`_default/` holds the bundled OFL fonts) | ttf, otf |
| `luts/` | Colour presets | .cube |
| `templates/` | The looks, one JSON file each (see `fanpages/templates.py`) | json |

Then run:

```
fp assets scan        # probes every file (length, alpha, loudness); writes assets/catalog.json
fp templates          # which templates are ready, and what each still needs from the kit
fp sample             # renders the best moment in every template, to compare looks
```

## Licences (the "Music cleared" check)

A reel with music only reaches review when the track is licensed for every platform the page
posts to. You can say this per file, with a sidecar `.json` next to it
(`music/hype/drive.mp3.json`):

```json
{"license": "Epidemic Sound", "cleared": ["instagram", "youtube"], "accounts": ["business", "creator"],
 "kinds": ["savage", "funny"], "start_at": 12.5, "gain_db": 0}
```

Or for many files at once, in `assets/licenses.json` (glob → fields):

```json
{"music/epidemic/**": {"license": "Epidemic Sound", "cleared": ["instagram", "youtube"]},
 "sfx/**": {"license": "own recordings", "cleared": ["instagram", "youtube"]}}
```

The optional fields:

| Field | What it does |
|---|---|
| `kinds` | Makes the track preferred for those kinds of moment. |
| `start_at` | Skips a slow intro (seconds into the track). |
| `gain_db` | Nudges a track that sits too loud or too quiet. |

Levels are otherwise automatic. Music is measured in LUFS, short SFX by their peak, and every
reel is normalised to −14 LUFS.
