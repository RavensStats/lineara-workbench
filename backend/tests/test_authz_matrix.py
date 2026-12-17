"""Who may call what: every route in the API contract, called as each kind of user, must answer
the status checked in to backend/tests/authz_matrix.json.

The world is small and in memory: an edition of HT-1 owned by `owner`, shared at view with
`viewer` and at edit with `editor`, released once, with a comment, a change and a vote. Data
the fakes do not hold comes from a database that is down (503), so a 503 means "got past the
access checks". Request bodies are valid where it matters (BODIES), so a 422 does not hide a
403.

A route added to the API without an entry fails this test. After an intended change, regenerate
the table, then read its diff before committing it:

    UPDATE_AUTHZ_MATRIX=1 uv run --project backend python -m pytest backend/tests/test_authz_matrix.py

Also: every route that changes something refuses a request without the CSRF token, unless it is
listed in NO_CSRF with the reason.
"""

import json
import os
import re
from contextlib import ExitStack
from pathlib import Path

import mysql.connector
import pytest
from fastapi.testclient import TestClient

from backend.app import corpus_download, reading
from backend.app.data_controller import user_data_controller
from backend.app.auth import COOKIE_NAME, csrf_token, token_hash
from backend.app.data_controller.user_data_controller import UserDataController
from backend.app.main import app
from backend.app import rate_limit
from backend.app.rate_limit import Backoff, KnownClients, RateLimit
from backend.app.model.user import Account
from backend.app.routes import tablet_demo_routes
from backend.app.routes.box_set_routes import get_box_set_data_controller
from backend.app.routes.edition_routes import get_edition_data_controller
from backend.app.routes.notification_routes import (
    get_notification_data_controller as notifications_dependency,
)
from backend.tests.test_box_sets import FakeController
from backend.tests.test_corpus_tablets import corpus_index, tracing  # noqa: F401  (fixtures)
from backend.tests.test_editions import USERS, FakeEditions
from backend.tests.test_notifications import FakeNotifications

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.json"
MATRIX = Path(__file__).resolve().parent / "authz_matrix.json"

# role -> (user id, admin, reviewer); None is a visitor without a session.
ROLES = {
    "anonymous": None,
    "user": (12, False, False),
    "owner": (7, False, False),
    "shared_view": (8, False, False),
    "shared_edit": (9, False, False),
    "reviewer": (10, False, True),
    "admin": (11, True, False),
}
NAMES = {**USERS, 12: "stranger"}

# Path parameters: the world's ids.
PARAMS = {
    "set_id": "1",
    "user_id": "8",
    "analysis_id": "12",
    "comment_id": "1",
    "change_id": "1",
    "release_id": "1",
    "slug": "HT-1",
    "sign": "AB01",
    "position": "1",
    "discussion_id": "1",
    "annotation_id": "1",
    "correction_id": "1",
    "version": "v1",
    "fmt": "json",
    "sign_id": "1",
    "request_id": "1",
    "invite_id": "1",
}

BOX = {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.2}
REASON = "A reason long enough for the rules"
# Valid bodies, so that a refused body (422) does not hide an access check made after it.
BODIES = {
    "DELETE /users/me": {"password": "a password"},
    "PATCH /admin/users/{user_id}": {"reviewer": True},
    "PUT /admin/users/{user_id}/voting": {"can_vote": False, "reason": REASON},
    "POST /admin/users/{user_id}/suspend": {"reason": REASON},
    "POST /admin/users/{user_id}/unsuspend": {"reason": REASON},
    "POST /analysis/{analysis_id}/corrections": {"sign_id": 1, "uncertain": True},
    "POST /box-sets": {"tablet": "HT-1", "start": "scholar"},
    "PATCH /box-sets/{set_id}": {
        "version": 1,
        "changes": [{"op": "add", "box": BOX, "sign": "AB01"}],
    },
    "POST /box-sets/{set_id}/changes/{change_id}/revert": {"version": 1},
    "POST /box-sets/{set_id}/comments": {"body": "A comment"},
    "PUT /box-sets/{set_id}/everyone": {"permission": "comment"},
    "POST /box-sets/{set_id}/releases": {"version": 1},
    "PUT /box-sets/{set_id}/shares/{user_id}": {"permission": "comment"},
    "POST /community/discussions": {"analysis_id": 12, "title": "A discussion"},
    "POST /community/discussions/{discussion_id}/comments": {"body": "A comment"},
    "PUT /community/discussions/{discussion_id}/vote": {"value": 1},
    "POST /corrections/{correction_id}/review": {"decision": "approved"},
    "POST /glyphs/seen": {"tablet": "HT-1", "position": 1},
    "POST /glyphs/{sign}/annotations": {"body": "A note", "targets": []},
    "POST /notifications/read": {},
    "PUT /tablets/{slug}/edition-override": {"release_id": 1, "comment": REASON},
    "POST /tablets/{slug}/edition-override/clear": {"comment": REASON},
    "PUT /tablets/{slug}/vote": {"release_id": 1},
    "POST /users/login": {"username": "nobody", "password": "wrong"},
    "POST /users/me/analyses/{analysis_id}/comments": {"body": "A comment"},
    "POST /admin/invites": {"email": "new@example.com"},
    "POST /invites/requests": {"name": "A Scholar", "email": "new@example.com", "reason": REASON},
    "POST /invites/check": {"token": "t" * 43},
    "POST /users/me/password": {"current_password": "wrong", "new_password": "a-new-password"},
    "POST /users/password-reset": {"token": "t" * 43, "new_password": "a-new-password"},
    "POST /users/password-reset/check": {"token": "t" * 43},
    "POST /users/register": {
        "email": "new@example.com",
        "username": "newcomer",
        "password": "secret-pass",
    },
}

