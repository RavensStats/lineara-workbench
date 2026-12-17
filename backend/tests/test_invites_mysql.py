"""Real database round trip for invite-only sign-up (migration-invites/303_invites.sql)."""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.data_controller.user_data_controller import UserDataController
from backend.app.main import app
from backend.app.rate_limit import REGISTRATIONS

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]


def test_request_approve_register_once_and_revoke(monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "0")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    name = uuid4().hex[:12]
    controller = UserDataController()
    users, emails = [], [f"inv-{name}-{n}@example.org" for n in range(3)]
    admin = TestClient(app, headers={"X-Requested-With": "ASE"})
    visitor = TestClient(app, headers={"X-Requested-With": "ASE"})
    try:
        admin.__enter__()
        visitor.__enter__()
        # The first admin registers while sign-up is open.
        monkeypatch.setenv("REGISTRATION_MODE", "open")
        payload = {
            "username": f"inv-admin-{name}",
            "email": emails[0],
            "password": "secret-password",
        }
        created = admin.post("/users/register", json=payload)
        assert created.status_code == 201
        users.append(created.json()["id"])
        controller.set_roles(users[0], True, None)
        admin.headers["X-CSRF-Token"] = admin.post("/users/login", json=payload).json()[
            "csrf_token"
        ]

        monkeypatch.setenv("REGISTRATION_MODE", "invite")
        assert visitor.get("/config").json() == {"registration_mode": "invite"}
        member = {
            "username": f"inv-member-{name}",
            "email": emails[1],
            "password": "secret-password",
        }
        assert visitor.post("/users/register", json=member).status_code == 403

        ask = {"name": "Ada", "email": emails[1].upper(), "reason": "Research", "website": ""}
        assert visitor.post("/invites/requests", json=ask).status_code == 202
        assert visitor.post("/invites/requests", json=ask).status_code == 202  # no second row
        pending = [
            item
            for item in admin.get("/admin/invite-requests").json()["items"]
            if item["email"] == emails[1]
        ]
        assert len(pending) == 1

        decision = admin.post(f"/admin/invite-requests/{pending[0]['id']}/approve").json()
        token = decision["invite"]["link"].split("invite=", 1)[1]
        assert visitor.post("/invites/check", json={"token": token}).json() == {"email": emails[1]}
        wrong = {**member, "email": emails[2], "invite": token}
        assert visitor.post("/users/register", json=wrong).status_code == 403
        registered = visitor.post("/users/register", json={**member, "invite": token})
        assert registered.status_code == 201
        users.append(registered.json()["id"])
        again = {**member, "username": f"inv-again-{name}", "invite": token}
        assert visitor.post("/users/register", json=again).status_code == 403
        assert visitor.post("/invites/check", json={"token": token}).status_code == 404
        used = admin.get("/admin/invites", params={"status": "used"}).json()["items"]
        assert any(i["email"] == emails[1] and i["used_by"] == member["username"] for i in used)

        # A revoked invite stops working (and the registration limit starts again for it).
        REGISTRATIONS.reset()
        link = admin.post("/admin/invites", json={"email": emails[2]}).json()
        other = link["link"].split("invite=", 1)[1]
        assert admin.post(f"/admin/invites/{link['invite']['id']}/revoke").status_code == 204
        assert visitor.post("/invites/check", json={"token": other}).status_code == 404
        late = {"username": f"inv-late-{name}", "email": emails[2], "password": "secret-password"}
        assert visitor.post("/users/register", json={**late, "invite": other}).status_code == 403
    finally:
        for client in (admin, visitor):
            client.__exit__(None, None, None)
        with controller.connection() as connection:
            cursor = connection.cursor()
            cursor.execute(
                f"DELETE FROM invite WHERE email IN ({', '.join(['%s'] * len(emails))})", emails
            )
            cursor.execute(
                f"DELETE FROM invite_request WHERE email IN ({', '.join(['%s'] * len(emails))})",
                emails,
            )
            for identifier in users:
                cursor.execute("DELETE FROM `user` WHERE id = %s", (identifier,))
            cursor.close()


# The state machines' edges against real MySQL (the routes' tests use an in-memory fake).


@pytest.fixture
def scratch():
    """Emails for this test; their requests, invites and accounts are deleted afterwards."""
    tag = uuid4().hex[:10]
    emails = [f"sm-{tag}-{n}@example.org" for n in range(4)]
    yield tag, emails
    marks = ", ".join(["%s"] * len(emails))
    with UserDataController().connection() as connection:
        cursor = connection.cursor()
        cursor.execute(f"DELETE FROM invite WHERE email IN ({marks})", emails)
        cursor.execute(f"DELETE FROM invite_request WHERE email IN ({marks})", emails)
        cursor.execute(f"DELETE FROM `user` WHERE email IN ({marks})", emails)
        cursor.close()


def _execute(query, params=()):
    with UserDataController().connection() as connection:
        cursor = connection.cursor()
        cursor.execute(query, params)
        rows = cursor.fetchall() if cursor.with_rows else []
        cursor.close()
    return rows


