"""Model files are loaded only when their SHA-256 is pinned in scripts/release_manifest.json.

Weights are pickles: loading a replaced file could run code in the API process. Every file the
reader loads (weights, sign catalogue, reader config, neighbour bank, comparer, glyph embeddings)
goes through `verify` first. A file whose digest is not pinned for its name is refused and
logged, and the route that needed it answers 503 as when the reader is not installed.

`MODEL_INTEGRITY=off` turns the check off for local training and experiments only; it is
logged on every refused-but-loaded file. The test suite turns it off for its fake weight files
(backend/tests/conftest.py) and back on in test_model_integrity.py.
"""

import hashlib
import json
import logging
import os
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "scripts" / "release_manifest.json"

log = logging.getLogger(__name__)

# Read at call time, so tests and operators can change it without re-importing.
ENFORCE = os.getenv("MODEL_INTEGRITY", "enforce").strip().lower() != "off"


class ModelIntegrityError(FileNotFoundError):
    """A model file is not the pinned one. A FileNotFoundError, so every route that already
    answers 503 for a missing reader answers 503 for a refused one too."""


def harden_environment() -> None:
    """Restricted loading and no network side effects for Ultralytics.

    Ultralytics reads these at import time, so this runs from backend/app/__init__.py before
    anything imports it. `harden_ultralytics` re-applies them after the import in case another
    module imported Ultralytics first."""
    os.environ["ULTRALYTICS_SAFE_LOAD"] = "1"  # weights_only loading with a known-class allow-list
    os.environ["YOLO_AUTOINSTALL"] = "False"  # a checkpoint must never trigger `pip install`
    os.environ.setdefault("YOLO_OFFLINE", "1")  # no DNS probes, no usage events
    os.environ.setdefault("HF_HUB_OFFLINE", "1")


def harden_ultralytics() -> None:
    """Force restricted loading in the imported Ultralytics, and fail if it cannot be honoured."""
    from ultralytics.nn import tasks
    from ultralytics.utils import checks

    if not getattr(tasks, "_SafeLoad", None) or not tasks._SafeLoad.SUPPORTED:
        raise RuntimeError(
            "This Ultralytics/torch cannot load weights in restricted mode; refusing to load models."
        )
    tasks.SAFE_LOAD = True
    checks.AUTOINSTALL = False


@lru_cache(maxsize=1)
def _pins(manifest: str, modified_ns: int) -> dict[str, frozenset[str]]:
    """File name -> every SHA-256 pinned for that name, in any release or as a repo file."""
    data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    pins: dict[str, set[str]] = {}
    for files in data.get("releases", {}).values():
        for name, digest in files.items():
            pins.setdefault(name, set()).add(digest.lower())
    for name, entry in data.get("repo_files", {}).items():
        pins.setdefault(Path(name).name, set()).add(entry["sha256"].lower())
    return {name: frozenset(digests) for name, digests in pins.items()}


def pins() -> dict[str, frozenset[str]]:
    return _pins(str(MANIFEST), MANIFEST.stat().st_mtime_ns)


@lru_cache(maxsize=32)
def _digest(path: str, modified_ns: int, size: int) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256(path: Path) -> str:
    """The file's SHA-256, cached until its mtime or size changes."""
    stat = path.stat()
    return _digest(str(path.resolve()), stat.st_mtime_ns, stat.st_size)


def verify(path: Path) -> Path:
    """Return `path` if its digest is pinned for its file name; raise ModelIntegrityError if not."""
    path = Path(path)
    digest = sha256(path)
    if digest in pins().get(path.name, frozenset()):
        return path
    message = f"Model file {path.name} (sha256 {digest[:12]}…) is not pinned in scripts/release_manifest.json"
    if not ENFORCE:
        print(f"WARNING: {message}; loaded because MODEL_INTEGRITY=off", file=sys.stderr)
        return path
    log.error("%s: refused", message)
    print(f"ERROR: {message}: refused", file=sys.stderr)
    raise ModelIntegrityError(message)
