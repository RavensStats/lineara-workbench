# Runes feasibility test: plan for the go/no-go

Question: can the Linear A sign-reading pipeline (detector + comparer) read runes from
photos well enough to be worth building the rune app on?

**Go** if, on a held-out third of 30-50 boxed photos, **both** hold:

| Metric | Definition | Threshold |
| --- | --- | --- |
| Detector recall | true boxes matched by a prediction at IoU >= 0.5 (one prediction per box, greedy by confidence, conf >= 0.25) / all true boxes | **>= 70%** |
| Comparer top-3 | true boxes whose sign is among the comparer's 3 best proposals for the crop of the *true* box / true boxes whose sign is in the inventory | **>= 60%** |

Anything else is **no-go** for the current pipeline (which does not mean no-go for runes: see
"What a no-go means" below). The thresholds are fixed here, before any photo is boxed.

The script is undecided, so the inventories cover Elder Futhark (24), Younger Futhark (16, long-branch
and short-twig forms) and a provisional medieval set (28). Run the test on whichever script the photos
hold; `photos.csv` has a `script_guess` column. If the runologist settles on one script before the test,
report that script's numbers as the headline and the rest as context.

## What is ready (this PR)

| Piece | Where | Notes |
| --- | --- | --- |
| Candidate photos | `research/runes/photos.csv` (+ `DATA_SOURCES.md`) | Openly licensed Commons files, with SHA-256 of each original. Pixels in `_infra/runes-data/photos/` (2048 px work copies), never in git. |
| Sign inventories | `backend/app/inventories/*.yaml` | IDs such as `ef_fehu`, `yf_ar`, `md_e` are the class names everywhere below. |
| Synthetic data | `research/runes/synth_runes.py` | Font-rendered runes, varied by `la.augment.vary`, as `clean`, `stone` and `stone_ink` crop datasets plus carved `panels` with YOLO boxes. |
| Photo preprocessing | `research/runes/preprocess.py` | CLAHE, Hessian ridge filter, hysteresis binarisation to "ink". |
| Evaluation | `research/runes/feasibility_eval.py` | `prepare` (split + datasets), `recall`, `comparer`. Pure parts are unit-tested in `fraction-solver/tests/test_runes_research.py`. |

## Step by step

Paths below assume the repo root as working directory and the venv from the main project.
`DATA` = `../runes-data` (that is `_infra/runes-data`).

### 0. Fetch the data (CPU, ~10 min, free)

```bash
python research/runes/harvest_commons.py download      # originals -> sha256 check -> 2048 px copies in DATA/photos
python research/runes/synth_runes.py                    # DATA/synth: crops (30 train + 6 val per rune and form) and 200 panels
```

The font: `DATA/fonts/NotoSansRunic-Regular.ttf` (see `DATA_SOURCES.md` for URL and SHA-256).
`download` refuses a file whose SHA-256 no longer matches `photos.csv` (the original was replaced on Commons).

### 1. Choose and box 30-50 photos (Andrew, by hand: ~2-4 h)

1. Set `SCRIPT=younger_futhark` in `.env` (or `elder_futhark` / `medieval_runes` for those
   stones; see `.env.example`), run the app (`docker compose up`, or backend + frontend as in
   the README) and sign in. The sign picker then offers that script's runes instead of Linear A.
2. **Import each photo as an object**: upload it on the *Analyse* page (`POST /analysis`; PNG or
   JPEG, <= 10 MB, <= 40 MP: the 2048 px work copies fit). **Keep the filename** (`r001.jpg` etc.):
   the export maps a copy back to its photo, and through `photos.csv`'s `object` column to its
   stone, by that name. Uploads are capped at 200 per user per day, enough for all 50.
3. Open the analysis's **corrected copy** in the box editor (`POST /box-sets` with the analysis).
   The Linear A reader will have proposed boxes: **delete all of them** (they are Linear A guesses).
4. **Draw one box per rune**, tight around the carved strokes (not the paint overrun), including
   damaged runes you can still identify. Word dividers, ornament and framing lines get no box.
   **Naming:** name each box in the editor's sign picker as you draw it: type the rune's name
   (`fe` finds `fé`), its transliteration (`f`) or paste its character (`ᚠ`); the picker shows
   each rune's glyph, name and transliteration and saves its inventory ID (`yf_fe`, ...). The
   editor refuses names outside the active script. Step 3 reads the names straight from the
   export. A box left unnamed still counts for detector recall and is left out of top-3; one
   stone in another script can be named afterwards with `--names` (step 3).
5. If two photos show the same stone, make sure `photos.csv` gives them the same `object`
   (the harvest fills it from the runic signum where Commons names one; fill in the rest by hand
   *before* exporting). Photos of one object always share a split.

Aim for at least 400 boxed runes in total, so the held-out third has >= 100 true boxes; with
100 boxes, a measured 70% has a 95% interval of roughly +-9 points, so a result between 61% and
79% is "borderline", and the plan says so in the decision record rather than rounding it.

