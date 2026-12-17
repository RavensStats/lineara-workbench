"""Invite-only sign-up: who may register, invite requests and single-use invite links.

`REGISTRATION_MODE=open` lets anyone register, as before. `invite` asks for an invite: a visitor requests one, an admin approves it (or makes one for an email address), and
the link `/register?invite=<token>` lets that email address register once within 7 days.
Only the token's SHA-256 is stored, as with sessions.

The mode fails closed: an unknown value means `invite`, and so does no value when
APP_ENV=production. Only development defaults to `open`.

When `SMTP_HOST` is set, the link is also emailed; a failed email is logged and never fails
the request, since the admin page shows the link to copy.
"""

import hashlib
import logging
import os
import re
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from mysql.connector.errorcode import ER_DUP_ENTRY
from mysql.connector.errors import IntegrityError

from backend.app.data_controller.data_controller import DataController
from backend.app.notifications import notify

log = logging.getLogger(__name__)

INVITE_DAYS = 7
MAX_PENDING = 200  # requests waiting for an admin; more are refused until some are decided
CAP_LOCK = "invite_request_cap"  # named lock: one request at a time counts and inserts
CAP_LOCK_SECONDS = 5
NOTIFY_SECONDS = 10 * 60  # admins hear about new requests at most this often
PENDING_DAYS = 30  # undecided requests are deleted after this long
DECIDED_DAYS = 90  # decided requests (name, email, reason) are deleted after this long
URL = re.compile(r"(?:https?://|ftp://|www\.)\S+", re.IGNORECASE)
STATUSES = ("pending", "approved", "rejected")
INVITE_STATES = ("active", "used", "revoked", "expired")
INVITE_NOT_VALID = "This invite link is not valid. It may have been used, revoked or expired."
INVITE_WRONG_EMAIL = "This invite is for a different email address."


MODES = ("open", "invite")
_warned: set[str] = set()


def production() -> bool:
    return os.getenv("APP_ENV", "").strip().lower() == "production"


def registration_mode() -> str:
    """`open` or `invite`, from REGISTRATION_MODE. Fails closed: an unknown value is `invite`
    (with a warning), and so is a missing one when APP_ENV=production."""
    value = os.getenv("REGISTRATION_MODE", "").strip().lower()
    if value in MODES:
        return value
    if not value:
        return "invite" if production() else "open"
    if value not in _warned:  # read on every request: warn once per value
        _warned.add(value)
        log.warning("REGISTRATION_MODE=%r is not open or invite; treating it as invite", value)
    return "invite"


def normalise_email(email: str) -> str:
    return email.strip().lower()


def strip_urls(text: str) -> str:
    return " ".join(URL.sub("", text).split())


def new_token() -> tuple[str, str]:
    """A new invite token and the SHA-256 hex digest that is stored instead of it."""
    token = secrets.token_urlsafe(32)
    return token, token_digest(token)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invite_path(token: str) -> str:
    return f"/register?invite={token}"


def invite_link(token: str) -> str:
    """The link to send: absolute when PUBLIC_BASE_URL is set, else a path on this site."""
    return os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/") + invite_path(token)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class InvalidInvite(Exception):
    """The invite does not exist, is used, revoked or expired, or is for another email."""

    def __init__(self, wrong_email: bool = False):
        self.wrong_email = wrong_email
        super().__init__("wrong email" if wrong_email else "invalid invite")


class RequestsPaused(Exception):
    """MAX_PENDING requests are already waiting."""


