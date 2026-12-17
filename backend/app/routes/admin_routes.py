"""Admin page: find users and grant or remove the admin and reviewer roles, export corrections (#87),
and decide invite requests and manage invite links (invite-only sign-up)."""

import os
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, Response
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from mysql.connector import Error as DatabaseError

from backend.app import invites, training_export
from backend.app.auth import Admin, AdminWrite, reviewer_from_env
from backend.app.data_controller.correction_data_controller import CorrectionDataController
from backend.app.data_controller.user_data_controller import (
    DELETED_EMAIL_DOMAIN,
    AccountInactive,
    LastAdmin,
    SuspensionConflict,
    UserDataController,
    account_state,
)
from backend.app.invites import InviteDataController
from backend.app.training_export import ExportDataController
from backend.app.model.analysis import ApiError
from backend.app.model.invite import (
    AdminInvite,
    AdminInvitePage,
    AdminInviteRequest,
    AdminInviteRequestPage,
    InviteCreate,
    InviteDecision,
    InviteLink,
)
from backend.app.model.user import (
    AccountSuspension,
    AdminUser,
    AdminUserPage,
    PasswordResetLink,
    RoleUpdate,
)
from backend.app.routes.edition_routes import (
    Editions,
)  # accepted editions for the export (workbench)

router = APIRouter(prefix="/admin", tags=["admin"])
Identifier = Annotated[int, Path(gt=0, le=2**64 - 1)]
DENIED = {401: {"model": ApiError}, 403: {"model": ApiError}, 503: {"model": ApiError}}


def get_user_data_controller() -> UserDataController:
    return UserDataController()


UserController = Annotated[UserDataController, Depends(get_user_data_controller)]


def admin_user(row: dict) -> AdminUser:
    return AdminUser(
        id=row["id"],
        username=row["username"],
        email=row["email"],
        admin=bool(row["is_admin"]),
        reviewer=bool(row["is_reviewer"]),
        reviewer_from_env=reviewer_from_env(row["id"], row["email"]),
        state=account_state(row),
        suspended_at=_utc(row.get("suspended_at")),
        suspended_reason=row.get("suspended_reason"),
    )


def inactive(error: AccountInactive, what: str) -> HTTPException:
    """409 for a change refused because the account is deleted or suspended."""
    if error.state == "deleted":
        return HTTPException(409, f"This account was deleted: {what}.")
    return HTTPException(409, f"This account is suspended: {what}. Lift the suspension first.")


