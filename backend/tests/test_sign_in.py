"""Sign-in hardening: login limits keyed on the account, equal-cost failures, username rules,
password change and admin reset links, reviewers by id or email, and the production preflight.

Routes run against an in-memory account store; test_sign_in_mysql.py runs the SQL."""

import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import preflight, rate_limit
from backend.app.auth import COOKIE_NAME, csrf_token, token_hash
from backend.app.data_controller import user_data_controller
from backend.app.data_controller.user_data_controller import UserDataController
from backend.app.main import app
from backend.app.model.user import Account, User, check_username
from backend.app.rate_limit import Backoff
from backend.app.routes import admin_routes, user_routes

ROOT = Path(__file__).resolve().parents[2]


class FakeAccounts:
    """UserDataController in memory; passwords are compared as plain text (no hashing cost)."""

    def __init__(self):
        self.users = {
            5: {
                "id": 5,
                "email": "ada@example.org",
                "username": "ada",
                "password": "right-password",
            },
            6: {
                "id": 6,
                "email": "bob@example.org",
                "username": "bob",
                "password": "bobs-password",
            },
        }
        self.sessions = {}  # token hash -> user id
        self.resets = {}  # digest -> {user_id, expires_at, used_at}
        self.authentications = 0

    def _find(self, email, username):
        def same(a, b):
            fold = lambda text: unicodedata.normalize("NFKC", text).strip().casefold()  # noqa: E731
            return fold(a) == fold(b)

        for user in self.users.values():
            if email is not None and same(user["email"], email):
                return user
            if email is None and username is not None and same(user["username"], username):
                return user
        return None

    def account_id(self, email, username):
        user = self._find(email, username)
        return user["id"] if user else None

    def authenticate(self, email, username, password):
        self.authentications += 1
        user = self._find(email, username)
        if user is None or user["password"] != password:
            return None
        return User(**{k: user[k] for k in ("id", "email", "username", "password")})

    def create_session(self, user_id, digest, expires_at):
        self.sessions[digest] = user_id

    def delete_session(self, digest):
        self.sessions.pop(digest, None)

    def get_session_user(self, digest):
        user_id = self.sessions.get(digest)
        if user_id is None:
            return None
        user = self.users[user_id]
        return Account(
            id=user_id, email=user["email"], username=user["username"], is_admin=user_id == 6
        )

    def password_hash(self, user_id):
        return self.users[user_id]["password"]

    def change_password(self, user_id, password, keep_session=None):
        self.users[user_id]["password"] = password
        for digest in [d for d, owner in self.sessions.items() if owner == user_id]:
            if digest != keep_session:
                del self.sessions[digest]

    def create_password_reset(self, user_id, admin_id, digest, now):
        if user_id not in self.users:
            return None
        self.resets = {
            d: r for d, r in self.resets.items() if r["user_id"] != user_id or r["used_at"]
        }
        self.resets[digest] = {
            "user_id": user_id,
            "expires_at": now + timedelta(hours=24),
            "used_at": None,
        }
        return now + timedelta(hours=24)

    def _usable(self, digest, now):
        reset = self.resets.get(digest)
        return reset if reset and not reset["used_at"] and reset["expires_at"] > now else None

    def password_reset_user(self, digest, now):
        reset = self._usable(digest, now)
        return self.users[reset["user_id"]]["username"] if reset else None

    def reset_password(self, digest, password, now):
        reset = self._usable(digest, now)
        if reset is None:
            return False
        reset["used_at"] = now
        self.change_password(reset["user_id"], password)
        return True


