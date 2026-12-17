"""Your notifications (scholars' workbench, story I): the bell in the top bar."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from mysql.connector import Error as DatabaseError
from pydantic import BaseModel, Field

from backend.app import invites
from backend.app.auth import AuthenticatedWrite, CurrentUser
from backend.app.invites import InviteDataController
from backend.app.model.analysis import ApiError
from backend.app.notifications import NotificationDataController

router = APIRouter(tags=["notifications"])
ERRORS = {code: {"model": ApiError} for code in (401, 403, 422, 503)}
UNAVAILABLE = "Notifications are unavailable. Please try again."


def get_notification_data_controller() -> NotificationDataController:
    return NotificationDataController()


Notifications = Annotated[NotificationDataController, Depends(get_notification_data_controller)]


def get_invite_data_controller() -> InviteDataController:
    return InviteDataController()


Invites = Annotated[InviteDataController, Depends(get_invite_data_controller)]


def announce_invite_requests(user, controller: InviteDataController) -> None:
    """An admin's bell also announces invite requests that came in while the last announcement
    was less than 10 minutes old, so they never wait for a later request. Never raises."""
    if getattr(user, "is_admin", False) and invites.registration_mode() == "invite":
        invites.NOTIFIER.flush(controller)


class Notification(BaseModel):
    id: int
    kind: Literal[
        "share",
        "comment",
        "mention",
        "vote",
        "override",
        "merge",
        "voting_rights",
        "invite_request",
    ]
    actor: str | None  # who did it (None if their account was deleted)
    message: str
    link: str | None  # where to look, a page of this app
    tablet: str | None
    created_at: datetime
    read: bool


class NotificationPage(BaseModel):
    items: list[Notification]  # newest first
    next_before: int | None  # pass as `before` for older ones
    unread: int


class Unread(BaseModel):
    unread: int


class MarkRead(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=200)  # None: all of them
    # Only notifications up to this id: the newest one shown, so "mark all read" leaves any
    # that arrived after the list was shown unread.
    up_to: int | None = Field(default=None, gt=0, le=2**64 - 1)


def _item(row: dict) -> Notification:
    return Notification(
        id=row["id"],
        kind=row["kind"],
        actor=row["actor"],
        message=row["message"],
        link=row["link"],
        tablet=row["tablet_slug"],
        created_at=row["created_at"].replace(tzinfo=timezone.utc),
        read=row["read_at"] is not None,
    )


@router.get("/notifications", response_model=NotificationPage, responses=ERRORS)
def list_notifications(
    user: CurrentUser,
    notifications: Notifications,
    invite_controller: Invites,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    before: Annotated[int | None, Query(gt=0, le=2**64 - 1)] = None,
) -> NotificationPage:
    announce_invite_requests(user, invite_controller)
    try:
        rows = notifications.page(user.id, limit, before)
        unread = notifications.unread(user.id)
    except DatabaseError as error:
        raise HTTPException(503, UNAVAILABLE) from error
    return NotificationPage(
        items=[_item(row) for row in rows[:limit]],
        next_before=rows[limit - 1]["id"] if len(rows) > limit else None,
        unread=unread,
    )


@router.get("/notifications/unread-count", response_model=Unread, responses=ERRORS)
def unread_count(
    user: CurrentUser, notifications: Notifications, invite_controller: Invites
) -> Unread:
    announce_invite_requests(user, invite_controller)
    try:
        return Unread(unread=notifications.unread(user.id))
    except DatabaseError as error:
        raise HTTPException(503, UNAVAILABLE) from error


@router.post("/notifications/read", response_model=Unread, responses=ERRORS)
def mark_read(request: MarkRead, user: AuthenticatedWrite, notifications: Notifications) -> Unread:
    """Mark some of your notifications read (`ids`), or all of them; `up_to` limits either to
    notifications up to that id (send the newest one you showed)."""
    try:
        notifications.mark_read(user.id, request.ids, request.up_to)
        return Unread(unread=notifications.unread(user.id))
    except DatabaseError as error:
        raise HTTPException(503, UNAVAILABLE) from error
