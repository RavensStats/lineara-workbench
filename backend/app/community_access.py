"""Who may read community content: discussions, their comments and images, public symbols,
linked discussions and glyph annotations.

COMMUNITY_VISIBILITY=members (the default) lets only logged-in users read them; =public also lets
anonymous visitors read them. An uploaded image is shown to visitors only when its uploader chose
to share it publicly, whatever the setting (community_data_controller.get_image).
"""

import os
from typing import Annotated

from fastapi import Depends, HTTPException, Response

from backend.app.auth import current_user, session_cookie
from backend.app.model.user import UserPublic

VISIBILITIES = ("members", "public")


def community_visibility() -> str:
    """The setting, read on every request; anything but "public" means members."""
    value = os.getenv("COMMUNITY_VISIBILITY", "members").strip().lower()
    return value if value in VISIBILITIES else "members"


def optional_user(
    response: Response, token: Annotated[str | None, Depends(session_cookie)]
) -> UserPublic | None:
    """The logged-in user, or None for a visitor (an expired session counts as a visitor)."""
    if not token:
        return None
    try:
        return current_user(response, token)
    except HTTPException as error:
        if error.status_code == 401:
            return None
        raise


OptionalUser = Annotated[UserPublic | None, Depends(optional_user)]


def community_reader(user: OptionalUser) -> UserPublic | None:
    if user is None and community_visibility() != "public":
        raise HTTPException(401, "Log in to read the community pages.")
    return user


CommunityReader = Annotated[UserPublic | None, Depends(community_reader)]
