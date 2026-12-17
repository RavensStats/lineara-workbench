"""Real database round trip for invite-only sign-up (migration-invites/301_invites.sql)."""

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
        assert visitor.get(f"/invites/{token}").json() == {"email": emails[1]}
        wrong = {**member, "email": emails[2], "invite": token}
        assert visitor.post("/users/register", json=wrong).status_code == 403
        registered = visitor.post("/users/register", json={**member, "invite": token})
        assert registered.status_code == 201
        users.append(registered.json()["id"])
        again = {**member, "username": f"inv-again-{name}", "invite": token}
        assert visitor.post("/users/register", json=again).status_code == 403
        assert visitor.get(f"/invites/{token}").status_code == 404
        used = admin.get("/admin/invites", params={"status": "used"}).json()["items"]
        assert any(i["email"] == emails[1] and i["used_by"] == member["username"] for i in used)

        # A revoked invite stops working (and the registration limit starts again for it).
        REGISTRATIONS.reset()
        link = admin.post("/admin/invites", json={"email": emails[2]}).json()
        other = link["link"].split("invite=", 1)[1]
        assert admin.post(f"/admin/invites/{link['invite']['id']}/revoke").status_code == 204
        assert visitor.get(f"/invites/{other}").status_code == 404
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
