"""Remove metadata (EXIF with GPS, XMP, comments, PNG text) from uploads stored before the
upload route started doing it. Run once on the server, from the repository root:

    python scripts/strip_upload_metadata.py            # TABLET_STORAGE_DIR or storage/tablets
    python scripts/strip_upload_metadata.py --dry-run  # only count what would change

Pixels keep their stored orientation: the saved boxes of these uploads were read from them as
they are. Each file is replaced atomically, and only when its bytes change, so a second run
changes nothing. Back up the storage folder first.
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.image_storage import image_path, strip_metadata

FORMATS = {".png": "PNG", ".jpg": "JPEG"}


def storage_dir() -> Path:
    return image_path("0" * 32 + ".png").parent


def strip_all(folder: Path, dry_run: bool = False, log=print) -> dict[str, int]:
    counts = {"changed": 0, "unchanged": 0, "failed": 0}
    for path in sorted(folder.glob("*")):
        image_format = FORMATS.get(path.suffix)
        if image_format is None or not path.is_file():
            continue
        try:
            original = path.read_bytes()
            cleaned = strip_metadata(original, image_format, transpose=False)
        except (OSError, ValueError, SyntaxError) as error:
            counts["failed"] += 1
            log(f"failed     {path.name}: {error}")
            continue
        if cleaned == original:
            counts["unchanged"] += 1
            continue
        counts["changed"] += 1
        if not dry_run:
            partial = path.with_name(path.name + ".part")
            partial.write_bytes(cleaned)
            os.replace(partial, path)
    log(
        f"{'would change' if dry_run else 'changed'} {counts['changed']}, "
        f"unchanged {counts['unchanged']}, failed {counts['failed']}"
    )
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="count only, change nothing")
    args = parser.parse_args()
    folder = storage_dir()
    if not folder.is_dir():
        print(f"No upload folder at {folder}", file=sys.stderr)
        return 1
    return 1 if strip_all(folder, args.dry_run)["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
