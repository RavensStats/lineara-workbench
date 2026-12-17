"""Public side of invite-only sign-up: the registration mode, requesting an invite, checking a link."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from mysql.connector import Error as DatabaseError

from backend.app import invites
from backend.app.auth import require_ajax
from backend.app.invites import InviteDataController, RequestsPaused
from backend.app.model.analysis import ApiError
from backend.app.model.invite import (
    InviteCheck,
    InviteRequestAnswer,
    InviteRequestCreate,
    SiteConfig,
)
from backend.app.rate_limit import INVITE_CHECKS, INVITE_REQUESTS_DAY, INVITE_REQUESTS_HOUR

router = APIRouter(tags=["invites"])
RECEIVED = "Request received. If it is approved, you will get an invite link."
NOT_VALID = invites.INVITE_NOT_VALID


def get_invite_data_controller() -> InviteDataController:
    return InviteDataController()


Invites = Annotated[InviteDataController, Depends(get_invite_data_controller)]


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/config", response_model=SiteConfig)
def config() -> SiteConfig:
    """Public settings the frontend needs before anyone logs in."""
    return SiteConfig(registration_mode=invites.registration_mode())


@router.post(
    "/invites/requests",
    response_model=InviteRequestAnswer,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_ajax)],
    responses={code: {"model": ApiError} for code in (403, 404, 429, 503)},
)
def request_invite(
    payload: InviteRequestCreate, request: Request, controller: Invites
) -> InviteRequestAnswer:
    """Ask an admin for an invite. The answer is the same whether or not the email already has a
    pending request, so it does not tell anyone who asked. At most 3 requests an hour and 10 a
    day per client address (429)."""
    if invites.registration_mode() != "invite":
        raise HTTPException(404, "Anyone can register: invites are not needed.")
    address = f"address:{client_address(request)}"
    for limit in (INVITE_REQUESTS_HOUR, INVITE_REQUESTS_DAY):
        limit.check(address, "Too many requests. Try again later.")
    for limit in (INVITE_REQUESTS_HOUR, INVITE_REQUESTS_DAY):
        limit.record(address)
    if payload.website.strip():  # filled in by a bot: answer as usual, keep nothing
        return InviteRequestAnswer(message=RECEIVED)
    try:
        added = controller.add_request(
            payload.name.strip(),
            invites.normalise_email(str(payload.email)),
            invites.strip_urls(payload.reason),
        )
    except RequestsPaused as error:
        raise HTTPException(429, "Requests are paused. Please try again later.") from error
    except DatabaseError as error:
        raise HTTPException(503, "Invite storage is unavailable.") from error
    if added:
        invites.NOTIFIER.request_added(controller.admin_ids)
    return InviteRequestAnswer(message=RECEIVED)


@router.get(
    "/invites/{token}",
    response_model=InviteCheck,
    responses={code: {"model": ApiError} for code in (404, 429, 503)},
)
def check_invite(
    token: Annotated[str, Path(min_length=1, max_length=100)], request: Request, controller: Invites
) -> InviteCheck:
    """The email an invite link is for, while it can still be used. At most 10 checks a minute per
    client address (429). Every invalid link gets the same 404."""
    address = f"address:{client_address(request)}"
    INVITE_CHECKS.check(address, "Too many requests. Try again later.")
    INVITE_CHECKS.record(address)
    try:
        email = controller.valid_email(invites.token_digest(token))
    except DatabaseError as error:
        raise HTTPException(503, "Invite storage is unavailable.") from error
    if email is None:
        raise HTTPException(404, NOT_VALID)
    return InviteCheck(email=email)