# Routes that change something but need no CSRF token, and why.
NO_CSRF = {
    "POST /users/login": "no session yet; needs the X-Requested-With header instead",
    "POST /users/register": "no session yet; needs the X-Requested-With header instead",
    "POST /invites/requests": "no session yet; needs the X-Requested-With header instead",
    "POST /invites/check": "no session; reads the token's email, changes nothing, plus X-Requested-With",
    "POST /users/password-reset": "no session; the one-time token is the credential, plus X-Requested-With",
    "POST /users/password-reset/check": "no session; reads the token's account, changes nothing",
    "POST /glyphs/sketch": "public search: reads an image, changes nothing",
    "POST /glyphs/{sign}/occurrences/search": "public search: reads an image, changes nothing",
}


def routes() -> list[tuple[str, str]]:
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return sorted(
        (method.upper(), path)
        for path, operations in contract["paths"].items()
        for method in operations
    )


def world():
    """Fresh fakes for one request."""
    boxes = FakeController()
    boxes.usernames.update(NAMES)
    set_id = boxes.create_edition(
        7,
        "HT-1",
        "Agreed",
        1000,
        500,
        [
            {
                "box": BOX,
                "sign": "AB77",
                "origin": "scholar",
                "source_kind": "copy",
                "source_set_id": 99,
                "source_box_id": 1,
                "source_version": 2,
                "source_author_id": 8,
            }
        ],
        [{"key": "scholar", "kind": "scholar"}],
    )
    assert set_id == 1
    boxes.share_rows[(1, 8)] = "view"
    boxes.share_rows[(1, 9)] = "edit"
    editions = FakeEditions(boxes)
    for user_id in NAMES:
        editions.users.setdefault(
            user_id, {"can_vote": True, "old_enough": True, "is_reviewer": False}
        )
    return boxes, editions, FakeNotifications()


def client_for(role: str, csrf: bool = True) -> TestClient:
    client = TestClient(
        app,
        raise_server_exceptions=bool(os.getenv("AUTHZ_DEBUG")),
        headers={"X-Requested-With": "ASE"},
    )
    return as_role(client, role, csrf)


def as_role(client: TestClient, role: str, csrf: bool = True) -> TestClient:
    """Set the client's session cookie and CSRF header for `role` (again: a logout may clear them)."""
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    if ROLES[role] is not None:
        token = f"{ROLES[role][0]}".rjust(43, "m")
        client.cookies.set(COOKIE_NAME, token)
        if csrf:
            client.headers["X-CSRF-Token"] = csrf_token(token)
    return client


def call(client: TestClient, method: str, path: str):
    url = re.sub(r"\{(\w+)\}", lambda match: PARAMS[match.group(1)], path)
    key = f"{method} {path}"
    if method == "GET":
        return client.get(url)
    if key in BODIES:
        return client.request(method, url, json=BODIES[key])
    return client.request(method, url)


def reset_limits():
    """Every rate limit and lockout, so one role's calls never change another's answer."""
    for limit in vars(rate_limit).values():
        if isinstance(limit, (RateLimit, Backoff, KnownClients)):
            limit.reset()


