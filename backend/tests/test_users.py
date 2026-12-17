import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from mysql.connector.errorcode import ER_BAD_NULL_ERROR, ER_DUP_ENTRY
from mysql.connector.errors import IntegrityError

from backend.app.data_controller.data_controller import DataController
from backend.app.data_controller.user_data_controller import (
    UserDataController,
    hash_password,
    verify_password,
)
from backend.app.main import app
from backend.app.model.user import User
from backend.app.routes.user_routes import get_user_data_controller


@pytest.fixture
def connection(monkeypatch):
    connection = MagicMock()
    monkeypatch.setattr(
        "backend.app.data_controller.data_controller.mysql.connector.connect",
        MagicMock(return_value=connection),
    )
    return connection


@pytest.fixture
def client(connection):
    # Exercise routes, controllers, hashing and SQL; replace only the DB driver.
    with TestClient(app, headers={"X-Requested-With": "ASE"}) as client:
        yield client


def test_password_hashes_are_salted():
    first = hash_password("dev")
    second = hash_password("dev")
    assert first != second
    assert first != "dev"
    assert verify_password("dev", first)
    assert verify_password("dev", second)
    assert not verify_password("wrong", first)


@pytest.mark.parametrize("stored", [
    "dev", "unknown$600000$00$00", "pbkdf2_sha256$invalid$00$00",
    "pbkdf2_sha256$0$00$00", "pbkdf2_sha256$-1$00$00",
    "pbkdf2_sha256$9999999999$00$00", "pbkdf2_sha256$600000$zz$zz",
    "pbkdf2_sha256$600000$00$00",
])
def test_invalid_password_hash_is_rejected(stored):
    assert not verify_password("dev", stored)


def test_development_seed_password():
    sql = (Path(__file__).parents[1] / "app/database/dev-seed.sql").read_text()
    stored = re.search(r"'(pbkdf2_sha256\$[^']+)'", sql).group(1)
    assert verify_password("dev", stored)
    assert not verify_password("incorrect", stored)


def test_mysql_configuration_uses_environment(monkeypatch):
    values = {
        "MYSQL_HOST": "db.example", "MYSQL_PORT": "3307",
        "MYSQL_USER": "test-user", "MYSQL_PASSWORD": "test-password",
        "MYSQL_DATABASE": "test-db",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    assert DataController().config == {
        "host": "db.example", "port": 3307, "user": "test-user",
        "password": "test-password", "database": "test-db", "connection_timeout": 5,
    }


@pytest.mark.parametrize("username", ["Student", "  Student\t"])
def test_registration_stores_hash_and_returns_public_user(client, connection, username):
    cursor = connection.cursor.return_value
    cursor.lastrowid = 42
    response = client.post("/users/register", json={"email": "Student@ASE3.com", "username": username, "password": "secret-password"})
    assert response.status_code == 201
    assert response.json() == {"id": 42, "email": "student@ase3.com", "username": "Student"}
    sql, parameters = cursor.execute.call_args.args
    assert "VALUES (%s, %s, %s)" in sql
    assert parameters[0] == "student@ase3.com"
    assert parameters[1] == "Student"
    assert verify_password("secret-password", parameters[2])
    assert parameters[2] != "secret-password"
    connection.commit.assert_called_once()
    connection.rollback.assert_not_called()
    cursor.close.assert_called_once()
    connection.close.assert_called_once()


@pytest.mark.parametrize("message,field", [
    ("Duplicate entry 'dev@ase3.com' for key 'user.uq_user_email'", "email"),
    ("Duplicate entry 'dev' for key 'user.uq_user_username'", "username"),
    ("Duplicate entry 'uq_user_email' for key 'uq_user_username'", "username"),
    ("Duplicate entry 'dev' for key 'legacy_index'", None),
])
def test_duplicate_user_rolls_back_and_returns_conflict(client, connection, message, field):
    connection.cursor.return_value.execute.side_effect = IntegrityError(msg=message, errno=ER_DUP_ENTRY)
    response = client.post("/users/register", json={"email": "dev@ase3.com", "username": "ada", "password": "dev-password"})
    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "duplicate_user", "field": field}}
    connection.rollback.assert_called_once()
    connection.commit.assert_not_called()
    connection.cursor.return_value.close.assert_called_once()
    connection.close.assert_called_once()


def test_other_integrity_errors_are_not_reported_as_duplicate(connection):
    connection.cursor.return_value.execute.side_effect = IntegrityError(errno=ER_BAD_NULL_ERROR)
    with pytest.raises(IntegrityError):
        UserDataController().create_user("dev@ase3.com", "dev", "dev")
    connection.rollback.assert_called_once()
    connection.close.assert_called_once()


def test_transaction_error_rolls_back_and_closes(connection):
    with pytest.raises(RuntimeError):
        with DataController().connection():
            raise RuntimeError("query failed")
    connection.rollback.assert_called_once()
    connection.commit.assert_not_called()
    connection.close.assert_called_once()


