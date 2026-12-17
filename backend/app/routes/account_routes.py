"""Deleting your own account (privacy: the right to erasure). What is kept and why is in
docs/privacy.md; the SQL is in account_data_controller.py."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from mysql.connector import Error as DatabaseError
from pydantic import BaseModel, Field

from backend.app.auth import COOKIE_NAME, AuthenticatedWrite, cookie_secure
from backend.app.data_controller.account_data_controller import (
    AccountDataController,
    LastAdmin,
    WrongPassword,
)
from backend.app.model.analysis import ApiError
from backend.app.rate_limit import ACCOUNT_DELETIONS

router = APIRouter(prefix="/users", tags=["users"])
Accounts = Annotated[AccountDataController, Depends(AccountDataController)]


class AccountDeletion(BaseModel):
    password: str = Field(min_length=1, max_length=1024, repr=False)  # entered again to confirm


@router.delete(
    "/me",
    status_code=204,
    response_class=Response,
    responses={code: {"model": ApiError} for code in (401, 403, 409, 429, 503)},
)
def delete_account(payload: AccountDeletion, user: AuthenticatedWrite, accounts: Accounts):
    """Delete your account. You are logged out everywhere, and your uploads, private notes and
    copies, notifications, bookmarks and votes are deleted. What you published (comments,
    edits, released editions) stays, credited to former-member-<id> instead of your name."""
    key = f"user:{user.id}"
    ACCOUNT_DELETIONS.check(key, "Too many attempts. Please try again later.")
    try:
        accounts.delete_account(user.id, payload.password)
    except WrongPassword as error:
        ACCOUNT_DELETIONS.record(key)
        raise HTTPException(403, "The password is not correct.") from error
    except LastAdmin as error:
        raise HTTPException(
            409, "You are the only admin. Make someone else an admin before deleting your account."
        ) from error
    except DatabaseError as error:
        raise HTTPException(503, "Your account could not be deleted. Please try again.") from error
    response = Response(status_code=204)
    response.delete_cookie(
        COOKIE_NAME, path="/", secure=cookie_secure(), httponly=True, samesite="lax"
    )
    return response
