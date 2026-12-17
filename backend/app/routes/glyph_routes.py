"""Corpus occurrences of a sign, ordered by look, and comments saved against many of them."""

import re
from functools import lru_cache
from io import BytesIO
from typing import Annotated

import numpy as np
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
)
from mysql.connector import Error as DatabaseError
from PIL import Image, ImageDraw

from backend.app import glyph_index, reading, sketch_search, tablet_demo
from backend.app.rate_limit import ANNOTATIONS, ANNOTATIONS_DAILY, SKETCHES, check_all, record_all
from backend.app.auth import AuthenticatedWrite, is_admin
from backend.app.community_access import CommunityReader
from backend.app.data_controller.correction_data_controller import (
    catalogue,
    catalogue_spelling,
    sign_key,
)
from backend.app.data_controller.glyph_data_controller import GlyphDataController
from backend.app.model.analysis import ApiError
from backend.app.model.glyph import (
    Annotation,
    AnnotationCreate,
    AnnotationPage,
    GlyphBox,
    SketchCandidate,
    SketchCandidates,
    GlyphOccurrence,
    GlyphOccurrencePage,
)
from backend.app.reading import CREDIT
from backend.app.reading_pipeline.glyphs import glyph as unicode_glyph
from la import glyphembed

router = APIRouter(tags=["glyphs"])