class InviteDataController(DataController):
    # Requests

    def add_request(self, name: str, email: str, reason: str) -> bool:
        """Store a pending request; False when this email already has one (nothing is stored).

        Requests older than PENDING_DAYS (undecided) or DECIDED_DAYS (decided) are deleted
        first, so stale ones neither keep personal data nor hold places under MAX_PENDING.

        The count and the insert run under one named lock (released when the connection closes,
        after the commit), so concurrent requests cannot all see 199 pending and pass the cap.
        Raises RequestsPaused also when the lock is not free within CAP_LOCK_SECONDS."""
        now = _now()
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute("SELECT GET_LOCK(%s, %s)", (CAP_LOCK, CAP_LOCK_SECONDS))
                if (cursor.fetchone() or (None,))[0] != 1:
                    raise RequestsPaused()
                cursor.execute(
                    "DELETE FROM invite_request WHERE (status = 'pending' AND created_at < %s) "
                    "OR (status <> 'pending' AND decided_at < %s)",
                    (now - timedelta(days=PENDING_DAYS), now - timedelta(days=DECIDED_DAYS)),
                )
                cursor.execute(
                    "SELECT COUNT(*) FROM invite_request WHERE status = 'pending' AND email = %s",
                    (email,),
                )
                if cursor.fetchone()[0]:
                    return False
                cursor.execute("SELECT COUNT(*) FROM invite_request WHERE status = 'pending'")
                if cursor.fetchone()[0] >= MAX_PENDING:
                    raise RequestsPaused()
                try:
                    cursor.execute(
                        "INSERT INTO invite_request (name, email, reason, status, created_at) "
                        "VALUES (%s, %s, %s, 'pending', %s)",
                        (name, email, reason, now),
                    )
                except IntegrityError as error:  # the same email at the same moment
                    if error.errno == ER_DUP_ENTRY:
                        return False
                    raise
                return True
            finally:
                cursor.close()

    def requests(self, status: str, limit: int) -> list[dict]:
        return self._rows(
            "SELECT r.id, r.name, r.email, r.reason, r.status, r.created_at, r.decided_at, "
            "u.username AS decided_by, EXISTS (SELECT 1 FROM `user` a "
            "WHERE LOWER(a.email) = r.email) AS has_account FROM invite_request r "
            "LEFT JOIN `user` u ON u.id = r.decided_by WHERE r.status = %s "
            "ORDER BY r.id " + ("ASC" if status == "pending" else "DESC") + " LIMIT %s",
            (status, limit),
        )

    def decide(
        self, request_id: int, admin_id: int, approve: bool
    ) -> tuple[dict | None, dict | None, str]:
        """Approve or reject a pending request: (request row or None, invite row or None, token).

        The request row's `changed` is False when it was already decided. Approving also
        creates the invite, in the same transaction, unless the email already has an account:
        such an invite could never be used, so the request is approved without one."""
        status = "approved" if approve else "rejected"
        now = _now()
        token, invite = "", None
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    "UPDATE invite_request SET status = %s, decided_by = %s, decided_at = %s "
                    "WHERE id = %s AND status = 'pending'",
                    (status, admin_id, now, request_id),
                )
                changed = cursor.rowcount == 1
                cursor.execute(
                    "SELECT id, name, email, reason, status, created_at, decided_at FROM invite_request "
                    "WHERE id = %s",
                    (request_id,),
                )
                row = cursor.fetchone()
                if changed and approve and not self._has_account(cursor, row["email"]):
                    token, digest = new_token()
                    invite = self._insert_invite(
                        cursor, digest, row["email"], admin_id, now, request_id
                    )
            finally:
                cursor.close()
        if row is None:
            return None, None, ""
        return {**row, "changed": changed}, invite, token

    # Invites

    def create_invite(self, email: str, admin_id: int) -> tuple[dict, str]:
        token, digest = new_token()
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                row = self._insert_invite(cursor, digest, email, admin_id, _now(), None)
            finally:
                cursor.close()
        return row, token

    @staticmethod
    def _has_account(cursor, email: str) -> bool:
        cursor.execute("SELECT COUNT(*) AS n FROM `user` WHERE LOWER(email) = %s", (email,))
        row = cursor.fetchone()
        return bool(row["n"] if isinstance(row, dict) else row[0])

    def _insert_invite(self, cursor, digest, email, admin_id, now, request_id) -> dict:
        """Insert an invite; older active invites for the same email are revoked, so one email
        has at most one usable link."""
        expires = now + timedelta(days=INVITE_DAYS)
        cursor.execute(
            "UPDATE invite SET revoked_at = %s WHERE email = %s AND used_at IS NULL "
            "AND revoked_at IS NULL AND expires_at > %s",
            (now, email, now),
        )
        cursor.execute(
            "INSERT INTO invite (token_hash, email, created_by, created_at, expires_at, request_id) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (digest, email, admin_id, now, expires, request_id),
        )
        return {
            "id": cursor.lastrowid,
            "email": email,
            "created_at": now,
            "expires_at": expires,
            "request_id": request_id,
        }

    def valid_email(self, digest: str) -> str | None:
        """The email an unused, unrevoked, unexpired invite is for; None otherwise."""
        rows = self._rows(
            "SELECT email FROM invite WHERE token_hash = %s AND used_at IS NULL "
            "AND revoked_at IS NULL AND expires_at > %s",
            (digest, _now()),
        )
        return rows[0]["email"] if rows else None

    def invites(self, state: str, limit: int) -> list[dict]:
        where = {
            "active": "i.used_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > %s",
            "used": "i.used_at IS NOT NULL",
            "revoked": "i.revoked_at IS NOT NULL AND i.used_at IS NULL",
            "expired": "i.used_at IS NULL AND i.revoked_at IS NULL AND i.expires_at <= %s",
        }[state]
        return self._rows(
            "SELECT i.id, i.email, c.username AS created_by, i.created_at, i.expires_at, i.used_at, "
            "u.username AS used_by, i.revoked_at, i.request_id FROM invite i "
            "LEFT JOIN `user` c ON c.id = i.created_by LEFT JOIN `user` u ON u.id = i.used_by "
            f"WHERE {where} ORDER BY i.id DESC LIMIT %s",
            ((_now(),) if "%s" in where else ()) + (limit,),
        )

    def revoke(self, invite_id: int) -> bool | None:
        """Revoke an active invite. True if revoked now, False if used, revoked or expired
        already, None if there is no such invite."""
        now = _now()
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "UPDATE invite SET revoked_at = %s WHERE id = %s AND used_at IS NULL "
                    "AND revoked_at IS NULL AND expires_at > %s",
                    (now, invite_id, now),
                )
                if cursor.rowcount == 1:
                    return True
                cursor.execute("SELECT id FROM invite WHERE id = %s", (invite_id,))
                return False if cursor.fetchone() else None
            finally:
                cursor.close()

    # Announcing new requests to the admins

    def claim_unannounced(self, window_seconds: float) -> tuple[int, datetime | None]:
        """Mark the pending requests no admin has heard about as announced now, unless the last
        announcement is less than `window_seconds` old: (how many, the stamp used).

        The conditional UPDATE decides who announces: if two workers race, the second one
        changes no rows."""
        now = _now()
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute("SELECT MAX(announced_at) FROM invite_request")
                last = cursor.fetchone()[0]
                if last is not None and (now - last).total_seconds() < window_seconds:
                    return 0, None
                cursor.execute(
                    "UPDATE invite_request SET announced_at = %s "
                    "WHERE status = 'pending' AND announced_at IS NULL",
                    (now,),
                )
                return cursor.rowcount, now
            finally:
                cursor.close()

    def unclaim(self, stamp: datetime) -> None:
        """Undo claim_unannounced after the notification failed, so the next try includes them."""
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "UPDATE invite_request SET announced_at = NULL WHERE announced_at = %s",
                    (stamp,),
                )
            finally:
                cursor.close()

    def admin_ids(self) -> list[int]:
        return [row["id"] for row in self._rows("SELECT id FROM `user` WHERE is_admin = TRUE", ())]

    def _rows(self, query: str, params: tuple) -> list[dict]:
        with self.connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(query, params)
                return cursor.fetchall()
            finally:
                cursor.close()


