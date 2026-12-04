# Presentation deck

`deck.html` is the whole talk in one file: page, animation code and data. It needs
no server. A copy is published with the writeup at
[zyang310.github.io/SysTFT/slides.html](https://zyang310.github.io/SysTFT/slides.html).

## Present it

Open `deck.html` in Chrome, Edge, Firefox or Safari. Keys:

| Key | Action |
| --- | --- |
| → / Space / PageDown / click | next step; during an animation, finish it |
| ← / PageUp | previous step |
| 1–4 | jump to a section |
| N | speaker notes |
| S | playback speed 1× / 2× / 0.5× |
| R | replay the current step |
| F | fullscreen |

Adding `#b=8` to the address opens a specific step (numbered from 0). The talk is
15 steps in four sections, timed for about 8 minutes (1 / 3 / 3 / 1).

Fonts load from Google Fonts; offline the page falls back to system fonts.

## Edit it

All text lives in `deck.template.html`, in the `BEATS` array: one entry per click
with `headline`, `caption` (HTML) and `notes` (speaker notes). Numbers in captions
come from the data, so they stay in step with the results. Then rebuild:

```bash
python presentation/build_deck.py
```

This writes `presentation/deck.html` and `docs/slides.html`.

Pictures live in `images/models`, `images/champions` and `images/items`. A file is
found by its name in lowercase with dashes and no apostrophes
(`guinsoos-rageblade.png`), and the build puts it inside the deck, so the slides
work offline. A name with no picture falls back to a plain circle or letters.
Champion and item icons are Riot Games art from CommunityDragon.

## Refresh the data

Only needed if the results change. The board replay comes from the trace of
held-out game 100005 under the full sheet, rounds 3-7 to 4-5:

```bash
python scripts/export_deck_data.py
python presentation/build_deck.py
```