@pytest.fixture
def accounts(monkeypatch):
    fake = FakeAccounts()
    app.dependency_overrides[user_routes.get_user_data_controller] = lambda: fake
    app.dependency_overrides[admin_routes.get_user_data_controller] = lambda: fake
    monkeypatch.setattr(
        UserDataController, "get_session_user", lambda self, digest: fake.get_session_user(digest)
    )
    monkeypatch.setattr(user_routes, "verify_password", lambda password, stored: password == stored)
    # Each test client says which network it is on: X-Test-Client.
    monkeypatch.setattr(
        user_routes,
        "client_key",
        lambda request: "address:" + request.headers.get("X-Test-Client", "198.51.100.1"),
    )
    yield fake
    app.dependency_overrides.clear()


def client(name="198.51.100.1"):
    return TestClient(app, headers={"X-Requested-With": "ASE", "X-Test-Client": name})


def login(http, password="wrong-password", **who):
    who = who or {"email": "ada@example.org"}
    return http.post("/users/login", json={**who, "password": password})


# Login limits


def test_email_username_and_variants_share_one_count(accounts):
    with client() as http:
        variants = [
            {"email": "ada@example.org"},
            {"username": "ada"},
            {"username": "ADA"},
            {"username": "ａｄａ"},  # full width
            {"email": "Ada@Example.org"},
        ]
        for attempt in range(10):
            assert login(http, **variants[attempt % len(variants)]).status_code == 401
        blocked = login(http, username="Ａda")
    assert blocked.status_code == 429
    assert "Too many failed logins" in blocked.json()["detail"]
    assert accounts.authentications == 10  # the 11th never checked a password


def test_unknown_names_are_counted_after_normalising(accounts):
    with client() as http:
        for name in ["ghost", "GHOST", "ｇｈｏｓｔ"] * 3 + ["ghost"]:
            assert login(http, username=name).status_code == 401
        assert login(http, username="Ghost").status_code == 429
        assert login(http, username="other").status_code == 401  # another name is not blocked


def test_guessing_from_one_network_does_not_lock_the_owner_out(accounts, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
    with client("192.0.2.1") as owner:
        assert login(owner, "right-password").status_code == 200  # the owner's usual network
    with client("203.0.113.9") as attacker:
        for _ in range(10):
            assert login(attacker).status_code == 401
        assert login(attacker).status_code == 429  # this network's guesses are used up
    # Another network now waits a little (backoff across the account), not 15 minutes...
    with client("198.51.100.7") as stranger:
        waiting = login(stranger, "right-password")
        assert waiting.status_code == 429
        assert int(waiting.headers["retry-after"]) <= 3
        now[0] += 3
        assert login(stranger, "right-password").status_code == 200
    # ...and the owner's own network is not held up at all.
    with client("192.0.2.1") as owner:
        assert login(owner, "right-password").status_code == 200


def test_the_account_backoff_grows_and_is_capped(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
    backoff = Backoff(free=3, seconds=900, base=2, cap=10)
    waits = []
    for _ in range(7):
        waits.append(round(backoff.wait("k")))
        backoff.record("k")
    assert waits == [0, 0, 0, 2, 4, 8, 10]
    now[0] += 10
    assert backoff.wait("k") == 0
    backoff.clear("k")
    backoff.record("k")
    assert backoff.wait("k") == 0


def test_a_successful_login_is_not_counted_and_clears_the_backoff(accounts):
    with client() as http:
        for _ in range(9):
            login(http)
        assert login(http, "right-password").status_code == 200
        assert login(http).status_code == 401  # the 10th failure, not blocked
        assert login(http).status_code == 429


def test_one_network_is_limited_across_accounts(accounts):
    with client() as http:
        for index in range(30):
            assert login(http, username=f"user{index}").status_code == 401
        assert login(http, username="someone-else").status_code == 429


def test_a_failed_login_for_a_missing_account_costs_a_password_check(monkeypatch):
    checked = []
    monkeypatch.setattr(user_data_controller, "verify_password", lambda p, h: checked.append(h))
    monkeypatch.setattr(UserDataController, "get_by_email", lambda self, email: None)
    assert UserDataController().authenticate("nobody@example.org", None, "guess") is None
    assert checked == [user_data_controller._DUMMY_HASH]
    # A well-formed hash, so checking it costs the full 600,000 rounds.
    scheme, rounds, salt, digest = user_data_controller._DUMMY_HASH.split("$")
    assert (scheme, rounds, len(bytes.fromhex(salt)), len(bytes.fromhex(digest))) == (
        "pbkdf2_sha256",
        "600000",
        16,
        32,
    )


def test_ipv6_clients_share_a_limit_per_64():
    key = rate_limit.client_key
    one = key(SimpleNamespace(client=SimpleNamespace(host="2001:db8::1")))
    other = key(SimpleNamespace(client=SimpleNamespace(host="2001:db8::ffff:2")))
    assert one == other == "network:2001:db8::/64"


# Usernames


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        ("ada", "ada"),
        ("  Ada.Lovelace_1-2 ", "Ada.Lovelace_1-2"),
        ("ａｄａ", "ada"),
        ("x" * 64, "x" * 64),
    ],
)
def test_usernames_are_normalised(name, kept):
    assert check_username(name) == kept


