"""`/api/camera`: the live picture for aiming the camera.

Only the recorder opens the camera (decision 13). The web service asks for
a preview by touching the request file and serves the picture the recorder
writes (docs/data-format.md); it writes nothing else.
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from zeitmaschine.core.scenes.format import (
    PREVIEW_FILE,
    PREVIEW_REQUEST_FILE,
    STATUS_FILE,
    read_recorder_status,
)
from zeitmaschine.web.recording import written
from zeitmaschine.web.status import STALE_STATUS_S
from zeitmaschine.web.thumbs import Turn, turn_jpeg


class Preview(BaseModel):
    """The preview picture and whether the recorder makes new ones."""

    available: bool = Field(description="preview.jpg exists")
    age_s: float | None = Field(
        description="Seconds since preview.jpg was written; null without one"
    )
    recorder_state: str | None = Field(
        description="As in the status; null without a readable status file"
    )
    reporting: bool = Field(
        description="The recorder rewrote its status file within 180 s"
    )
    preview_active: bool = Field(
        description="The recorder has taken up the request and makes"
        " previews; false until it next looks, up to about 5 s"
    )
    preview_index: int | None = Field(
        description="Counts the preview pictures; changes with each new one"
    )


router = APIRouter(prefix="/api/camera")

NO_DATA_DIR = (
    "Vorschau nicht möglich: der Datenordner fehlt."
    " Ist die SD-Karte eingebunden?"
)


@router.post("/preview")
async def request_preview(request: Request) -> Preview:
    """Ask the recorder for previews for the next 10 s; returns the latest."""
    data_dir: Path = request.app.state.config.data_dir
    try:
        return await written(_request, data_dir, request.app.state.clock())
    except HTTPException as error:
        # written() says the scene is gone; here the data folder is.
        if isinstance(error.__cause__, FileNotFoundError):
            raise HTTPException(500, detail=NO_DATA_DIR) from error.__cause__
        raise


@router.get(
    "/preview.jpg",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def get_preview_image(
    request: Request, turn: Turn = Turn.NONE
) -> Response:
    """The latest preview picture turned clockwise by turn degrees; 404
    before the first."""
    path = request.app.state.config.data_dir / PREVIEW_FILE
    try:
        # Read whole: the recorder replaces the file, never writes into it.
        jpeg = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError:
        raise HTTPException(404, detail="Noch kein Kamerabild.") from None
    try:
        jpeg = await asyncio.to_thread(turn_jpeg, jpeg, turn)
    except ValueError:
        raise HTTPException(
            404, detail="Das Kamerabild ist nicht lesbar."
        ) from None
    return Response(
        jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"}
    )


def _request(data_dir: Path, now: float) -> Preview:
    """Touch the request file and read the preview's state; blocks."""
    # The recorder compares the mtime with the system clock, which touch
    # sets it from.
    (data_dir / PREVIEW_REQUEST_FILE).touch()
    status = read_recorder_status(data_dir) or {}
    status_age = _age(data_dir / STATUS_FILE, now)
    preview_age = _age(data_dir / PREVIEW_FILE, now)
    state = status.get("state")
    index = status.get("preview_index")
    return Preview(
        available=preview_age is not None,
        age_s=preview_age,
        recorder_state=state if isinstance(state, str) else None,
        reporting=bool(status)
        and status_age is not None
        and status_age <= STALE_STATUS_S,
        preview_active=status.get("preview_active") is True,
        preview_index=(
            index
            if isinstance(index, int) and not isinstance(index, bool)
            else None
        ),
    )


def _age(path: Path, now: float) -> float | None:
    try:
        return now - path.stat().st_mtime
    except OSError:
        return None
