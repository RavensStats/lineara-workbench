"""Find, vet and fetch openly licensed rune photos from Wikimedia Commons.

Three stages, each resumable, all requests sequential and rate limited:

    python research/runes/harvest_commons.py pool       # walk seed categories -> pool.json
    python research/runes/harvest_commons.py sheets     # numbered contact sheets of the pool
    python research/runes/harvest_commons.py select 3 17 42 ...   # chosen pool numbers -> photos.csv
    python research/runes/harvest_commons.py download   # fetch originals, sha256, 2048 px work copies

Only files whose Commons licence (`extmetadata.LicenseShortName`) is CC0, CC BY or
CC BY-SA are kept; anything else (public-domain tags, GFDL-only, NC, ND, unclear)
is dropped, so every row of photos.csv can be reused with attribution. Images
never enter git: the repo stores photos.csv with each original's SHA-256, and
the pixels live in `_infra/runes-data/photos/` (`RUNES_DATA` overrides it).
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("RUNES_DATA", HERE.parents[2] / "runes-data"))
POOL = DATA / "pool.json"
PHOTOS = DATA / "photos"
SHEETS = DATA / "sheets"
CSV_PATH = HERE / "photos.csv"
API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "runes-workbench-research/0.1 (https://github.com/RavensStats/runes-workbench)"
DELAY = 1.5  # seconds between requests
WORK_MAX_SIDE = 2048
MIN_SIDE = 800  # a photo smaller than this rarely shows individual runes

COLUMNS = (
    "id",
    "object",
    "script_guess",
    "medium",
    "surface",
    "url",
    "source_page",
    "author",
    "licence",
    "licence_url",
    "width",
    "height",
    "sha256",
    "notes",
)

# (category, script guess, how many subcategories to walk)
SEEDS = (
    ("Category:Elder Futhark inscriptions", "elder_futhark", 40),
    ("Category:Painted runestones", "younger_futhark", 10),
    ("Category:Runestones in Uppland", "younger_futhark", 45),
    ("Category:Runestones in Södermanland", "younger_futhark", 15),
    ("Category:Runestones in Norway", "younger_futhark", 12),
    ("Category:Runestone images released by Nationalmuseet, Copenhagen", "younger_futhark", 0),
    ("Category:Jelling Runestones", "younger_futhark", 3),
    ("Category:Medieval runic inscriptions in Sweden", "medieval", 16),
    ("Category:Medieval runic inscriptions", "medieval", 6),
)

LICENCE_OK = re.compile(
    r"^(CC0( 1\.0)?|CC BY(-SA)? \d\.\d( [a-z]{2})?|CC BY(-SA)?)$", re.IGNORECASE
)

PROVINCES = {
    "Upplands": "U",
    "Södermanlands": "Sö",
    "Östergötlands": "Ög",
    "Västergötlands": "Vg",
    "Smålands": "Sm",
    "Gotlands": "G",
    "Ölands": "Öl",
    "Västmanlands": "Vs",
    "Gästriklands": "Gs",
    "Hälsinglands": "Hs",
    "Närkes": "Nä",
    "Bohusläns": "Bo",
    "Danmarks": "DR",
}
SIGNUM = re.compile(r"\b(U|Sö|Ög|Vg|Sm|G|Öl|Vs|Gs|Hs|Nä|Bo|DR|N)\s?(\d{1,4}[A-Z]?)\b")


def _session():
    import requests

    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


_SESSION = None


def api(**params) -> dict:
    """One Commons API call, sequential, with `maxlag` and Retry-After honoured."""
    global _SESSION
    _SESSION = _SESSION or _session()
    params.update(format="json", formatversion=2, maxlag=5)
    for attempt in range(6):
        time.sleep(DELAY)
        r = _SESSION.get(API, params=params, timeout=60)
        if r.status_code == 429 or r.status_code >= 500 or "maxlag" in r.text[:200]:
            wait = float(r.headers.get("Retry-After", 10 * (attempt + 1)))
            print(f"  backing off {wait:.0f}s ({r.status_code})", file=sys.stderr)
            time.sleep(min(wait, 120))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"Commons kept refusing {params}")


def fetch_bytes(url: str) -> bytes:
    global _SESSION
    _SESSION = _SESSION or _session()
    for attempt in range(6):
        time.sleep(DELAY)
        r = _SESSION.get(url, timeout=120)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(min(float(r.headers.get("Retry-After", 15 * (attempt + 1))), 120))
            continue
        r.raise_for_status()
        return r.content
    raise RuntimeError(f"could not fetch {url}")


def plain(text: str | None) -> str:
    """Commons metadata is HTML; keep its text."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", text or ""))).strip()


def signum(*names: str) -> str:
    for name in names:
        m = re.search(r"(\w+) runinskrifter ([\w;.]+)", name)
        if m and m.group(1) in PROVINCES:
            return f"{PROVINCES[m.group(1)]} {m.group(2)}"
    for name in names:
        m = SIGNUM.search(name)
        if m:
            return f"{m.group(1)} {m.group(2)}"
    return ""


def subcategories(category: str, limit: int) -> list[str]:
    if limit <= 0:
        return []
    d = api(
        action="query", list="categorymembers", cmtitle=category, cmtype="subcat", cmlimit=limit
    )
    return [m["title"] for m in d.get("query", {}).get("categorymembers", [])][:limit]


def files_in(category: str) -> list[dict]:
    """Files of one category with size, licence metadata and a 320 px thumbnail URL."""
    d = api(
        action="query",
        generator="categorymembers",
        gcmtitle=category,
        gcmtype="file",
        gcmlimit=50,
        prop="imageinfo",
        iiprop="url|size|mime|extmetadata",
        iiurlwidth=320,
    )
    return d.get("query", {}).get("pages", [])


