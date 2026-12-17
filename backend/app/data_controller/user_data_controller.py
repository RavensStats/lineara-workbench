import hashlib
import hmac
import secrets
import unicodedata
from datetime import datetime, timedelta

from mysql.connector.errors import IntegrityError
from mysql.connector.errorcode import ER_DUP_ENTRY

from backend.app import moderation
from backend.app.data_controller.data_controller import Conflict, DataController
from backend.app.invites import use_invite
from backend.app.model.user import Account, User, UserPublic


_PASSWORD_SCHEME = "pbkdf2_sha256"
_PASSWORD_ITERATIONS = 600_000
DELETED_USERNAME_PREFIX = "former-member-"
DELETED_EMAIL_DOMAIN = "deleted.example.com"
# Checked when no account matches a login, so that answer takes as long as a wrong password
# (no one can tell from the timing which emails and usernames have accounts). Its password is
# random and was thrown away.
_DUMMY_HASH = (
    "pbkdf2_sha256$600000$45b9f174fdf01b83f05a04a582c7cf4f$"
    "d204eab01c7d38367f3e42043a18a58f494a75ed61b3fa044054dda2bfbf8cf9"
)
# The hash of the old seeded development account's password `dev` (dev-seed.sql). The startup
# check (preflight.py) refuses to run in production while any account has it.
DEV_SEED_HASH = (
    "pbkdf2_sha256$600000$c131c210dfbcd7f1103c170d34f25f56$"
    "200b07591435d567598aecf533471cd64e06fefa58c8c1332b56822a8c740c6c"
)
RESET_HOURS = 24  # an admin's password reset link works once within this time
# The admin page's row of an account (admin_routes.admin_user).
ADMIN_COLUMNS = (
    "id, username, email, is_admin, is_reviewer, deleted_at, suspended_at, suspended_reason"
)

class DuplicateUserError(Exception):
    """Raised when an email or username is already registered."""

    def __init__(self, field: str | None = None):
        self.field = field
        super().__init__(field or "email or username")


def _normalize_email(email: str) -> str:
    """
    Normalizes an email address to lower case.
    :param email:
    :return: Email address to lower case
    """
    return email.strip().lower()

def _normalize_username(username: str) -> str:
    """
    NFKC-normalises (full-width and other compatibility forms become plain letters) and trims
    surrounding whitespace; MySQL's configured collation compares case-insensitively.
    :param username:
    :return: Username without surrounding whitespace
    """
    return unicodedata.normalize("NFKC", username).strip()

class LastAdmin(Exception):
    """Removing this admin role would leave the site without an admin."""


# Account states (docs/state-machines.md, "Accounts"): active, suspended (an admin can lift it)
# and deleted (final). Only an active account can log in, hold a session, use or be given a
# password reset link, or have its roles or voting rights changed.
ACTIVE = "deleted_at IS NULL AND suspended_at IS NULL"


def account_state(row: dict) -> str:
    """'deleted', 'suspended' or 'active', from a row with deleted_at and suspended_at."""
    if row.get("deleted_at") is not None:
        return "deleted"
    return "suspended" if row.get("suspended_at") is not None else "active"


class AccountInactive(Conflict):
    """The account is deleted or suspended, so this change is refused (routes answer 409)."""

    def __init__(self, state: str):
        self.state = state
        super().__init__(state)


class SuspensionConflict(Conflict):
    """The account is already in the state asked for, or the admin making the change is no
    longer an active admin (two admins suspending each other at once: one gets this)."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def lock_account_state(cursor, user_id: int) -> str | None:
    """Lock the account's row for this transaction; its state, or None if there is none. Lock
    it before any password_reset row, so these transactions take their locks in one order."""
    cursor.execute(
        "SELECT deleted_at, suspended_at FROM `user` WHERE id = %s FOR UPDATE", (user_id,)
    )
    row = cursor.fetchone()
    if row is None:
        return None
    if not isinstance(row, dict):
        row = {"deleted_at": row[0], "suspended_at": row[1]}
    return account_state(row)


def like_escape(text: str) -> str:
    """Make `text` match literally inside a LIKE pattern (MySQL's default escape is the backslash)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def hash_password(password: str) -> str:
    """
    Hashes a password using PBKDF2-HMAC-SHA256 with a random salt.
    :param password:
    :return:
    """
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        _PASSWORD_ITERATIONS,
    )
    return (
        f"{_PASSWORD_SCHEME}${_PASSWORD_ITERATIONS}"
        f"${salt.hex()}${digest.hex()}"
    )


