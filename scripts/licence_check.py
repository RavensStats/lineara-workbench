"""Fail CI when a runtime dependency has a licence the MIT-licensed repo cannot take on.

    python3 scripts/licence_check.py --npm package-lock.json frontend/package-lock.json
    uv run --project backend --no-sync python scripts/licence_check.py --python

--npm reads the licence recorded for each production (non-dev) package in the lockfile.
--python checks every distribution installed in the interpreter running this script.
Strong copyleft (GPL, AGPL, SSPL) and non-commercial licences fail the check unless the
package is in ALLOWED below with the reason. LGPL and MPL are weak copyleft and pass.
Packages with no recorded licence are listed but do not fail. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from importlib import metadata

# Each entry needs a reason: adding one is a licensing decision, reviewed in the PR.
ALLOWED = {
    # Known and documented in NOTICE.md: the sign reader runs on Ultralytics YOLO.
    "ultralytics": "AGPL-3.0, documented in NOTICE.md",
    "ultralytics-thop": "AGPL-3.0, an Ultralytics dependency, documented in NOTICE.md",
    "ultralytics-platform": "AGPL-3.0, an Ultralytics dependency, documented in NOTICE.md",
    # Oracle's MySQL driver: GPL-2.0 with the Universal FOSS Exception, which lets
    # MIT-licensed programs use it unchanged. Documented in NOTICE.md.
    "mysql-connector-python": "GPL-2.0 with Universal FOSS Exception, documented in NOTICE.md",
}

WEAK = re.compile(
    r"\S*GPL\S* WITH (GCC|Classpath)-exception\S*|LGPL|Lesser General Public|Library General Public",
    re.IGNORECASE,
)
DENIED = re.compile(
    r"\bA?GPL\b|AGPL|GPL-?[23]|General Public Licen[cs]e|Affero|SSPL|Server Side Public"
    r"|Non-?Commercial|\bNC\b|-NC-|BUSL|Business Source",
    re.IGNORECASE,
)


def denied(licence: str) -> bool:
    """True when the licence text names a strong copyleft or non-commercial licence."""
    # An "or" choice that includes a permissive option is fine (e.g. "MIT OR GPL-3.0").
    options = re.split(r"\s+OR\s+|\s*/\s*|\s*;\s*", licence)
    return all(DENIED.search(WEAK.sub("", option)) for option in options if option.strip())


def npm_licences(lockfile: str) -> dict[str, str]:
    with open(lockfile, encoding="utf-8") as handle:
        packages = json.load(handle)["packages"]
    found = {}
    for path, entry in packages.items():
        if not path or entry.get("dev") or entry.get("link"):
            continue
        name = entry.get("name") or path.rsplit("node_modules/", 1)[-1]
        licence = entry.get("license") or ""
        found[name] = licence if isinstance(licence, str) else json.dumps(licence)
    return found


def python_licence(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    classifiers = [
        c.split("::")[-1].strip()
        for c in meta.get_all("Classifier") or []
        if c.startswith("License ::")
    ]
    if classifiers:
        return " OR ".join(classifiers)
    # The License field sometimes holds the whole licence text, which can quote other
    # licences (bundled runtime notices); only a short value is a licence name.
    licence = (meta.get("License") or "").strip()
    return licence if len(licence) <= 80 else ""


def python_licences() -> dict[str, str]:
    return {
        dist.metadata["Name"].lower(): python_licence(dist) for dist in metadata.distributions()
    }


def check(source: str, licences: dict[str, str]) -> int:
    failures = 0
    for name, licence in sorted(licences.items()):
        if not licence:
            print(f"note    {source}: {name} records no licence")
        elif denied(licence):
            if name.lower() in ALLOWED:
                print(f"allowed {source}: {name} ({licence}): {ALLOWED[name.lower()]}")
            else:
                print(f"FAIL    {source}: {name} ({licence})")
                failures += 1
    print(f"{source}: {len(licences)} packages, {failures} not allowed")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--npm", nargs="*", default=[], metavar="LOCKFILE")
    parser.add_argument("--python", action="store_true", help="check this interpreter's packages")
    args = parser.parse_args()
    failures = sum(check(lockfile, npm_licences(lockfile)) for lockfile in args.npm)
    if args.python:
        failures += check("python", python_licences())
    if failures:
        print(
            "\nA dependency's licence conflicts with this MIT repo. Replace it, or add it to "
            "ALLOWED in scripts/licence_check.py with the reason and a NOTICE.md entry.",
            file=sys.stderr,
        )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
