"""The runes feasibility kit (research/runes): sign inventories, synthetic data, preprocessing.

The font and photos are not in the repository, so the synthetic-data tests draw
their own glyph masks; one extra test uses the real font when it is present.
"""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from research.runes import preprocess, synth_runes

RUNIC = range(0x16A0, 0x1700)
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def inventories() -> dict[str, dict]:
    return {s: synth_runes.load_inventory(s) for s in synth_runes.SCRIPTS}


# ----------------------------------------------------------------------------- inventories


@pytest.mark.parametrize(
    ("script", "count"), [("elder_futhark", 24), ("younger_futhark", 16), ("medieval", 28)]
)
def test_inventory_counts(inventories, script, count):
    inv = inventories[script]
    assert inv["script"] == script
    assert inv["expected_count"] == count
    assert len(inv["signs"]) == count


def test_sign_ids_are_unique_safe_folder_names(inventories):
    ids = [s["id"] for inv in inventories.values() for s in inv["signs"]]
    assert len(ids) == len(set(ids))
    assert len({i.lower() for i in ids}) == len(ids)  # case-insensitive filesystems
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", i) for i in ids)
    prefixes = {"elder_futhark": "ef_", "younger_futhark": "yf_", "medieval": "md_"}
    for script, inv in inventories.items():
        assert all(s["id"].startswith(prefixes[script]) for s in inv["signs"])


@pytest.mark.parametrize("script", synth_runes.SCRIPTS)
def test_code_points_unique_and_runic(inventories, script):
    forms = [f for s in inventories[script]["signs"] for f in s["forms"]]
    points = [int(f["codepoint"].removeprefix("U+"), 16) for f in forms]
    assert len(points) == len(set(points)), "a code point is listed twice in one script"
    for f, cp in zip(forms, points):
        assert cp in RUNIC, f["codepoint"]
        assert f["char"] == chr(cp), f["codepoint"]
        assert unicodedata.name(f["char"]) == f["unicode_name"], f["codepoint"]
        assert f["variants"], f["codepoint"]


def test_every_sign_has_a_transliteration_and_name(inventories):
    for inv in inventories.values():
        for s in inv["signs"]:
            assert s["translit"] and s["name"], s["id"]


def test_younger_futhark_has_both_variant_sets(inventories):
    for s in inventories["younger_futhark"]["signs"]:
        variants = {v for f in s["forms"] for v in f["variants"]}
        assert {"long_branch", "short_twig"} <= variants, s["id"]


def test_medieval_is_marked_provisional(inventories):
    assert inventories["medieval"]["status"] == "provisional"
    assert (
        inventories["elder_futhark"]["status"]
        == inventories["younger_futhark"]["status"]
        == "established"
    )


# ----------------------------------------------------------------------------- photos.csv


def test_photos_csv_licences_and_hashes():
    path = ROOT / "research" / "runes" / "photos.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    assert 40 <= len(rows) <= 60
    assert len({r["id"] for r in rows}) == len(rows)
    assert len({r["url"] for r in rows}) == len(rows)
    for r in rows:
        assert re.fullmatch(r"CC0( 1\.0)?|CC BY(-SA)? \d\.\d( [a-z]{2})?", r["licence"]), r["id"]
        assert "NC" not in r["licence"] and "ND" not in r["licence"]
        assert r["url"].startswith("https://upload.wikimedia.org/"), r["id"]
        assert r["source_page"].startswith("https://commons.wikimedia.org/"), r["id"]
        assert r["author"].strip(), r["id"]
        assert re.fullmatch(r"[0-9a-f]{64}", r["sha256"]), r["id"]
        assert r["script_guess"] in synth_runes.SCRIPTS, r["id"]
        assert r["medium"] in ("photo", "drawing"), r["id"]
        assert int(r["width"]) > 0 and int(r["height"]) > 0


# ----------------------------------------------------------------------------- synthetic data


def _toy_masks(chars):
    """A distinct stick figure per character, so no font is needed."""
    out = {}
    for n, c in enumerate(chars):
        m = np.zeros((60, 30), dtype=bool)
        m[:, 13:17] = True  # the stave
        y = 5 + (n * 7) % 40
        for k in range(12):  # one diagonal twig, its height depending on the rune
            m[y + k, 15 + k : 18 + k] = True
        out[c] = m
    return out


