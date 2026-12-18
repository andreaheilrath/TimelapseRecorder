"""`/api/recording`: start, pause, stop and retime the live scene.

A bad field is answered with FastAPI's 422: each item of `detail` names
the field in `loc` (`["body", "title"]`) and carries one German text in
`msg`, which the phone shows at that field.
"""

import asyncio
import errno
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
)
from pydantic_core import PydanticCustomError

from zeitmaschine.core.scenes.edit import (
    NotRecording,
    new_scene,
    pause_live,
    retime_live,
    stop_live,
)
from zeitmaschine.core.scenes.format import (
    MAX_INTERVAL_S,
    MIN_INTERVAL_S,
    SceneError,
)

logger = logging.getLogger(__name__)

TITLE_MAX = 80
# Shown under the title on the display's preview card (S6): a short text.
DESCRIPTION_MAX = 300
NO_RECORDING = "Es läuft keine Aufnahme."
NOT_THIS_RECORDING = "Diese Aufnahme läuft nicht mehr."


def in_german(message: str) -> WrapValidator:
    """Any error of the field becomes message, whatever pydantic found."""

    def validate(value: Any, handler: ValidatorFunctionWrapHandler) -> Any:
        try:
            return handler(value)
        except ValidationError:
            raise PydanticCustomError("invalid", message) from None

    return WrapValidator(validate)


Title = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=TITLE_MAX
    ),
    in_german(f"Der Titel muss 1 bis {TITLE_MAX} Zeichen lang sein."),
]
Description = Annotated[
    str | None,
    StringConstraints(strip_whitespace=True, max_length=DESCRIPTION_MAX),
    # An empty description is none: the display shows no empty line.
    AfterValidator(lambda text: text or None),
    in_german(
        f"Die Beschreibung darf höchstens {DESCRIPTION_MAX} Zeichen lang sein."
    ),
]
Interval = Annotated[
    float,
    Field(ge=MIN_INTERVAL_S, le=MAX_INTERVAL_S, allow_inf_nan=False),
    in_german("Das Intervall muss zwischen 1 s und 24 h liegen."),
]


class NewRecording(BaseModel):
    """A scene to record from now on; title and description stored trimmed."""

    title: Title
    interval_s: Interval
    description: Description = None


class Ending(BaseModel):
    """How the ended scene is kept; a field left out stays as it is.

    Checked as a scene edit is. title and hidden have no usable default:
    null is refused like any bad value, while leaving the field out keeps
    it. scene: the id of the scene the phone means to end; if another
    one is recording by now, the stop is refused with 409.
    """

    title: Title = Field(default=None)
    description: Description = None
    hidden: bool = Field(default=None)
    scene: str | None = None


class IntervalChange(BaseModel):
    """A new capture interval for the live scene."""

    interval_s: Interval


class Recording(BaseModel):
    """The scene a request started, stopped or changed."""

    id: str


router = APIRouter(prefix="/api")


@router.post("/recording")
async def start_recording(body: NewRecording, request: Request) -> Recording:
    """Start a new live scene; the one recording so far ends (L1, L11)."""
    listed = await _listed(request)
    scene_id = await written(
        new_scene,
        _data_dir(request),
        body.title,
        body.interval_s,
        description=body.description,
        listed=listed,
    )
    await request.app.state.hub.refresh_status()
    return Recording(id=scene_id)


@router.post("/recording/stop")
async def stop_recording(
    request: Request, body: Ending | None = None
) -> Recording:
    """End the live scene, with the fields sent; 409 if none is live.

    Also 409, with nothing written, if body.scene is given and another
    scene is recording. The ended scene becomes the first one in the list
    (L11).
    """
    listed = await _listed(request)
    changes = {} if body is None else body.model_dump(exclude_unset=True)
    try:
        scene_id = await written(
            stop_live, _data_dir(request), listed, **changes
        )
    except NotRecording as error:
        raise HTTPException(409, detail=NOT_THIS_RECORDING) from error
    if scene_id is None:
        raise HTTPException(409, detail=NO_RECORDING)
    await request.app.state.hub.refresh_status()
    return Recording(id=scene_id)


@router.post("/recording/pause")
async def pause_recording(request: Request) -> Recording:
    """Pause the live scene (L10); 409 if none is live."""
    return await _pause(request, True)


@router.post("/recording/resume")
async def resume_recording(request: Request) -> Recording:
    """Resume the paused live scene (L10); 409 if none is live."""
    return await _pause(request, False)


@router.patch("/recording")
async def change_interval(body: IntervalChange, request: Request) -> Recording:
    """Change the live scene's capture interval; 409 if none is live."""
    scene_id = await written(retime_live, _data_dir(request), body.interval_s)
    if scene_id is None:
        raise HTTPException(409, detail=NO_RECORDING)
    await request.app.state.hub.refresh_status()
    return Recording(id=scene_id)


async def _pause(request: Request, paused: bool) -> Recording:
    """Pause or resume; asking for the state it has already is fine."""
    scene_id = await written(pause_live, _data_dir(request), paused)
    if scene_id is None:
        raise HTTPException(409, detail=NO_RECORDING)
    await request.app.state.hub.refresh_status()
    return Recording(id=scene_id)


async def written[T](write: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """write(...) off the loop; a failed write becomes a German 500.

    Without it the phone gets a bare 500 and blames the connection, while
    the likely cause is the SD card.
    """
    return await on_disk("Speichern", write, *args, **kwargs)


async def on_disk[T](
    action: str, work: Callable[..., T], *args: Any, **kwargs: Any
) -> T:
    """work(...) off the loop; a failure becomes a German 500 that says
    `<action> fehlgeschlagen` and why."""
    try:
        return await asyncio.to_thread(work, *args, **kwargs)
    except (OSError, SceneError) as error:
        logger.exception("%s failed", work.__name__)
        raise HTTPException(
            500, detail=f"{action} fehlgeschlagen: {_reason(error)}"
        ) from error


# The phone gets German only; the English strerror goes to the log.
_REASONS = {
    errno.ENOSPC: "kein Platz mehr auf der SD-Karte.",
    errno.EROFS: "die SD-Karte ist nur lesbar eingebunden.",
    errno.ENOENT: "die Szene ist nicht mehr da.",
    errno.EACCES: "keine Schreibrechte.",
    errno.EPERM: "keine Schreibrechte.",
}


def _reason(error: OSError | SceneError) -> str:
    if isinstance(error, SceneError):
        return "eine Szenendatei ist nicht lesbar."
    return _REASONS.get(
        error.errno or 0, "Ein-/Ausgabefehler. Ist die SD-Karte in Ordnung?"
    )


async def _listed(request: Request) -> list[str]:
    """The scene ids in list order, as the disk is now, for L11.

    Read before the write takes the meta lock, as reading every frame
    takes a while; the catalog only reloads what changed since its last
    poll.
    """
    await request.app.state.hub.refresh_status()
    return [info.id for info in request.app.state.catalog.scenes()]


def _data_dir(request: Request) -> Path:
    return request.app.state.config.data_dir
