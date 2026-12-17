"""Sign-in hardening against real MySQL: one account id for every spelling, password change and
reset links, the development account's retirement, and the preflight's database checks."""

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import mysql.connector
import pytest

from backend.app.data_controller.user_data_controller import (
    DEV_SEED_HASH,
    UserDataController,
    verify_password,
)
from backend.app.invites import new_token
from backend.app.preflight import PreflightDataController

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]
DATABASE = Path(__file__).resolve().parents[1] / "app" / "database"


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def account():
    tag = uuid4().hex[:10]
    controller = UserDataController()
    user = controller.create_user(f"signin-{tag}@example.org", f"signin-{tag}", "first-password")
    yield controller, user
    with controller.connection() as connection:
        cursor = connection.cursor()
        cursor.execute("DELETE FROM `user` WHERE id = %s", (user.id,))
        cursor.close()


def sessions(controller, user_id):
    with controller.connection() as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT token_hash FROM user_session WHERE user_id = %s", (user_id,))
        rows = [row[0] for row in cursor.fetchall()]
        cursor.close()
    return sorted(rows)


def test_every_spelling_of_an_account_has_one_id(account):
    controller, user = account
    spellings = [
        (user.email, None),
        (user.email.upper(), None),
        (None, user.username),
        (None, user.username.upper()),
        (
            None,
            "".join(chr(ord(c) + 0xFEE0) if c.isalnum() else c for c in user.username),
        ),  # full width
    ]
    assert {controller.account_id(email, name) for email, name in spellings} == {user.id}
    assert controller.account_id("nobody-" + user.email, None) is None


def test_a_password_change_ends_the_other_sessions(account):
    controller, user = account
    expires = now() + timedelta(hours=1)
    for digest in ("a" * 64, "b" * 64):
        controller.create_session(user.id, digest, expires)
    controller.change_password(user.id, "second-password", keep_session="a" * 64)
    assert sessions(controller, user.id) == ["a" * 64]
    assert verify_password("second-password", controller.password_hash(user.id))


def test_a_reset_link_works_once_and_ends_every_session(account):
    controller, user = account
    controller.create_session(user.id, "c" * 64, now() + timedelta(hours=1))
    _, old = new_token()
    _, digest = new_token()
    assert controller.create_password_reset(user.id, None, old, now()) is not None
    assert controller.create_password_reset(user.id, None, digest, now()) is not None
    assert controller.create_password_reset(10**15, None, "d" * 64, now()) is None
    assert controller.password_reset_user(old, now()) is None  # replaced
    assert controller.password_reset_user(digest, now()) == user.username
    assert controller.reset_password(digest, "reset-password", now())
    assert not controller.reset_password(digest, "again-password", now())
    assert verify_password("reset-password", controller.password_hash(user.id))
    assert sessions(controller, user.id) == []
    _, late = new_token()
    controller.create_password_reset(user.id, None, late, now() - timedelta(days=2))
    assert not controller.reset_password(late, "late-password", now())


def test_the_development_account_is_found_and_retired_by_its_migration():
    # docker-compose.yml loads dev-seed.sql into the test database.
    assert PreflightDataController().dev_accounts() >= 1
    connection = mysql.connector.connect(**UserDataController().config)
    try:
        cursor = connection.cursor()
        script = (DATABASE / "migration-auth" / "402_retire_dev_account.sql").read_text(
            encoding="utf-8"
        )
        for chunk in script.split(";"):
            lines = [line for line in chunk.splitlines() if not line.strip().startswith("--")]
            if "\n".join(lines).strip():
                cursor.execute("\n".join(lines))
        cursor.execute("SELECT COUNT(*) FROM `user` WHERE password = %s", (DEV_SEED_HASH,))
        assert cursor.fetchone()[0] == 0
        cursor.execute("SELECT is_admin, is_reviewer FROM `user` WHERE email = 'dev@ase3.com'")
        assert cursor.fetchone() == (0, 0)
        cursor.close()
    finally:
        connection.rollback()  # other tests still log in as dev
        connection.close()
    assert PreflightDataController().dev_accounts() >= 1


def test_the_preflight_reads_the_grants():
    grants = PreflightDataController().grants()
    assert grants and all(grant.upper().startswith("GRANT") for grant in grants)
