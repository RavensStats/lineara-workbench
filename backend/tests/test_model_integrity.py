"""Model files load only when pinned in scripts/release_manifest.json, in restricted mode."""

import json
import os
from unittest.mock import patch

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient

from backend.app import glyph_index, model_integrity, tablet_demo
from backend.app.main import app
from backend.app.model_integrity import ModelIntegrityError, verify

ROOT = model_integrity.ROOT


@pytest.fixture
def enforced(monkeypatch):
    """The check as production runs it (conftest turns it off for fake weights)."""
    monkeypatch.setattr(model_integrity, "ENFORCE", True)


@pytest.fixture
def manifest(monkeypatch, tmp_path, enforced):
    """A manifest pinning whatever the test writes with `pin`."""
    path = tmp_path / "release_manifest.json"
    pinned: dict[str, str] = {}

    def pin(file):
        pinned[file.name] = model_integrity.sha256(file)
        path.write_text(json.dumps({"releases": {"test": pinned}}), encoding="utf-8")
        os.utime(
            path, ns=(path.stat().st_mtime_ns + 1_000_000, path.stat().st_mtime_ns + 1_000_000)
        )
        return file

    path.write_text(json.dumps({"releases": {"test": {}}}), encoding="utf-8")
    monkeypatch.setattr(model_integrity, "MANIFEST", path)
    return pin


def test_a_pinned_file_is_accepted_and_one_changed_byte_is_refused(manifest, tmp_path, capsys):
    weights = tmp_path / "linear_a_signs.pt"
    weights.write_bytes(b"weights v1")
    assert verify(manifest(weights)) == weights
    weights.write_bytes(b"weights v2")  # same size, one byte different
    os.utime(weights, ns=(1, 1))
    with pytest.raises(ModelIntegrityError):
        verify(weights)
    assert "not pinned" in capsys.readouterr().err  # logged, so an operator can see why


def test_a_file_under_an_unknown_name_is_refused(manifest, tmp_path):
    other = tmp_path / "linear_a_signs.pt"
    other.write_bytes(b"x")
    manifest(other)
    renamed = tmp_path / "surprise.pt"
    renamed.write_bytes(b"x")
    with pytest.raises(ModelIntegrityError):
        verify(renamed)


def test_the_check_can_be_turned_off_for_local_training_only_with_a_warning(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(model_integrity, "ENFORCE", False)
    weights = tmp_path / "my_experiment.pt"
    weights.write_bytes(b"x")
    assert verify(weights) == weights
    assert "MODEL_INTEGRITY=off" in capsys.readouterr().err


def test_the_committed_baseline_and_every_release_file_are_pinned(enforced):
    assert verify(ROOT / "yolo26n.pt")
    pins = model_integrity.pins()
    for name in (
        "linear_a_signs.pt",
        "linear_a_classifier.pt",
        "linear_a_classifier.json",
        "linear_a_reader.json",
        "linear_a_bank.npz",
        "linear_a_comparer.pt",
        "glyph_embeddings.npz",
    ):
        assert pins.get(name), name


def test_replaced_weights_are_never_unpickled_and_the_demo_answers_503(
    enforced, monkeypatch, tmp_path
):
    weights = tmp_path / "linear_a_signs.pt"
    weights.write_bytes(b"not the pinned detector")
    monkeypatch.setattr(tablet_demo, "SIGN_WEIGHTS", weights)
    with patch.object(tablet_demo, "_load_model", side_effect=AssertionError("unpickled")) as load:
        with TestClient(app) as client:
            response = client.get("/tablet-demo/ht13/predictions")
    assert response.status_code == 503
    load.assert_not_called()


def test_an_unpinned_reader_config_is_refused(manifest, tmp_path, monkeypatch):
    config = tmp_path / "linear_a_reader.json"
    config.write_text(json.dumps({"version": "x"}), encoding="utf-8")
    monkeypatch.setattr(tablet_demo, "READER_CONFIG", config)
    with pytest.raises(ModelIntegrityError):
        tablet_demo.refinements(tmp_path / "linear_a_classifier.pt")


@pytest.mark.parametrize("backbone", ["dinov2", "resnet50"])
def test_only_the_classifier_backbone_may_embed_crops(tmp_path, backbone):
    """Other backbones download code or weights at run time, which nothing pins."""
    np.savez(tmp_path / "linear_a_bank.npz", signs=np.array(["A707"]), vectors=np.eye(1, 4))
    config = tmp_path / "linear_a_reader.json"
    config.write_text(
        json.dumps(
            {
                "knn": {
                    "bank": "linear_a_bank.npz",
                    "backbone": backbone,
                    "weight": 0.3,
                    "temperature": 0.02,
                }
            }
        ),
        encoding="utf-8",
    )
    tablet_demo._load_refinements.cache_clear()
    with (
        patch("la.embeddings.embedder") as embedder,
        pytest.raises(RuntimeError, match="not allowed"),
    ):
        tablet_demo._load_refinements(
            str(config), config.stat().st_mtime_ns, str(tmp_path / "c.pt")
        )
    embedder.assert_not_called()


def test_unpinned_glyph_embeddings_are_dropped_not_loaded(enforced, tmp_path):
    path = tmp_path / "glyph_embeddings.npz"
    np.savez(path, vectors=np.zeros((1, 2)))
    assert glyph_index._load_embeddings(path) is None


def test_ultralytics_loads_in_restricted_mode_without_network_side_effects():
    from ultralytics.nn import tasks
    from ultralytics.utils import checks

    assert tasks.SAFE_LOAD is True and tasks._SafeLoad.SUPPORTED
    assert checks.AUTOINSTALL is False  # a checkpoint can never trigger `pip install`
    assert os.environ["ULTRALYTICS_SAFE_LOAD"] == "1"
    assert os.environ["YOLO_OFFLINE"] == "1"


TRIGGERED = []


class Payload:
    """Unpickling this object would call TRIGGERED.append: a stand-in for arbitrary code."""

    def __reduce__(self):
        return (TRIGGERED.append, ("ran",))


def test_a_comparer_checkpoint_with_code_in_it_is_refused(tmp_path):
    from la import comparer

    bad = tmp_path / "linear_a_comparer.pt"
    torch.save({"meta": {}, "state": {}, "bank": Payload()}, bad)
    with pytest.raises(Exception, match="(?i)weights.only|unsupported|global"):
        comparer.load_checkpoint(bad)
    assert TRIGGERED == []


def test_a_comparer_checkpoint_with_numpy_arrays_loads(tmp_path):
    from la import comparer

    good = tmp_path / "linear_a_comparer.pt"
    torch.save(
        {"bank": {"vectors": np.ones((2, 3), np.float32), "is_font": np.array([True, False])}}, good
    )
    loaded = comparer.load_checkpoint(good)
    assert loaded["bank"]["vectors"].shape == (2, 3)


def test_probing_a_classifier_file_never_runs_its_code(tmp_path):
    from la import classifiers

    bad = tmp_path / "classifier.pt"
    torch.save({"arch": "resnet18", "classes": [], "state": Payload()}, bad)
    assert classifiers.is_torchvision(bad) is False
    assert TRIGGERED == []
