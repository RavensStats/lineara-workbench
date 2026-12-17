"""The writing system the workbench names signs in, chosen with the SCRIPT setting.

`linear_a` (the default) is the Linear A catalogue built from the sign reader and Unicode.
The rune scripts take their catalogue from the inventories in backend/app/inventories/, one file
per SCRIPT value (`<script>.yaml`), shipped inside the backend package so every image has them:
one entry per rune, with its ID (e.g. `yf_fe`), name, transliteration and Unicode forms.

Only Linear A has a sign reader. With a rune script no reader runs on an upload: the scholar
draws and names the boxes in the box editor, and no model file is needed.
"""

import os
from functools import lru_cache
from pathlib import Path

import yaml

LINEAR_A = "linear_a"
INVENTORIES = Path(__file__).resolve().parent / "inventories"
RUNE_SCRIPTS = ("elder_futhark", "younger_futhark", "medieval_runes")
SCRIPTS = (LINEAR_A, *RUNE_SCRIPTS)


def active_script() -> str:
    """The SCRIPT setting; an unknown value is refused rather than silently read as Linear A."""
    script = os.getenv("SCRIPT", "").strip().lower() or LINEAR_A
    if script not in SCRIPTS:
        raise ValueError(f"SCRIPT={script!r} is not one of {', '.join(SCRIPTS)}.")
    return script


def has_reader(script: str | None = None) -> bool:
    """Whether uploads are read by a sign reader: only Linear A has one."""
    return (script or active_script()) == LINEAR_A


def check() -> str:
    """The SCRIPT setting, with its inventory loaded: raises ValueError or OSError at startup
    instead of on the first request."""
    script = active_script()
    if script != LINEAR_A and not rune_inventory(script):
        raise ValueError(f"The {script} inventory has no runes.")
    return script


@lru_cache(maxsize=len(RUNE_SCRIPTS))
def rune_inventory(script: str) -> tuple[dict, ...]:
    """The runes of a rune script, in inventory order: id, name, translit, chars (one per form)."""
    if script not in RUNE_SCRIPTS:
        raise ValueError(f"{script!r} is not a rune script.")
    data = yaml.safe_load((INVENTORIES / f"{script}.yaml").read_text("utf-8"))
    return tuple(
        {
            "id": sign["id"],
            "name": sign["name"],
            "translit": sign["translit"],
            "chars": [form["char"] for form in sign["forms"]],
        }
        for sign in data["signs"]
    )
