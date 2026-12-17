"""Download the trained sign reader into models/ from this project's GitHub release.

    python scripts/fetch_models.py                 # release lineara-reader-v2 (the full reader)
    python scripts/fetch_models.py --minimal       # only the detector and classifier

The releases are public and immutable, so no token is needed. Every file is checked against
the SHA-256 in scripts/release_manifest.json, including files already in models/: a file
whose digest differs is refused, never loaded. Files already present and correct are kept
unless --force is given.

MODELS_REPO (owner/name) reads the release from another repository; its files must still
match the manifest. GITHUB_TOKEN or GH_TOKEN is sent only if set, and never to the storage
host GitHub redirects downloads to.
"""

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads(
    (Path(__file__).with_name("release_manifest.json")).read_text(encoding="utf-8")
)
# The release the weights come from; MODELS_REPO overrides it (owner/name).
REPO = os.getenv("MODELS_REPO", MANIFEST["repo"])
TAG = "lineara-reader-v2"
ASSETS = ("linear_a_signs.pt", "linear_a_classifier.pt", "linear_a_classifier.json")
# Downloaded when the release has them: the reader refinements the app uses when present
# (scripts/build_reader.py) and the glyph pane's similarity embeddings (scripts/build_glyph_embeddings.py).
OPTIONAL = (
    "linear_a_reader.json",
    "linear_a_bank.npz",
    "linear_a_comparer.pt",
    "glyph_embeddings.npz",
)
MODELS = ROOT / "models"


class FetchError(Exception):
    """A release could not be read, a download failed, or a file is not the pinned one."""


def token() -> str | None:
    """A token from the environment only; the git credential store is never read."""
    return os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or None


def request(url: str, auth: str | None, accept: str) -> urllib.request.Request:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "workbench-fetch"})
    if auth:
        # Unredirected: GitHub answers asset downloads with a redirect to its storage host,
        # which must not receive the token.
        req.add_unredirected_header("Authorization", f"token {auth}")
    return req


def pins(tag: str) -> dict[str, str]:
    """File name -> SHA-256 for a release, from the manifest."""
    if tag not in MANIFEST["releases"]:
        raise FetchError(
            f"Release {tag} is not in scripts/release_manifest.json: add its digests first"
        )
    return MANIFEST["releases"][tag]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def release(tag: str, auth: str | None) -> dict[str, dict]:
    """The release's assets by name."""
    try:
        with urllib.request.urlopen(
            request(
                f"https://api.github.com/repos/{REPO}/releases/tags/{tag}",
                auth,
                "application/vnd.github+json",
            )
        ) as response:
            return {asset["name"]: asset for asset in json.load(response)["assets"]}
    except urllib.error.HTTPError as error:
        raise FetchError(f"Cannot read release {tag} of {REPO}: HTTP {error.code}") from error
    except urllib.error.URLError as error:
        raise FetchError(f"Cannot reach GitHub: {error.reason}") from error


def download(asset: dict, target: Path, expected: str, auth: str | None) -> None:
    """Download to target.part, check size and SHA-256, then move into place."""
    partial = target.with_suffix(target.suffix + ".part")
    try:
        with urllib.request.urlopen(
            request(asset["url"], auth, "application/octet-stream")
        ) as response:
            partial.write_bytes(response.read())
        if partial.stat().st_size != asset["size"]:
            raise FetchError(f"Download of {asset['name']} was incomplete")
        if sha256(partial) != expected:
            raise FetchError(f"{asset['name']} does not match its pinned SHA-256: refused")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def fetch(tag: str = TAG, minimal: bool = False, force: bool = False, log=print) -> None:
    expected = pins(tag)
    auth = token()
    assets = release(tag, auth)
    missing = [name for name in ASSETS if name not in assets]
    if missing:
        raise FetchError(f"Release {tag} lacks {', '.join(missing)}")
    names = ASSETS if minimal else ASSETS + tuple(name for name in OPTIONAL if name in assets)
    unpinned = [name for name in names if name not in expected]
    if unpinned:
        raise FetchError(f"No pinned SHA-256 for {', '.join(unpinned)} in release {tag}")

    MODELS.mkdir(exist_ok=True)
    for name in names:
        target = MODELS / name
        if target.is_file() and not force:
            if sha256(target) != expected[name]:
                raise FetchError(
                    f"{target.relative_to(ROOT)} is not the pinned file: rerun with --force"
                )
            log(f"kept       {target.relative_to(ROOT)} (checked)")
            continue
        download(assets[name], target, expected[name], auth)
        log(f"downloaded {target.relative_to(ROOT)} ({assets[name]['size']:,} bytes, checked)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", default=TAG, help=f"release tag (default: {TAG})")
    parser.add_argument("--minimal", action="store_true", help="only the detector and classifier")
    parser.add_argument(
        "--force", action="store_true", help="download files that are already present"
    )
    args = parser.parse_args()
    try:
        fetch(args.tag, args.minimal, args.force)
    except FetchError as error:
        print(error, file=sys.stderr)
        return 1
    print("Restart the backend to load the models.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
