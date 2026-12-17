"""Account states (docs/state-machines.md, "Accounts"): deleted and suspended accounts cannot log
in, keep a session, use or be given a reset link, or have their roles or voting rights changed;
admins suspend and lift suspensions with a reason. Routes and SQL, in memory; the
test_account_states_mysql.py twin runs the SQL, its locks and a race against real MySQL."""

from datetime import datetime
from unittest.mock import MagicMock

import pytest

from backend.app.data_controller import user_data_controller
from backend.app.data_controller.edition_data_controller import EditionDataController
from backend.app.data_controller.mention_data_controller import MentionDataController
from backend.app.data_controller.user_data_controller import (
    AccountInactive,
    SuspensionConflict,
    UserDataController,
    account_state,
)
from backend.app.main import app
from backend.app.model.user import User
from backend.app.routes.admin_routes import get_invite_data_controller, get_user_data_controller
from backend.app.routes.edition_routes import get_edition_data_controller
from backend.tests.test_admin import logged_in

NOW = datetime(2026, 12, 17, 12, 0)
ROW = {
    "id": 9,
    "username": "anouk",
    "email": "anouk@ase3.com",
    "is_admin": 0,
    "is_reviewer": 0,
    "deleted_at": None,
    "suspended_at": None,
    "suspended_reason": None,
}
REASON = {"reason": "Posted the same advert in every discussion."}


def scripted(controller, *fetchone, fetchall=()):
    """Run `controller`'s SQL on a mock cursor that answers fetchone() with these rows in turn."""
    cursor = MagicMock()
    cursor.fetchone.side_effect = list(fetchone)
    cursor.fetchall.side_effect = list(fetchall)
    connection = MagicMock()
    connection.cursor.return_value = cursor
    controller.connection = MagicMock()
    controller.connection.return_value.__enter__.return_value = connection
    return cursor


def statements(cursor) -> list[str]:
    return [call.args[0] for call in cursor.execute.call_args_list]


# --- the state of a row -------------------------------------------------------------------


def test_the_state_of_an_account_row():
    assert account_state({"deleted_at": None, "suspended_at": None}) == "active"
    assert account_state({"deleted_at": None, "suspended_at": NOW}) == "suspended"
    # Deletion is final and wins over a suspension made before it.
    assert account_state({"deleted_at": NOW, "suspended_at": NOW}) == "deleted"


# --- logging in ---------------------------------------------------------------------------


@pytest.mark.parametrize("found", ["missing", "inactive", "wrong password"])
def test_an_inactive_account_gets_the_wrong_password_answer_at_the_same_cost(monkeypatch, found):
    checked = []
    monkeypatch.setattr(
        user_data_controller,
        "verify_password",
        lambda password, stored: checked.append(stored) or False,
    )
    user = User(id=9, email="anouk@ase3.com", username="anouk", password="!", active=False)
    if found == "missing":
        user = None
    elif found == "wrong password":
        user = user.model_copy(update={"active": True, "password": "pbkdf2_sha256$1$aa$bb"})
    monkeypatch.setattr(UserDataController, "get_by_email", lambda self, email: user)
    assert UserDataController().authenticate("anouk@ase3.com", None, "the-right-password") is None
    # Exactly one full password check every time: a deleted account's "!" is never checked,
    # since it would fail at once and the timing would tell.
    assert len(checked) == 1
    if found != "wrong password":
        assert checked == [user_data_controller._DUMMY_HASH]


def test_a_suspended_account_with_the_right_password_is_refused(monkeypatch):
    stored = user_data_controller.hash_password("the-right-password")
    user = User(id=9, email="a@ase3.com", username="anouk", password=stored, active=False)
    monkeypatch.setattr(UserDataController, "get_by_username", lambda self, name: user)
    assert UserDataController().authenticate(None, "anouk", "the-right-password") is None
    active = user.model_copy(update={"active": True})
    monkeypatch.setattr(UserDataController, "get_by_username", lambda self, name: active)
    assert UserDataController().authenticate(None, "anouk", "the-right-password") == active


def test_login_lookups_read_whether_the_account_is_active():
    controller = UserDataController()
    cursor = scripted(controller, {**ROW, "password": "x", "active": 0})
    assert controller.get_by_email("anouk@ase3.com").active is False
    assert "deleted_at IS NULL AND suspended_at IS NULL" in statements(cursor)[0]


def test_sessions_of_inactive_accounts_are_not_honoured():
    controller = UserDataController()
    cursor = scripted(controller, None)
    assert controller.get_session_user("a" * 64) is None
    assert "u.deleted_at IS NULL AND u.suspended_at IS NULL" in statements(cursor)[0]


