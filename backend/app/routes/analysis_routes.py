from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, UploadFile, status
from fastapi.responses import FileResponse

from backend.app.data_controller.analysis_data_controller import AnalysisDataController, ImageTooLargeError
from backend.app.model.analysis import SavedAnalysisResult, ApiError
from backend.app.auth import AuthenticatedWrite, CurrentUser
from backend.app.image_storage import strip_metadata
from backend.app.rate_limit import UPLOADS
from backend.app.tablet_demo import ReaderBusy
from backend.app.routes.community_routes import tablet_response
from mysql.connector import Error as DatabaseError
from PIL import Image, UnidentifiedImageError
from PIL.PngImagePlugin import PngImageFile
from PIL.JpegImagePlugin import JpegImageFile
from io import BytesIO
import re


router = APIRouter(prefix="/analysis", tags=["analysis"])
MAX_FILESIZE = 10 * 1024 * 1024 # For now

def get_analysis_data_controller() -> AnalysisDataController:
    return AnalysisDataController()

AnalysisController = Annotated[AnalysisDataController, Depends(get_analysis_data_controller)]

@router.post("", response_model=SavedAnalysisResult, status_code=status.HTTP_200_OK,
             responses={
                 401: {"model": ApiError},
                 403: {"model": ApiError},
                 413: {"model": ApiError, "description": "Content Too Large"},
                 503: {"model": ApiError},
             })
def analyze(file: UploadFile, analysis_data_controller: AnalysisController, user: AuthenticatedWrite) -> SavedAnalysisResult:
    # Each upload keeps up to 10 MB on disk and runs the reader: a day's allowance per user (#98).
    # Counted when let through (checked and recorded at once, so parallel uploads cannot all pass).
    UPLOADS.hit(f"user:{user.id}", "You have uploaded a lot of images today. Please try again tomorrow.")
    image_bytes = file.file.read(MAX_FILESIZE + 1)
    if len(image_bytes) > MAX_FILESIZE:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="The image is larger than 10 MB.",
        )

    # Use the two supported Pillow decoders directly. Ultralytics replaces
    # Image.open with a fallback that tries installing HEIF support on bad input.
    decoder = PngImageFile if image_bytes.startswith(b"\x89PNG\r\n\x1a\n") else JpegImageFile
    if decoder is JpegImageFile and not image_bytes.startswith(b"\xff\xd8\xff"):
        raise HTTPException(422, "Only PNG or JPEG images are supported.")
    try:
        with decoder(BytesIO(image_bytes)) as image:
            image_format = image.format
            if image.width * image.height > 40_000_000:
                raise HTTPException(422, "The image exceeds the 40 megapixel limit.")
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "Invalid image.") from error
    # Photos carry EXIF: GPS position, camera serial and time. Only the pixels are kept, and
    # they are what the reader reads, what is stored and what is ever served.
    try:
        image_bytes = strip_metadata(image_bytes, image_format)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "Invalid image.") from error
    filename = re.sub(r"[\x00-\x1f\x7f]", "", (file.filename or "upload").replace("\\", "/").split("/")[-1])[:255] or "upload"
    try:
        result = analysis_data_controller.analyze(
            image_bytes=image_bytes,
            filename=file.filename,
        )
    except ImageTooLargeError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The image dimensions are too large.",
        ) from error
    except ReaderBusy as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error), headers={"Retry-After": "5"}
        ) from error
    except (FileNotFoundError, RuntimeError) as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The sign reader is unavailable.",
        ) from error

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Something went wrong with the image analysis",
        )

    try:
        saved = analysis_data_controller.save_analysis(user.id, filename, image_format, len(image_bytes), result,
                                                       image_bytes=image_bytes)
    except (DatabaseError, OSError) as error:
        raise HTTPException(503, "The analysis could not be saved. Please try again.") from error
    return SavedAnalysisResult(**result.model_dump(), analysis_id=saved.id, created_at=saved.created_at)


@router.get("/{analysis_id}/image", response_class=FileResponse,
            responses={code: {"model": ApiError} for code in (401, 404, 503)})
def private_image(analysis_id: Annotated[int, Path(gt=0, le=2**64 - 1)], user: CurrentUser,
                  analysis_data_controller: AnalysisController):
    return tablet_response(analysis_data_controller.get_image(user.id, analysis_id))
