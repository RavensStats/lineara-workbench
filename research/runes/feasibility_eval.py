"""The runes go/no-go: detector recall and comparer top-3 on a held-out third of boxed photos.

Steps (see FEASIBILITY_PLAN.md for the whole procedure):

    # 1. split the boxed photos by object and write detector and crop datasets
    python research/runes/feasibility_eval.py prepare --export corrections.zip --out RUN
    # 2. train the detector (GPU): python train.py detect --data RUN/detect/data.yaml ...
    # 3. detector recall on the held-out photos
    python research/runes/feasibility_eval.py recall --run RUN --weights runs/detect/<name>/weights/best.pt
    # 4. train the comparer on synthetic + train-photo crops, then top-3 on held-out true boxes
    python research/runes/feasibility_eval.py comparer --run RUN --synth SYNTH_DIR

`--export` is the admin export `GET /admin/export/corrections.zip?everyone=true`
(images/, labels/, corrections.json). Each box's rune comes from the export's `sign`,
as named in the box editor with SCRIPT=younger_futhark (or another rune script) set;
`--names` overrides it for boxes named outside the app. Each copy is mapped to its photo by the
uploaded filename (`r001.jpg` -> `r001` in photos.csv) and to its *object* by
photos.csv's `object` column, so two photos of one stone never straddle the
split. The split is `la.signboxes.split_for(object, 0, TEST_FRACTION)`: fixed by
a hash, decided before any result is seen.

Metrics, both on held-out (test) photos only:
* detector recall = true boxes matched by a prediction at IoU >= 0.5 (one
  prediction per true box, greedy by confidence) / all true boxes;
* comparer top-3 = true boxes whose sign is among the comparer's 3 best
  proposals for the box's crop / true boxes with a sign in the inventory.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import zipfile
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (ROOT, ROOT / "fraction-solver"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from la import augment
from la.signboxes import split_for

from research.runes import preprocess, synth_runes

TEST_FRACTION = 1 / 3
IOU_MATCH = 0.5
RECALL_GO = 0.70
TOP3_GO = 0.60


# ----------------------------------------------------------------------------- pure helpers


def iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def matched(
    truths: list[Sequence[float]],
    preds: list[tuple[Sequence[float], float]],
    thr: float = IOU_MATCH,
) -> int:
    """True boxes matched one-to-one by predictions (box, confidence), greedy by confidence."""
    free = set(range(len(truths)))
    hits = 0
    for box, _ in sorted(preds, key=lambda p: -p[1]):
        best, best_iou = None, thr
        for t in free:
            v = iou(truths[t], box)
            if v >= best_iou:
                best, best_iou = t, v
        if best is not None:
            free.discard(best)
            hits += 1
    return hits


def topk_hits(proposals: list[list[str]], truths: list[str], k: int = 3) -> int:
    return sum(1 for props, truth in zip(proposals, truths) if truth in props[:k])


def object_of(row: dict) -> str:
    """The split key of a photo: its object (e.g. 'U 344') or, without one, the photo itself."""
    return row.get("object", "").strip() or row["id"]


def assign_splits(objects: Sequence[str], test_fraction: float = TEST_FRACTION) -> dict[str, str]:
    return {o: split_for(o, 0.0, test_fraction) for o in sorted(set(objects))}


def verdict(recall: float | None, top3: float | None) -> str:
    if recall is None or top3 is None:
        return "incomplete"
    return "GO" if recall >= RECALL_GO and top3 >= TOP3_GO else "NO-GO"


# ----------------------------------------------------------------------------- prepare


def load_photos(path: Path = HERE / "photos.csv") -> dict[str, dict]:
    with path.open(encoding="utf-8", newline="") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def load_names(path: Path | None) -> dict[tuple[str, int], str]:
    """Sign names given outside the app: CSV `photo,box_id,sign` (e.g. a filled-in boxes.csv)."""
    if path is None:
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {
            (r["photo"], int(r["box_id"])): r["sign"].strip()
            for r in csv.DictReader(f)
            if r["sign"].strip()
        }


def prepare(
    export: Path,
    out: Path,
    photos: dict[str, dict],
    names: dict[tuple[str, int], str] | None = None,
) -> dict:
    """Unpack the export, split by object, write `detect/` (YOLO), `crops/{raw,preproc}/` and `boxes.csv`.

    A box's sign is the rune the box editor saved for it (the export's `sign`); `names` (from
    `load_names`) overrides it. `boxes.csv` lists every box with its crop, to check the names or
    fill in missing ones by looking at the crops. `summary["named"]` counts boxes whose sign is
    an inventory rune, per split; any other sign (e.g. a Linear A one) counts as unlabelled.
    """
    names = names or {}
    listing = []
    with zipfile.ZipFile(export) as z:
        data = json.loads(z.read("corrections.json"))
        copies = [c for c in data["copies"] if c["source"] == "analysis"]
        rows = []
        for c in copies:
            photo = Path(c["filename"] or "").stem
            if photo not in photos:
                print(
                    f"skipping copy {c['copy_id']}: {c['filename']} is not in photos.csv",
                    file=sys.stderr,
                )
                continue
            boxes = [
                dict(s)
                for s in c["signs"]
                if s["xyxy"][2] > s["xyxy"][0] and s["xyxy"][3] > s["xyxy"][1]
            ]
            for s in boxes:
                s["sign"] = names.get((photo, s.get("box_id", -1)), s["sign"])
            rows.append((photo, c, boxes))
        splits = assign_splits([object_of(photos[p]) for p, _, _ in rows])
        shutil.rmtree(out, ignore_errors=True)
        summary = {
            "photos": {},
            "objects": splits,
            "boxes": {"train": 0, "test": 0},
            "named": {"train": 0, "test": 0},
        }
        known = set(synth_runes.catalogue(synth_runes.SCRIPTS))
        for photo, c, boxes in rows:
            split = splits[object_of(photos[photo])]
            summary["photos"][photo] = split
            summary["boxes"][split] += len(boxes)
            summary["named"][split] += sum(1 for s in boxes if s["sign"] in known)
            image = Image.open(z.open(c["image"])).convert("RGB")
            w, h = image.size
            for sub in ("images", "labels"):
                (out / "detect" / sub / split).mkdir(parents=True, exist_ok=True)
            image.save(out / "detect" / "images" / split / f"{photo}.jpg", quality=92)
            lines = [
                f"0 {(x0 + x1) / 2 / w:.6f} {(y0 + y1) / 2 / h:.6f} {(x1 - x0) / w:.6f} {(y1 - y0) / h:.6f}"
                for x0, y0, x1, y1 in (s["xyxy"] for s in boxes)
            ]
            (out / "detect" / "labels" / split / f"{photo}.txt").write_text(
                "\n".join(lines) + "\n", "utf-8"
            )
            pixels = np.asarray(image)
            inks = {"raw": pixels.mean(axis=2) < 128, "preproc": preprocess.ink_mask(pixels)}
            for mode, ink in inks.items():
                for n, s in enumerate(boxes):
                    sign = s["sign"] if s["sign"] in known else "unlabelled"
                    folder = out / "crops" / mode / split / sign
                    folder.mkdir(parents=True, exist_ok=True)
                    Image.fromarray(augment.square_crop(ink, tuple(s["xyxy"]))).save(
                        folder / f"{photo}_{n:03d}.png"
                    )
                    if mode == "raw":
                        x0, y0, x1, y1 = s["xyxy"]
                        listing.append(
                            {
                                "photo": photo,
                                "box_id": s.get("box_id", ""),
                                "split": split,
                                "x0": x0,
                                "y0": y0,
                                "x1": x1,
                                "y1": y1,
                                "sign": s["sign"] or "",
                                "crop": f"crops/preproc/{split}/{sign}/{photo}_{n:03d}.png",
                            }
                        )
    (out / "detect" / "data.yaml").write_text(
        f"path: {(out / 'detect').as_posix()}\ntrain: images/train\nval: images/test\nnames:\n  0: sign\n",
        encoding="utf-8",
    )
    with (out / "boxes.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            ["photo", "box_id", "split", "x0", "y0", "x1", "y1", "sign", "crop"],
            lineterminator="\n",
        )
        w.writeheader()
        w.writerows(listing)
    (out / "split.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", "utf-8"
    )
    return summary


# ----------------------------------------------------------------------------- metrics


def read_yolo(path: Path, w: int, h: int) -> list[tuple[float, float, float, float]]:
    out = []
    for line in filter(None, path.read_text(encoding="utf-8").splitlines()):
        _, cx, cy, bw, bh = map(float, line.split())
        out.append(((cx - bw / 2) * w, (cy - bh / 2) * h, (cx + bw / 2) * w, (cy + bh / 2) * h))
    return out


def detector_recall(run: Path, weights: Path, conf: float = 0.25, imgsz: int = 1024) -> dict:
    from ultralytics import YOLO

    model = YOLO(str(weights))
    total = hits = 0
    per_photo = {}
    for image in sorted((run / "detect" / "images" / "test").glob("*.jpg")):
        w, h = Image.open(image).size
        truths = read_yolo(run / "detect" / "labels" / "test" / f"{image.stem}.txt", w, h)
        result = model.predict(str(image), conf=conf, imgsz=imgsz, verbose=False)[0]
        preds = [
            (b.tolist(), float(c))
            for b, c in zip(result.boxes.xyxy.cpu().numpy(), result.boxes.conf.cpu().numpy())
        ]
        k = matched(truths, preds)
        per_photo[image.stem] = {"true": len(truths), "matched": k, "predicted": len(preds)}
        total, hits = total + len(truths), hits + k
    return {
        "recall": hits / total if total else None,
        "true_boxes": total,
        "matched": hits,
        "photos": per_photo,
    }


def _items(folder: Path, limit: int | None = None):
    from la.comparer import Item

    items = []
    for cls in sorted(p for p in folder.iterdir() if p.is_dir() and p.name != "unlabelled"):
        for png in sorted(cls.glob("*.png"))[:limit]:
            crop = np.asarray(Image.open(png).convert("L"))
            items.append(Item(cls.name, crop, augment.trim(crop < 128)))
    return items


def comparer_top3(
    run: Path, synth: Path, mode: str = "preproc", epochs: int = 20, device: str | None = None
) -> dict:
    """Train the Linear A comparer on synthetic + train-photo crops; top-3 on held-out true boxes."""
    from la import comparer

    items = _items(synth / "clean" / "train") + _items(synth / "stone_ink" / "train")
    real_train = run / "crops" / mode / "train"
    if real_train.exists():
        items += _items(real_train)
    chars = synth_runes.glyphs(synth_runes.SCRIPTS)
    masks = synth_runes.font_masks([c for _, c, _ in chars])
    fonts = {}
    for sign, char, _ in chars:  # one font render per class for the bank (the first form)
        if char in masks and sign not in fonts:
            fonts[sign] = masks[char]
    model = comparer.train(
        items, fonts, run / "comparer", epochs=epochs, use_font=True, device=device
    )
    test = _items(run / "crops" / mode / "test")
    proposals = model.propose([i.crop for i in test], k=3)
    names = [[s for s, _ in p] for p in proposals]
    hits = topk_hits(names, [i.sign for i in test], 3)
    return {
        "top3": hits / len(test) if test else None,
        "test_boxes": len(test),
        "hits": hits,
        "mode": mode,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--export", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--photos", type=Path, default=HERE / "photos.csv")
    p.add_argument("--names", type=Path, help="CSV photo,box_id,sign overriding the export's signs")
    r = sub.add_parser("recall")
    r.add_argument("--run", type=Path, required=True)
    r.add_argument("--weights", type=Path, required=True)
    r.add_argument("--conf", type=float, default=0.25)
    c = sub.add_parser("comparer")
    c.add_argument("--run", type=Path, required=True)
    c.add_argument("--synth", type=Path, default=synth_runes.DATA / "synth")
    c.add_argument("--mode", choices=["raw", "preproc"], default="preproc")
    c.add_argument("--epochs", type=int, default=20)
    c.add_argument("--device")
    args = parser.parse_args()
    if args.cmd == "prepare":
        summary = prepare(args.export, args.out, load_photos(args.photos), load_names(args.names))
        print(json.dumps({"boxes": summary["boxes"], "named": summary["named"]}))
    elif args.cmd == "recall":
        res = detector_recall(args.run, args.weights, args.conf)
        (args.run / "recall.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
        print(f"recall {res['recall']} on {res['true_boxes']} true boxes (go >= {RECALL_GO})")
    else:
        res = comparer_top3(args.run, args.synth, args.mode, args.epochs, args.device)
        (args.run / f"top3_{args.mode}.json").write_text(
            json.dumps(res, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"top-3 {res['top3']} on {res['test_boxes']} true boxes ({args.mode}; go >= {TOP3_GO})"
        )


if __name__ == "__main__":
    main()