def use_invite(cursor, token: str, email: str) -> int:
    """Mark the invite used inside the registration's transaction; returns its id.

    Raises InvalidInvite unless the token is valid and for `email` (case-insensitive). The
    `used_at IS NULL` condition and the row count make two registrations with one link race
    safely: only one of them changes the row."""
    digest = token_digest(token)
    now = _now()
    cursor.execute(
        "UPDATE invite SET used_at = %s WHERE token_hash = %s AND used_at IS NULL "
        "AND revoked_at IS NULL AND expires_at > %s AND LOWER(email) = %s",
        (now, digest, now, normalise_email(email)),
    )
    if cursor.rowcount != 1:
        cursor.execute(
            "SELECT email FROM invite WHERE token_hash = %s AND used_at IS NULL "
            "AND revoked_at IS NULL AND expires_at > %s",
            (digest, now),
        )
        raise InvalidInvite(wrong_email=cursor.fetchone() is not None)
    cursor.execute("SELECT id FROM invite WHERE token_hash = %s", (digest,))
    row = cursor.fetchone()
    return row["id"] if isinstance(row, dict) else row[0]


# Admins hear about new requests at most once per NOTIFY_SECONDS, as one batched message.
#
# The state lives in the database (`invite_request.announced_at`), so it survives restarts and
# is shared by workers. A request that arrives inside the window is announced by the first
# flush after the window ends: flushes run when a request arrives and whenever an admin's
# notification bell asks for its count, so nothing waits for a later request.