@pytest.fixture
def stage(monkeypatch, tmp_path, corpus_index):  # noqa: F811
    sessions = {}
    for role, spec in ROLES.items():
        if spec is None:
            continue
        user_id, admin, reviewer = spec
        sessions[token_hash(f"{user_id}".rjust(43, "m"))] = Account(
            id=user_id,
            email=f"u{user_id}@ase3.com",
            username=NAMES[user_id],
            is_admin=admin,
            is_reviewer=reviewer,
        )
    monkeypatch.setattr(
        UserDataController, "get_session_user", lambda self, digest: sessions.get(digest)
    )
    monkeypatch.delenv("SIGN_REVIEWERS", raising=False)

    def down(**kwargs):
        raise mysql.connector.errors.InterfaceError("The test database is down.")

    monkeypatch.setattr(mysql.connector, "connect", down)
    monkeypatch.setattr(corpus_download, "start", lambda: False)  # never download in a test
    # No downloaded corpus, as in CI: with one on disk the reading routes found its tablets
    # (200 where CI answers 404), so the table depended on the machine.
    monkeypatch.setattr(reading.fetch, "CACHE_DIR", tmp_path / "no-corpus")
    # Public, auth-free and slow (the reader on a demo tablet; a 600k-round password hash):
    # stubbed so the table does not depend on the model files or the machine's speed.
    monkeypatch.setattr(tablet_demo_routes, "demo_png", lambda confidence: b"png")
    monkeypatch.setattr(tablet_demo_routes, "demo_predictions", lambda confidence: {})
    monkeypatch.setattr(user_data_controller, "hash_password", lambda password: "stub")

    setup = client_for("owner").__enter__()

    def prepare():
        boxes, editions, notes = world()
        app.dependency_overrides[get_box_set_data_controller] = lambda: boxes
        app.dependency_overrides[get_edition_data_controller] = lambda: editions
        app.dependency_overrides[notifications_dependency] = lambda: notes
        reset_limits()
        owner = as_role(setup, "owner")  # comment 1, change 1 (version 1), release 1, a vote
        box_id = owner.get("/box-sets/1").json()["boxes"][0]["id"]
        made = owner.post("/box-sets/1/comments", json={"body": "First", "box_id": box_id})
        assert made.status_code == 201, made.text
        saved = owner.patch(
            "/box-sets/1",
            json={"version": 0, "changes": [{"op": "update", "box_id": box_id, "sign": "AB02"}]},
        )
        assert saved.status_code == 200, saved.text
        assert owner.post("/box-sets/1/releases", json={"version": 1}).status_code == 201
        editions.vote("HT-1", 8, 1)
        reset_limits()

    yield prepare
    setup.__exit__(None, None, None)
    app.dependency_overrides.clear()


def observe(prepare) -> dict:
    found = {}
    with ExitStack() as stack:
        clients = {role: stack.enter_context(client_for(role)) for role in ROLES}
        for method, path in routes():
            row = {}
            for role, client in clients.items():
                prepare()
                status = call(as_role(client, role), method, path).status_code
                if status == 500:
                    # One retry: a sign preview has been seen to fail once on a cold start
                    # (not reproduced in isolation). A crash that repeats is recorded and fails.
                    prepare()
                    status = call(as_role(client, role), method, path).status_code
                row[role] = status
            found[f"{method} {path}"] = row
    return found


def test_every_route_answers_each_role_as_recorded(stage):
    found = observe(stage)
    if os.getenv("UPDATE_AUTHZ_MATRIX") == "1":
        MATRIX.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    expected = json.loads(MATRIX.read_text(encoding="utf-8"))
    missing = sorted(set(found) - set(expected))
    assert not missing, (
        f"Routes without an access table entry (see this file's docstring): {missing}"
    )
    changed = {
        route: {
            role: (expected[route].get(role), status)
            for role, status in row.items()
            if expected[route].get(role) != status
        }
        for route, row in found.items()
    }
    changed = {route: diff for route, diff in changed.items() if diff}
    assert not changed, f"Access changed (role: (expected, now)): {json.dumps(changed, indent=1)}"
    assert not set(expected) - set(found), "authz_matrix.json lists routes the API no longer has"


def test_nothing_is_open_to_visitors_by_accident(stage):
    """Sanity rules over the recorded table, so a regenerated table cannot quietly open a route."""
    expected = json.loads(MATRIX.read_text(encoding="utf-8"))
    for route, row in expected.items():
        method, path = route.split(" ", 1)
        if method != "GET" and route not in NO_CSRF and route != "POST /users/logout":
            assert row["anonymous"] in (401, 403), route  # every write needs a session
        if path.startswith("/admin/") or route in (
            "POST /tablets/download",
            "GET /tablets/download",
        ):
            assert all(row[role] in (401, 403) for role in ROLES if role != "admin"), route
        if 500 in row.values():
            pytest.fail(f"{route} crashes for {[r for r, s in row.items() if s == 500]}")


def test_every_write_needs_the_csrf_token(stage):
    for method, path in routes():
        key = f"{method} {path}"
        if method == "GET" or key in NO_CSRF:
            continue
        stage()
        with client_for("owner", csrf=False) as client:
            status = call(client, method, path).status_code
        assert status == 403, f"{key} answered {status} without a CSRF token"
