# Data sources for the runes feasibility test

Nothing listed here is committed except this file, `photos.csv` and the inventories: images,
the font and generated data live in `_infra/runes-data/` (outside the repository), and each
external file is pinned by SHA-256 so a re-download can be checked.

## Photos: `photos.csv` (52 files, 50 objects)

All from **Wikimedia Commons**, found by walking these categories (and up to 45 of their
subcategories each; see `SEEDS` in `harvest_commons.py`): *Elder Futhark inscriptions*,
*Painted runestones*, *Runestones in Uppland*, *Runestones in Södermanland*, *Runestones in
Norway*, *Runestone images released by Nationalmuseet, Copenhagen*, *Jelling Runestones*,
*Medieval runic inscriptions (in Sweden)*. 607 files passed the licence and size filter; 164
(at most two per category) were looked at as contact sheets, and 53 with clearly visible runes
were picked by eye; one was then dropped because Commons gives no author for it.

**Licence rule.** A file is kept only if its Commons `extmetadata.LicenseShortName` is CC0,
CC BY or CC BY-SA (any version or port), read per file from the API
(`action=query&prop=imageinfo&iiprop=url|size|mime|extmetadata`). Public-domain tags,
GFDL-only, NC, ND and anything unclear are dropped, as is any file without an author or credit.
The `author`, `licence` and `licence_url` columns are what Commons states; reuse needs that
attribution, and CC BY-SA derivatives (e.g. crops published elsewhere) must stay CC BY-SA.

| Licence | Files |
| --- | --- |
| CC BY-SA (2.0, 2.0 de, 2.5, 3.0, 4.0) | 35 |
| CC BY (2.5, 3.0, 4.0) | 11 |
| CC0 | 6 |

| Script guess | Files | Notes |
| --- | --- | --- |
| Elder Futhark | 14 | 11 stones, the Vimose comb (bone), the Tjurkö bracteate (gold), the Bergakker drawing |
| Younger Futhark | 33 | Uppland and Södermanland stones, Jelling, Öland, Norway, Denmark |
| Medieval | 5 | grave slabs, the Burseryd font, a drawing |

| Surface | Files |
| --- | --- |
| Painted stone (incl. one painted slab) | 29 |
| Unpainted stone (incl. slabs and a font) | 18 |
| Drawings (`medium` = drawing) | 3 |
| Bone, metal | 1 each |

`script_guess` comes from the Commons category (corrected by hand once, r045 Stenstad), not
from reading the runes. `object` is the runic signum where the category or file names one
(e.g. `U 344`, `DR 360`), otherwise a short name; photos of one object share it, and the
feasibility split is made per object. The three Jelling photos (two of the originals, one of a
painted replica) share one object so the same inscription cannot sit on both sides of the split.

Several Swedish photos are **Swedish National Heritage Board (Riksantikvarieämbetet, RAÄ)**
Kulturmiljöbild images (file names ending `- KMB - <id>`), published by RAÄ under CC BY on
Commons. They were taken from Commons rather than from the Kringla / K-samsök API: Commons
already carries the per-file licence in a form the harvest checks, which Kringla would need a
second, differently shaped licence check for.

**Not found:** Bryggen rune-sticks with an open licence and a usable resolution. Commons
search for them returned nothing suitable; the runologist's curated set should cover wood.

**How to reproduce** (requests are sequential, 1.5 s apart, `maxlag` and `Retry-After`
honoured, User-Agent `runes-workbench-research/0.1 (https://github.com/RavensStats/runes-workbench)`):

```bash
python research/runes/harvest_commons.py pool        # -> _infra/runes-data/pool.json
python research/runes/harvest_commons.py sheets      # -> _infra/runes-data/sheets/*.jpg
python research/runes/harvest_commons.py download    # originals -> sha256 -> 2048 px JPEG work copies
```

`download` fetches each original once, records its SHA-256 and true size in `photos.csv`,
and keeps only a copy downscaled to at most 2048 px (`_infra/runes-data/photos/<id>.jpg`).
On a later run it refuses a file whose SHA-256 has changed. Needs `requests` (Apache-2.0),
which is in the backend environment; nothing in CI imports it.

## Font: Noto Sans Runic

| | |
| --- | --- |
| File | `_infra/runes-data/fonts/NotoSansRunic-Regular.ttf` (9,856 bytes) |
| SHA-256 | `c43f941ef6c8a4f8217e7ffb332fce74f760140a7fd5919f86347e5e2a10b5c9` |
| Source | https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansRunic/hinted/ttf/NotoSansRunic-Regular.ttf |
| Licence | SIL Open Font License 1.1, Copyright 2022 The Noto Project Authors (https://github.com/notofonts/runic) |
| Licence text | `_infra/runes-data/fonts/OFL.txt` from https://raw.githubusercontent.com/notofonts/runic/main/OFL.txt (SHA-256 `b0fbcb9eaf0f5f415358bfefa5999ee75e18cde4a275b78285b2140a9e381865`) |

The font covers every code point in the three inventories (checked by
`test_font_has_every_inventory_glyph` when the font is present). Rendered images of an OFL
font are not themselves under the OFL; the synthetic data carries a notice anyway.

## Stone textures

Procedural (multi-octave value noise, grain, crystals, lichen, raking-light relief) in
`synth_runes.py`; no third-party texture images are used.

## Sign inventories: `backend/app/inventories/*.yaml`

They live in the backend package so every app image ships them (the app reads them when
`SCRIPT` is a rune script); the research code reads the same files. The medieval file is
`medieval_runes.yaml` (the `SCRIPT` value); research code calls that script `medieval`.


Code points and names from the Unicode Standard's Runic block (U+16A0-U+16FF); rune names,
order and transliterations from Barnes, *Runes: A Handbook* (2012), Düwel, *Runenkunde*
(4th ed., 2008) and Spurkland, *Norwegian Runes and Runic Inscriptions* (2005); each file's
header gives the details. The medieval inventory is **provisional** until the runologist
confirms it.