### 2. Export the boxes (admin, 1 min)

An admin downloads `GET /admin/export/corrections.zip?everyone=true` (the *Export* button on the
admin page). The zip holds `images/copy-<id>.jpg`, YOLO `labels/`, `classes.txt` and
`corrections.json` with every box as pixel `xyxy`, its sign and where it came from.

### 3. Split by object and build the datasets (CPU, ~2 min)

```bash
python research/runes/feasibility_eval.py prepare --export corrections.zip --out runs/runes_feasibility
# prints {"boxes": ..., "named": ...}: boxes named in the editor, per split. To name or rename
# boxes outside the app, copy runs/runes_feasibility/boxes.csv, fill in `sign`, then
python research/runes/feasibility_eval.py prepare --export corrections.zip --out runs/runes_feasibility --names names.csv
```

* Split key: `object` from `photos.csv` (the photo's own ID when empty), then
  `la.signboxes.split_for(object, val_fraction=0, test_fraction=1/3)`: the same CRC32 bucket
  split the Linear A datasets use (`tablet_groups` keeps faces and joins together there; here the
  object column does that job). It depends only on the object names, so it is fixed before any
  result is seen. **Do not re-split after seeing results.** If the test split ends up outside
  25-40% of the boxes, box more photos rather than changing the split.
* Writes `runs/runes_feasibility/split.json` (which object went where, box counts),
  `detect/` (YOLO: images, one-class labels, `data.yaml` with `val: images/test`) and
  `crops/{raw,preproc}/{train,test}/<sign id>/*.png`: each true box cut by `la.augment.square_crop`
  from the photo's ink, either the raw grey threshold the reader uses today (`raw`) or
  `preprocess.ink_mask` (`preproc`).

### 4. Train the detector (GPU recommended)

Train on the train photos plus the synthetic panels. Make a combined list once:

```bash
# data.yaml for training: real train photos + synthetic panels; validation on synthetic val panels,
# so the test photos are never used for early stopping
cat > runs/runes_feasibility/detect/train.yaml <<EOF
path: .
train: [$(pwd)/runs/runes_feasibility/detect/images/train, $(realpath ../runes-data/synth/panels/images/train)]
val: $(realpath ../runes-data/synth/panels/images/val)
names: {0: sign}
EOF
python train.py detect --data runs/runes_feasibility/detect/train.yaml --epochs 100 --imgsz 1024 --batch 8 --name runes_feasibility
```

Cost: ~1,200 images at 1024 px, 100 epochs of YOLO26n: roughly 30-60 min on a free Colab/Kaggle
T4; many hours on this laptop's CPU (use `--imgsz 640 --epochs 50` there, and say so in the record).
**Nothing runs on paid compute.**

### 5. Detector recall (CPU is fine, ~2 min)

```bash
python research/runes/feasibility_eval.py recall --run runs/runes_feasibility \
    --weights runs/detect/runes_feasibility/weights/best.pt
```

Writes `recall.json` (overall and per photo).

### 6. Comparer top-3 (GPU optional)

```bash
python research/runes/feasibility_eval.py comparer --run runs/runes_feasibility --mode preproc
python research/runes/feasibility_eval.py comparer --run runs/runes_feasibility --mode raw
```

Trains `la.comparer` (ResNet-18, ArcFace, as for Linear A) on synthetic `clean` + `stone_ink` crops
plus the train photos' true-box crops, with font renders of every rune in the reference bank; then
asks it for the 3 best signs of each held-out true box. Writes `top3_<mode>.json`. 20 epochs on
~7,000 crops: ~5-10 min on a T4, ~1-2 h on CPU. The headline number is `preproc`; `raw` is the
"pipeline as it is" baseline, so the value of the preprocessing is measured, not assumed.

### 7. Record the decision

Fill in `research/feasibility.md` (template there): date, commit, photo count by script and
licence, split sizes, both metrics with their box counts and the verdict
(`feasibility_eval.verdict`: GO only if recall >= 0.70 **and** top-3 >= 0.60), what ran where
(GPU/CPU, minutes), and anything that broke the plan. Commit the JSON results (`split.json`,
`recall.json`, `top3_*.json`; small) with it, not the images.

## What a no-go means

The test checks *this pipeline*, trained on a bootstrap set. A no-go with recall high and top-3 low
points at the crop representation (try the `stone` RGB crops with a colour classifier); recall low
points at the detector data (more real boxes from the runologist's curated set). Either way the
runologist's data replaces the bootstrap, and the test is re-run unchanged.

## Known limits of the bootstrap

* Commons photos favour famous, painted, well-lit stones: easier than a typical field photo.
* `script_guess` is from the Commons category, not checked rune by rune.
* Synthetic carving is procedural, not modelled on measured relief.
* The medieval inventory is provisional (see `backend/app/inventories/medieval_runes.yaml`).
