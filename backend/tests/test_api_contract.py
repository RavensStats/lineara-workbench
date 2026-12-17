"""The committed OpenAPI snapshot is the contract the frontend tests check against.

After an intentional API change, regenerate it and commit the result:

    UPDATE_API_CONTRACT=1 uv run --project backend python -m pytest backend/tests/test_api_contract.py

The snapshot does not depend on the Python version: FastAPI describes a response by its HTTP
reason phrase, and Python 3.13 renamed two of them (RFC 9110). `render` writes the RFC 9110
names whichever Python generates it, so 3.12 (CI) and 3.14 produce the same file.
"""

import json
import os
from pathlib import Path

from backend.app.main import app

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.json"

# Reason phrases that differ between Python versions -> the one the contract uses.
REASON_PHRASES = {
    "413": {"Request Entity Too Large": "Content Too Large"},
    "422": {"Unprocessable Entity": "Unprocessable Content"},
}


def normalise(schema: dict) -> dict:
    """Give version-dependent response descriptions one spelling (changes `schema` in place)."""
    for operations in schema.get("paths", {}).values():
        for operation in operations.values():
            if not isinstance(operation, dict):
                continue
            for code, response in operation.get("responses", {}).items():
                renamed = REASON_PHRASES.get(str(code), {})
                if isinstance(response, dict) and response.get("description") in renamed:
                    response["description"] = renamed[response["description"]]
    return schema


def render(schema: dict) -> str:
    return json.dumps(normalise(schema), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_openapi_matches_committed_contract():
    current = render(app.openapi())
    if os.getenv("UPDATE_API_CONTRACT") == "1":
        CONTRACT.parent.mkdir(exist_ok=True)
        CONTRACT.write_text(current, encoding="utf-8")
    assert CONTRACT.is_file(), "contract/openapi.json is missing; see this file's docstring"
    assert CONTRACT.read_text(encoding="utf-8") == current, (
        "The API no longer matches contract/openapi.json. If the change is intended, "
        "regenerate the contract (see this file's docstring) and check the frontend tests."
    )


def test_reason_phrases_are_the_same_on_every_python():
    old = {
        "paths": {
            "/x": {
                "post": {
                    "responses": {
                        "413": {"description": "Request Entity Too Large"},
                        "422": {"description": "Unprocessable Entity"},
                        "200": {"description": "Successful Response"},
                    }
                }
            }
        }
    }
    new = {
        "paths": {
            "/x": {
                "post": {
                    "responses": {
                        "413": {"description": "Content Too Large"},
                        "422": {"description": "Unprocessable Content"},
                        "200": {"description": "Successful Response"},
                    }
                }
            }
        }
    }
    assert render(old) == render(new)
