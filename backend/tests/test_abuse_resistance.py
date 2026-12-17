"""Public endpoints do bounded work: a cached demo, inference refused (not queued) when busy,
one-pass edition search and capped pages. Thumbnails: test_glyph_routes.py; exports and CSV
safety: test_edition_export.py; reading without fetching: test_reading.py."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
from fastapi.testclient import TestClient
from ultralytics.engine.results import Results

from backend.app import glyph_index, tablet_demo
from backend.app.main import app
from backend.app.routes import edition_routes
from backend.tests.test_analysis_routes import image_bytes


def empty_result():
    return Results(
        np.zeros((20, 10, 3), dtype=np.uint8),
        path=str(tablet_demo.HT13_IMAGE),
        names={0: "object"},
        boxes=np.empty((0, 6)),
    )


@pytest.mark.parametrize(
    "given, snapped",
    [
        (0.001, 0.05),
        (0.07, 0.05),
        (0.08, 0.1),
        (0.25, 0.25),
        (0.26, 0.25),
        (0.274, 0.25),
        (0.276, 0.3),
        (1.0, 1.0),
    ],
)
def test_demo_confidence_snaps_to_steps_of_five_hundredths(given, snapped):
    assert tablet_demo.snap_confidence(given) == snapped


def test_the_public_demo_reads_once_per_confidence_step(monkeypatch, tmp_path):
    monkeypatch.setattr(tablet_demo, "SIGN_WEIGHTS", tmp_path / "missing.pt")
    with patch.object(tablet_demo, "ht13_result", return_value=empty_result()) as read:
        with TestClient(app) as client:
            for confidence in (0.25, 0.26, 0.24, 0.251, 0.25):
                assert (
                    client.get(
                        "/tablet-demo/ht13/predictions", params={"confidence": confidence}
                    ).status_code
                    == 200
                )
            assert read.call_count == 1
            assert read.call_args.kwargs["confidence"] == 0.25
            client.get("/tablet-demo/ht13/predictions", params={"confidence": 0.5})
            assert read.call_count == 2


def test_the_annotated_demo_image_is_cached_too(monkeypatch, tmp_path):
    monkeypatch.setattr(tablet_demo, "SIGN_WEIGHTS", tmp_path / "missing.pt")
    with patch.object(tablet_demo, "annotate_ht13", return_value=b"png") as draw:
        with TestClient(app) as client:
            bodies = {
                client.get("/tablet-demo/ht13", params={"confidence": c}).content
                for c in (0.3, 0.31, 0.29)
            }
    assert bodies == {b"png"} and draw.call_count == 1


@pytest.fixture
def reader_in_use(monkeypatch):
    """Another request holds the reader; waiting is cut short so the test is quick."""
    monkeypatch.setattr(tablet_demo, "INFERENCE_WAIT_SECONDS", 0.05)
    assert tablet_demo.INFERENCE_LOCK.acquire(timeout=1)
    yield
    tablet_demo.INFERENCE_LOCK.release()


def test_a_busy_reader_refuses_the_demo_with_503_instead_of_queueing(
    reader_in_use, monkeypatch, tmp_path
):
    monkeypatch.setattr(tablet_demo, "SIGN_WEIGHTS", tmp_path / "missing.pt")
    with patch.object(tablet_demo, "_load_model") as load, TestClient(app) as client:
        response = client.get("/tablet-demo/ht13/predictions", params={"confidence": 0.4})
        annotated = client.get("/tablet-demo/ht13", params={"confidence": 0.4})
    assert response.status_code == annotated.status_code == 503
    assert response.json()["detail"] == "The reader is busy. Please try again in a moment."
    assert response.headers["retry-after"] == "5"
    load.assert_not_called()


def test_every_inference_entry_point_gives_up_when_busy(reader_in_use, monkeypatch, tmp_path):
    monkeypatch.setattr(tablet_demo, "SIGN_WEIGHTS", tmp_path / "missing.pt")
    with pytest.raises(tablet_demo.ReaderBusy):
        tablet_demo.read_image(np.zeros((8, 8, 3), dtype=np.uint8))
    classifier = tmp_path / "linear_a_classifier.pt"
    classifier.write_bytes(b"x")
    monkeypatch.setattr(tablet_demo, "CLASSIFIER_WEIGHTS", classifier)
    monkeypatch.setattr(glyph_index.glyphembed, "ink_from_png_bytes", lambda data: np.zeros((4, 4)))
    with pytest.raises(tablet_demo.ReaderBusy):
        glyph_index.embed_crop(b"png")
    monkeypatch.setattr(tablet_demo, "active_classifier", lambda: classifier)
    result = SimpleNamespace(
        boxes=SimpleNamespace(xyxy=SimpleNamespace(tolist=lambda: [[0, 0, 1, 1]])),
        orig_img=np.zeros((4, 4, 3), dtype=np.uint8),
    )
    monkeypatch.setattr(tablet_demo, "sign_catalogue", lambda weights: {})
    with pytest.raises(tablet_demo.ReaderBusy):
        tablet_demo.name_signs(result)


def test_an_upload_finding_the_reader_busy_gets_503(monkeypatch):
    from backend.app.auth import require_csrf
    from backend.app.model.user import UserPublic

    app.dependency_overrides[require_csrf] = lambda: UserPublic(id=1, email="a@b.ch", username="a")
    try:
        with (
            patch.object(
                tablet_demo, "read_image", side_effect=tablet_demo.ReaderBusy("The reader is busy.")
            ),
            TestClient(app) as client,
        ):
            response = client.post(
                "/analysis", files={"file": ("t.png", image_bytes("PNG"), "image/png")}
            )
    finally:
        app.dependency_overrides.pop(require_csrf, None)
    assert response.status_code == 503 and response.headers["retry-after"] == "5"


class StateOnly:
    """An editions store that only answers the one-pass query: the per-tablet ones fail."""

    def __init__(self, state):
        self.state = state

    def released_state(self):
        return self.state

    def __getattr__(self, name):
        raise AssertionError(f"{name} queried per tablet")


def row(release_id, slug="HT-1"):
    return {
        "id": release_id,
        "tablet_slug": slug,
        "set_id": 1,
        "number": 1,
        "title": "t",
        "notes": None,
        "version": 1,
        "width": 10,
        "height": 10,
        "boxes": [],
        "merged_from": [],
        "contributors": [],
        "created_at": __import__("datetime").datetime(2026, 1, release_id),
        "owner": "o",
        "everyone": "view",
        "owner_id": 1,
    }


def test_accepted_editions_are_found_in_one_pass():
    store = StateOnly(
        {
            "HT-1": {
                "releases": [row(1), row(2)],
                "counts": {1: (1, 0), 2: (3, 1)},
                "override": None,
            },
            "HT-2": {
                "releases": [row(3, "HT-2"), row(4, "HT-2")],
                "counts": {3: (5, 0)},
                "override": {
                    "release_id": 4,
                    "admin": "boss",
                    "comment": "c",
                    "created_at": row(4)["created_at"],
                },
            },
            "HT-3": {
                "releases": [row(5, "HT-3")],
                "counts": {},
                "override": None,
            },  # no votes: none accepted
        }
    )
    accepted = edition_routes.accepted_releases(store)
    assert {slug: found["id"] for slug, found in accepted.items()} == {"HT-1": 2, "HT-2": 4}


def page_parameters():
    schema = json.loads(json.dumps(app.openapi()))
    components = schema["components"]["schemas"]
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            for parameter in operation.get("parameters", []):
                if parameter["in"] == "query":
                    yield f"{method.upper()} {path}", parameter["name"], parameter["schema"]
            for content in operation.get("requestBody", {}).get("content", {}).values():
                ref = content.get("schema", {}).get("$ref", "")
                for name, prop in (
                    components.get(ref.split("/")[-1], {}).get("properties", {}).items()
                ):
                    yield f"{method.upper()} {path}", name, prop


def test_every_page_size_and_offset_is_capped():
    """A new list endpoint must cap its page size (and offset), or this fails."""
    seen = 0
    for route, name, schema in page_parameters():
        if name in ("limit", "offset", "page_size", "per_page", "width"):
            seen += 1
            assert "maximum" in schema, f"{route}: {name} has no maximum"
            if name == "limit":
                assert schema["maximum"] <= 500, f"{route}: limit above 500"
    assert seen > 15