SIGN_PATH = Path(pattern=r"^[A-Za-z0-9]{1,12}$")
SLUG_PATH = Path(pattern=r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$", max_length=64)
MAX_THUMBNAIL = 960
MAX_CHARACTERS = 20
SIGN_ID = re.compile(r"[A-Za-z0-9]{1,12}")
ERRORS = {code: {"model": ApiError} for code in (404, 503)}


def get_index() -> glyph_index.GlyphIndex:
    try:
        return glyph_index.get_index()
    except glyph_index.CorpusMissing as error:
        raise HTTPException(503, str(error)) from error


Index = Annotated[glyph_index.GlyphIndex, Depends(get_index)]


def get_glyph_data_controller() -> GlyphDataController:
    return GlyphDataController()


GlyphController = Annotated[GlyphDataController, Depends(get_glyph_data_controller)]


def _item(
    index: glyph_index.GlyphIndex, occurrence: glyph_index.Occurrence, similarity: float | None
) -> GlyphOccurrence:
    z = index.z.get((occurrence.slug, occurrence.position))
    base = f"/tablets/{occurrence.slug}"
    return GlyphOccurrence(
        tablet=occurrence.slug,
        title=occurrence.tablet,
        position=occurrence.position,
        sign=occurrence.sign,
        reading=occurrence.reading,
        role=occurrence.role,
        similarity=None if similarity is None else round(similarity, 4),
        outlier=index.is_outlier(occurrence),
        outlier_score=None if z is None or np.isnan(z) else round(z, 2),
        crop_url=f"{base}/signs/{occurrence.position}.png" if occurrence.has_crop else None,
        thumbnail_url=f"{base}/thumbnail.png?position={occurrence.position}"
        if occurrence.box
        else f"{base}/thumbnail.png",
        box=GlyphBox(
            x=occurrence.box[0], y=occurrence.box[1], w=occurrence.box[2], h=occurrence.box[3]
        )
        if occurrence.box
        else None,
    )


def _page(
    index: glyph_index.GlyphIndex, sign: str, limit: int, offset: int, reference
) -> GlyphOccurrencePage:
    if sign not in index.by_sign:
        raise HTTPException(404, "No corpus tablet has this sign.")
    mode, ranked = index.ranked(sign, reference)
    return GlyphOccurrencePage(
        sign=sign,
        glyph=unicode_glyph(sign),
        total=len(ranked),
        limit=limit,
        offset=offset,
        ranked_by=mode,
        items=[_item(index, o, s) for o, s in ranked[offset : offset + limit]],
        credit=CREDIT,
    )


@router.get(
    "/glyphs/characters", response_model=dict[str, str | None], responses={422: {"model": ApiError}}
)
def characters(signs: Annotated[str, Query(min_length=1, max_length=400)]) -> dict[str, str | None]:
    """The Unicode Linear A character of each sign ID (null where Unicode has none).

    `signs` is a comma-separated list of at most 20 distinct sign IDs, e.g. AB45,AB47,A343.
    """
    wanted = signs.split(",")
    if len(wanted) > MAX_CHARACTERS:
        raise HTTPException(422, f"At most {MAX_CHARACTERS} signs per request.")
    if not all(SIGN_ID.fullmatch(sign) for sign in wanted):
        raise HTTPException(422, "Sign IDs are 1 to 12 letters or digits, separated by commas.")
    return {sign: unicode_glyph(sign) for sign in dict.fromkeys(wanted)}


PREVIEW_PX = (
    96  # the previews in sign pickers are drawn at up to 48 CSS px, so 2x for sharp screens
)
PREVIEW_PAD = 0.08  # a little of the tablet around a box cut from its tracing
_previews: dict[tuple[int, str], bytes | None] = {}


def _on_white(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    flat = Image.new("RGBA", rgba.size, "white")
    flat.alpha_composite(rgba)  # SigLA strokes live in the alpha channel
    return flat.convert("L")


def _framed(image: Image.Image) -> bytes:
    """The image scaled to fit a white PREVIEW_PX square, centred, as PNG."""
    image.thumbnail((PREVIEW_PX - 8, PREVIEW_PX - 8), Image.LANCZOS)
    square = Image.new("L", (PREVIEW_PX, PREVIEW_PX), 255)
    square.paste(image, ((PREVIEW_PX - image.width) // 2, (PREVIEW_PX - image.height) // 2))
    out = BytesIO()
    square.save(out, "PNG", optimize=True)
    return out.getvalue()


def _drawn_preview(occurrence: glyph_index.Occurrence) -> bytes | None:
    """The occurrence's own drawing if its crop is downloaded, else its box cut from the tracing."""
    try:
        crop = (
            reading.sign_image(occurrence.slug, occurrence.position)
            if occurrence.has_crop
            else None
        )
    except ValueError:  # the tablet's document is not downloaded: use its tracing, if any
        crop = None
    if crop is not None:
        with Image.open(crop) as source:
            return _framed(_on_white(source))
    tracing = glyph_index.tracing_path(occurrence.slug)
    if tracing is None or occurrence.box is None:
        return None
    with Image.open(tracing) as source:
        image = _on_white(source)
    x, y, w, h = occurrence.box
    pad_x, pad_y = w * PREVIEW_PAD, h * PREVIEW_PAD
    left, top = max(0.0, x - pad_x), max(0.0, y - pad_y)
    right, bottom = min(1.0, x + w + pad_x), min(1.0, y + h + pad_y)
    if right <= left or bottom <= top:
        return None
    return _framed(
        image.crop(
            (
                round(left * image.width),
                round(top * image.height),
                max(round(left * image.width) + 1, round(right * image.width)),
                max(round(top * image.height) + 1, round(bottom * image.height)),
            )
        )
    )


@lru_cache(maxsize=1)
def _font():
    from PIL import ImageFont

    from la import cropsplus

    return ImageFont.truetype(str(cropsplus.FONT), cropsplus.FONT_PX)


def _font_preview(sign: str) -> bytes | None:
    """The sign's Unicode character in Noto Sans Linear A, for signs with no drawing."""
    character = unicode_glyph(sign)
    if not character:
        return None
    try:
        from la import cropsplus

        mask = cropsplus.font_mask(character, _font())
    except OSError:  # the font file is missing
        return None
    if mask is None:
        return None
    return _framed(Image.fromarray(np.where(mask, 0, 255).astype(np.uint8)))


def preview_png(index: glyph_index.GlyphIndex, sign: str) -> bytes | None:
    """The picture shown beside a sign in pickers: its most typical drawing in the corpus,
    else its Unicode character. Cached per index (a new download builds a new index)."""
    key = (id(index), sign)
    if key not in _previews:
        if len(_previews) > 2048:
            _previews.clear()
        occurrence = index.typical(sign)
        _previews[key] = (_drawn_preview(occurrence) if occurrence else None) or _font_preview(sign)
    return _previews[key]


@router.get(
    "/glyphs/{sign}/preview.png",
    response_class=Response,
    responses={404: {"model": ApiError}, 200: {"content": {"image/png": {}}}},
)
def sign_preview(sign: Annotated[str, SIGN_PATH], index: Index) -> Response:
    """A small picture of the sign for pickers and search results: its most typical drawing
    in the corpus (from the scholars' sign boxes), or its Unicode character when the corpus
    has no drawing of it. Sign IDs are matched however they are written (AB1, AB01)."""
    png = preview_png(index, catalogue_spelling(sign))
    if png is None:
        raise HTTPException(404, "No drawing or character for this sign.")
    return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/glyphs/{sign}/occurrences", response_model=GlyphOccurrencePage, responses=ERRORS)
def occurrences(
    sign: Annotated[str, SIGN_PATH],
    index: Index,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ref_tablet: Annotated[
        str | None, Query(pattern=r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$", max_length=64)
    ] = None,
    ref_position: Annotated[int | None, Query(ge=0, le=1_000_000)] = None,
):
    """Every corpus tablet with this sign. With ref_tablet + ref_position, ordered by similarity to that
    corpus glyph; without, the most typical examples come first."""
    reference = None
    if (ref_tablet is None) != (ref_position is None):
        raise HTTPException(422, "ref_tablet and ref_position go together.")
    if ref_tablet is not None:
        if index.lookup(ref_tablet, ref_position) is None:
            raise HTTPException(404, "Unknown reference glyph.")
        reference = index.vector_of(ref_tablet, ref_position)
    return _page(index, sign, limit, offset, reference)


def limit_body(request: Request) -> None:
    """Refuse an oversized upload before it is parsed (the multipart overhead is small)."""
    declared = request.headers.get("content-length", "")
    if not declared.isdigit() or int(declared) > glyphembed.MAX_CROP_BYTES + 64 * 1024:
        raise HTTPException(413, "The crop is larger than 2 MB.")


MAX_SKETCH_BYTES = 256 * 1024


@router.post(
    "/glyphs/sketch",
    response_model=SketchCandidates,
    dependencies=[Depends(limit_body)],
    responses={
        **ERRORS,
        413: {"model": ApiError},
        422: {"model": ApiError},
        429: {"model": ApiError},
    },
)
def sketch(
    request: Request,
    file: Annotated[UploadFile, File()],
    limit: Annotated[int, Form(ge=1, le=30)] = 12,
) -> SketchCandidates:
    """The signs that look most like a sketch: a PNG of strokes on a transparent background (as a
    canvas exports) or dark strokes on a light one. The sketch is redrawn with the corpus
    tracings' pen and named by the reader (classifier blended with its neighbour bank).

    Public, limited to 60 sketches a minute per address; the image is not stored.
    """
    SKETCHES.hit(
        f"address:{request.client.host if request.client else 'unknown'}",
        "Too many sketch searches. Try again in a minute.",
    )
    data = file.file.read(MAX_SKETCH_BYTES + 1)
    if len(data) > MAX_SKETCH_BYTES:
        raise HTTPException(413, "The sketch is larger than 256 KB.")
    try:
        found = sketch_search.candidates(data, top=limit)
    except glyphembed.BadCrop as error:
        raise HTTPException(422, str(error)) from error
    except sketch_search.SketchBusy as error:
        raise HTTPException(503, str(error), headers={"Retry-After": "5"}) from error
    except (FileNotFoundError, RuntimeError) as error:
        raise HTTPException(503, "The sign reader is unavailable.") from error
    named = {sign_key(entry.sign): entry for entry in catalogue()}
    items = []
    for sign, score in found:
        entry = named.get(sign_key(sign))
        items.append(
            SketchCandidate(
                sign=entry.sign if entry else sign,
                name=entry.name if entry else sign,
                reading=entry.reading if entry else None,
                glyph=entry.glyph if entry else unicode_glyph(sign),
                preview_url=f"/glyphs/{entry.sign if entry else sign}/preview.png",
                score=round(score * 100, 2),
            )
        )
    return SketchCandidates(items=items)


@router.post(
    "/glyphs/{sign}/occurrences/search",
    response_model=GlyphOccurrencePage,
    dependencies=[Depends(limit_body)],
    responses={
        **ERRORS,
        401: {"model": ApiError},
        403: {"model": ApiError},
        413: {"model": ApiError},
        422: {"model": ApiError},
    },
)
def occurrences_for_crop(
    sign: Annotated[str, SIGN_PATH],
    index: Index,
    user: AuthenticatedWrite,
    file: Annotated[UploadFile, File()],
    limit: Annotated[int, Form(ge=1, le=100)] = 30,
    offset: Annotated[int, Form(ge=0, le=100_000)] = 0,
):
    """Order the occurrences by similarity to an uploaded crop (the PNG of a detected sign).

    Needs a login session: embedding holds the shared inference lock, which /analysis also uses.
    The crop is embedded on the server with the same classifier as the corpus; it is not stored.
    """
    data = file.file.read(glyphembed.MAX_CROP_BYTES + 1)
    if len(data) > glyphembed.MAX_CROP_BYTES:
        raise HTTPException(413, "The crop is larger than 2 MB.")
    if sign not in index.by_sign:
        raise HTTPException(404, "No corpus tablet has this sign.")
    reference = None
    if index.has_embeddings():
        try:
            reference = glyph_index.embed_crop(data)
        except glyphembed.BadCrop as error:
            raise HTTPException(422, str(error)) from error
        except tablet_demo.ReaderBusy as error:
            raise HTTPException(503, str(error), headers={"Retry-After": "5"}) from error
        except (FileNotFoundError, RuntimeError) as error:
            raise HTTPException(503, "The sign reader is unavailable.") from error
    return _page(index, sign, limit, offset, reference)


@router.get(
    "/glyphs/{sign}/annotations",
    response_model=AnnotationPage,
    responses={401: {"model": ApiError}, 503: {"model": ApiError}},
)
def annotations(
    sign: Annotated[str, SIGN_PATH],
    controller: GlyphController,
    response: Response,
    _reader: CommunityReader,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: Annotated[int | None, Query(ge=1, le=2**64 - 1)] = None,
):
    response.headers["Cache-Control"] = "no-store"
    try:
        rows = controller.list_annotations(sign, limit, before)
    except DatabaseError as error:
        raise HTTPException(503, "Comment storage is unavailable.") from error
    return AnnotationPage(
        items=rows[:limit], next_before=rows[limit - 1].id if len(rows) > limit else None
    )


@router.post(
    "/glyphs/{sign}/annotations",
    response_model=Annotation,
    status_code=201,
    responses={
        **ERRORS,
        401: {"model": ApiError},
        403: {"model": ApiError},
        422: {"model": ApiError},
        429: {"model": ApiError},
    },
)
def create_annotation(
    sign: Annotated[str, SIGN_PATH],
    payload: AnnotationCreate,
    index: Index,
    user: AuthenticatedWrite,
    controller: GlyphController,
):
    """One comment, saved against every listed occurrence. Each must really be this sign."""
    limits = (ANNOTATIONS, ANNOTATIONS_DAILY)
    check_all(limits, f"user:{user.id}", "You are commenting very fast. Please wait a little.")
    wrong = [
        f"{t.tablet}#{t.position}"
        for t in payload.targets
        if (found := index.lookup(t.tablet, t.position)) is None or found.sign != sign
    ]
    if wrong:
        raise HTTPException(422, f"Not occurrences of {sign}: {', '.join(wrong[:5])}")
    try:
        created = controller.create_annotation(
            user.id,
            sign,
            payload.body,
            [(t.tablet, t.position) for t in payload.targets],
            user.username,
        )
    except DatabaseError as error:
        raise HTTPException(503, "The comment could not be saved. Please try again.") from error
    record_all(limits, f"user:{user.id}")
    return created


@router.delete(
    "/glyphs/annotations/{annotation_id}",
    status_code=204,
    responses={
        401: {"model": ApiError},
        403: {"model": ApiError},
        404: {"model": ApiError},
        503: {"model": ApiError},
    },
)
def delete_annotation(
    annotation_id: Annotated[int, Path(gt=0, le=2**64 - 1)],
    user: AuthenticatedWrite,
    controller: GlyphController,
    reason: Annotated[str | None, Query(max_length=500)] = None,
):
    """Delete your comment; an admin may remove anyone's (kept out of sight, with a record)."""
    try:
        deleted = controller.delete_annotation(annotation_id, user.id)
        if not deleted and is_admin(user):
            deleted = controller.remove_annotation(annotation_id, user.id, reason)
    except DatabaseError as error:
        raise HTTPException(503, "The comment could not be deleted. Please try again.") from error
    if not deleted:
        raise HTTPException(404, "Comment not found.")
    return Response(status_code=204)


@router.get(
    "/tablets/{slug}/thumbnail.png",
    response_class=Response,
    responses={**ERRORS, 200: {"content": {"image/png": {}}}},
)
def tablet_thumbnail(
    slug: Annotated[str, SLUG_PATH],
    index: Index,
    position: Annotated[int | None, Query(ge=0, le=1_000_000)] = None,
    width: Annotated[int, Query(ge=64, le=MAX_THUMBNAIL)] = 480,
) -> Response:
    """The tablet drawing, downscaled, with one sign's box outlined when `position` has a known box.

    `width` is rounded up to the next of 120, 240, 480 or 960 pixels, so every request is one
    of a few cached renderings."""
    width = thumbnail_width(width)
    path = glyph_index.tracing_path(slug)
    if path is None:
        raise HTTPException(404, "This tablet's drawing is not cached.")
    box = None
    if position is not None and (found := index.lookup(slug, position)) is not None:
        box = found.box
    return Response(
        _thumbnail(str(path), path.stat().st_mtime_ns, width, box),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


THUMBNAIL_WIDTHS = (120, 240, 480, MAX_THUMBNAIL)


def thumbnail_width(width: int) -> int:
    """The smallest rendered width at least `width` (the largest for anything above it)."""
    return next((size for size in THUMBNAIL_WIDTHS if size >= width), MAX_THUMBNAIL)


@lru_cache(maxsize=256)
def _thumbnail(path: str, _modified_ns: int, width: int, box) -> bytes:
    with Image.open(path) as source:
        image = source.convert("RGBA")
    flat = Image.new("RGBA", image.size, "white")
    flat.alpha_composite(image)  # SigLA strokes live in the alpha channel
    image = flat.convert("RGB")
    scale = min(1.0, width / image.width)
    image = image.resize(
        (max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS
    )
    if box:
        draw = ImageDraw.Draw(image)
        x, y, w, h = box
        pad = 2
        draw.rectangle(
            [
                x * image.width - pad,
                y * image.height - pad,
                (x + w) * image.width + pad,
                (y + h) * image.height + pad,
            ],
            outline=(220, 38, 38),
            width=max(2, round(image.width / 240)),
        )
    out = BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()
