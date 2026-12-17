"""The SCRIPT setting: which catalogue the sign picker offers and which names the box editor saves."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import scripts
from backend.app.data_controller.correction_data_controller import catalogue_sign
from backend.app.main import app
from backend.tests.test_box_sets import copy, fake, owner, save  # noqa: F401 (fixtures)

# SCRIPT value -> (number of runes, a rune ID, its name, transliteration and first glyph)
RUNES = {
    "elder_futhark": (24, "ef_fehu", "fehu", "f", "ᚠ"),
    "younger_futhark": (16, "yf_fe", "fé", "f", "ᚠ"),
    "medieval_runes": (28, "md_e", "dotted íss", "e", "ᛂ"),
}


def catalogue(client: TestClient) -> dict[str, dict]:
    response = client.get("/corrections/catalogue")
    assert response.status_code == 200
    return {sign["sign"]: sign for sign in response.json()}


@pytest.mark.parametrize("value", ["", "linear_a", "LINEAR_A"])
def test_linear_a_is_the_default_and_unchanged(monkeypatch, value):
    monkeypatch.setenv("SCRIPT", value)
    assert scripts.active_script() == "linear_a"
    with TestClient(app) as client:
        signs = catalogue(client)
    assert signs["AB81"]["glyph"] == "\U00010642"
    assert signs["AB81"]["script"] == "linear_a" and signs["AB81"]["forms"] == []
    assert len(signs) >= 300 and not any(sign.startswith(("ef_", "yf_", "md_")) for sign in signs)
    assert catalogue_sign("ab081") == "AB81" and catalogue_sign("yf_fe") is None


def test_an_unknown_script_is_refused(monkeypatch):
    monkeypatch.setenv("SCRIPT", "klingon")
    with pytest.raises(ValueError, match="klingon"):
        scripts.active_script()


@pytest.mark.parametrize("script", list(RUNES))
def test_a_rune_script_offers_its_runes(monkeypatch, script):
    monkeypatch.setenv("SCRIPT", script)
    count, rune, name, translit, char = RUNES[script]
    with TestClient(app) as client:
        signs = catalogue(client)
    inventory = scripts.rune_inventory(script)
    assert list(signs) == [r["id"] for r in inventory]
    assert len(signs) == count
    assert "AB81" not in signs
    entry = signs[rune]
    assert entry["script"] == script and entry["reading"] == translit
    assert entry["glyph"] == entry["forms"][0] and entry["preview_url"] is None
    assert (entry["name"], entry["glyph"]) == (name, char)
    assert catalogue_sign(rune.upper()) == rune and catalogue_sign("AB81") is None


def test_younger_futhark_lists_both_forms_of_a_rune(monkeypatch):
    monkeypatch.setenv("SCRIPT", "younger_futhark")
    with TestClient(app) as client:
        assert catalogue(client)["yf_oss"]["forms"] == ["ᚬ", "ᚭ"]


@pytest.mark.parametrize("script", list(RUNES))
def test_the_box_editor_saves_a_rune_name_and_refuses_others(
    monkeypatch,
    owner,  # noqa: F811 (fixture)
    copy,  # noqa: F811 (fixture)
    fake,  # noqa: F811 (fixture)
    script,
):
    monkeypatch.setenv("SCRIPT", script)
    _count, rune, name, translit, char = RUNES[script]
    body = save(owner, copy, {"op": "update", "box_id": 2, "sign": rune.upper()}).json()
    assert body["boxes"][1]["sign"] == rune  # stored as the inventory spells it
    sign = next(s for s in body["reading"]["signs"] if s["id"] == 2)
    assert (sign["label"], sign["reading"], sign["glyph"]) == (name, translit, char)

    refused = save(owner, copy | {"version": 1}, {"op": "update", "box_id": 1, "sign": "AB81"})
    assert (refused.status_code, refused.json()["detail"]) == (
        422,
        "AB81 is not a sign in the catalogue.",
    )
    assert fake.boxes[1]["sign"] == "AB81"  # unchanged


# The inventories ship inside the backend package (the deploy image copies backend/).


@pytest.mark.parametrize("script", scripts.RUNE_SCRIPTS)
def test_every_rune_inventory_loads_from_the_backend_package(script):
    path = scripts.INVENTORIES / f"{script}.yaml"
    assert path.parent == Path(scripts.__file__).parent / "inventories" and path.is_file()
    inventory = scripts.rune_inventory(script)
    ids = [rune["id"] for rune in inventory]
    assert len(ids) == RUNES[script][0] == len(set(ids))
    assert all(rune["chars"] and rune["translit"] for rune in inventory)


def test_only_linear_a_has_a_reader(monkeypatch):
    assert scripts.has_reader("linear_a")
    assert not any(scripts.has_reader(script) for script in scripts.RUNE_SCRIPTS)
    with pytest.raises(ValueError):
        scripts.rune_inventory("linear_a")


# A rune site has no reader and needs no model file.


@pytest.fixture
def no_model_files(monkeypatch, tmp_path):
    """Every file the Linear A reader would load is absent, and model preloading is on."""
    from backend.app import tablet_demo

    for name in ("YOLO_WEIGHTS", "SIGN_WEIGHTS", "CLASSIFIER_WEIGHTS", "READER_CONFIG"):
        monkeypatch.setattr(tablet_demo, name, tmp_path / f"missing-{name.lower()}.pt")
    monkeypatch.setenv("PRELOAD_MODELS", "1")
    warmed = []
    monkeypatch.setattr(tablet_demo, "warm_up", lambda: warmed.append(True))

    def no_reader(*_args, **_kwargs):
        raise AssertionError("a rune site must not run the reader")

    monkeypatch.setattr(tablet_demo, "read_image", no_reader)
    return warmed


def test_a_rune_site_starts_without_any_model_file(monkeypatch, no_model_files):
    monkeypatch.setenv("SCRIPT", "younger_futhark")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/config").json() | {"registration_mode": None} == {
            "registration_mode": None,
            "script": "younger_futhark",
            "reader": False,
        }
        assert len(catalogue(client)) == 16
    assert no_model_files == []  # no reader to warm up


def test_linear_a_still_warms_its_reader_at_startup(monkeypatch, no_model_files):
    monkeypatch.delenv("SCRIPT", raising=False)
    with TestClient(app):
        pass
    assert no_model_files  # the background warm-up was started (it only logs if files are absent)


def test_an_unknown_script_stops_startup(monkeypatch):
    monkeypatch.setenv("SCRIPT", "klingon")
    with pytest.raises(ValueError, match="klingon"), TestClient(app):
        pass


def test_production_preflight_does_not_ask_a_rune_site_for_model_files(monkeypatch, no_model_files):
    from types import SimpleNamespace

    from backend.app import preflight

    class Database:
        def dev_accounts(self):
            return 0

        def grants(self):
            return ["GRANT SELECT, INSERT, UPDATE, DELETE ON `runes`.* TO `app`@`%`"]

    monkeypatch.setenv("SCRIPT", "younger_futhark")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "1")
    monkeypatch.setenv("REGISTRATION_MODE", "invite")
    monkeypatch.delenv("SIGN_REVIEWERS", raising=False)
    monkeypatch.delenv("MODEL_INTEGRITY", raising=False)
    docs = SimpleNamespace(docs_url=None, redoc_url=None, openapi_url=None)
    assert preflight.problems(docs, Database()) == []


def test_a_rune_upload_is_kept_unread_and_boxed_by_hand(monkeypatch, no_model_files):
    from datetime import datetime, timezone
    from io import BytesIO
    from unittest.mock import patch

    from PIL import Image

    from backend.app.auth import require_csrf
    from backend.app.model.analysis import AnalysisMetadata
    from backend.app.model.user import UserPublic

    monkeypatch.setenv("SCRIPT", "younger_futhark")
    buffer = BytesIO()
    Image.new("RGB", (40, 30), "white").save(buffer, format="PNG")
    saved = []

    def keep(user_id, filename, image_format, size_bytes, result, **_):
        saved.append(result)
        return AnalysisMetadata(
            id=1,
            created_at=datetime.now(timezone.utc),
            filename=filename,
            format=image_format,
            size_bytes=size_bytes,
        )

    app.dependency_overrides[require_csrf] = lambda: UserPublic(id=1, email="a@b.c", username="a")
    try:
        with (
            patch(
                "backend.app.data_controller.analysis_data_controller.AnalysisDataController.save_analysis",
                side_effect=keep,
            ),
            TestClient(app) as client,
        ):
            response = client.post(
                "/analysis", files={"file": ("stone.png", buffer.getvalue(), "image/png")}
            )
    finally:
        app.dependency_overrides.pop(require_csrf, None)
    assert response.status_code == 200
    body = response.json()
    assert (body["width"], body["height"], body["trained"], body["signs"]) == (40, 30, False, [])
    assert body["model_version"] is None and "box editor" in body["summary"]
    assert saved and saved[0].signs == []
