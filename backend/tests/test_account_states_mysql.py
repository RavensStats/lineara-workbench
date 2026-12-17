"""Account states against real MySQL: suspending and lifting it, deletion being final, and a
suspension racing a password reset (docs/state-machines.md, "Accounts")."""

import os
import threading
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import mysql.connector
import pytest

from backend.app.data_controller.account_data_controller import AccountDataController
from backend.app.data_controller.edition_data_controller import EditionDataController
from backend.app.data_controller.user_data_controller import (
    AccountInactive,
    SuspensionConflict,
    UserDataController,
    verify_password,
)
from backend.app.invites import new_token

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.skipif(os.getenv("RUN_MYSQL_TESTS") != "1", reason="Set RUN_MYSQL_TESTS=1"),
]
PASSWORD = "first-password"
REASON = "Posted the same advert in every discussion."


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def sql(query, params=(), fetch=False):
    with UserDataController().connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(query, params)
            return cursor.fetchall() if fetch else None
        finally:
            cursor.close()


@pytest.fixture
def people():
    """(controller, admin, member): an admin and a member with a session each."""
    controller = UserDataController()
    made = []
    for role in ("admin", "member"):
        tag = uuid4().hex[:10]
        made.append(
            controller.create_user(f"state-{role}-{tag}@example.org", f"state-{tag}", PASSWORD)
        )
    admin, member = made
    sql("UPDATE `user` SET is_admin = TRUE WHERE id = %s", (admin.id,))
    for user in made:
        controller.create_session(user.id, uuid4().hex + uuid4().hex, now() + timedelta(hours=1))
    yield controller, admin, member
    ids = (admin.id, member.id)
    sql("DELETE FROM moderation_action WHERE target_user_id IN (%s, %s)", ids)
    sql("UPDATE `user` SET suspended_by = NULL WHERE id IN (%s, %s)", ids)
    sql("DELETE FROM `user` WHERE id IN (%s, %s)", ids)


def sessions(user_id):
    return sql("SELECT COUNT(*) AS n FROM user_session WHERE user_id = %s", (user_id,), True)[0][
        "n"
    ]


def test_a_suspension_refuses_every_path_until_it_is_lifted(people):
    controller, admin, member = people
    _, digest = new_token()
    controller.create_password_reset(member.id, admin.id, digest, now())
    token = uuid4().hex + uuid4().hex
    controller.create_session(member.id, token, now() + timedelta(hours=1))
    assert controller.get_session_user(token) is not None

    row = controller.set_suspended(member.id, admin.id, True, REASON, now())
    assert row["suspended_at"] is not None and row["suspended_reason"] == REASON
    assert sessions(member.id) == 0  # logged out everywhere
    assert controller.password_reset_user(digest, now()) is None  # the unused link is gone
    assert not controller.reset_password(digest, "a-new-password", now())
    assert controller.authenticate(member.email, None, PASSWORD) is None  # the right password
    assert controller.authenticate(None, member.username, PASSWORD) is None
    # A session that somehow exists is not honoured either.
    controller.create_session(member.id, token, now() + timedelta(hours=1))
    assert controller.get_session_user(token) is None
    with pytest.raises(AccountInactive):
        controller.create_password_reset(member.id, admin.id, new_token()[1], now())
    with pytest.raises(AccountInactive):
        controller.set_roles(member.id, None, True)
    with pytest.raises(AccountInactive):
        EditionDataController().set_voting_rights(member.id, admin.id, False, REASON)
    with pytest.raises(SuspensionConflict):
        controller.set_suspended(member.id, admin.id, True, REASON, now())
    assert member.username not in [
        r["username"] for r in controller.search_usernames("state-", 100, 0)
    ]
    listed = controller.list_users(member.username, 10, 0)[0]
    assert listed[0]["suspended_at"] is not None

    controller.set_suspended(member.id, admin.id, False, "Appeal heard and accepted.", now())
    assert controller.authenticate(member.email, None, PASSWORD) is not None  # old password
    assert controller.get_session_user(token) is not None
    with pytest.raises(SuspensionConflict):
        controller.set_suspended(member.id, admin.id, False, REASON, now())
    log = sql(
        "SELECT actor_id, action, content_type, content_id, reason FROM moderation_action "
        "WHERE target_user_id = %s ORDER BY id",
        (member.id,),
        fetch=True,
    )
    assert [(r["action"], r["content_type"], r["content_id"], r["actor_id"]) for r in log] == [
        ("suspend", "user", member.id, admin.id),
        ("unsuspend", "user", member.id, admin.id),
    ]
    assert log[0]["reason"] == REASON