@pytest.mark.parametrize(
    "name",
    [
        "ab",
        "x" * 65,
        "-ada",
        ".ada",
        "ada lovelace",
        "ádá",
        "=HYPERLINK(1)",
        "ad@",
        "аda",
    ],  # Cyrillic а
)
def test_unsafe_usernames_are_refused(name):
    with pytest.raises(ValueError, match="3 to 64 characters"):
        check_username(name)


@pytest.mark.parametrize(
    "name",
    ["admin", "Admin", "ADMIN", "ad-min", "root", "dev", "s.u.p.p.o.r.t", "System", "moderator"],
)
def test_reserved_usernames_are_refused(name):
    with pytest.raises(ValueError, match="reserved"):
        check_username(name)


def test_registration_explains_the_username_rules(accounts, monkeypatch):
    monkeypatch.setenv("REGISTRATION_MODE", "open")
    with client() as http:
        response = http.post(
            "/users/register",
            json={"email": "new@example.org", "username": "root", "password": "long-enough-pw"},
        )
    assert response.status_code == 422
    assert "reserved" in response.json()["detail"][0]["msg"]


# Password change


def logged_in(accounts, user_id=5, name="198.51.100.1"):
    token = f"{user_id}".ljust(43, "t")
    accounts.sessions[token_hash(token)] = user_id
    http = client(name)
    http.cookies.set(COOKIE_NAME, token)
    http.headers["X-CSRF-Token"] = csrf_token(token)
    return http, token


def test_changing_the_password_ends_other_sessions_and_rotates_this_one(accounts):
    other = "o" * 43
    accounts.sessions[token_hash(other)] = 5
    http, token = logged_in(accounts)
    with http:
        response = http.post(
            "/users/me/password",
            json={"current_password": "right-password", "new_password": "a-new-password"},
        )
        assert response.status_code == 200
        new_token = response.cookies.get(COOKIE_NAME)
        assert new_token and new_token != token
        assert response.json()["csrf_token"] == csrf_token(new_token)
        assert response.headers["cache-control"] == "no-store"
        assert list(accounts.sessions.values()) == [5]  # only the new session is left
        assert token_hash(new_token) in accounts.sessions
        assert accounts.users[5]["password"] == "a-new-password"
        http.cookies.clear()
        http.cookies.set(COOKIE_NAME, new_token)
        assert http.get("/users/me").status_code == 200


def test_changing_the_password_needs_the_current_one_and_ten_characters(accounts):
    http, _ = logged_in(accounts)
    with http:
        wrong = http.post(
            "/users/me/password",
            json={"current_password": "guess", "new_password": "a-new-password"},
        )
        assert wrong.status_code == 403
        short = http.post(
            "/users/me/password",
            json={"current_password": "right-password", "new_password": "x" * 9},
        )
        assert short.status_code == 422
        http.headers.pop("X-CSRF-Token")
        assert (
            http.post(
                "/users/me/password",
                json={"current_password": "right-password", "new_password": "a-new-password"},
            ).status_code
            == 403
        )
    assert accounts.users[5]["password"] == "right-password"