def test_login_returns_public_user(client, connection, monkeypatch):
    monkeypatch.delenv("SIGN_REVIEWERS", raising=False)
    connection.cursor.return_value.fetchone.return_value = {
        "id": 1, "email": "dev@ase3.com", "username": "dev", "password": hash_password("dev"),
    }
    response = client.post("/users/login", json={"email": "DEV@ase3.com", "password": "dev"})
    assert response.status_code == 200
    assert response.json().pop("csrf_token")
    assert {k: v for k, v in response.json().items() if k != "csrf_token"} == {"authenticated": True, "reviewer": False, "admin": False, "user": {"id": 1, "email": "dev@ase3.com", "username": "dev"}}
    sql, parameters = connection.cursor.return_value.execute.call_args_list[0].args
    assert "WHERE email = %s" in sql
    assert parameters == ("dev@ase3.com",)
    assert "HttpOnly" in response.headers["set-cookie"]
    # The account's id (for the login limits), the account, and the new session.
    assert connection.close.call_count == 3


@pytest.mark.parametrize("exists", [True, False])
def test_login_uses_same_error_for_wrong_password_and_unknown_user(client, connection, exists):
    connection.cursor.return_value.fetchone.return_value = (
        {"id": 1, "email": "dev@ase3.com", "username": "dev", "password": hash_password("dev")}
        if exists else None
    )
    response = client.post("/users/login", json={"email": "dev@ase3.com", "password": "wrong"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password."}


@pytest.mark.parametrize("route", ["register", "login"])
@pytest.mark.parametrize("payload", [
    {"email": "invalid", "password": "dev"},
    {"email": "dev@ase3.com", "password": ""},
    {"email": "dev@ase3.com", "password": "x" * 1025},
    {"email": "dev@ase3.com"},
    {"password": "dev"},
])
def test_invalid_credentials_are_rejected_before_database_access(client, connection, route, payload):
    if route == "register":
        payload = {**payload, "username": "dev"}
    assert client.post(f"/users/{route}", json=payload).status_code == 422
    connection.cursor.assert_not_called()


@pytest.mark.parametrize("username", [None, "", "   ", "x" * 256])
def test_registration_rejects_missing_or_invalid_username(client, connection, username):
    payload = {"email": "dev@ase3.com", "password": "dev"}
    if username is not None:
        payload["username"] = username
    response = client.post("/users/register", json=payload)
    assert response.status_code == 422
    assert any(error["loc"] == ["body", "username"] for error in response.json()["detail"])
    connection.cursor.assert_not_called()


def test_lookup_parameterizes_untrusted_input(connection):
    connection.cursor.return_value.fetchone.return_value = None
    value = "' OR 1=1 --"
    assert UserDataController().get_by_email(value) is None
    sql, parameters = connection.cursor.return_value.execute.call_args.args
    assert value not in sql
    assert parameters == (value.lower(),)


def test_routes_support_controller_injection(monkeypatch):
    monkeypatch.setenv("SIGN_REVIEWERS", "dev@ase3.com")
    controller = MagicMock()
    controller.authenticate.return_value = User(id=7, email="dev@ase3.com", username="dev", password="private-hash")
    app.dependency_overrides[get_user_data_controller] = lambda: controller
    try:
        with TestClient(app, headers={"X-Requested-With": "ASE"}) as client:
            response = client.post("/users/login", json={"email": "dev@ase3.com", "password": "dev"})
        assert response.json().pop("csrf_token")
        assert {k: v for k, v in response.json().items() if k != "csrf_token"} == {"authenticated": True, "reviewer": True, "admin": False, "user": {"id": 7, "email": "dev@ase3.com", "username": "dev"}}
    finally:
        app.dependency_overrides.clear()


def test_login_reports_the_roles_stored_on_the_account(client, connection, monkeypatch):
    monkeypatch.delenv("SIGN_REVIEWERS", raising=False)
    connection.cursor.return_value.fetchone.return_value = {
        "id": 1, "email": "dev@ase3.com", "username": "dev", "password": hash_password("dev"),
        "is_admin": 1, "is_reviewer": 1,
    }
    body = client.post("/users/login", json={"email": "dev@ase3.com", "password": "dev"}).json()
    assert (body["admin"], body["reviewer"]) == (True, True)
    # The roles are flags beside the user, never fields of the public user object.
    assert body["user"] == {"id": 1, "email": "dev@ase3.com", "username": "dev"}
    sql = connection.cursor.return_value.execute.call_args_list[1].args[0]  # [0]: the id
    assert "is_admin" in sql and "is_reviewer" in sql


def test_health_and_openapi_import_without_mysql():
    with TestClient(app, headers={"X-Requested-With": "ASE"}) as client:
        assert client.get("/health").json() == {"status": "ok"}
        paths = client.get("/openapi.json").json()["paths"]
    assert "post" in paths["/users/register"]
    assert "post" in paths["/users/login"]


@pytest.fixture
def as_42(monkeypatch, client):
    """The client logged in as user 42 (the session lookup is stubbed; the field query is real)."""
    from backend.app.auth import COOKIE_NAME
    from backend.app.model.user import Account
    monkeypatch.setattr(UserDataController, "get_session_user", lambda self, digest:
                        Account(id=42, email="dev@ase3.com", username="Developer"))
    client.cookies.set(COOKIE_NAME, "c" * 43)
    return client


@pytest.mark.parametrize("field,value", [("email", "dev@ase3.com"), ("username", "Developer")])
def test_profile_field_returns_selected_value_without_password(as_42, connection, field, value):
    client = as_42
    cursor = connection.cursor.return_value
    cursor.execute.return_value = None
    cursor.fetchone.return_value = {field: value}
    response = client.get(f"/users/42/{field}")
    assert response.status_code == 200
    assert response.json() == {field: value}
    sql, parameters = cursor.execute.call_args.args
    assert f"SELECT {field}" in sql
    assert "password" not in sql
    assert "WHERE id = %s" in sql
    assert parameters == (42,)
    cursor.close.assert_called_once()
    connection.close.assert_called_once()


@pytest.mark.parametrize("field", ["email", "username"])
def test_profile_field_returns_not_found(as_42, connection, field):
    connection.cursor.return_value.fetchone.return_value = None
    response = as_42.get(f"/users/42/{field}")
    assert response.status_code == 404
    assert response.json() == {"detail": "User not found."}


@pytest.mark.parametrize("field", ["email", "username"])
@pytest.mark.parametrize("user_id", ["0", "-1", "invalid"])
def test_profile_field_rejects_invalid_id(as_42, connection, field, user_id):
    assert as_42.get(f"/users/{user_id}/{field}").status_code == 422
    connection.cursor.assert_not_called()


@pytest.mark.parametrize("field", ["email", "username"])
def test_profile_fields_are_private(client, as_42, connection, field):
    """Nobody can list other accounts' emails or usernames by counting ids (#98)."""
    connection.cursor.return_value.fetchone.return_value = {field: "someone@else.com"}
    response = as_42.get(f"/users/43/{field}")
    assert (response.status_code, response.json()) == (404, {"detail": "User not found."})
    connection.cursor.return_value.execute.assert_not_called()
    as_42.cookies.clear()
    assert as_42.get(f"/users/42/{field}").status_code == 401


@pytest.mark.parametrize("username", ["dev", "  dev\t"])
def test_login_accepts_username_from_existing_frontend(client, connection, username):
    connection.cursor.return_value.fetchone.return_value = {
        "id": 1, "email": "dev@ase3.com", "username": "dev", "password": hash_password("dev"),
    }
    response = client.post("/users/login", json={"username": username, "password": "dev"})
    assert response.status_code == 200
    assert response.json()["user"]["username"] == "dev"
    sql, parameters = connection.cursor.return_value.execute.call_args_list[0].args
    assert "WHERE username = %s" in sql
    assert parameters == ("dev",)


@pytest.mark.parametrize("username", [None, "", "   "])
def test_login_requires_nonblank_identifier(client, connection, username):
    response = client.post("/users/login", json={"username": username, "password": "dev"})
    assert response.status_code == 422
    connection.cursor.assert_not_called()


def test_login_prefers_email_when_both_identifiers_are_given(client, connection):
    connection.cursor.return_value.fetchone.return_value = {
        "id": 1, "email": "dev@ase3.com", "username": "dev", "password": hash_password("dev"),
    }
    response = client.post("/users/login", json={"email": "dev@ase3.com", "username": "other", "password": "dev"})
    assert response.status_code == 200
    # Login also opens a session (#65), so find the user lookup among the statements.
    lookups = [call.args for call in connection.cursor.return_value.execute.call_args_list
               if call.args[0].lstrip().startswith("SELECT") and "password" in call.args[0]]
    assert [(("WHERE email = %s" in sql), parameters) for sql, parameters in lookups] == [(True, ("dev@ase3.com",))]
    sql, parameters = connection.cursor.return_value.execute.call_args_list[0].args
    assert "WHERE email = %s" in sql
    assert parameters == ("dev@ase3.com",)


def test_registration_accepts_maximum_lengths(client, connection):
    connection.cursor.return_value.lastrowid = 5
    username, password = "u" * 64, "p" * 1024
    response = client.post("/users/register", json={"email": "dev@ase3.com", "username": username, "password": password})
    assert response.status_code == 201
    assert response.json()["username"] == username


def test_unicode_password_round_trips():
    stored = hash_password("pässwörd-🔑")
    assert verify_password("pässwörd-🔑", stored)
    assert not verify_password("passwort-🔑", stored)


def test_login_does_not_reveal_password_hash(client, connection):
    connection.cursor.return_value.fetchone.return_value = {
        "id": 1, "email": "dev@ase3.com", "username": "dev", "password": hash_password("dev"),
    }
    body = client.post("/users/login", json={"email": "dev@ase3.com", "password": "dev"}).text
    assert "pbkdf2" not in body
