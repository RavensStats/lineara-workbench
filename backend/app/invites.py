"""Invite-only sign-up: who may register, invite requests and single-use invite links.

`REGISTRATION_MODE=open` (the default) lets anyone register, as before. `invite` asks for an
invite: a visitor requests one, an admin approves it (or makes one for an email address), and
the link `/register?invite=<token>` lets that email address register once within 7 days.
Only the token's SHA-256 is stored, as with sessions.

When `SMTP_HOST` is set, the link is also emailed; a failed email is logged and never fails
the request, since the admin page shows the link to copy.
"""

import hashlib
import logging
import os
import re
import secrets
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from threading import Lock

from mysql.connector.errorcode import ER_DUP_ENTRY
from mysql.connector.errors import IntegrityError

from backend.app.data_controller.data_controller import DataController
from backend.app.notifications import notify

log = logging.getLogger(__name__)

INVITE_DAYS = 7
MAX_PENDING = 200  # requests waiting for an admin; more are refused until some are decided
NOTIFY_SECONDS = 10 * 60  # admins hear about new requests at most this often
URL = re.compile(r"(?:https?://|ftp://|www\.)\S+", re.IGNORECASE)
STATUSES = ("pending", "approved", "rejected")
INVITE_STATES = ("active", "used", "revoked", "expired")
INVITE_NOT_VALID = "This invite link is not valid. It may have been used, revoked or expired."
INVITE_WRONG_EMAIL = "This invite is for a different email address."


def registration_mode() -> str:
    """`open` or `invite`, from REGISTRATION_MODE; anything else is `open`."""
    return (
        "invite" if os.getenv("REGISTRATION_MODE", "open").strip().lower() == "invite" else "open"
    )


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
        """Store a pending request; False when this email already has one (nothing is stored)."""
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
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
                        (name, email, reason, _now()),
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
            "u.username AS decided_by FROM invite_request r "
            "LEFT JOIN `user` u ON u.id = r.decided_by WHERE r.status = %s "
            "ORDER BY r.id " + ("ASC" if status == "pending" else "DESC") + " LIMIT %s",
            (status, limit),
        )

    def decide(
        self, request_id: int, admin_id: int, approve: bool
    ) -> tuple[dict | None, dict | None, str]:
        """Approve or reject a pending request: (request row or None, invite row or None, token).

        The request row's `changed` is False when it was already decided. Approving also
        creates the invite, in the same transaction."""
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
                if changed and approve:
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

    def _insert_invite(self, cursor, digest, email, admin_id, now, request_id) -> dict:
        expires = now + timedelta(days=INVITE_DAYS)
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
        """Revoke an unused invite. True if revoked now, False if used or revoked already,
        None if there is no such invite."""
        with self.connection() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "UPDATE invite SET revoked_at = %s "
                    "WHERE id = %s AND used_at IS NULL AND revoked_at IS NULL",
                    (_now(), invite_id),
                )
                if cursor.rowcount == 1:
                    return True
                cursor.execute("SELECT id FROM invite WHERE id = %s", (invite_id,))
                return False if cursor.fetchone() else None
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


class RequestNotifier:
    def __init__(self) -> None:
        self._lock = Lock()
        self._waiting = 0
        self._last = float("-inf")

    def request_added(self, admins) -> None:
        """Count a new request; notify the admins if the last notification is old enough.

        `admins` is called only when a notification goes out."""
        with self._lock:
            self._waiting += 1
            now = time.monotonic()
            if now - self._last < NOTIFY_SECONDS:
                return
            count, self._waiting, self._last = self._waiting, 0, now
        message = "1 new invite request" if count == 1 else f"{count} new invite requests"
        try:
            notify(admins(), "invite_request", None, message, link="/admin")
        except Exception:  # noqa: BLE001  (a notification must never fail the request)
            log.warning("Could not notify admins about invite requests", exc_info=True)

    def reset(self) -> None:
        with self._lock:
            self._waiting, self._last = 0, float("-inf")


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
