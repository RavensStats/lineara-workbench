"""Invite-only sign-up: the registration mode, invite requests, invite links and registering with one.

Routes run against an in-memory invite store with the same methods as InviteDataController;
test_invites_mysql.py runs the SQL."""

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.app import invites
from backend.app.auth import COOKIE_NAME, csrf_token, token_hash
from backend.app.data_controller.user_data_controller import (
    DuplicateUserError,
    UserDataController,
)
from backend.app.invites import InvalidInvite, RequestsPaused, token_digest, use_invite
from backend.app.main import app
from backend.app.model.user import Account, User
from backend.app.routes import admin_routes, invite_routes, notification_routes, user_routes

TOKEN = "a" * 43
ADMIN_ID = 7


def now():
    return invites._now()


class FakeInvites:
    """InviteDataController in memory."""

    def __init__(self):
        self.requests_ = []
        self.invites_ = []
        self.admins = [ADMIN_ID, 8]

    # requests
    def add_request(self, name, email, reason):
        if any(r["email"] == email and r["status"] == "pending" for r in self.requests_):
            return False
        if sum(r["status"] == "pending" for r in self.requests_) >= invites.MAX_PENDING:
            raise RequestsPaused()
        self.requests_.append(
            {
                "id": len(self.requests_) + 1,
                "name": name,
                "email": email,
                "reason": reason,
                "status": "pending",
                "created_at": now(),
                "decided_at": None,
                "decided_by": None,
                "announced_at": None,
            }
        )
        return True

    def requests(self, status, limit):
        return [
            {**r, "has_account": r["email"] in self.users.created}
            for r in self.requests_
            if r["status"] == status
        ][:limit]

    def decide(self, request_id, admin_id, approve):
        row = next((r for r in self.requests_ if r["id"] == request_id), None)
        if row is None:
            return None, None, ""
        if row["status"] != "pending":
            return {**row, "changed": False}, None, ""
        row.update(status="approved" if approve else "rejected", decided_at=now())
        invite, token = (
            self.create_invite(row["email"], admin_id, request_id)
            if approve and row["email"] not in self.users.created
            else (None, "")
        )
        return {**row, "changed": True}, invite, token

    # invites
    def create_invite(self, email, admin_id, request_id=None):
        token, digest = invites.new_token()
        for older in self.invites_:
            if older["email"] == email and admin_routes._invite_status(older) == "active":
                older["revoked_at"] = now()
        row = {
            "id": len(self.invites_) + 1,
            "token_hash": digest,
            "email": email,
            "created_by": "boss",
            "created_at": now(),
            "expires_at": now() + timedelta(days=7),
            "used_at": None,
            "used_by": None,
            "revoked_at": None,
            "request_id": request_id,
        }
        self.invites_.append(row)
        return row, token

    def _usable(self, digest):
        return next(
            (
                i
                for i in self.invites_
                if i["token_hash"] == digest
                and not i["used_at"]
                and not i["revoked_at"]
                and i["expires_at"] > now()
            ),
            None,
        )

    def valid_email(self, digest):
        row = self._usable(digest)
        return row["email"] if row else None

    def invites(self, state, limit):
        return [i for i in self.invites_ if admin_routes._invite_status(i) == state][:limit]

    def revoke(self, invite_id):
        row = next((i for i in self.invites_ if i["id"] == invite_id), None)
        if row is None:
            return None
        if admin_routes._invite_status(row) != "active":
            return False
        row["revoked_at"] = now()
        return True

    def claim_unannounced(self, window_seconds):
        stamps = [r["announced_at"] for r in self.requests_ if r["announced_at"]]
        if stamps and (now() - max(stamps)).total_seconds() < window_seconds:
            return 0, None
        stamp, count = now(), 0
        for r in self.requests_:
            if r["status"] == "pending" and r["announced_at"] is None:
                r["announced_at"], count = stamp, count + 1
        return count, stamp

    def unclaim(self, stamp):
        for r in self.requests_:
            if r["announced_at"] == stamp:
                r["announced_at"] = None

    def admin_ids(self):
        return self.admins

    def use(self, token, email):
        row = self._usable(token_digest(token))
        if row is None:
            raise InvalidInvite()
        if row["email"] != email.strip().lower():
            raise InvalidInvite(wrong_email=True)
        row["used_at"] = now()