def record(page: dict, category: str, script: str) -> dict | None:
    info = (page.get("imageinfo") or [{}])[0]
    meta = info.get("extmetadata", {})
    licence = plain(meta.get("LicenseShortName", {}).get("value"))
    if info.get("mime") not in ("image/jpeg", "image/png", "image/tiff"):
        return None
    if not LICENCE_OK.match(licence):
        return None
    if min(info.get("width", 0), info.get("height", 0)) < MIN_SIDE:
        return None
    title = page["title"]
    return {
        "title": title,
        "category": category,
        "script_guess": script,
        "object": signum(category, title),
        "url": info["url"].split("?")[0],
        "thumb": info.get("thumburl", ""),
        "source_page": info.get("descriptionurl", ""),
        "author": plain(meta.get("Artist", {}).get("value"))
        or plain(meta.get("Credit", {}).get("value")),
        "licence": licence,
        "licence_url": plain(meta.get("LicenseUrl", {}).get("value")),
        "width": info["width"],
        "height": info["height"],
        "description": plain(meta.get("ImageDescription", {}).get("value"))[:300],
    }


def build_pool() -> list[dict]:
    pool: dict[str, dict] = {}
    if POOL.exists():
        pool = {r["title"]: r for r in json.loads(POOL.read_text(encoding="utf-8"))}
    for seed, script, depth in SEEDS:
        for category in [seed, *subcategories(seed, depth)]:
            print(category, file=sys.stderr)
            for page in files_in(category):
                rec = record(page, category, script)
                # The first (most specific) seed wins: Elder Futhark comes first.
                if rec and rec["title"] not in pool:
                    pool[rec["title"]] = rec
        POOL.parent.mkdir(parents=True, exist_ok=True)
        POOL.write_text(
            json.dumps(list(pool.values()), indent=1, ensure_ascii=False), encoding="utf-8"
        )
    return list(pool.values())


def contact_sheets(
    per_category: int = 2, per_sheet: int = 30, cols: int = 6, cell: int = 220
) -> None:
    """Numbered thumbnails of the pool, at most `per_category` per Commons category (for variety)."""
    from PIL import Image, ImageDraw

    pool = json.loads(POOL.read_text(encoding="utf-8"))
    seen: dict[str, int] = {}
    numbered = []
    for n, rec in enumerate(pool):
        seen[rec["category"]] = seen.get(rec["category"], 0) + 1
        if seen[rec["category"]] <= per_category:
            numbered.append((n, rec))
    thumbs = DATA / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    SHEETS.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(numbered), per_sheet):
        chunk = numbered[start : start + per_sheet]
        rows = (len(chunk) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cell, rows * cell), "white")
        draw = ImageDraw.Draw(sheet)
        for k, (n, rec) in enumerate(chunk):
            path = thumbs / f"{n:04d}.jpg"
            if not path.exists():
                path.write_bytes(fetch_bytes(rec["thumb"]))
            im = Image.open(path).convert("RGB")
            im.thumbnail((cell - 6, cell - 22))
            x, y = (k % cols) * cell, (k // cols) * cell
            sheet.paste(im, (x + 3, y + 20))
            draw.text((x + 4, y + 3), f"{n} {rec['script_guess'][:5]} {rec['object']}", fill="red")
        sheet.save(SHEETS / f"sheet_{start // per_sheet:02d}.jpg", quality=80)


def select(numbers: list[int]) -> None:
    """Append the chosen pool entries to photos.csv (without hashes yet)."""
    pool = json.loads(POOL.read_text(encoding="utf-8"))
    rows = read_csv()
    have = {r["url"] for r in rows}
    for n in numbers:
        rec = pool[n]
        if rec["url"] in have:
            continue
        rows.append(
            {
                "id": f"r{len(rows) + 1:03d}",
                "object": rec["object"],
                "script_guess": rec["script_guess"],
                "medium": "drawing" if rec["title"].lower().endswith(".png") else "photo",
                "surface": "",
                "url": rec["url"],
                "source_page": rec["source_page"],
                "author": rec["author"],
                "licence": rec["licence"],
                "licence_url": rec["licence_url"],
                "width": rec["width"],
                "height": rec["height"],
                "sha256": "",
                "notes": "",
            }
        )
    write_csv(rows)


def read_csv() -> list[dict]:
    if not CSV_PATH.exists():
        return []
    with CSV_PATH.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(rows: list[dict]) -> None:
    with CSV_PATH.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def download() -> None:
    """Fetch each original once, record its SHA-256, keep only a 2048 px work copy."""
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = 200_000_000
    PHOTOS.mkdir(parents=True, exist_ok=True)
    rows = read_csv()
    for row in rows:
        out = PHOTOS / f"{row['id']}.jpg"
        if row["sha256"] and out.exists():
            continue
        print(row["id"], row["url"], file=sys.stderr)
        raw = fetch_bytes(row["url"])
        digest = hashlib.sha256(raw).hexdigest()
        if row["sha256"] and row["sha256"] != digest:
            raise SystemExit(f"{row['id']}: the original changed on Commons ({digest})")
        row["sha256"] = digest
        im = Image.open(io.BytesIO(raw))
        row["width"], row["height"] = im.size
        im = im.convert("RGB")
        im.thumbnail((WORK_MAX_SIDE, WORK_MAX_SIDE), Image.LANCZOS)
        im.save(out, quality=90)
        write_csv(rows)  # resumable


def main(argv: list[str]) -> None:
    stage = argv[0] if argv else "help"
    if stage == "pool":
        print(len(build_pool()), "files in the pool")
    elif stage == "sheets":
        contact_sheets(int(argv[1]) if len(argv) > 1 else 2)
    elif stage == "select":
        select([int(a) for a in argv[1:]])
    elif stage == "download":
        download()
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