def test_guessing_the_current_password_is_limited(accounts):
    http, _ = logged_in(accounts)
    with http:
        for _ in range(10):
            body = {"current_password": "guess", "new_password": "a-new-password"}
            assert http.post("/users/me/password", json=body).status_code == 403
        assert http.post("/users/me/password", json=body).status_code == 429


# Admin reset links


def test_an_admin_reset_link_sets_a_new_password_once(accounts, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://site.example/")
    admin, _ = logged_in(accounts, user_id=6)
    member, _ = logged_in(accounts, user_id=5)
    with admin:
        made = admin.post("/admin/users/5/password-reset")
        assert made.status_code == 201
        link = made.json()["link"]
        assert link.startswith("https://site.example/reset-password?token=")
        assert admin.post("/admin/users/99/password-reset").status_code == 404
    token = link.split("token=", 1)[1]
    assert token not in str(accounts.resets)  # only the hash is kept
    with client() as visitor:
        assert visitor.post("/users/password-reset/check", json={"token": token}).json() == {
            "username": "ada"
        }
        body = {"token": token, "new_password": "brand-new-password"}
        assert (
            visitor.post(
                "/users/password-reset", json={**body, "new_password": "short"}
            ).status_code
            == 422
        )
        assert visitor.post("/users/password-reset", json=body).status_code == 204
        assert visitor.post("/users/password-reset", json=body).status_code == 404  # used
        assert visitor.post("/users/password-reset/check", json={"token": token}).status_code == 404
        assert login(visitor, "brand-new-password").status_code == 200
    with member:
        assert member.get("/users/me").status_code == 401  # every old session ended


def test_a_new_reset_link_replaces_the_old_one_and_links_expire(accounts):
    admin, _ = logged_in(accounts, user_id=6)
    with admin:
        first = admin.post("/admin/users/5/password-reset").json()["link"].split("token=")[1]
        second = admin.post("/admin/users/5/password-reset").json()["link"].split("token=")[1]
    with client() as visitor:
        assert visitor.post("/users/password-reset/check", json={"token": first}).status_code == 404
        for reset in accounts.resets.values():
            reset["expires_at"] = datetime(2000, 1, 1)
        body = {"token": second, "new_password": "brand-new-password"}
        assert visitor.post("/users/password-reset", json=body).status_code == 404


def test_only_admins_make_reset_links(accounts):
    member, _ = logged_in(accounts, user_id=5)
    with member:
        assert member.post("/admin/users/6/password-reset").status_code == 403
    with client() as visitor:
        assert visitor.post("/admin/users/6/password-reset").status_code == 401
        no_ajax = TestClient(app)
        assert (
            no_ajax.post(
                "/users/password-reset", json={"token": "x", "new_password": "y" * 10}
            ).status_code
            == 403
        )


# Production preflight


class FakePreflight:
    def __init__(
        self, dev=0, grants=("GRANT SELECT, INSERT, UPDATE, DELETE ON `ase3`.* TO `app`@`%`",)
    ):
        self.dev, self._grants = dev, list(grants)

    def dev_accounts(self):
        if isinstance(self.dev, Exception):
            raise self.dev
        return self.dev

    def grants(self):
        return self._grants


SAFE_DOCS = SimpleNamespace(docs_url=None, redoc_url=None, openapi_url=None)


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "1")
    monkeypatch.setenv("REGISTRATION_MODE", "invite")
    monkeypatch.setenv("SIGN_REVIEWERS", "12, reviewer@example.org")