def test_announcements_are_claimed_once_per_window_and_released_on_failure(scratch):
    from backend.app.invites import InviteDataController

    _, emails = scratch
    invites = InviteDataController()
    assert invites.add_request("A", emails[0], "")
    assert invites.add_request("B", emails[1], "")
    count, stamp = invites.claim_unannounced(0)
    assert count >= 2 and stamp is not None
    marks = "%s, %s"
    announced = (
        "SELECT COUNT(*) FROM invite_request WHERE email IN (" + marks + ") AND announced_at "
    )
    assert _execute(announced + "IS NOT NULL", tuple(emails[:2]))[0][0] == 2
    # Inside the window nothing is claimed, even with a new request.
    assert invites.add_request("C", emails[2], "")
    assert invites.claim_unannounced(600) == (0, None)
    # A failed notification releases exactly that batch.
    invites.unclaim(stamp)
    assert _execute(announced + "IS NULL", tuple(emails[:2]))[0][0] == 2
    count, _ = invites.claim_unannounced(0)
    assert count >= 3


def test_a_new_invite_revokes_the_old_one_and_expired_ones_cannot_be_revoked(scratch):
    from backend.app.invites import InviteDataController

    _, emails = scratch
    invites = InviteDataController()
    admin = None
    first, _ = invites.create_invite(emails[0], admin)
    second, _ = invites.create_invite(emails[0], admin)
    rows = dict(
        _execute("SELECT id, revoked_at IS NOT NULL FROM invite WHERE email = %s", (emails[0],))
    )
    assert rows == {first["id"]: 1, second["id"]: 0}
    _execute(
        "UPDATE invite SET created_at = NOW(6) - INTERVAL 9 DAY, "
        "expires_at = NOW(6) - INTERVAL 2 DAY WHERE id = %s",
        (second["id"],),
    )
    assert invites.revoke(second["id"]) is False
    assert invites.revoke(10**15) is None


def test_approving_for_a_registered_email_makes_no_invite(scratch):
    from backend.app.invites import InviteDataController

    tag, emails = scratch
    UserDataController().create_user(emails[0], f"sm-{tag}", "secret-password")
    invites = InviteDataController()
    assert invites.add_request("A", emails[0], "")
    row = next(r for r in invites.requests("pending", 200) if r["email"] == emails[0])
    assert row["has_account"] == 1
    decided, invite, token = invites.decide(row["id"], None, True)
    assert (decided["status"], decided["changed"], invite, token) == ("approved", True, None, "")


def test_stale_requests_are_deleted(scratch):
    from backend.app.invites import InviteDataController

    _, emails = scratch
    _execute(
        "INSERT INTO invite_request (name, email, reason, status, created_at) "
        "VALUES ('old', %s, '', 'pending', NOW(6) - INTERVAL 31 DAY)",
        (emails[0],),
    )
    _execute(
        "INSERT INTO invite_request (name, email, reason, status, created_at, decided_at) "
        "VALUES ('done', %s, '', 'rejected', NOW(6) - INTERVAL 100 DAY, NOW(6) - INTERVAL 91 DAY)",
        (emails[1],),
    )
    assert InviteDataController().add_request("new", emails[2], "")
    left = _execute(
        "SELECT email FROM invite_request WHERE email IN (%s, %s, %s)", tuple(emails[:3])
    )
    assert [row[0] for row in left] == [emails[2]]


def test_the_database_refuses_impossible_states(scratch):
    from mysql.connector import Error

    from backend.app.invites import InviteDataController

    _, emails = scratch
    row, _ = InviteDataController().create_invite(emails[0], None)
    with pytest.raises(Error):
        _execute(
            "UPDATE invite SET used_at = NOW(6), revoked_at = NOW(6) WHERE id = %s", (row["id"],)
        )
    with pytest.raises(Error):
        _execute("UPDATE invite SET expires_at = created_at WHERE id = %s", (row["id"],))
    with pytest.raises(Error):
        _execute(
            "INSERT INTO invite_request (name, email, reason, status, created_at) "
            "VALUES ('x', %s, '', 'approved', NOW(6))",
            (emails[1],),
        )


def test_two_registrations_with_one_invite_create_one_account(scratch):
    import threading

    from backend.app.data_controller.user_data_controller import DuplicateUserError
    from backend.app.invites import InvalidInvite, InviteDataController

    tag, emails = scratch
    _, token = InviteDataController().create_invite(emails[0], None)
    outcomes, start = [], threading.Barrier(2)

    def register(n):
        start.wait()
        try:
            UserDataController().create_user(
                emails[0], f"sm-{tag}-{n}", "secret-password", invite=token
            )
            outcomes.append("created")
        except (InvalidInvite, DuplicateUserError):
            outcomes.append("refused")

    threads = [threading.Thread(target=register, args=(n,)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["created", "refused"]
    assert _execute("SELECT COUNT(*) FROM `user` WHERE email = %s", (emails[0],))[0][0] == 1


def test_concurrent_requests_cannot_pass_the_pending_cap(monkeypatch):
    """Twelve requests at once with three places left: exactly three are stored."""
    import threading

    from backend.app import invites as module
    from backend.app.invites import InviteDataController, RequestsPaused

    tag = uuid4().hex[:10]
    emails = [f"cap-{tag}-{n}@example.org" for n in range(12)]
    pending = _execute("SELECT COUNT(*) FROM invite_request WHERE status = 'pending'")[0][0]
    monkeypatch.setattr(module, "MAX_PENDING", pending + 3)
    stored, paused, start = [], [], threading.Barrier(len(emails))

    def ask(email):
        start.wait()
        try:
            if InviteDataController().add_request("x", email, ""):
                stored.append(email)
        except RequestsPaused:
            paused.append(email)

    threads = [threading.Thread(target=ask, args=(email,)) for email in emails]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert (len(stored), len(paused)) == (3, 9)
    finally:
        marks = ", ".join(["%s"] * len(emails))
        _execute(f"DELETE FROM invite_request WHERE email IN ({marks})", tuple(emails))