class RequestNotifier:
    def flush(self, controller) -> int:
        """Announce the unannounced pending requests if the window allows; returns how many.

        Never raises: a notification must never fail the request that triggered it. When the
        notification fails, the requests stay unannounced for the next flush."""
        try:
            count, stamp = controller.claim_unannounced(NOTIFY_SECONDS)
        except Exception:  # noqa: BLE001
            log.warning("Could not check for unannounced invite requests", exc_info=True)
            return 0
        if not count:
            return 0
        message = "1 new invite request" if count == 1 else f"{count} new invite requests"
        try:
            notify(
                controller.admin_ids(), "invite_request", None, message, link="/admin", strict=True
            )
        except Exception:  # noqa: BLE001
            log.warning("Could not notify admins about invite requests", exc_info=True)
            try:
                controller.unclaim(stamp)
            except Exception:  # noqa: BLE001
                log.warning("Could not release unannounced invite requests", exc_info=True)
            return 0
        return count

    def reset(self) -> None:
        """Kept for tests: the state is in the database."""


NOTIFIER = RequestNotifier()


# Email


def smtp_configured() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip())


def send_invite_email(email: str, token: str) -> None:
    """Email the invite link when SMTP_HOST is set. Never raises: failures are logged."""
    if not smtp_configured():
        return
    base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base:
        log.warning("SMTP_HOST is set but PUBLIC_BASE_URL is not; the invite was not emailed")
        return
    message = EmailMessage()
    message["Subject"] = "Your invitation"
    message["From"] = os.getenv("SMTP_FROM", "").strip() or os.getenv("SMTP_USER", "")
    message["To"] = email
    message.set_content(
        "You have been invited to create an account.\n\n"
        f"Open this link to register with this email address:\n{base}{invite_path(token)}\n\n"
        f"The link works once and expires in {INVITE_DAYS} days.\n"
    )
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
        with smtplib.SMTP(os.getenv("SMTP_HOST", "").strip(), port, timeout=10) as server:
            server.starttls()
            user = os.getenv("SMTP_USER", "")
            if user:
                server.login(user, os.getenv("SMTP_PASSWORD", ""))
            server.send_message(message)
    except Exception:  # noqa: BLE001  (an email must never fail the request)
        log.warning("Could not email an invite", exc_info=True)