def test_stone_texture_is_deterministic_and_in_range():
    a = synth_runes.stone_texture(40, 50, np.random.default_rng(3))
    b = synth_runes.stone_texture(40, 50, np.random.default_rng(3))
    assert a.shape == (40, 50, 3) and a.dtype == np.float32
    assert np.array_equal(a, b)
    assert 0 <= a.min() and a.max() <= 1


def test_carved_groove_is_darker_than_the_stone_around_it():
    mask = np.zeros((96, 96), dtype=bool)
    mask[10:86, 42:54] = True
    rgb = synth_runes.carve(mask, np.random.default_rng(0), paint=False)
    assert rgb.shape == (96, 96, 3) and rgb.dtype == np.uint8
    grey = rgb.mean(axis=2)
    assert grey[20:76, 45:51].mean() < grey[:, :25].mean()


def test_build_crops_writes_the_signcrops_layout(tmp_path):
    report = synth_runes.build_crops(
        tmp_path, ["younger_futhark"], per_sign=2, val_per_sign=1, seed=1, masks=_toy_masks
    )
    assert report["classes"] == 16 and report["missing_glyphs"] == []
    for form in synth_runes.FORMS:
        classes = json.loads((tmp_path / form / "classes.json").read_text(encoding="utf-8"))
        assert sorted(classes) == sorted(p.name for p in (tmp_path / form / "train").iterdir())
        assert classes["yf_ar"]["reading"] == "a" and len(classes["yf_ar"]["chars"]) == 2
        assert len(list((tmp_path / form / "train").rglob("*.png"))) == 32
        assert len(list((tmp_path / form / "val").rglob("*.png"))) == 16
        assert (tmp_path / form / "report.json").exists() and (
            tmp_path / form / "LICENCE.txt"
        ).exists()
        crop = Image.open(next((tmp_path / form / "train" / "yf_fe").glob("*.png")))
        assert crop.size == (128, 128)
        assert crop.mode == ("RGB" if form == "stone" else "L")


def test_build_crops_is_reproducible(tmp_path):
    for run in ("a", "b"):
        synth_runes.build_crops(
            tmp_path / run, ["elder_futhark"], 1, 1, seed=5, forms=["stone"], masks=_toy_masks
        )
    a = np.asarray(Image.open(tmp_path / "a/stone/val/ef_fehu/ef_fehu_val_000.png"))
    b = np.asarray(Image.open(tmp_path / "b/stone/val/ef_fehu/ef_fehu_val_000.png"))
    assert np.array_equal(a, b)


def test_build_panels_writes_yolo_labels(tmp_path):
    out = synth_runes.build_panels(tmp_path, ["elder_futhark"], count=3, seed=0, masks=_toy_masks)
    assert out["boxes"] > 0
    labels = sorted((tmp_path / "panels" / "labels").rglob("*.txt"))
    assert len(labels) == 3
    for path in labels:
        for row in filter(None, path.read_text(encoding="utf-8").splitlines()):
            cls, *xywh = row.split()
            assert cls == "0" and all(0 < float(v) <= 1 for v in xywh)
    assert "0: sign" in (tmp_path / "panels" / "data.yaml").read_text(encoding="utf-8")


def test_unknown_form_is_refused(tmp_path):
    with pytest.raises(ValueError):
        synth_runes.build_crops(tmp_path, ["medieval"], 1, 1, forms=["sketch"], masks=_toy_masks)


@pytest.mark.skipif(
    not synth_runes.FONT.exists(), reason="Noto Sans Runic is not committed; see DATA_SOURCES.md"
)
def test_font_has_every_inventory_glyph():
    chars = [c for _, c, _ in synth_runes.glyphs(synth_runes.SCRIPTS)]
    masks = synth_runes.font_masks(chars)
    assert set(chars) == set(masks)


# ----------------------------------------------------------------------------- preprocessing


def test_ink_mask_recovers_a_carved_stroke():
    mask = np.zeros((128, 128), dtype=bool)
    mask[14:114, 58:70] = True
    rgb = synth_runes.carve(mask, np.random.default_rng(2), paint=False)
    ink = synth_runes.ink_crop(rgb) == 0
    inside = ink[20:108, 54:74].mean()
    outside = ink[:, :40].mean()
    assert inside > 0.15 and inside > 4 * outside