def verify_password(password: str, stored_password: str) -> bool:
    """
    Verifies a plaintext password against the stored PBKDF2 representation.
    :param password:
    :param stored_password:
    :return:
    """
    try:
        scheme, iterations_text, salt_hex, expected_hex = stored_password.split("$", 3)
        if scheme != _PASSWORD_SCHEME:
            return False
        iterations = int(iterations_text)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
        if not 1 <= iterations <= 2_000_000 or len(salt) != 16 or len(expected) != 32:
            return False
    except (ValueError, TypeError):
        return False

    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(actual, expected)


class UserDataController(DataController):
    """
    Inherit from DataController. This class is used whenever we want to query user data.
    """
    #region getter
    def get_by_email(self, email: str) -> User | None:
        """
        Get a user by email address.
        :param email:
        :return:
        """
        normalized_email = _normalize_email(email)
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    """
                    SELECT id, email, username, password, is_admin, is_reviewer,
                        (deleted_at IS NULL AND suspended_at IS NULL) AS active
                    FROM `user`
                    WHERE email = %s
                    LIMIT 1
                    """,
                    (normalized_email,),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()

        if row is None:
            return None

        return User(
            id=row["id"],
            email=row["email"],
            username=row["username"],
            password=row["password"],
            is_admin=bool(row.get("is_admin")),
            is_reviewer=bool(row.get("is_reviewer")),
            active=bool(row.get("active", True)),
        )

    def get_by_username(self, username: str) -> User | None:
        """
        Get a user by username.
        :param username:
        :return:
        """
        normalized_username = _normalize_username(username)
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    """
                    SELECT id, email, username, password, is_admin, is_reviewer,
                        (deleted_at IS NULL AND suspended_at IS NULL) AS active
                    FROM `user`
                    WHERE username = %s
                    LIMIT 1
                    """,
                    (normalized_username,),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
        if row is None:
            return None

        return User(
            id=row["id"],
            email=row["email"],
            username=row["username"],
            password=row["password"],
            is_admin=bool(row.get("is_admin")),
            is_reviewer=bool(row.get("is_reviewer")),
            active=bool(row.get("active", True)),
        )

    def get_email_by_id(self, user_id: int) -> str | None:
        """
        Gets the email according to the user id.
        :param user_id:
        :return:
        """
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    """
                    SELECT email
                    FROM `user`
                    WHERE id = %s
                    LIMIT 1
                    """,
                    (user_id,),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
        if row is None:
            return None

        return row["email"]

    def get_username_by_id(self, user_id: int) -> str | None:
        """
        Gets the username according to the user id.
        :param user_id:
        :return:
        """
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    """
                    SELECT username
                    FROM `user`
                    WHERE id = %s
                    LIMIT 1
                    """,
                    (user_id,),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
        if row is None:
            return None
        return row["username"]

    #endregion

    #region setter
    def create_user(self, email: str, username: str, password: str, invite: str | None = None) -> User:
        """
        Creates a new user using email, username, and password.
        :param email:
        :param username:
        :param password:
        :param invite: an invite token to use up in the same transaction (invite-only sign-up);
            raises InvalidInvite, and creates nothing, unless it is valid and for this email
        :return:
        """
        normalized_email = _normalize_email(email)
        normalized_username = _normalize_username(username)
        # Deleted accounts are renamed to these (account_data_controller): nobody may take them.
        if normalized_username.casefold().startswith(DELETED_USERNAME_PREFIX):
            raise DuplicateUserError("username")
        if normalized_email.endswith("@" + DELETED_EMAIL_DOMAIN):
            raise DuplicateUserError("email")
        password_hash = hash_password(password)

        try:
            with self.connection() as connection:
                cursor = connection.cursor()
                try:
                    invite_id = use_invite(cursor, invite, normalized_email) if invite else None
                    cursor.execute(
                        """
                        INSERT INTO `user` (email, username, password)
                        VALUES (%s, %s, %s)
                        """,
                        (normalized_email, normalized_username, password_hash),
                    )
                    user_id = cursor.lastrowid
                    if invite_id is not None:
                        cursor.execute("UPDATE invite SET used_by = %s WHERE id = %s", (user_id, invite_id))
                finally:
                    cursor.close()
        except IntegrityError as error:
            if error.errno == ER_DUP_ENTRY:
                # Inspect the key, not the duplicate value (which is user input).
                key = error.msg.rsplit(" for key ", 1)[-1].strip("'").rsplit(".", 1)[-1]
                field = {"uq_user_email": "email", "uq_user_username": "username"}.get(key)
                raise DuplicateUserError(field) from error
            raise

        return User(
            id=user_id,
            email=normalized_email,
            username=normalized_username,
            password=password_hash,
        )
    #endregion

    #region other
    def authenticate(self, email: str | None, username: str | None, password: str) -> User | None:
        """
        Authenticates a user by email or username, password is mandatory.
        :param email:
        :param username:
        :param password:
        :return:
        """
        user = None
        if email is not None:
            user = self.get_by_email(email)
        elif username is not None:
            user = self.get_by_username(username)
        if user is None or not user.active:
            # The same cost and answer as a wrong password: a deleted or suspended account's
            # password is not checked (a deleted one's is "!", which would fail at once).
            verify_password(password, _DUMMY_HASH)
            return None
        if not verify_password(password, user.password):
            return None
        return user

    def account_id(self, email: str | None, username: str | None) -> int | None:
        """The id of the account a login names (by email, else username), or None.

        The database's collation finds the same row for case, accent and width variants, so
        keying login limits on this id covers every spelling of one account."""
        if email is not None:
            column, value = "email", _normalize_email(email)
        elif username is not None:
            column, value = "username", _normalize_username(username)
        else:
            return None
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(f"SELECT id FROM `user` WHERE {column} = %s LIMIT 1", (value,))
                row = cursor.fetchone()
            finally:
                cursor.close()
        return int(row["id"]) if row else None

    def password_hash(self, user_id: int) -> str | None:
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute("SELECT password FROM `user` WHERE id = %s", (user_id,))
                row = cursor.fetchone()
            finally:
                cursor.close()
        return row["password"] if row else None

    def change_password(self, user_id: int, password: str, keep_session: str | None = None) -> None:
        """Set a new password and end every session of the account except `keep_session` (the
        token hash of the one that made the change, if any)."""
        password_hash = hash_password(password)
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute("UPDATE `user` SET password = %s WHERE id = %s", (password_hash, user_id))
                cursor.execute(
                    "DELETE FROM user_session WHERE user_id = %s AND token_hash <> %s",
                    (user_id, keep_session or ""),
                )
            finally:
                cursor.close()

    # Password reset links, made by an admin (like invite links: only the token's hash is kept)

    def create_password_reset(self, user_id: int, admin_id: int | None, digest: str,
                              now: datetime) -> datetime | None:
        """Store a reset link for this account, replacing any unused one; its expiry, or None
        if there is no such account. Raises AccountInactive for a deleted or suspended one: a
        reset link must not bring it back."""
        expires = now + timedelta(hours=RESET_HOURS)
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                state = lock_account_state(cursor, user_id)
                if state is None:
                    return None
                if state != "active":
                    raise AccountInactive(state)
                cursor.execute(
                    "DELETE FROM password_reset WHERE user_id = %s AND used_at IS NULL", (user_id,)
                )
                cursor.execute(
                    "INSERT INTO password_reset (token_hash, user_id, created_by, created_at, expires_at) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (digest, user_id, admin_id, now, expires),
                )
            finally:
                cursor.close()
        return expires

    def password_reset_user(self, digest: str, now: datetime) -> str | None:
        """The username a usable reset link is for, or None."""
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    "SELECT u.username FROM password_reset r JOIN `user` u ON u.id = r.user_id "
                    "WHERE r.token_hash = %s AND r.used_at IS NULL AND r.expires_at > %s "
                    "AND u.deleted_at IS NULL AND u.suspended_at IS NULL",
                    (digest, now),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
        return row["username"] if row else None

    def reset_password(self, digest: str, password: str, now: datetime) -> bool:
        """Use a reset link: set the new password and end every session, in one transaction.
        False when the link is unknown, used or expired, or its account is deleted or suspended
        (nothing changes).

        The account's row is locked first, then the link's (the order suspending uses too), so a
        suspension and a reset at the same moment run one after the other: the reset either
        finishes before the suspension, which then ends its sessions, or sees the suspension
        and changes nothing."""
        password_hash = hash_password(password)
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    "SELECT user_id FROM password_reset WHERE token_hash = %s "
                    "AND used_at IS NULL AND expires_at > %s",
                    (digest, now),
                )
                found = cursor.fetchone()
                if found is None or lock_account_state(cursor, found["user_id"]) != "active":
                    return False
                cursor.execute(
                    "SELECT id, user_id FROM password_reset WHERE token_hash = %s AND user_id = %s "
                    "AND used_at IS NULL AND expires_at > %s FOR UPDATE",
                    (digest, found["user_id"], now),
                )
                row = cursor.fetchone()
                if row is None:
                    return False
                cursor.execute(
                    "UPDATE password_reset SET used_at = %s WHERE id = %s AND used_at IS NULL",
                    (now, row["id"]),
                )
                if cursor.rowcount != 1:
                    return False
                cursor.execute(
                    "UPDATE `user` SET password = %s WHERE id = %s", (password_hash, row["user_id"])
                )
                cursor.execute("DELETE FROM user_session WHERE user_id = %s", (row["user_id"],))
            finally:
                cursor.close()
        return True
    #endregion

    def create_session(self, user_id: int, token_hash: str, expires_at: datetime) -> None:
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute("DELETE FROM user_session WHERE expires_at <= UTC_TIMESTAMP(6)")
                cursor.execute(
                    "INSERT INTO user_session (user_id, token_hash, expires_at) VALUES (%s, %s, %s)",
                    (user_id, token_hash, expires_at),
                )
            finally:
                cursor.close()

    def get_session_user(self, token_hash: str) -> Account | None:
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    "SELECT u.id, u.email, u.username, u.is_admin, u.is_reviewer FROM user_session s "
                    "JOIN `user` u ON u.id = s.user_id "
                    "WHERE s.token_hash = %s AND s.expires_at > UTC_TIMESTAMP(6) "
                    "AND u.deleted_at IS NULL AND u.suspended_at IS NULL",
                    (token_hash,),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
        return Account(**{**row, "is_admin": bool(row.get("is_admin")), "is_reviewer": bool(row.get("is_reviewer"))}) if row else None

    def delete_session(self, token_hash: str) -> None:
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute("DELETE FROM user_session WHERE token_hash = %s", (token_hash,))
            finally:
                cursor.close()

    def list_users(self, query: str, limit: int, offset: int) -> tuple[list[dict], int]:
        """Users whose username or email contains `query`, by username, with the total count."""
        pattern = "%" + like_escape(query) + "%"
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute("SELECT COUNT(*) AS total FROM `user` WHERE username LIKE %s OR email LIKE %s",
                               (pattern, pattern))
                total = cursor.fetchone()["total"]
                cursor.execute(
                    f"SELECT {ADMIN_COLUMNS} FROM `user` "
                    "WHERE username LIKE %s OR email LIKE %s ORDER BY username, id LIMIT %s OFFSET %s",
                    (pattern, pattern, limit, offset),
                )
                rows = cursor.fetchall()
            finally:
                cursor.close()
        return rows, total

    def set_roles(self, user_id: int, admin: bool | None, reviewer: bool | None) -> dict | None:
        """Change the given roles; None when the user does not exist. Raises AccountInactive
        for a deleted or suspended account."""
        changes = [(column, value) for column, value in (("is_admin", admin), ("is_reviewer", reviewer)) if value is not None]
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                if admin is False:
                    # Lock this account's and the admins' rows in one statement (in id order), so
                    # two admins cannot demote each other at once. A suspended admin cannot log
                    # in, so does not count as the remaining admin.
                    cursor.execute(
                        "SELECT id, is_admin, deleted_at, suspended_at FROM `user` "
                        "WHERE id = %s OR is_admin = TRUE ORDER BY id FOR UPDATE",
                        (user_id,),
                    )
                    rows = cursor.fetchall()
                    target = next((row for row in rows if row["id"] == user_id), None)
                    state = None if target is None else account_state(target)
                    others = [
                        row for row in rows
                        if row["id"] != user_id and row["is_admin"] and account_state(row) == "active"
                    ]
                else:
                    state, others = lock_account_state(cursor, user_id), None
                if state is None:
                    return None
                if state != "active":
                    raise AccountInactive(state)
                if others == []:
                    raise LastAdmin()
                cursor.execute(
                    "UPDATE `user` SET " + ", ".join(f"{column} = %s" for column, _ in changes) + " WHERE id = %s",
                    (*[value for _, value in changes], user_id),
                )
                cursor.execute(f"SELECT {ADMIN_COLUMNS} FROM `user` WHERE id = %s", (user_id,))
                row = cursor.fetchone()
            finally:
                cursor.close()
        return row

    def set_suspended(self, user_id: int, admin_id: int, suspend: bool, reason: str,
                      now: datetime) -> dict | None:
        """Suspend an account, or lift its suspension, with a reason; the admin row, or None when
        there is no such account. In one transaction: the change, a moderation_action row and,
        when suspending, the end of the account's sessions and unused reset links.

        Raises AccountInactive for a deleted account (deletion is final) and SuspensionConflict
        when it is already so, or when `admin_id` is no longer an active admin. Both rows are
        locked in id order first, so two admins suspending each other at once cannot both
        succeed and leave the site with no admin who can log in."""
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    "SELECT id, is_admin, deleted_at, suspended_at FROM `user` WHERE id IN (%s, %s) "
                    "ORDER BY id FOR UPDATE",
                    (user_id, admin_id),
                )
                rows = {row["id"]: row for row in cursor.fetchall()}
                target, actor = rows.get(user_id), rows.get(admin_id)
                if target is None:
                    return None
                if actor is None or not actor["is_admin"] or account_state(actor) != "active":
                    raise SuspensionConflict("Only an active admin can do this.")
                state = account_state(target)
                if state == "deleted":
                    raise AccountInactive(state)
                if suspend and state == "suspended":
                    raise SuspensionConflict("This account is already suspended.")
                if not suspend and state == "active":
                    raise SuspensionConflict("This account is not suspended.")
                if suspend:
                    cursor.execute(
                        "UPDATE `user` SET suspended_at = %s, suspended_by = %s, suspended_reason = %s "
                        "WHERE id = %s",
                        (now, admin_id, reason, user_id),
                    )
                    cursor.execute("DELETE FROM user_session WHERE user_id = %s", (user_id,))
                    cursor.execute(
                        "DELETE FROM password_reset WHERE user_id = %s AND used_at IS NULL", (user_id,)
                    )
                else:
                    cursor.execute(
                        "UPDATE `user` SET suspended_at = NULL, suspended_by = NULL, "
                        "suspended_reason = NULL WHERE id = %s",
                        (user_id,),
                    )
                moderation.record_account(
                    cursor, actor_id=admin_id, suspend=suspend, user_id=user_id, reason=reason, stamp=now
                )
                cursor.execute(f"SELECT {ADMIN_COLUMNS} FROM `user` WHERE id = %s", (user_id,))
                row = cursor.fetchone()
            finally:
                cursor.close()
        return row

    def search_usernames(self, prefix: str, limit: int, exclude_id: int) -> list[dict]:
        """Usernames starting with `prefix` (literally), for sharing (#84); never emails."""
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                # Deleted and suspended accounts cannot use a share, so they are not offered.
                cursor.execute(f"SELECT id, username FROM `user` WHERE username LIKE %s AND id <> %s "
                               f"AND {ACTIVE} ORDER BY username LIMIT %s",
                               (like_escape(prefix) + "%", exclude_id, limit))
                return cursor.fetchall()
            finally:
                cursor.close()