# --- password reset links -----------------------------------------------------------------


@pytest.mark.parametrize("state", ["deleted", "suspended"])
def test_no_reset_link_is_made_for_an_inactive_account(state):
    controller = UserDataController()
    stamps = (NOW, None) if state == "deleted" else (None, NOW)
    cursor = scripted(controller, stamps)  # a plain cursor's row: (deleted_at, suspended_at)
    with pytest.raises(AccountInactive) as raised:
        controller.create_password_reset(9, 7, "d" * 64, NOW)
    assert raised.value.state == state
    assert "FOR UPDATE" in statements(cursor)[0]
    assert not any("password_reset" in sql for sql in statements(cursor))


def test_a_reset_link_is_made_for_an_active_account_after_locking_it():
    controller = UserDataController()
    cursor = scripted(controller, (None, None))
    assert controller.create_password_reset(9, 7, "d" * 64, NOW) is not None
    sql = statements(cursor)
    assert sql[0].startswith("SELECT deleted_at, suspended_at FROM `user`")
    assert sql[1].startswith("DELETE FROM password_reset") and sql[2].startswith("INSERT")


def test_a_reset_link_does_not_name_an_inactive_account():
    controller = UserDataController()
    cursor = scripted(controller, None)
    assert controller.password_reset_user("d" * 64, NOW) is None
    assert "u.deleted_at IS NULL AND u.suspended_at IS NULL" in statements(cursor)[0]


@pytest.mark.parametrize("state", [{"deleted_at": NOW}, {"suspended_at": NOW}])
def test_a_reset_link_of_an_inactive_account_changes_nothing(state):
    controller = UserDataController()
    account = {"deleted_at": None, "suspended_at": None, **state}
    cursor = scripted(controller, {"user_id": 9}, account)
    assert controller.reset_password("d" * 64, "a-new-password", NOW) is False
    sql = statements(cursor)
    assert len(sql) == 2 and "FOR UPDATE" in sql[1]  # the link is not even locked or used
    assert not any(s.startswith("UPDATE") or s.startswith("DELETE") for s in sql)


def test_a_reset_locks_the_account_before_the_link():
    controller = UserDataController()
    account = {"deleted_at": None, "suspended_at": None}
    cursor = scripted(controller, {"user_id": 9}, account, {"id": 3, "user_id": 9})
    cursor.rowcount = 1
    assert controller.reset_password("d" * 64, "a-new-password", NOW) is True
    sql = statements(cursor)
    assert sql[1].startswith("SELECT deleted_at, suspended_at FROM `user`")
    assert sql[2].startswith("SELECT id, user_id FROM password_reset") and "FOR UPDATE" in sql[2]
    assert sql[3].startswith("UPDATE password_reset") and sql[4].startswith("UPDATE `user`")


# --- roles, voting rights, searches -------------------------------------------------------


@pytest.mark.parametrize("stamps", [{"deleted_at": NOW}, {"suspended_at": NOW}])
def test_roles_of_an_inactive_account_cannot_change(stamps):
    controller = UserDataController()
    cursor = scripted(controller, {**ROW, **stamps})
    with pytest.raises(AccountInactive):
        controller.set_roles(9, None, True)
    assert not any(s.startswith("UPDATE") for s in statements(cursor))


def test_a_suspended_admin_does_not_count_as_the_remaining_admin():
    controller = UserDataController()
    target = {"id": 9, "is_admin": 1, "deleted_at": None, "suspended_at": None}
    other = {**target, "id": 11, "suspended_at": NOW}
    cursor = scripted(controller, fetchall=[[target, other]])
    with pytest.raises(user_data_controller.LastAdmin):
        controller.set_roles(9, False, None)
    assert "ORDER BY id FOR UPDATE" in statements(cursor)[0]
    assert len(statements(cursor)) == 1
    cursor = scripted(controller, ROW, fetchall=[[target, {**other, "suspended_at": None}]])
    assert controller.set_roles(9, False, None) == ROW


def test_removing_the_admin_role_of_an_inactive_account_is_refused_first():
    controller = UserDataController()
    target = {"id": 9, "is_admin": 1, "deleted_at": NOW, "suspended_at": None}
    scripted(controller, fetchall=[[target]])
    with pytest.raises(AccountInactive):
        controller.set_roles(9, False, None)
    scripted(controller, fetchall=[[{**target, "id": 11, "deleted_at": None}]])
    assert controller.set_roles(9, False, None) is None  # no such account