@router.get("/users", response_model=AdminUserPage, responses=DENIED)
def list_users(
    _admin: Admin,
    controller: UserController,
    q: Annotated[str, Query(max_length=255)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> AdminUserPage:
    try:
        rows, total = controller.list_users(q.strip(), limit, offset)
    except DatabaseError as error:
        raise HTTPException(503, "User storage is unavailable.") from error
    return AdminUserPage(items=[admin_user(row) for row in rows], total=total)


@router.patch(
    "/users/{user_id}",
    response_model=AdminUser,
    responses={**DENIED, 404: {"model": ApiError}, 409: {"model": ApiError}},
)
def set_roles(
    user_id: Identifier, roles: RoleUpdate, admin: AdminWrite, controller: UserController
) -> AdminUser:
    # Removing your own admin role could leave the site with no admin at all.
    if user_id == admin.id and roles.admin is False:
        raise HTTPException(409, "You cannot remove your own admin role.")
    try:
        row = controller.set_roles(user_id, roles.admin, roles.reviewer)
    except LastAdmin as error:
        raise HTTPException(409, "The site needs at least one admin.") from error
    except AccountInactive as error:
        raise inactive(error, "its roles cannot be changed") from error
    except DatabaseError as error:
        raise HTTPException(503, "User storage is unavailable.") from error
    if row is None:
        raise HTTPException(404, "User not found.")
    return admin_user(row)


SUSPENSION_ERRORS = {**DENIED, 404: {"model": ApiError}, 409: {"model": ApiError}}


def _suspension(
    user_id: int, suspend: bool, change: AccountSuspension, admin, controller
) -> AdminUser:
    if user_id == admin.id:
        raise HTTPException(409, "You cannot suspend your own account.")
    try:
        row = controller.set_suspended(
            user_id,
            admin.id,
            suspend,
            change.reason,
            datetime.now(timezone.utc).replace(tzinfo=None),
        )
    except AccountInactive as error:
        raise HTTPException(409, "This account was deleted; deletion cannot be undone.") from error
    except SuspensionConflict as error:
        raise HTTPException(409, error.message) from error
    except DatabaseError as error:
        raise HTTPException(503, "User storage is unavailable.") from error
    if row is None:
        raise HTTPException(404, "User not found.")
    return admin_user(row)


@router.post("/users/{user_id}/suspend", response_model=AdminUser, responses=SUSPENSION_ERRORS)
def suspend_user(
    user_id: Identifier, change: AccountSuspension, admin: AdminWrite, controller: UserController
) -> AdminUser:
    """Suspend an account, with a reason of at least 15 characters (kept in the moderation log).
    It is logged out everywhere, its unused password reset links stop working, and until the
    suspension is lifted it cannot log in or be given roles, voting rights or a reset link. Its
    votes are kept but not counted. Admins cannot suspend themselves; a deleted account: 409."""
    return _suspension(user_id, True, change, admin, controller)


@router.post("/users/{user_id}/unsuspend", response_model=AdminUser, responses=SUSPENSION_ERRORS)
def unsuspend_user(
    user_id: Identifier, change: AccountSuspension, admin: AdminWrite, controller: UserController
) -> AdminUser:
    """Lift a suspension, with a reason (kept in the moderation log). The account can log in
    again with its old password. Not suspended, or deleted: 409."""
    return _suspension(user_id, False, change, admin, controller)


@router.post(
    "/users/{user_id}/password-reset",
    response_model=PasswordResetLink,
    status_code=201,
    responses={**DENIED, 404: {"model": ApiError}, 409: {"model": ApiError}},
)
def create_password_reset(
    user_id: Identifier, admin: AdminWrite, controller: UserController
) -> PasswordResetLink:
    """A one-time link for this account to set a new password, valid for 24 hours (shown once:
    only the token's hash is kept). It replaces an unused earlier link. Give it to the person
    over a channel you trust; using it ends all of the account's sessions. A deleted or
    suspended account gets no link (409)."""
    token, digest = invites.new_token()
    try:
        expires = controller.create_password_reset(
            user_id, admin.id, digest, datetime.now(timezone.utc).replace(tzinfo=None)
        )
    except AccountInactive as error:
        raise inactive(error, "it cannot be given a password reset link") from error
    except DatabaseError as error:
        raise HTTPException(503, "User storage is unavailable.") from error
    if expires is None:
        raise HTTPException(404, "User not found.")
    base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    return PasswordResetLink(
        link=f"{base}/reset-password?token={token}", expires_at=expires.replace(tzinfo=timezone.utc)
    )


# Training export (#87): every corrected copy, plus #73's approved label corrections.


def get_export_data_controller() -> ExportDataController:
    return ExportDataController()


def get_correction_controller() -> CorrectionDataController:
    return CorrectionDataController()


Exports = Annotated[ExportDataController, Depends(get_export_data_controller)]
Corrections = Annotated[CorrectionDataController, Depends(get_correction_controller)]


def _export_data(
    exports: ExportDataController,
    corrections: CorrectionDataController,
    everyone: bool,
    accepted_only: bool = False,
    editions=None,
) -> tuple[list, list]:
    try:
        if accepted_only:
            from backend.app.routes.edition_routes import accepted_copies  # noqa: PLC0415

            return accepted_copies(editions), corrections.export_approved()
        return exports.copies(everyone), corrections.export_approved()
    except DatabaseError as error:
        raise HTTPException(503, "Correction storage is unavailable.") from error


@router.get("/export/corrections", responses=DENIED)
def export_corrections(
    _admin: Admin,
    exports: Exports,
    corrections: Corrections,
    editions: Editions,
    everyone: bool = False,
    accepted_only: bool = False,
) -> dict:
    """Corrected copies' boxes in the training annotations' shape, and the approved label corrections.
    Copies by admins and reviewers only, unless `everyone` (anyone can register and edit);
    `accepted_only` gives each tablet's accepted edition release instead, one per tablet."""
    return training_export.corrections(
        *_export_data(exports, corrections, everyone, accepted_only, editions)
    )


@router.get(
    "/export/corrections.zip",
    response_class=FileResponse,
    responses={
        **DENIED,
        200: {"content": {"application/zip": {}}, "description": "YOLO images, labels and classes"},
    },
)
def export_corrections_zip(
    _admin: Admin,
    exports: Exports,
    corrections: Corrections,
    editions: Editions,
    everyone: bool = False,
    accepted_only: bool = False,
) -> FileResponse:
    """The same as a YOLO dataset: images/, labels/, classes.txt and corrections.json, streamed from disk."""
    path = training_export.yolo_zip(
        *_export_data(exports, corrections, everyone, accepted_only, editions)
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"corrections-{stamp}.zip",
        headers={"Cache-Control": "no-store"},
        background=BackgroundTask(os.remove, path),
    )


# Invite-only sign-up: requests waiting for a decision, and invite links.


def get_invite_data_controller() -> InviteDataController:
    return InviteDataController()


InviteController = Annotated[InviteDataController, Depends(get_invite_data_controller)]
INVITES_UNAVAILABLE = "Invite storage is unavailable."


def _invite_status(row: dict) -> str:
    if row.get("used_at"):
        return "used"
    if row.get("revoked_at"):
        return "revoked"
    expires = row["expires_at"]
    return "expired" if expires <= datetime.now(timezone.utc).replace(tzinfo=None) else "active"


def _utc(stamp: datetime | None) -> datetime | None:
    return stamp.replace(tzinfo=timezone.utc) if stamp else None


def _admin_invite(row: dict) -> AdminInvite:
    return AdminInvite(
        id=row["id"],
        email=row["email"],
        status=_invite_status(row),
        created_by=row.get("created_by"),
        created_at=_utc(row["created_at"]),
        expires_at=_utc(row["expires_at"]),
        used_at=_utc(row.get("used_at")),
        used_by=row.get("used_by"),
        revoked_at=_utc(row.get("revoked_at")),
        request_id=row.get("request_id"),
    )


def _admin_request(row: dict) -> AdminInviteRequest:
    return AdminInviteRequest(
        id=row["id"],
        name=row["name"],
        email=row["email"],
        reason=row["reason"],
        status=row["status"],
        created_at=_utc(row["created_at"]),
        decided_at=_utc(row.get("decided_at")),
        decided_by=row.get("decided_by"),
        has_account=bool(row.get("has_account")),
    )


def _link(row: dict, token: str, background: BackgroundTasks, admin) -> InviteLink:
    background.add_task(invites.send_invite_email, row["email"], token)
    return InviteLink(
        invite=_admin_invite({**row, "created_by": admin.username}),
        link=invites.invite_link(token),
        emailed=invites.smtp_configured(),
    )


@router.get("/invite-requests", response_model=AdminInviteRequestPage, responses=DENIED)
def list_invite_requests(
    _admin: Admin,
    controller: InviteController,
    status: Literal["pending", "approved", "rejected"] = "pending",
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
) -> AdminInviteRequestPage:
    """Requests with this status: pending ones oldest first, decided ones newest first."""
    try:
        rows = controller.requests(status, limit)
    except DatabaseError as error:
        raise HTTPException(503, INVITES_UNAVAILABLE) from error
    return AdminInviteRequestPage(items=[_admin_request(row) for row in rows])


def _decide(
    request_id: int, approve: bool, admin, controller: InviteDataController, background
) -> InviteDecision:
    try:
        row, invite, token = controller.decide(request_id, admin.id, approve)
    except DatabaseError as error:
        raise HTTPException(503, INVITES_UNAVAILABLE) from error
    if row is None:
        raise HTTPException(404, "Request not found.")
    if not row["changed"]:
        raise HTTPException(409, f"This request was already {row['status']}.")
    decided = _admin_request({**row, "decided_by": admin.username})
    if invite is None:
        return InviteDecision(request=decided)
    return InviteDecision(request=decided, invite=_link(invite, token, background, admin))


DECISION_ERRORS = {**DENIED, 404: {"model": ApiError}, 409: {"model": ApiError}}


@router.post(
    "/invite-requests/{request_id}/approve",
    response_model=InviteDecision,
    responses=DECISION_ERRORS,
)
def approve_invite_request(
    request_id: Identifier,
    admin: AdminWrite,
    controller: InviteController,
    background: BackgroundTasks,
) -> InviteDecision:
    """Approve a pending request: makes an invite for its email and returns the link (shown once).
    When the email already has an account no invite is made (it could never be used): the
    request is approved and `invite` is null."""
    return _decide(request_id, True, admin, controller, background)


@router.post(
    "/invite-requests/{request_id}/reject", response_model=InviteDecision, responses=DECISION_ERRORS
)
def reject_invite_request(
    request_id: Identifier,
    admin: AdminWrite,
    controller: InviteController,
    background: BackgroundTasks,
) -> InviteDecision:
    return _decide(request_id, False, admin, controller, background)


@router.get("/invites", response_model=AdminInvitePage, responses=DENIED)
def list_invites(
    _admin: Admin,
    controller: InviteController,
    status: Literal["active", "used", "revoked", "expired"] = "active",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> AdminInvitePage:
    """Invites in this state, newest first."""
    try:
        rows = controller.invites(status, limit)
    except DatabaseError as error:
        raise HTTPException(503, INVITES_UNAVAILABLE) from error
    return AdminInvitePage(items=[_admin_invite(row) for row in rows])


@router.post(
    "/invites",
    response_model=InviteLink,
    status_code=201,
    responses={**DENIED, 409: {"model": ApiError}},
)
def create_invite(
    payload: InviteCreate,
    admin: AdminWrite,
    controller: InviteController,
    background: BackgroundTasks,
) -> InviteLink:
    """An invite link for this email address, valid once for 7 days (shown once). Older active
    invites for the same address are revoked. A deleted account's pseudonymous address: 409
    (it could never register, and deletion is final)."""
    email = invites.normalise_email(str(payload.email))
    if email.endswith("@" + DELETED_EMAIL_DOMAIN):
        raise HTTPException(409, "This address belongs to a deleted account; it cannot be invited.")
    try:
        row, token = controller.create_invite(email, admin.id)
    except DatabaseError as error:
        raise HTTPException(503, INVITES_UNAVAILABLE) from error
    return _link(row, token, background, admin)


@router.post(
    "/invites/{invite_id}/revoke",
    status_code=204,
    response_class=Response,
    responses={**DENIED, 404: {"model": ApiError}, 409: {"model": ApiError}},
)
def revoke_invite(invite_id: Identifier, _admin: AdminWrite, controller: InviteController):
    """Revoke an active invite: its link stops working. Used, revoked and expired invites: 409."""
    try:
        revoked = controller.revoke(invite_id)
    except DatabaseError as error:
        raise HTTPException(503, INVITES_UNAVAILABLE) from error
    if revoked is None:
        raise HTTPException(404, "Invite not found.")
    if not revoked:
        raise HTTPException(409, "This invite was already used, revoked or expired.")
    return Response(status_code=204)
