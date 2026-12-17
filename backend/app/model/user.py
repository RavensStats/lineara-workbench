import re
import unicodedata
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


class User(BaseModel):
    """Internal representation matching the SQL user table."""

    id: int
    email: EmailStr
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(repr=False)
    is_admin: bool = False
    is_reviewer: bool = False
    active: bool = True  # False when the account is deleted or suspended: it cannot log in


MIN_PASSWORD = 10  # new accounts; logging in accepts any length, for accounts made before

# New usernames: 3 to 64 letters, digits, dots, hyphens and underscores, starting with a letter
# or digit (no look-alike letters, and nothing a spreadsheet reads as a formula).
USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{2,63}")
USERNAME_RULE = (
    "Usernames have 3 to 64 characters: letters, digits, dots, hyphens and underscores, "
    "starting with a letter or digit."
)
# Names that look official. Compared without case, dots, hyphens and underscores.
RESERVED_USERNAMES = frozenset(
    """abuse admin administrator api dev developer help helpdesk hostmaster info mod moderator
    noreply null official postmaster root security staff support sysadmin system team undefined
    webmaster www""".split()
)


def normalise_username(username: str) -> str:
    """NFKC (so full-width and other compatibility forms become plain letters), trimmed."""
    return unicodedata.normalize("NFKC", username).strip()


def check_username(username: str) -> str:
    """The normalised username, or ValueError if a new account may not use it."""
    name = normalise_username(username)
    if not USERNAME.fullmatch(name):
        raise ValueError(USERNAME_RULE)
    if re.sub(r"[._-]", "", name).casefold() in RESERVED_USERNAMES:
        raise ValueError("This username is reserved. Please choose another.")
    return name


class UserCreate(BaseModel):
    email: EmailStr = Field(max_length=255)
    username: str = Field(min_length=1, max_length=255, description=USERNAME_RULE)
    password: str = Field(min_length=MIN_PASSWORD, max_length=1024, repr=False)
    invite: str | None = Field(
        default=None,
        max_length=100,
        repr=False,
        description="The token from an invite link; required when REGISTRATION_MODE is invite, "
        "ignored otherwise.",
    )

    @field_validator("username")
    @classmethod
    def safe_username(cls, value: str) -> str:
        return check_username(value)


class UserLogin(BaseModel):
    email: EmailStr | None = Field(default=None, max_length=255)
    username: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"\S")
    password: str = Field(min_length=1, max_length=1024, repr=False)

    @model_validator(mode="after")
    def require_identifier(self):
        if self.email is None and self.username is None:
            raise ValueError("An email or username is required.")
        return self


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024, repr=False)
    new_password: str = Field(min_length=MIN_PASSWORD, max_length=1024, repr=False)


class PasswordReset(BaseModel):
    token: str = Field(min_length=1, max_length=100, repr=False)
    new_password: str = Field(min_length=MIN_PASSWORD, max_length=1024, repr=False)


class ResetToken(BaseModel):
    token: str = Field(min_length=1, max_length=100, repr=False)


class PasswordResetCheck(BaseModel):
    username: str


class PasswordResetLink(BaseModel):
    """A one-time link to set a new password. It holds the token and is shown only now."""

    link: str = Field(description="Absolute when PUBLIC_BASE_URL is set, else a path on the site.")
    expires_at: datetime


class UserPublic(BaseModel):
    id: int
    username: str
    email: EmailStr


class Account(UserPublic):
    """The logged-in user with their roles. Serialised as UserPublic wherever a response declares that."""

    is_admin: bool = False
    is_reviewer: bool = False


class DuplicateUserDetail(BaseModel):
    code: Literal["duplicate_user"]
    field: Literal["email", "username"] | None = Field(
        description="The conflicting field, or null if the database constraint is not recognized.",
    )


class RegistrationConflict(BaseModel):
    detail: DuplicateUserDetail


class SessionUser(BaseModel):
    user: UserPublic
    csrf_token: str
    reviewer: bool = False  # may review sign corrections (the reviewer role, or SIGN_REVIEWERS)
    admin: bool = False  # may manage roles on the admin page


class LoginResponse(SessionUser):
    authenticated: bool


class UserEmail(BaseModel):
    email: EmailStr


class UserUsername(BaseModel):
    username: str


class AdminUser(BaseModel):
    """A row on the admin page."""

    id: int
    username: str
    email: EmailStr
    admin: bool
    reviewer: bool
    reviewer_from_env: bool = Field(
        description="Named in SIGN_REVIEWERS (by id or email), so a reviewer whatever the role says."
    )
    state: Literal["active", "suspended", "deleted"] = Field(
        default="active",
        description="Deleted accounts (pseudonymised, final) and suspended ones cannot log in, and "
        "their roles, voting rights and password cannot be changed.",
    )
    suspended_at: datetime | None = None
    suspended_reason: str | None = None


class AdminUserPage(BaseModel):
    items: list[AdminUser]
    total: int


class AccountSuspension(BaseModel):
    """Suspending an account or lifting its suspension: the reason is kept in the moderation log."""

    reason: str = Field(max_length=500)

    @field_validator("reason")
    @classmethod
    def long_enough(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < MIN_SUSPENSION_REASON:
            raise ValueError(f"Give a reason of at least {MIN_SUSPENSION_REASON} characters.")
        return value


MIN_SUSPENSION_REASON = 15


class RoleUpdate(BaseModel):
    """Roles to set; a missing role is left as it is."""

    admin: bool | None = None
    reviewer: bool | None = None

    @model_validator(mode="after")
    def require_a_role(self):
        if self.admin is None and self.reviewer is None:
            raise ValueError("Give admin, reviewer or both.")
        return self