@pytest.mark.parametrize("stamps", [(NOW, None), (None, NOW)])
def test_voting_rights_of_an_inactive_account_cannot_change(stamps):
    controller = EditionDataController()
    cursor = scripted(controller, stamps)
    with pytest.raises(AccountInactive):
        controller.set_voting_rights(9, 7, False, "Spam votes on every tablet here.")
    assert not any(s.startswith("UPDATE") or s.startswith("INSERT") for s in statements(cursor))


def test_votes_of_suspended_accounts_are_not_counted():
    controller = EditionDataController()
    cursor = scripted(controller, fetchall=[[]])
    controller.vote_counts("HT-1")
    assert "u.suspended_at IS NULL" in statements(cursor)[0]


def test_share_and_mention_searches_leave_out_inactive_accounts():
    users = UserDataController()
    cursor = scripted(users, fetchall=[[]])
    users.search_usernames("an", 10, 7)
    assert "deleted_at IS NULL AND suspended_at IS NULL" in statements(cursor)[0]
    cursor = MagicMock()
    cursor.fetchall.return_value = []
    MentionDataController().search_user_mentions(cursor, "an", 10, 0)
    assert "deleted_at IS NULL AND suspended_at IS NULL" in statements(cursor)[0]


# --- suspending, in SQL -------------------------------------------------------------------

ADMIN = {"id": 7, "is_admin": 1, "deleted_at": None, "suspended_at": None}


def test_suspending_ends_sessions_and_reset_links_and_is_logged():
    controller = UserDataController()
    target = {"id": 9, "is_admin": 0, "deleted_at": None, "suspended_at": None}
    cursor = scripted(controller, {**ROW, "suspended_at": NOW}, fetchall=[[ADMIN, target]])
    row = controller.set_suspended(9, 7, True, "A reason that is long.", NOW)
    assert row["suspended_at"] == NOW
    sql = statements(cursor)
    assert "WHERE id IN (%s, %s) ORDER BY id FOR UPDATE" in sql[0]
    assert sql[1].startswith("UPDATE `user` SET suspended_at = %s")
    assert sql[2] == "DELETE FROM user_session WHERE user_id = %s"
    assert sql[3].startswith("DELETE FROM password_reset WHERE user_id = %s AND used_at IS NULL")
    assert sql[4].startswith("INSERT INTO moderation_action")
    assert cursor.execute.call_args_list[4].args[1] == (
        7,
        "suspend",
        9,
        9,
        "A reason that is long.",
        NOW,
    )


def test_lifting_a_suspension_is_logged_and_keeps_nothing_of_it():
    controller = UserDataController()
    target = {"id": 9, "is_admin": 0, "deleted_at": None, "suspended_at": NOW}
    cursor = scripted(controller, ROW, fetchall=[[ADMIN, target]])
    controller.set_suspended(9, 7, False, "Appeal heard and accepted.", NOW)
    sql = statements(cursor)
    assert sql[1].startswith("UPDATE `user` SET suspended_at = NULL, suspended_by = NULL")
    assert not any(s.startswith("DELETE") for s in sql)
    assert cursor.execute.call_args_list[2].args[1][1] == "unsuspend"


@pytest.mark.parametrize(
    ("suspend", "target", "actor", "error"),
    [
        (True, {"suspended_at": NOW}, {}, SuspensionConflict),  # already suspended
        (False, {}, {}, SuspensionConflict),  # not suspended
        (True, {"deleted_at": NOW}, {}, AccountInactive),  # deletion is final
        (False, {"deleted_at": NOW, "suspended_at": NOW}, {}, AccountInactive),
        (True, {}, {"suspended_at": NOW}, SuspensionConflict),  # suspended while asking
        (True, {}, {"is_admin": 0}, SuspensionConflict),  # no longer an admin
    ],
)
def test_suspension_changes_only_from_the_other_state(suspend, target, actor, error):
    controller = UserDataController()
    target = {"id": 9, "is_admin": 1, "deleted_at": None, "suspended_at": None, **target}
    cursor = scripted(controller, fetchall=[[{**ADMIN, **actor}, target]])
    with pytest.raises(error):
        controller.set_suspended(9, 7, suspend, "A reason that is long.", NOW)
    assert len(statements(cursor)) == 1  # nothing written, nothing logged


def test_suspending_a_missing_account_is_none():
    controller = UserDataController()
    scripted(controller, fetchall=[[ADMIN]])
    assert controller.set_suspended(99, 7, True, "A reason that is long.", NOW) is None


# --- the admin routes ---------------------------------------------------------------------


