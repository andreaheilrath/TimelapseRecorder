"""`/api/scenes`: list, rename, describe, reorder and hide scenes (S11).

Scenes are looked up in the catalog by id, never by building a path from
the id a request sent. Bad fields are answered as in recording.py.
"""

from datetime import datetime
from enum import IntEnum
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from zeitmaschine.core.scenes.catalog import Catalog, Scene
from zeitmaschine.core.scenes.edit import set_scene_order, update_scene_meta
from zeitmaschine.core.scenes.format import MAX_TEMPO, MIN_TEMPO
from zeitmaschine.web.recording import Description, Title, written
from zeitmaschine.web.thumbs import Turn

UNKNOWN_SCENE = "Diese Szene gibt es nicht."
ORDER_OUTDATED = (
    "Die Reihenfolge passt nicht mehr zur Sammlung. Bitte neu laden."
)
# A frame file never changes once written (decision 14), and the URL names
# it by its own index, which no reload shifts, and the turn.
THUMB_CACHE_CONTROL = "public, max-age=31536000, immutable"


class SceneSummary(BaseModel):
    """A scene as the scene list shows it; also the `scenes` event."""

    id: str = Field(description="The folder name (slug)")
    title: str
    description: str | None
    order: int | None = Field(
        description="Position set by the last reordering; the live scene"
        " comes first whatever it says (L1)"
    )
    live: bool
    live_fresh: bool = Field(
        description="The live scene's newest frame is recent (L6)"
    )
    hidden: bool = Field(description="Left out of the player's show (S11)")
    tempo: int | None = Field(
        description="How fast the player shows it (Z1): every tempo-th"
        " frame, 30 pictures a second; null for the player's default"
    )
    frame_count: int
    real_duration_s: float | None = Field(
        description="Recorded time from first to last frame; null without"
        " time stamps"
    )
    first_wall: datetime | None
    first_wall_confirmed: bool = Field(
        description="first_wall was taken on a confirmed clock"
    )
    last_wall: datetime | None
    last_wall_confirmed: bool
    thumb_index: int | None = Field(
        description="The index column of the frame to show as the"
        " thumbnail (the newest); null without frames"
    )


class SceneChange(BaseModel):
    """What a request changes; a field left out stays as it is.

    title and hidden have no usable default: null is refused like any bad
    value, while leaving the field out keeps it.
    """

    title: Title = Field(default=None)
    description: Description = None
    hidden: bool = Field(default=None)
    tempo: int | None = Field(
        default=None, strict=True, ge=MIN_TEMPO, le=MAX_TEMPO
    )


class SceneOrder(BaseModel):
    """Every scene of the list, hidden ones included, in the new order."""

    ids: list[str]


class ThumbWidth(IntEnum):
    """Thumbnail widths; the image is at least this wide."""

    SMALL = 160
    MEDIUM = 320
    LARGE = 640


def scene_summaries(catalog: Catalog) -> list[SceneSummary]:
    """The catalog's scenes in its order; reads memory only."""
    summaries = []
    for info in catalog.scenes():
        scene = catalog.scene(info.id)
        assert scene is not None  # listed by the same refresh
        first = scene.frames[0] if scene.frames else None
        last = scene.frames[-1] if scene.frames else None
        summaries.append(
            SceneSummary(
                id=info.id,
                title=info.title,
                description=info.description,
                order=scene.meta.order,
                live=info.is_live,
                live_fresh=info.live_fresh,
                hidden=info.hidden,
                tempo=info.tempo,
                frame_count=info.frame_count,
                real_duration_s=info.real_duration_s,
                first_wall=first.wall if first else None,
                first_wall_confirmed=first.wall_confirmed if first else False,
                last_wall=last.wall if last else None,
                last_wall_confirmed=last.wall_confirmed if last else False,
                thumb_index=last.index if last else None,
            )
        )
    return summaries


router = APIRouter(prefix="/api")


@router.get("/scenes")
async def list_scenes(request: Request) -> list[SceneSummary]:
    """Every scene, hidden ones included, live scene first (L1)."""
    return request.app.state.hub.latest("scenes") or []


@router.put("/scenes/order", status_code=204)
async def order_scenes(body: SceneOrder, request: Request) -> None:
    """Number the scenes in this order; 409 if the list has changed since."""
    hub = request.app.state.hub
    # Checked against the disk as it is now, not as of the last poll.
    await hub.refresh_status()
    listed = [info.id for info in request.app.state.catalog.scenes()]
    try:
        await written(
            set_scene_order, request.app.state.config.data_dir, body.ids, listed
        )
    except ValueError:
        raise HTTPException(409, detail=ORDER_OUTDATED) from None
    await hub.refresh_status()


@router.patch("/scenes/{scene_id}", status_code=204)
async def change_scene(
    scene_id: str, body: SceneChange, request: Request
) -> None:
    """Rename, describe, hide, show or time a scene; 404 for an unknown id."""
    scene = listed_scene(request, scene_id)
    changes: dict[str, Any] = body.model_dump(exclude_unset=True)
    await written(update_scene_meta, scene.path, **changes)
    await request.app.state.hub.refresh_status()


@router.get(
    "/scenes/{scene_id}/frames/{index}/thumb",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def get_thumb(
    scene_id: str,
    index: int,
    w: ThumbWidth,
    request: Request,
    turn: Turn = Turn.NONE,
) -> Response:
    """Frame index (its index column) turned clockwise by turn degrees and
    scaled to at least w px wide, as JPEG."""
    scene = listed_scene(request, scene_id)
    # Newest first: the thumbnail the list asks for is the last frame.
    # reversed() keeps the list it started on; a reload may replace it.
    frame = next((f for f in reversed(scene.frames) if f.index == index), None)
    if frame is None:
        raise HTTPException(404, detail="Dieses Bild gibt es nicht.")
    return await thumb_response(
        request, scene.path / frame.file, w, turn, THUMB_CACHE_CONTROL
    )


async def thumb_response(  # pylint: disable=too-many-arguments
    request: Request,
    path: Path,
    width: int,
    turn: int,
    cache_control: str,
) -> Response:
    """The frame at path as a thumbnail; 404 if it cannot be read."""
    jpeg = await request.app.state.thumbs.get(path, width, turn)
    if jpeg is None:
        raise HTTPException(404, detail="Dieses Bild ist nicht lesbar.")
    return Response(
        jpeg,
        media_type="image/jpeg",
        headers={"Cache-Control": cache_control},
    )


def listed_scene(request: Request, scene_id: str) -> Scene:
    """The scene the catalog lists under this id, else a 404."""
    catalog: Catalog = request.app.state.catalog
    scene = catalog.scene(scene_id)
    if scene is None or all(i.id != scene_id for i in catalog.scenes()):
        raise HTTPException(404, detail=UNKNOWN_SCENE)
    return scene
