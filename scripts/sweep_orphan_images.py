#!/usr/bin/env python3
"""Delete uploaded tablet images that no analysis refers to.

An upload writes its image file first and then saves the analysis and its image row in one
transaction; if the server stops in between, the file stays on disk with nothing pointing to it.
Run this now and then (a daily timer on the server is plenty):

    python scripts/sweep_orphan_images.py            # remove orphans older than an hour
    python scripts/sweep_orphan_images.py --dry-run  # only list them

It uses the app's settings: MYSQL_* for the database and TABLET_STORAGE_DIR for the files. Only
files older than --hours are touched, so an upload still on its way to the database is safe.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import image_storage
from backend.app.data_controller.data_controller import DataController


def known_keys(database: DataController | None = None) -> set[str]:
    """Every storage key an analysis refers to."""
    with (database or DataController()).connection() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT storage_key FROM analysis_image")
            return {row[0] for row in cursor.fetchall()}
        finally:
            cursor.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--hours", type=float, default=1.0, help="minimum age of a removed file")
    parser.add_argument("--dry-run", action="store_true", help="list orphans, remove nothing")
    args = parser.parse_args(argv)
    orphans = image_storage.sweep_orphans(known_keys(), args.hours * 3600, remove=not args.dry_run)
    if args.dry_run:
        print("\n".join(orphans) or "No orphaned images.")
    else:
        print(f"Removed {len(orphans)} orphaned image(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
