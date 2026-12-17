import hashlib
import io
import json
import urllib.error

import pytest

from scripts import fetch_models

TAG = "test-release"
NAMES = fetch_models.ASSETS + fetch_models.OPTIONAL[:2]


def asset(index, name):
    return {"name": name, "url": f"https://api.github.test/assets/{index}", "size": len(name)}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def github(monkeypatch, tmp_path):
    """A fake GitHub whose release holds the required files plus two optional ones; each
    asset's bytes are its own name, and the manifest pins those bytes."""
    monkeypatch.setattr(fetch_models, "MODELS", tmp_path / "models")
    monkeypatch.setattr(fetch_models, "ROOT", tmp_path)
    monkeypatch.setattr(fetch_models, "token", lambda: None)
    monkeypatch.setattr("sys.argv", ["fetch_models.py", "--tag", TAG])
    state = {
        "assets": [asset(i, name) for i, name in enumerate(NAMES)],
        "bytes": {name: name.encode() for name in NAMES},
    }
    monkeypatch.setitem(
        fetch_models.MANIFEST["releases"], TAG, {n: digest(n.encode()) for n in NAMES}
    )
    requests = []

    def urlopen(req):
        requests.append(req)
        if "/releases/tags/" in req.full_url:
            return io.BytesIO(json.dumps({"assets": state["assets"]}).encode())
        name = next(a["name"] for a in state["assets"] if a["url"] == req.full_url)
        return io.BytesIO(state["bytes"][name])

    monkeypatch.setattr(fetch_models.urllib.request, "urlopen", urlopen)
    state["requests"] = requests
    return state


def test_downloads_and_checks_every_file(github):
    assert fetch_models.main() == 0
    for name in NAMES:
        assert (fetch_models.MODELS / name).read_bytes() == name.encode()
    assert not list(fetch_models.MODELS.glob("*.part"))


def test_minimal_downloads_only_the_detector_and_classifier(github, monkeypatch):
    monkeypatch.setattr("sys.argv", ["fetch_models.py", "--tag", TAG, "--minimal"])
    assert fetch_models.main() == 0
    assert sorted(p.name for p in fetch_models.MODELS.iterdir()) == sorted(fetch_models.ASSETS)


def test_a_file_that_differs_from_its_pin_is_refused(github, capsys):
    github["bytes"]["linear_a_signs.pt"] = b"tampered"
    github["assets"][0]["size"] = len(b"tampered")
    assert fetch_models.main() == 1
    assert "does not match its pinned SHA-256" in capsys.readouterr().err
    assert not (fetch_models.MODELS / "linear_a_signs.pt").exists()
    assert not list(fetch_models.MODELS.glob("*.part"))


def test_a_release_without_pins_is_refused_before_any_download(github, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["fetch_models.py", "--tag", "unknown-release"])
    assert fetch_models.main() == 1
    assert "release_manifest.json" in capsys.readouterr().err
    assert github["requests"] == []


def test_a_correct_file_already_present_is_kept(github):
    fetch_models.MODELS.mkdir()
    (fetch_models.MODELS / "linear_a_signs.pt").write_bytes(b"linear_a_signs.pt")
    assert fetch_models.main() == 0
    downloads = [r for r in github["requests"] if "/assets/" in r.full_url]
    assert len(downloads) == len(NAMES) - 1


def test_a_wrong_file_already_present_is_refused(github, capsys):
    fetch_models.MODELS.mkdir()
    (fetch_models.MODELS / "linear_a_signs.pt").write_bytes(b"mine")
    assert fetch_models.main() == 1
    assert "--force" in capsys.readouterr().err


def test_incomplete_download_is_discarded(github):
    github["assets"][0]["size"] = 10**6
    assert fetch_models.main() == 1
    assert not (fetch_models.MODELS / fetch_models.ASSETS[0]).exists()
    assert not list(fetch_models.MODELS.glob("*.part"))


def test_no_token_is_sent_by_default(github):
    assert fetch_models.main() == 0
    assert all(not req.has_header("Authorization") for req in github["requests"])
    assert all(not req.unredirected_hdrs for req in github["requests"])


def test_a_token_is_never_forwarded_on_a_redirect(github, monkeypatch):
    monkeypatch.setattr(fetch_models, "token", lambda: "secret")
    assert fetch_models.main() == 0
    for req in github["requests"]:
        assert req.unredirected_hdrs == {"Authorization": "token secret"}
        assert "Authorization" not in req.headers  # plain headers are the ones copied to a redirect


def test_the_token_comes_only_from_the_environment(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert fetch_models.token() is None
    monkeypatch.setenv("GH_TOKEN", "from-env")
    assert fetch_models.token() == "from-env"


def test_missing_release_is_reported(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(fetch_models, "MODELS", tmp_path / "models")
    monkeypatch.setattr("sys.argv", ["fetch_models.py"])

    def not_found(req):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(fetch_models.urllib.request, "urlopen", not_found)
    assert fetch_models.main() == 1
    assert "HTTP 404" in capsys.readouterr().err


def test_the_default_release_is_this_projects_reader(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch_models, "fetch", lambda tag, minimal, force: calls.append(tag))
    monkeypatch.setattr("sys.argv", ["fetch_models.py"])
    assert fetch_models.main() == 0
    assert calls == ["lineara-reader-v2"]
    assert fetch_models.MANIFEST["repo"] == "RavensStats/lineara-workbench"


def test_every_pinned_release_lists_the_required_files():
    for tag, files in fetch_models.MANIFEST["releases"].items():
        if tag.startswith("lineara-reader"):
            assert set(fetch_models.ASSETS) <= set(files)
        assert all(len(sha) == 64 for sha in files.values())
