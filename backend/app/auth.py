"""Opaque server sessions; CSRF tokens are bound to the HttpOnly session cookie."""
import hashlib
import hmac
import logging
import os
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, Response
from fastapi.security import APIKeyCookie
from mysql.connector import Error as DatabaseError

from backend.app.data_controller.user_data_controller import UserDataController
from backend.app.model.user import UserPublic

log = logging.getLogger(__name__)
COOKIE_NAME = "ase_session"
SESSION_SECONDS = 86400
session_cookie = APIKeyCookie(name=COOKIE_NAME, auto_error=False)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(token: str) -> str:
    return hashlib.sha256(("csrf:" + token).encode()).hexdigest()


def cookie_secure() -> bool:
    return os.getenv("SESSION_COOKIE_SECURE", "1") != "0"


def require_ajax(x_requested_with: Annotated[str | None, Header()] = None):
    # A cross-origin form cannot set this header; no credentialed CORS is enabled.
    if x_requested_with != "ASE":
        raise HTTPException(403, "The X-Requested-With: ASE header is required.")


def current_user(response: Response, token: Annotated[str | None, Depends(session_cookie)]) -> UserPublic:
    response.headers["Cache-Control"] = "no-store"
    if not token or len(token) != 43:
        raise HTTPException(401, "Please log in.")
    try:
        user = UserDataController().get_session_user(token_hash(token))
    except DatabaseError as error:
        raise HTTPException(503, "Session storage is unavailable.") from error
    if user is None:
        raise HTTPException(401, "Your session has expired. Please log in.")
    return user


CurrentUser = Annotated[UserPublic, Depends(current_user)]


_warned_names: set[str] = set()


def env_reviewers() -> tuple[set[int], set[str], list[str]]:
    """SIGN_REVIEWERS (comma-separated): user ids, emails (case-insensitive), and entries that
    are neither. Usernames are not accepted: anyone could register a listed name that is
    still free and become a reviewer."""
    ids, emails, others = set(), set(), []
    for entry in (item.strip() for item in os.getenv("SIGN_REVIEWERS", "").split(",")):
        if entry.isdigit():
            ids.add(int(entry))
        elif "@" in entry:
            emails.add(entry.casefold())
        elif entry:
            others.append(entry)
    return ids, emails, others


def reviewer_from_env(user_id: int, email: str) -> bool:
    """Named in SIGN_REVIEWERS by user id or email, the setting #52 started with."""
    ids, emails, others = env_reviewers()
    for entry in others:
        if entry not in _warned_names:
            _warned_names.add(entry)
            log.warning("SIGN_REVIEWERS lists %r, which is not a user id or email; ignored", entry)
    return user_id in ids or email.strip().casefold() in emails


def is_reviewer(user: UserPublic) -> bool:
    """Reviewers of sign corrections: the reviewer role, or an id or email in SIGN_REVIEWERS."""
    return bool(getattr(user, "is_reviewer", False)) or reviewer_from_env(user.id, user.email)


def is_admin(user: UserPublic) -> bool:
    """Admins manage roles and export corrections; only the admin role grants it."""
    return bool(getattr(user, "is_admin", False))


def require_csrf(request: Request, user: CurrentUser,
                 x_csrf_token: Annotated[str | None, Header()] = None) -> UserPublic:
    expected = csrf_token(request.cookies.get(COOKIE_NAME, ""))
    if not x_csrf_token or not hmac.compare_digest(x_csrf_token.encode(), expected.encode()):
        raise HTTPException(403, "Invalid CSRF token.")
    return user


AuthenticatedWrite = Annotated[UserPublic, Depends(require_csrf)]


def require_admin(user: CurrentUser) -> UserPublic:
    if not is_admin(user):
        raise HTTPException(403, "Only admins can do this.")
    return user


def require_admin_write(user: AuthenticatedWrite) -> UserPublic:
    return require_admin(user)


Admin = Annotated[UserPublic, Depends(require_admin)]
AdminWrite = Annotated[UserPublic, Depends(require_admin_write)]