@pytest.fixture
def users():
    controller = MagicMock()
    controller.list_users.return_value = (
        [
            {**ROW, "suspended_at": NOW, "suspended_reason": "Spam, again and again."},
            {**ROW, "id": 12, "username": "former-member-12", "deleted_at": NOW},
        ],
        2,
    )
    controller.set_suspended.return_value = {**ROW, "suspended_at": NOW, "suspended_reason": "x"}
    app.dependency_overrides[get_user_data_controller] = lambda: controller
    yield controller
    app.dependency_overrides.clear()


@pytest.fixture
def admin(monkeypatch, users):
    monkeypatch.delenv("SIGN_REVIEWERS", raising=False)
    with logged_in(monkeypatch, admin=True) as client:
        yield client


def test_the_admin_list_shows_each_accounts_state(admin):
    items = admin.get("/admin/users").json()["items"]
    assert [item["state"] for item in items] == ["suspended", "deleted"]
    assert items[0]["suspended_reason"] == "Spam, again and again."
    assert items[0]["suspended_at"].startswith("2026-12-17T12:00:00")


def test_an_admin_suspends_and_lifts_a_suspension(admin, users):
    response = admin.post("/admin/users/9/suspend", json=REASON)
    assert response.status_code == 200 and response.json()["state"] == "suspended"
    users.set_suspended.assert_called_once()
    assert users.set_suspended.call_args.args[:4] == (9, 7, True, REASON["reason"])
    users.set_suspended.return_value = ROW
    response = admin.post("/admin/users/9/unsuspend", json=REASON)
    assert response.status_code == 200 and response.json()["state"] == "active"
    assert users.set_suspended.call_args.args[2] is False


def test_a_suspension_needs_a_reason_and_not_yourself(admin, users):
    assert admin.post("/admin/users/9/suspend", json={"reason": "spam"}).status_code == 422
    assert admin.post("/admin/users/9/suspend", json={}).status_code == 422
    response = admin.post("/admin/users/7/suspend", json=REASON)
    assert response.status_code == 409 and "your own" in response.json()["detail"]
    users.set_suspended.assert_not_called()


@pytest.mark.parametrize(
    ("raised", "status", "words"),
    [
        (AccountInactive("deleted"), 409, "cannot be undone"),
        (SuspensionConflict("This account is already suspended."), 409, "already suspended"),
    ],
)
def test_refused_suspensions_are_409(admin, users, raised, status, words):
    users.set_suspended.side_effect = raised
    response = admin.post("/admin/users/9/suspend", json=REASON)
    assert response.status_code == status and words in response.json()["detail"]


def test_suspending_a_missing_account_is_404(admin, users):
    users.set_suspended.return_value = None
    assert admin.post("/admin/users/99/unsuspend", json=REASON).status_code == 404


def test_only_admins_suspend(monkeypatch, users):
    with logged_in(monkeypatch, admin=False) as client:
        assert client.post("/admin/users/9/suspend", json=REASON).status_code == 403
    with logged_in(monkeypatch, admin=True, csrf=False) as client:
        assert client.post("/admin/users/9/suspend", json=REASON).status_code == 403
    users.set_suspended.assert_not_called()


@pytest.mark.parametrize("state", ["deleted", "suspended"])
def test_reset_links_and_roles_for_inactive_accounts_are_409(admin, users, state):
    users.create_password_reset.side_effect = AccountInactive(state)
    users.set_roles.side_effect = AccountInactive(state)
    response = admin.post("/admin/users/9/password-reset")
    assert response.status_code == 409 and state in response.json()["detail"]
    response = admin.patch("/admin/users/9", json={"reviewer": True})
    assert response.status_code == 409 and state in response.json()["detail"]


@pytest.mark.parametrize("state", ["deleted", "suspended"])
def test_voting_rights_of_inactive_accounts_are_409(admin, state):
    editions = MagicMock()
    editions.set_voting_rights.side_effect = AccountInactive(state)
    app.dependency_overrides[get_edition_data_controller] = lambda: editions
    response = admin.put(
        "/admin/users/9/voting", json={"can_vote": False, "reason": REASON["reason"]}
    )
    assert response.status_code == 409 and state in response.json()["detail"]


def test_a_deleted_accounts_address_cannot_be_invited(admin):
    invites = MagicMock()
    app.dependency_overrides[get_invite_data_controller] = lambda: invites
    response = admin.post("/admin/invites", json={"email": "former-member-12@deleted.example.com"})
    assert response.status_code == 409
    invites.create_invite.assert_not_called()
