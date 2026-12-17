from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class SiteConfig(BaseModel):
    registration_mode: Literal["open", "invite"] = Field(
        description="`invite`: registering needs an invite link; visitors may request one."
    )
    script: str = Field(
        default="linear_a",
        description="The writing system signs are named in (the SCRIPT setting), e.g. "
        "`linear_a` or `younger_futhark`.",
    )
    reader: bool = Field(
        default=True,
        description="Whether a sign reader reads uploads. Without one, boxes are drawn by hand.",
    )


class InviteRequestCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    email: EmailStr = Field(max_length=255)
    reason: str = Field(default="", max_length=1000)
    website: str = Field(
        default="", max_length=200, description="Leave empty (a field people never see)."
    )


class InviteRequestAnswer(BaseModel):
    message: str


class InviteToken(BaseModel):
    token: str = Field(min_length=1, max_length=100, repr=False)


class InviteCheck(BaseModel):
    email: EmailStr


class AdminInviteRequest(BaseModel):
    id: int
    name: str
    email: str
    reason: str
    status: Literal["pending", "approved", "rejected"]
    created_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None
    has_account: bool = Field(
        default=False,
        description="The email already has an account: approving makes no invite.",
    )


class AdminInviteRequestPage(BaseModel):
    items: list[AdminInviteRequest]


class AdminInvite(BaseModel):
    id: int
    email: str
    status: Literal["active", "used", "revoked", "expired"]
    created_by: str | None = None
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None
    used_by: str | None = None
    revoked_at: datetime | None = None
    request_id: int | None = None


class AdminInvitePage(BaseModel):
    items: list[AdminInvite]


class InviteCreate(BaseModel):
    email: EmailStr = Field(max_length=255)


class InviteLink(BaseModel):
    """A new invite. `link` holds the token and is shown only now: the server keeps its hash."""

    invite: AdminInvite
    link: str = Field(description="Absolute when PUBLIC_BASE_URL is set, else a path on the site.")
    emailed: bool = Field(description="An email with the link is being sent (SMTP_HOST is set).")


class InviteDecision(BaseModel):
    request: AdminInviteRequest
    invite: InviteLink | None = None