def test_a_safe_production_configuration_starts(production):
    preflight.run(SAFE_DOCS, FakePreflight())


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"SESSION_COOKIE_SECURE": "0"}, "SESSION_COOKIE_SECURE is off"),
        ({"REGISTRATION_MODE": "open"}, "REGISTRATION_MODE=open"),
        ({"SIGN_REVIEWERS": "12, dev"}, "SIGN_REVIEWERS lists names"),
        ({"MODEL_INTEGRITY": "off"}, "MODEL_INTEGRITY=off"),
        ({"SCRIPT": "klingon"}, "SCRIPT: SCRIPT='klingon' is not one of"),
        ({"docs": True}, "API docs"),
        ({"dev": 1}, "development account"),
        ({"dev": RuntimeError("down")}, "could not be checked"),
        ({"grants": ["GRANT ALL PRIVILEGES ON `ase3`.* TO `ase`@`%`"]}, "may change the schema"),
        ({"grants": ["GRANT SELECT, DROP ON `ase3`.* TO `app`@`%`"]}, "may change the schema"),
        (
            {"grants": ["GRANT SELECT ON `ase3`.* TO `app`@`%` WITH GRANT OPTION"]},
            "may change the schema",
        ),
    ],
)
def test_production_refuses_to_start_when_unsafe(production, monkeypatch, change, problem):
    docs, fake = SAFE_DOCS, FakePreflight()
    for name, value in change.items():
        if name == "docs":
            docs = SimpleNamespace(docs_url="/docs", redoc_url=None, openapi_url="/openapi.json")
        elif name == "dev":
            fake.dev = value
        elif name == "grants":
            fake._grants = value
        else:
            monkeypatch.setenv(name, value)
    with pytest.raises(preflight.PreflightError, match=problem):
        preflight.run(docs, fake)


def test_outside_production_nothing_is_checked(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "0")
    preflight.run(
        SimpleNamespace(docs_url="/docs", redoc_url="/redoc", openapi_url="/o"),
        FakePreflight(dev=1),
    )


def test_the_app_does_not_start_when_the_preflight_fails(production, monkeypatch):
    monkeypatch.setattr(preflight, "problems", lambda app, controller: ["something unsafe"])
    with pytest.raises(preflight.PreflightError, match="something unsafe"):
        with TestClient(app):
            pass


def test_production_turns_the_api_docs_off():
    script = (
        "from backend.app.main import app\nprint(app.docs_url, app.redoc_url, app.openapi_url)\n"
    )
    env = {"APP_ENV": "production", "PRELOAD_MODELS": "0", "PATH": ""}
    import os

    env = {**os.environ, **env}
    out = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.stdout.split() == ["None", "None", "None"], out.stderr[-2000:]


def test_development_keeps_the_api_docs(monkeypatch):
    assert (app.docs_url, app.openapi_url) == ("/docs", "/openapi.json")


# The development account


def test_the_schema_creates_no_account_and_the_dev_seed_is_only_for_compose():
    init = (ROOT / "backend/app/database/init.sql").read_text(encoding="utf-8")
    assert "INTO `user`" not in init
    assert user_data_controller.DEV_SEED_HASH not in init
    seed = (ROOT / "backend/app/database/dev-seed.sql").read_text(encoding="utf-8")
    assert user_data_controller.DEV_SEED_HASH in seed
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "dev-seed.sql:/docker-entrypoint-initdb.d/002-dev-seed.sql" in compose
    for migration in (ROOT / "backend/app/database").glob("migration-*/*.sql"):
        text = migration.read_text(encoding="utf-8").upper()
        assert "DEV@ASE3.COM" not in text or "INSERT" not in text, migration
    # migration-80 may only give roles to the account while it still has the seeded password.
    roles = (ROOT / "backend/app/database/migration-80/080_user_roles.sql").read_text(
        encoding="utf-8"
    )
    assert user_data_controller.DEV_SEED_HASH in roles
    retire = (ROOT / "backend/app/database/migration-auth/402_retire_dev_account.sql").read_text(
        encoding="utf-8"
    )
    assert user_data_controller.DEV_SEED_HASH in retire and "INSERT" not in retire.upper()