class FakeUsers:
    def __init__(self, store):
        self.store = store
        self.created = []
        self.attempts = 0

    def create_user(self, email, username, password, invite=None):
        self.attempts += 1  # the real controller hashes the password here
        if email.strip().lower() in self.created:
            raise DuplicateUserError("email")
        if invite:
            self.store.use(invite, email)
        self.created.append(email.strip().lower())
        return User(id=len(self.created), email=email, username=username, password="x")


class EmptyBell:
    """NotificationDataController with nothing stored (the bell's own rows are not under test)."""

    def page(self, user_id, limit, before=None):
        return []

    def unread(self, user_id):
        return 0


@pytest.fixture
def store():
    fake = FakeInvites()
    users = FakeUsers(fake)
    app.dependency_overrides[invite_routes.get_invite_data_controller] = lambda: fake
    app.dependency_overrides[admin_routes.get_invite_data_controller] = lambda: fake
    app.dependency_overrides[notification_routes.get_invite_data_controller] = lambda: fake
    app.dependency_overrides[notification_routes.get_notification_data_controller] = lambda: (
        EmptyBell()
    )
    app.dependency_overrides[user_routes.get_user_data_controller] = lambda: users
    fake.users = users
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def invite_mode(monkeypatch):
    monkeypatch.setenv("REGISTRATION_MODE", "invite")
    for name in ("SMTP_HOST", "PUBLIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def public(store):
    with TestClient(app, headers={"X-Requested-With": "ASE"}) as client:
        yield client


def logged_in(monkeypatch, admin=True, csrf=True):
    monkeypatch.setattr(
        UserDataController,
        "get_session_user",
        lambda self, digest: (
            Account(id=ADMIN_ID, email="boss@ase3.com", username="boss", is_admin=admin)
            if digest == token_hash(TOKEN)
            else None
        ),
    )
    client = TestClient(app)
    client.cookies.set(COOKIE_NAME, TOKEN)
    if csrf:
        client.headers["X-CSRF-Token"] = csrf_token(TOKEN)
    return client


@pytest.fixture
def admin(monkeypatch, store):
    with logged_in(monkeypatch) as client:
        yield client


def ask(client, **fields):
    body = {"name": "Ada", "email": "ada@example.org", "reason": "Linear A", "website": ""}
    return client.post("/invites/requests", json={**body, **fields})


def register(client, invite=None, email="ada@example.org"):
    body = {"email": email, "username": "ada", "password": "secret-password"}
    if invite is not None:
        body["invite"] = invite
    return client.post("/users/register", json=body)


def token_of(link):
    return link.split("invite=", 1)[1]


# Registration mode


@pytest.mark.parametrize(
    ("value", "mode"),
    [
        (None, "open"),
        ("open", "open"),
        ("invite", "invite"),
        (" Invite ", "invite"),
        ("x", "invite"),
    ],
)
def test_config_reports_the_registration_mode(monkeypatch, public, value, mode):
    monkeypatch.delenv("APP_ENV", raising=False)
    if value is None:
        monkeypatch.delenv("REGISTRATION_MODE", raising=False)
    else:
        monkeypatch.setenv("REGISTRATION_MODE", value)
    assert public.get("/config").json() == {
        "registration_mode": mode,
        "script": "linear_a",
        "reader": True,
    }


def test_open_mode_registers_without_an_invite_and_ignores_one(monkeypatch, public, store):
    monkeypatch.delenv("REGISTRATION_MODE", raising=False)
    assert register(public).status_code == 201
    assert register(public, invite="nonsense", email="bob@example.org").status_code == 201
    assert store.users.created == ["ada@example.org", "bob@example.org"]


def test_open_mode_takes_no_invite_requests(monkeypatch, public, store):
    monkeypatch.delenv("REGISTRATION_MODE", raising=False)
    assert ask(public).status_code == 404
    assert store.requests_ == []


# Registering in invite mode


def test_invite_mode_needs_an_invite(invite_mode, public, store):
    response = register(public)
    assert response.status_code == 403
    assert "invitation" in response.json()["detail"]
    assert store.users.created == []


def test_an_invite_registers_its_email_once(invite_mode, public, store):
    _, token = store.create_invite("ada@example.org", ADMIN_ID)
    assert public.post("/invites/check", json={"token": token}).json() == {
        "email": "ada@example.org"
    }
    assert register(public, token, email="  ADA@Example.org ").status_code == 201
    # Used: the link and a second registration both fail.
    assert public.post("/invites/check", json={"token": token}).status_code == 404
    again = register(public, token)
    assert again.status_code == 403
    assert "not valid" in again.json()["detail"]
    assert store.users.created == ["ada@example.org"]


def test_an_invite_is_for_its_email_only(invite_mode, public, store):
    _, token = store.create_invite("ada@example.org", ADMIN_ID)
    response = register(public, token, email="eve@example.org")
    assert response.status_code == 403
    assert response.json()["detail"] == "This invite is for a different email address."
    assert store.users.created == []
    assert register(public, token).status_code == 201  # still usable by its own email


@pytest.mark.parametrize("change", ["expired", "revoked", "unknown"])
def test_expired_revoked_and_unknown_invites_fail_the_same_way(invite_mode, public, store, change):
    row, token = store.create_invite("ada@example.org", ADMIN_ID)
    if change == "expired":
        row["expires_at"] = now() - timedelta(seconds=1)
    elif change == "revoked":
        row["revoked_at"] = now()
    else:
        token = "b" * 43
    check = public.post("/invites/check", json={"token": token})
    assert check.status_code == 404
    assert check.json()["detail"] == invite_routes.NOT_VALID
    assert register(public, token).status_code == 403
    assert store.users.created == []


def test_bad_invites_are_refused_before_the_password_is_hashed(invite_mode, public, store):
    _, token = store.create_invite("ada@example.org", ADMIN_ID)
    assert register(public, "b" * 43).status_code == 403
    assert register(public, token, email="eve@example.org").status_code == 403
    assert register(public).status_code == 403
    assert store.users.attempts == 0


def test_a_registered_email_gets_the_invalid_invite_answer(invite_mode, public, store):
    store.users.created.append("ada@example.org")
    _, token = store.create_invite("ada@example.org", ADMIN_ID)
    response = register(public, token)
    assert (response.status_code, response.json()["detail"]) == (403, invites.INVITE_NOT_VALID)
    assert store.valid_email(token_digest(token)) == "ada@example.org"  # not used up


@pytest.mark.parametrize("mode", ["open", "invite"])
def test_registrations_are_limited_per_address(monkeypatch, public, store, mode):
    monkeypatch.setenv("REGISTRATION_MODE", mode)
    for index in range(5):
        register(public, invite="b" * 43, email=f"u{index}@example.org")
    response = register(public, email="late@example.org")
    assert response.status_code == 429
    assert "Try again later" in response.json()["detail"]


def test_new_passwords_have_at_least_ten_characters(monkeypatch, public, store):
    monkeypatch.delenv("REGISTRATION_MODE", raising=False)
    short = {"email": "ada@example.org", "username": "ada", "password": "x" * 9}
    assert public.post("/users/register", json=short).status_code == 422
    assert public.post("/users/register", json={**short, "password": "x" * 10}).status_code == 201


def test_checking_links_is_rate_limited(invite_mode, public):
    for _ in range(10):
        assert public.post("/invites/check", json={"token": "c" * 43}).status_code == 404
    response = public.post("/invites/check", json={"token": "c" * 43})
    assert response.status_code == 429
    assert "Try again later" in response.json()["detail"]


def test_use_invite_marks_it_used_only_if_unused():
    cursor = MagicMock()
    cursor.rowcount = 1
    cursor.fetchone.return_value = (5,)
    assert use_invite(cursor, "tok", " Ada@Example.org") == 5
    sql, params = cursor.execute.call_args_list[0].args
    assert "used_at IS NULL" in sql and "revoked_at IS NULL" in sql and "expires_at >" in sql
    assert params[1] == token_digest("tok") and params[3] == "ada@example.org"

    cursor = MagicMock()
    cursor.rowcount = 0  # someone used it first, or it never was valid
    cursor.fetchone.return_value = None
    with pytest.raises(InvalidInvite) as raised:
        use_invite(cursor, "tok", "ada@example.org")
    assert raised.value.wrong_email is False
    cursor.fetchone.return_value = ("ada@example.org",)  # still valid: the email is wrong
    with pytest.raises(InvalidInvite) as raised:
        use_invite(cursor, "tok", "eve@example.org")
    assert raised.value.wrong_email is True


def test_registration_with_an_invite_rolls_back_when_the_invite_fails(monkeypatch):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.rowcount = 0
    cursor.fetchone.return_value = None
    monkeypatch.setattr(
        "backend.app.data_controller.data_controller.mysql.connector.connect",
        MagicMock(return_value=connection),
    )
    with pytest.raises(InvalidInvite):
        UserDataController().create_user("ada@example.org", "ada", "secret", invite="tok")
    assert not any("INSERT INTO `user`" in c.args[0] for c in cursor.execute.call_args_list)
    connection.rollback.assert_called_once()
    connection.commit.assert_not_called()


# Requesting an invite


def test_a_request_is_stored_cleaned_and_answered(invite_mode, public, store):
    response = ask(
        public,
        name="  Ada  ",
        email=" Ada@Example.ORG ",
        reason="See https://spam.example/x and www.spam.example please",
    )
    assert response.status_code == 202
    assert response.json() == {"message": invite_routes.RECEIVED}
    [row] = store.requests_
    assert (row["name"], row["email"], row["reason"]) == (
        "Ada",
        "ada@example.org",
        "See and please",
    )


def test_a_second_request_for_one_email_gets_the_same_answer_and_no_row(invite_mode, public, store):
    first = ask(public)
    second = ask(public, email="ADA@example.org ", name="Someone else")
    assert first.json() == second.json() and second.status_code == 202
    assert len(store.requests_) == 1


def test_the_honeypot_answers_as_usual_and_keeps_nothing(invite_mode, public, store, notifications):
    response = ask(public, website="http://bot.example")
    assert (response.status_code, response.json()["message"]) == (202, invite_routes.RECEIVED)
    assert store.requests_ == [] and notifications.rows == []


@pytest.mark.parametrize(
    "fields",
    [{"name": "x" * 101}, {"reason": "x" * 1001}, {"email": "not-an-email"}, {"name": " "}],
)
def test_requests_are_validated(invite_mode, public, store, fields):
    assert ask(public, **fields).status_code == 422
    assert store.requests_ == []


def test_requests_need_the_ajax_header(invite_mode, store):
    with TestClient(app) as client:
        assert ask(client).status_code == 403


def test_three_requests_an_hour_per_address(invite_mode, public, store):
    for index in range(3):
        assert ask(public, email=f"p{index}@example.org").status_code == 202
    response = ask(public, email="p4@example.org")
    assert response.status_code == 429
    assert "Try again later" in response.json()["detail"]
    assert response.headers["Retry-After"]
    assert len(store.requests_) == 3


def test_ten_requests_a_day_per_address(invite_mode, public, store, monkeypatch):
    from backend.app.rate_limit import INVITE_REQUESTS_HOUR

    monkeypatch.setattr(INVITE_REQUESTS_HOUR, "limit", 1000)
    for index in range(10):
        assert ask(public, email=f"p{index}@example.org").status_code == 202
    assert ask(public, email="p11@example.org").status_code == 429
    assert len(store.requests_) == 10


def test_requests_pause_at_200_pending(invite_mode, public, store):
    for index in range(invites.MAX_PENDING):
        store.add_request("x", f"{index}@example.org", "")
    response = ask(public)
    assert response.status_code == 429
    assert "Requests are paused" in response.json()["detail"]
    assert len(store.requests_) == invites.MAX_PENDING


@pytest.fixture
def clock(monkeypatch):
    """invites._now, moved by hand."""
    stamp = [datetime(2026, 1, 1, 12, 0)]
    monkeypatch.setattr(invites, "_now", lambda: stamp[0])
    return stamp


def test_admins_are_notified_at_most_every_ten_minutes(
    invite_mode, public, store, notifications, monkeypatch, clock
):
    from backend.app.rate_limit import INVITE_REQUESTS_HOUR

    monkeypatch.setattr(INVITE_REQUESTS_HOUR, "limit", 1000)
    assert ask(public, email="a@example.org").status_code == 202
    assert [row[1:5] for row in notifications.to(ADMIN_ID)] == [
        ("invite_request", None, "1 new invite request", "/admin")
    ]
    assert len(notifications.to(8)) == 1
    for email in ("b@example.org", "c@example.org", "b@example.org"):  # b twice: one request
        ask(public, email=email)
    assert len(notifications.to(ADMIN_ID)) == 1
    clock[0] += timedelta(seconds=invites.NOTIFY_SECONDS)
    ask(public, email="d@example.org")
    assert [row[3] for row in notifications.to(ADMIN_ID)] == [
        "1 new invite request",
        "3 new invite requests",
    ]


def test_requests_inside_the_window_are_announced_when_it_ends_without_a_later_request(
    invite_mode, public, store, notifications, monkeypatch, clock
):
    from backend.app.rate_limit import INVITE_REQUESTS_HOUR

    monkeypatch.setattr(INVITE_REQUESTS_HOUR, "limit", 1000)
    ask(public, email="a@example.org")  # announced at once
    clock[0] += timedelta(minutes=1)
    ask(public, email="b@example.org")
    ask(public, email="c@example.org")
    with logged_in(monkeypatch) as admin:
        # Inside the window the bell announces nothing new.
        assert admin.get("/notifications/unread-count").status_code == 200
        assert [row[3] for row in notifications.to(ADMIN_ID)] == ["1 new invite request"]
        # After it, nobody else asks, but the admin's bell announces the two waiting requests.
        clock[0] += timedelta(seconds=invites.NOTIFY_SECONDS)
        admin.get("/notifications/unread-count")
        admin.get("/notifications")  # a second poll does not repeat them
    assert [row[3] for row in notifications.to(ADMIN_ID)] == [
        "1 new invite request",
        "2 new invite requests",
    ]


def test_requests_are_announced_on_a_poll_only_in_invite_mode_and_only_for_admins(
    invite_mode, public, store, notifications, monkeypatch, clock
):
    store.add_request("Ada", "ada@example.org", "")
    with logged_in(monkeypatch, admin=False) as user:
        user.get("/notifications/unread-count")
    assert notifications.rows == []
    monkeypatch.setenv("REGISTRATION_MODE", "open")
    with logged_in(monkeypatch) as admin:
        admin.get("/notifications/unread-count")
    assert notifications.rows == []


def test_a_failed_notification_keeps_the_batch_for_the_next_try(
    invite_mode, public, store, notifications, monkeypatch, clock, caplog
):
    broken, add = [True], notifications.add

    def flaky(rows):
        if broken[0]:
            raise RuntimeError("database down")
        add(rows)

    monkeypatch.setattr(notifications, "add", flaky)
    assert ask(public).status_code == 202  # the request itself still succeeds
    assert "Could not notify admins" in caplog.text
    assert store.requests_[0]["announced_at"] is None
    broken[0] = False
    assert invites.NOTIFIER.flush(store) == 1
    assert [row[3] for row in notifications.to(ADMIN_ID)] == ["1 new invite request"]


# Admin: requests and invites


def test_admin_approves_a_request_and_gets_a_working_link(invite_mode, admin, public, store):
    ask(public)
    pending = admin.get("/admin/invite-requests").json()["items"]
    assert [(r["name"], r["email"], r["status"]) for r in pending] == [
        ("Ada", "ada@example.org", "pending")
    ]
    response = admin.post(f"/admin/invite-requests/{pending[0]['id']}/approve")
    assert response.status_code == 200
    body = response.json()
    assert body["request"]["status"] == "approved"
    assert body["invite"]["invite"]["email"] == "ada@example.org"
    assert body["invite"]["invite"]["status"] == "active"
    assert body["invite"]["emailed"] is False
    link = body["invite"]["link"]
    assert link.startswith("/register?invite=")
    # Only the hash is kept.
    assert store.invites_[0]["token_hash"] == token_digest(token_of(link))
    assert token_of(link) not in str(store.invites_)
    assert admin.get("/admin/invite-requests").json()["items"] == []
    assert register(public, token_of(link)).status_code == 201
    # Decided requests cannot be decided again.
    assert admin.post(f"/admin/invite-requests/{pending[0]['id']}/reject").status_code == 409
    assert admin.post("/admin/invite-requests/99/approve").status_code == 404


def test_admin_rejects_a_request_without_an_invite(invite_mode, admin, public, store):
    ask(public)
    response = admin.post("/admin/invite-requests/1/reject")
    assert response.status_code == 200
    assert response.json()["invite"] is None
    assert store.invites_ == []
    rejected = admin.get("/admin/invite-requests", params={"status": "rejected"}).json()["items"]
    assert [r["id"] for r in rejected] == [1]


def test_admin_creates_lists_and_revokes_invites(invite_mode, admin, public, store, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://site.example/")
    response = admin.post("/admin/invites", json={"email": " Bob@Example.org"})
    assert response.status_code == 201
    link = response.json()["link"]
    assert link.startswith("https://site.example/register?invite=")
    assert len(token_of(link)) >= 43
    active = admin.get("/admin/invites").json()["items"]
    assert [(i["email"], i["status"]) for i in active] == [("bob@example.org", "active")]
    assert admin.post(f"/admin/invites/{active[0]['id']}/revoke").status_code == 204
    assert admin.post(f"/admin/invites/{active[0]['id']}/revoke").status_code == 409
    assert admin.post("/admin/invites/99/revoke").status_code == 404
    assert admin.get("/admin/invites").json()["items"] == []
    assert [i["status"] for i in admin.get("/admin/invites?status=revoked").json()["items"]] == [
        "revoked"
    ]
    assert public.post("/invites/check", json={"token": token_of(link)}).status_code == 404
    assert register(public, token_of(link), email="bob@example.org").status_code == 403


def test_used_and_expired_invites_are_listed_by_state(invite_mode, admin, public, store):
    _, used = store.create_invite("ada@example.org", ADMIN_ID)
    old, _ = store.create_invite("old@example.org", ADMIN_ID)
    old["expires_at"] = now() - timedelta(days=1)
    register(public, used)
    assert [i["email"] for i in admin.get("/admin/invites?status=used").json()["items"]] == [
        "ada@example.org"
    ]
    assert [i["email"] for i in admin.get("/admin/invites?status=expired").json()["items"]] == [
        "old@example.org"
    ]
    assert admin.get("/admin/invites?status=bogus").status_code == 422


ADMIN_CALLS = [
    ("get", "/admin/invite-requests", None),
    ("post", "/admin/invite-requests/1/approve", None),
    ("post", "/admin/invite-requests/1/reject", None),
    ("get", "/admin/invites", None),
    ("post", "/admin/invites", {"email": "x@example.org"}),
    ("post", "/admin/invites/1/revoke", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_CALLS)
def test_invite_admin_is_for_admins_only(monkeypatch, store, method, path, body):
    with TestClient(app) as anonymous:
        assert (
            getattr(anonymous, method)(path, **({"json": body} if body else {})).status_code == 401
        )
    with logged_in(monkeypatch, admin=False) as member:
        assert getattr(member, method)(path, **({"json": body} if body else {})).status_code == 403
    assert store.invites_ == []


@pytest.mark.parametrize(("method", "path", "body"), [c for c in ADMIN_CALLS if c[0] == "post"])
def test_invite_admin_writes_check_csrf(monkeypatch, store, method, path, body):
    store.add_request("Ada", "ada@example.org", "")
    store.create_invite("x@example.org", ADMIN_ID)
    with logged_in(monkeypatch, csrf=False) as client:
        response = client.post(path, **({"json": body} if body else {}))
    assert response.status_code == 403
    assert response.json()["detail"] == "Invalid CSRF token."
    assert store.requests_[0]["status"] == "pending"
    assert len(store.invites_) == 1 and store.invites_[0]["revoked_at"] is None


# Email


def test_no_email_without_smtp_host(invite_mode, admin, store, monkeypatch):
    smtp = MagicMock()
    monkeypatch.setattr(invites.smtplib, "SMTP", smtp)
    response = admin.post("/admin/invites", json={"email": "bob@example.org"})
    assert response.json()["emailed"] is False
    smtp.assert_not_called()


def test_invite_link_is_emailed_with_starttls_when_smtp_is_set(
    invite_mode, admin, store, monkeypatch
):
    for name, value in {
        "SMTP_HOST": "smtp.example",
        "SMTP_PORT": "2525",
        "SMTP_USER": "mailer",
        "SMTP_PASSWORD": "pw",
        "SMTP_FROM": "noreply@site.example",
        "PUBLIC_BASE_URL": "https://site.example",
    }.items():
        monkeypatch.setenv(name, value)
    smtp = MagicMock()
    monkeypatch.setattr(invites.smtplib, "SMTP", smtp)
    response = admin.post("/admin/invites", json={"email": "bob@example.org"})
    assert response.json()["emailed"] is True
    smtp.assert_called_once_with("smtp.example", 2525, timeout=10)
    server = smtp.return_value.__enter__.return_value
    server.starttls.assert_called_once()
    server.login.assert_called_once_with("mailer", "pw")
    message = server.send_message.call_args.args[0]
    assert (message["To"], message["From"]) == ("bob@example.org", "noreply@site.example")
    assert response.json()["link"] in message.get_content()


def test_a_failing_email_does_not_fail_the_request(invite_mode, admin, store, monkeypatch, caplog):
    monkeypatch.setenv("SMTP_HOST", "smtp.example")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://site.example")
    monkeypatch.setattr(invites.smtplib, "SMTP", MagicMock(side_effect=OSError("down")))
    ask_client = admin
    response = ask_client.post("/admin/invites", json={"email": "bob@example.org"})
    assert response.status_code == 201
    assert len(store.invites_) == 1
    assert "Could not email an invite" in caplog.text


# Fail-closed mode, and the lifecycle edges


@pytest.mark.parametrize("value", ["invites", "invite-only", "INVITE_ONLY", "closed", "on"])
def test_an_unknown_mode_means_invite_and_is_logged(monkeypatch, public, store, caplog, value):
    monkeypatch.setenv("REGISTRATION_MODE", value)
    invites._warned.discard(value.strip().lower())
    assert invites.registration_mode() == "invite"
    assert "treating it as invite" in caplog.text
    assert register(public).status_code == 403  # no invite: refused, never open
    assert store.users.created == []


@pytest.mark.parametrize(("app_env", "mode"), [("production", "invite"), ("", "open")])
def test_a_missing_mode_is_invite_in_production(monkeypatch, app_env, mode):
    monkeypatch.delenv("REGISTRATION_MODE", raising=False)
    monkeypatch.setenv("APP_ENV", app_env)
    assert invites.registration_mode() == mode
    monkeypatch.setenv("REGISTRATION_MODE", "  ")
    assert invites.registration_mode() == mode
    monkeypatch.setenv("REGISTRATION_MODE", "open")
    assert invites.registration_mode() == "open"  # an explicit choice is kept


def test_an_expired_invite_cannot_be_revoked(invite_mode, admin, store):
    row, _ = store.create_invite("ada@example.org", ADMIN_ID)
    row["expires_at"] = now() - timedelta(seconds=1)
    response = admin.post(f"/admin/invites/{row['id']}/revoke")
    assert response.status_code == 409
    assert "expired" in response.json()["detail"]
    assert row["revoked_at"] is None
    assert [i["status"] for i in admin.get("/admin/invites?status=expired").json()["items"]] == [
        "expired"
    ]


def test_a_new_invite_revokes_older_active_ones_for_the_same_email(
    invite_mode, admin, public, store
):
    first = admin.post("/admin/invites", json={"email": "ada@example.org"}).json()["link"]
    second = admin.post("/admin/invites", json={"email": "ADA@example.org"}).json()["link"]
    admin.post("/admin/invites", json={"email": "bob@example.org"})
    assert public.post("/invites/check", json={"token": token_of(first)}).status_code == 404
    assert public.post("/invites/check", json={"token": token_of(second)}).json() == {
        "email": "ada@example.org"
    }
    active = admin.get("/admin/invites").json()["items"]
    assert sorted(i["email"] for i in active) == ["ada@example.org", "bob@example.org"]


def test_approving_a_request_for_a_registered_email_makes_no_invite(
    invite_mode, admin, public, store
):
    ask(public)
    store.users.created.append("ada@example.org")
    pending = admin.get("/admin/invite-requests").json()["items"]
    assert pending[0]["has_account"] is True
    response = admin.post(f"/admin/invite-requests/{pending[0]['id']}/approve")
    assert response.status_code == 200
    assert response.json()["request"]["status"] == "approved"
    assert response.json()["invite"] is None
    assert store.invites_ == []


def test_the_public_answer_does_not_tell_who_has_an_account(invite_mode, public, store):
    store.users.created.append("ada@example.org")
    registered = ask(public).json()
    assert registered == ask(public, email="new@example.org").json()


def test_rate_limit_hit_is_atomic_under_a_concurrent_burst():
    import threading

    from fastapi import HTTPException

    from backend.app.rate_limit import RateLimit

    limit, passed, start = RateLimit(limit=3, seconds=60), [], threading.Barrier(20)

    def worker():
        start.wait()
        try:
            limit.hit("k", "slow down")
            passed.append(1)
        except HTTPException:
            pass

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(passed) == 3


@pytest.mark.parametrize(
    ("host", "key"),
    [
        ("203.0.113.7", "address:203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "network:2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::9", "network:2001:db8:1:2::/64"),
        ("::ffff:203.0.113.7", "address:203.0.113.7"),
        ("testclient", "address:testclient"),
    ],
)
def test_rate_limits_key_ipv6_clients_on_their_64(host, key):
    from types import SimpleNamespace

    from backend.app.rate_limit import client_key

    assert client_key(SimpleNamespace(client=SimpleNamespace(host=host))) == key


# The token travels in a request body, never in an API URL (access logs, browser history).


def test_an_invite_is_checked_with_the_token_in_the_body(invite_mode, public, store):
    _row, token = store.create_invite("ada@example.org", ADMIN_ID)
    assert public.get(f"/invites/{token}").status_code in (404, 405)  # no URL form any more
    assert public.post("/invites/check", json={"token": token}).json() == {
        "email": "ada@example.org"
    }
    with TestClient(app) as bare:  # needs the X-Requested-With header, like the reset check
        assert bare.post("/invites/check", json={"token": token}).status_code == 403
    assert public.post("/invites/check", json={}).status_code == 422


# The 200-pending cap is counted and filled under one lock.


def test_the_pending_cap_is_checked_under_a_named_lock(monkeypatch):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.side_effect = [(1,), (0,), (invites.MAX_PENDING,)]
    monkeypatch.setattr("mysql.connector.connect", lambda **kwargs: connection)
    with pytest.raises(RequestsPaused):
        invites.InviteDataController().add_request("Ada", "ada@example.org", "")
    first, params = cursor.execute.call_args_list[0].args
    assert first == "SELECT GET_LOCK(%s, %s)" and params[0] == invites.CAP_LOCK
    assert not any("INSERT" in call.args[0] for call in cursor.execute.call_args_list)

    cursor.reset_mock()
    cursor.fetchone.side_effect = [(0,)]  # another request holds the lock for too long
    with pytest.raises(RequestsPaused):
        invites.InviteDataController().add_request("Ada", "ada@example.org", "")
    assert len(cursor.execute.call_args_list) == 1