def test_a_deleted_account_stays_deleted(people):
    controller, admin, member = people
    AccountDataController().delete_account(member.id, PASSWORD)
    for make in (
        lambda: controller.create_password_reset(member.id, admin.id, new_token()[1], now()),
        lambda: controller.set_roles(member.id, True, None),
        lambda: controller.set_roles(member.id, None, False),
        lambda: EditionDataController().set_voting_rights(member.id, admin.id, True, REASON),
        lambda: controller.set_suspended(member.id, admin.id, True, REASON, now()),
        lambda: controller.set_suspended(member.id, admin.id, False, REASON, now()),
    ):
        with pytest.raises(AccountInactive) as raised:
            make()
        assert raised.value.state == "deleted"
    row = sql(
        "SELECT is_admin, password, deleted_at FROM `user` WHERE id = %s", (member.id,), True
    )[0]
    assert (row["is_admin"], row["password"]) == (0, "!") and row["deleted_at"] is not None
    pseudonym = f"former-member-{member.id}"
    assert controller.authenticate(None, pseudonym, "!") is None
    assert pseudonym not in [
        r["username"] for r in controller.search_usernames("former-member-", 100, 0)
    ]


def test_a_reset_link_made_before_deletion_does_not_bring_the_account_back(people):
    controller, admin, member = people
    _, digest = new_token()
    controller.create_password_reset(member.id, admin.id, digest, now())
    # Deleting does not clear reset links itself; the account's state stops them.
    sql("UPDATE `user` SET deleted_at = %s WHERE id = %s", (now(), member.id))
    assert controller.password_reset_user(digest, now()) is None
    assert not controller.reset_password(digest, "a-new-password", now())
    assert verify_password(PASSWORD, controller.password_hash(member.id))


def test_two_admins_cannot_suspend_each_other(people):
    controller, admin, member = people
    sql("UPDATE `user` SET is_admin = TRUE WHERE id = %s", (member.id,))
    controller.set_suspended(member.id, admin.id, True, REASON, now())
    # The suspended admin's request, already past its session check, arrives a moment later.
    with pytest.raises(SuspensionConflict):
        controller.set_suspended(admin.id, member.id, True, REASON, now())
    assert (
        sql("SELECT suspended_at FROM `user` WHERE id = %s", (admin.id,), True)[0]["suspended_at"]
        is None
    )


def test_a_reset_waiting_on_a_suspension_changes_nothing(people):
    """A suspension holds the account's row; a reset of the same account that starts meanwhile
    waits for it, then sees the suspension and changes nothing."""
    controller, admin, member = people
    _, digest = new_token()
    controller.create_password_reset(member.id, admin.id, digest, now())
    holder = mysql.connector.connect(**controller.config)
    result = {}
    try:
        cursor = holder.cursor()
        holder.start_transaction()
        # The first statement of set_suspended: lock both rows in id order.
        cursor.execute(
            "SELECT id FROM `user` WHERE id IN (%s, %s) ORDER BY id FOR UPDATE",
            (admin.id, member.id),
        )
        cursor.fetchall()
        worker = threading.Thread(
            target=lambda: result.update(
                done=controller.reset_password(digest, "taken-over-password", now())
            )
        )
        worker.start()
        worker.join(timeout=2)
        assert worker.is_alive(), "the reset should wait for the account's row"
        cursor.execute(
            "UPDATE `user` SET suspended_at = %s, suspended_by = %s, suspended_reason = %s WHERE id = %s",
            (now(), admin.id, REASON, member.id),
        )
        cursor.execute("DELETE FROM user_session WHERE user_id = %s", (member.id,))
        cursor.execute(
            "DELETE FROM password_reset WHERE user_id = %s AND used_at IS NULL", (member.id,)
        )
        holder.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        holder.close()
    assert result["done"] is False
    assert verify_password(PASSWORD, controller.password_hash(member.id))
    assert controller.authenticate(member.email, None, "taken-over-password") is None


def test_a_suspension_and_a_reset_at_once_leave_the_account_suspended(people):
    """Run both at the same moment, many times: whichever goes first, the account ends up
    suspended with no session, and the reset's password does not log in."""
    controller, admin, member = people
    for round_ in range(5):
        _, digest = new_token()
        controller.create_password_reset(member.id, admin.id, digest, now())
        start = threading.Barrier(2)
        errors = []

        def suspend():
            start.wait()
            try:
                controller.set_suspended(member.id, admin.id, True, REASON, now())
            except Exception as error:  # noqa: BLE001  (reported below)
                errors.append(error)

        def reset():
            start.wait()
            try:
                controller.reset_password(digest, f"password-{round_}-reset", now())
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=suspend), threading.Thread(target=reset)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        assert not errors, errors
        state = sql("SELECT suspended_at FROM `user` WHERE id = %s", (member.id,), True)[0]
        assert state["suspended_at"] is not None
        assert sessions(member.id) == 0
        assert controller.authenticate(member.email, None, f"password-{round_}-reset") is None
        assert controller.password_reset_user(digest, now()) is None
        controller.set_suspended(member.id, admin.id, False, "Round over, lifting it again.", now())
