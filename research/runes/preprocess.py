"""Turn a runestone photo into the black-on-white "ink" the Linear A pipeline reads.

The sign reader was built for clean tracings: `la.reader.ink_of` thresholds grey
at 128 and everything downstream (`la.augment.square_crop`, the classifier, the
comparer) sees a binary ink mask. A photo of carved relief has no ink: a rune is
a groove that is darker or lighter than the stone depending on the light, paint
and lichen. Three steps, each kept separate so the go/no-go can compare them
against the raw photo:

1. `normalise`: contrast-limited adaptive histogram equalisation (CLAHE) on the
   lightness channel, to even out raking light and shadow. Uses OpenCV when it
   is installed; otherwise a global histogram equalisation (numpy only).
2. `ridges`: a multi-scale Hessian ridge filter (dark valleys on light ground),
   which responds to groove-shaped strokes and not to blotches.
3. `ink_mask`: local-mean (Sauvola-style) binarisation of the ridge response,
   with small specks removed: the "ink" handed to `la.augment.square_crop`.

    python research/runes/preprocess.py PHOTO [PHOTO ...] --out DIR   # before/after previews

Only numpy, scipy and Pillow are required (all already pinned by fraction-solver).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

RIDGE_SIGMAS = (3.0, 5.0, 8.0)  # in pixels at WORK_SIDE: carved grooves, not stone grain
CROP_SIGMAS = (1.5, 2.5, 4.0)  # for 128 px crops, where a stroke is a few pixels wide
WORK_SIDE = 1024  # longest side the filters run at
MIN_SPECK = 0.0005  # connected ink smaller than this share of the image is dropped


def to_grey(image: np.ndarray) -> np.ndarray:
    """Float lightness in [0, 1] from a grey or RGB uint8 array."""
    a = image.astype(np.float32) / 255.0
    if a.ndim == 3:
        a = a[..., :3] @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    return a


def normalise(grey: np.ndarray, clip: float = 2.0, tiles: int = 8) -> np.ndarray:
    """CLAHE (OpenCV) or, without OpenCV, global histogram equalisation; float [0, 1]."""
    g8 = np.clip(grey * 255, 0, 255).astype(np.uint8)
    try:
        import cv2

        out = cv2.createCLAHE(clipLimit=clip, tileGridSize=(tiles, tiles)).apply(g8)
    except ImportError:
        hist = np.bincount(g8.ravel(), minlength=256).astype(np.float64)
        cdf = hist.cumsum()
        low = cdf[hist > 0][0]  # the darkest level present maps to 0
        cdf = np.clip((cdf - low) / max(cdf[-1] - low, 1.0), 0, 1)
        out = (cdf[g8] * 255).astype(np.uint8)
    return out.astype(np.float32) / 255.0


def ridges(grey: np.ndarray, sigmas=RIDGE_SIGMAS, dark: bool = True) -> np.ndarray:
    """Multi-scale ridge strength in [0, 1]: the largest positive Hessian eigenvalue.

    A dark groove on lighter stone is a valley: intensity curves upward across it,
    so the larger eigenvalue of the Hessian is large and positive. `dark=False`
    looks for light strokes instead (some painted or wet stones).
    """
    g = grey if dark else 1.0 - grey
    best = np.zeros_like(g)
    for s in sigmas:
        hxx = ndimage.gaussian_filter(g, s, order=(0, 2))
        hyy = ndimage.gaussian_filter(g, s, order=(2, 0))
        hxy = ndimage.gaussian_filter(g, s, order=(1, 1))
        tmp = np.sqrt((hxx - hyy) ** 2 + 4 * hxy**2)
        lam = (hxx + hyy + tmp) / 2  # larger eigenvalue
        best = np.maximum(best, np.clip(lam * s**2, 0, None))  # scale-normalised
    peak = np.percentile(best, 99.5)
    return np.clip(best / peak, 0, 1) if peak > 0 else best


def ink_mask(
    image: np.ndarray,
    window: int = 81,
    k: float = 0.2,
    use_ridges: bool = True,
    strong: float = 0.7,
    min_speck: float = MIN_SPECK,
    sigmas=RIDGE_SIGMAS,
) -> np.ndarray:
    """Boolean "ink" (rune strokes) from a photo or a synthetic stone crop.

    Sauvola-style threshold on the ridge response (or on the inverted lightness when
    `use_ridges` is False): a pixel is a candidate where it stands out from its own
    neighbourhood, so uneven light does not flood the mask. Hysteresis then keeps
    only candidate regions that contain a strong response (`strong`, as a share of
    the image's 99.5th-percentile ridge): long continuous grooves survive, stone
    grain and crystal edges mostly do not.
    """
    grey = normalise(to_grey(image))
    signal = ridges(grey, sigmas) if use_ridges else 1.0 - grey
    mean = ndimage.uniform_filter(signal, window)
    sq = ndimage.uniform_filter(signal**2, window)
    std = np.sqrt(np.clip(sq - mean**2, 0, None))
    ink = signal > mean * (1 + k * (std / 0.5 - 1)) + 0.05
    ink = ndimage.binary_opening(ink)
    labels, n = ndimage.label(ink)
    if n:
        sizes = ndimage.sum(ink, labels, index=np.arange(1, n + 1))
        peaks = ndimage.maximum(signal, labels, index=np.arange(1, n + 1))
        keep = np.zeros(n + 1, dtype=bool)
        keep[1:] = (sizes >= max(4, min_speck * ink.size)) & (peaks >= strong)
        ink = keep[labels]
    return ink


def shrink(image: Image.Image, side: int = WORK_SIDE) -> Image.Image:
    image = image.convert("RGB")
    image.thumbnail((side, side), Image.LANCZOS)
    return image


def preview(path: Path, out_dir: Path) -> Path:
    """One strip: raw | CLAHE | ridges | ink (as the reader would see it)."""
    rgb = np.asarray(shrink(Image.open(path)))
    grey = to_grey(rgb)
    norm = normalise(grey)
    ridge = ridges(norm)
    ink = ink_mask(rgb)
    panels = [
        Image.fromarray(rgb),
        Image.fromarray((norm * 255).astype(np.uint8)).convert("RGB"),
        Image.fromarray((255 - ridge * 255).astype(np.uint8)).convert("RGB"),
        Image.fromarray(np.where(ink, 0, 255).astype(np.uint8)).convert("RGB"),
    ]
    w, h = panels[0].size
    strip = Image.new("RGB", (w * 4, h), "white")
    for i, p in enumerate(panels):
        strip.paste(p, (i * w, 0))
    strip.thumbnail((2400, 2400))
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{path.stem}_preprocess.jpg"
    strip.save(target, quality=85)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("photos", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    for p in args.photos:
        print(preview(p, args.out))


if __name__ == "__main__":
    main()