def test_normalise_without_opencv_falls_back(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_cv2(name, *args, **kw):
        if name == "cv2":
            raise ImportError
        return real_import(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", no_cv2)
    grey = np.linspace(0.3, 0.5, 64 * 64, dtype=np.float32).reshape(64, 64)
    out = preprocess.normalise(grey)
    assert out.min() == 0 and out.max() == 1


# ----------------------------------------------------------------------------- go/no-go evaluation


def test_iou_and_greedy_matching():
    from research.runes import feasibility_eval as fe

    assert fe.iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1
    assert fe.iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0
    truths = [(0, 0, 10, 10), (20, 0, 30, 10)]
    # Two predictions on the first box: only one may count; the far one counts for nothing.
    preds = [((0, 0, 10, 10), 0.9), ((1, 0, 10, 10), 0.8), ((50, 50, 60, 60), 0.7)]
    assert fe.matched(truths, preds) == 1
    assert fe.matched(truths, preds + [((20, 0, 29, 10), 0.5)]) == 2


def test_topk_and_verdict():
    from research.runes import feasibility_eval as fe

    assert fe.topk_hits([["a", "b", "c"], ["x", "y", "z"]], ["c", "a"], 3) == 1
    assert fe.verdict(0.7, 0.6) == "GO"
    assert fe.verdict(0.69, 0.9) == "NO-GO"
    assert fe.verdict(None, 0.9) == "incomplete"


def test_prepare_splits_by_object_and_writes_datasets(tmp_path):
    import io
    import zipfile

    from research.runes import feasibility_eval as fe

    photos = {f"r{n:03d}": {"id": f"r{n:03d}", "object": f"U {n // 2}"} for n in range(12)}
    copies = []
    export = tmp_path / "corrections.zip"
    with zipfile.ZipFile(export, "w") as z:
        for n, pid in enumerate(photos):
            buf = io.BytesIO()
            Image.new("RGB", (200, 100), "white").save(buf, "JPEG")
            z.writestr(f"images/copy-{n}.jpg", buf.getvalue())
            signs = [
                {"box_id": 1, "sign": "yf_fe", "xyxy": [10, 10, 40, 80]},
                {"box_id": 2, "sign": None, "xyxy": [60, 10, 90, 80]},
            ]
            copies.append(
                {
                    "copy_id": n,
                    "source": "analysis",
                    "filename": f"{pid}.jpg",
                    "image": f"images/copy-{n}.jpg",
                    "signs": signs,
                }
            )
        copies.append(
            {"copy_id": 99, "source": "tablet", "filename": None, "image": "x", "signs": []}
        )
        z.writestr("corrections.json", json.dumps({"copies": copies}))
    summary = fe.prepare(export, tmp_path / "run", photos, {("r002", 2): "yf_ur"})
    # Both photos of one object land in the same split.
    for n in range(0, 12, 2):
        assert summary["photos"][f"r{n:03d}"] == summary["photos"][f"r{n + 1:03d}"]
    assert set(summary["photos"].values()) <= {"train", "test"}
    assert summary["boxes"]["train"] + summary["boxes"]["test"] == 24
    # Named in the editor (the export's sign) for 12 boxes, outside it for one more.
    assert summary["named"]["train"] + summary["named"]["test"] == 13
    split = summary["photos"]["r000"]
    label = (
        (tmp_path / "run/detect/labels" / split / "r000.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert len(label) == 2 and label[0].startswith("0 ")
    for mode in ("raw", "preproc"):
        assert (tmp_path / "run/crops" / mode / split / "yf_fe" / "r000_000.png").exists()
        assert (tmp_path / "run/crops" / mode / split / "unlabelled" / "r000_001.png").exists()
    split2 = summary["photos"]["r002"]
    assert (
        tmp_path / "run/crops/raw" / split2 / "yf_ur" / "r002_001.png"
    ).exists()  # named outside the app
    listing = list(csv.DictReader((tmp_path / "run/boxes.csv").open(encoding="utf-8")))
    assert len(listing) == 24 and {r["sign"] for r in listing} == {"yf_fe", "yf_ur", ""}
