from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from fastapi.responses import FileResponse

from backend.app import reading
from backend.app.model.analysis import ApiError

router = APIRouter(prefix="/tablets", tags=["tablet-reading"])
Slug = Annotated[
    str, Path(pattern=r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$", max_length=reading.MAX_SLUG)
]
ERRORS = {404: {"model": ApiError}, 422: {"model": ApiError}}


def _load(action, *args):
    """Only tablets in the downloaded corpus are served; nothing is fetched for a request."""
    try:
        return action(*args)
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Unknown tablet.") from error


@router.get("/{slug}/reading", responses=ERRORS)
def tablet_reading(slug: Slug) -> dict:
    return _load(reading.reading, slug)


@router.get("/{slug}/fraction-signs", responses=ERRORS)
def tablet_fraction_signs(slug: Slug) -> dict:
    return _load(reading.fraction_signs, slug)


@router.get("/{slug}/signs/{position}.png", response_class=FileResponse, responses=ERRORS)
def tablet_sign_image(slug: Slug, position: int) -> FileResponse:
    path = _load(reading.sign_image, slug, position)
    if path is None:
        raise HTTPException(status_code=404, detail="Sign image not cached.")
    return FileResponse(path, media_type="image/png")
