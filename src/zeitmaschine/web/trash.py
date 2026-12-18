"""`/api/trash`: delete a scene into the trash, restore it, purge it.

The trash lives in scenes/.papierkorb/ (core/scenes/trash.py). Its list
reads each trashed scene in full once, then only when its folder changed,
so opening the Szenen page often costs a few stats.
"""

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from zeitmaschine.core.scenes import trash
from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    SCENE_FILE,
    FileSig,
    signature,
)
from zeitmaschine.core.scenes.trash import LiveScene, NotFound, TrashedScene
from zeitmaschine.web.recording import on_disk
from zeitmaschine.web.scenes import (
    UNKNOWN_SCENE,
    ThumbWidth,
    listed_scene,
    thumb_response,
)
from zeitmaschine.web.thumbs import Turn

LIVE_SCENE = (
    "Die Live-Szene kann nicht gelöscht werden: der Recorder nimmt in sie"
    " auf. Beende zuerst die Aufnahme."
)
NOT_IN_TRASH = "Diese Szene ist nicht im Papierkorb."
# A purged id may come back with other frames: no immutable thumbnails.
TRASH_THUMB_CACHE_CONTROL = "no-cache"


class TrashedId(BaseModel):
    """Where a scene went: its id in the trash, or as a scene again."""

    id: str


class TrashedSceneSummary(BaseModel):
    """A scene in the trash as the trash list shows it."""

    id: str = Field(
        description="Its folder name in the trash: the id it had as a"
        " scene, with -2, -3, … if the trash held that one already"
    )
    title: str = Field(description="The id if scene.toml is unreadable")
    readable: bool = Field(description="scene.toml could be read")
    hidden: bool = Field(description="Hidden again once restored (S11)")
    frame_count: int
    size_bytes: int = Field(description="What purging it frees on disk")
    deleted_at: datetime
    first_wall: datetime | None
    thumb_index: int | None = Field(
        description="The index of its newest frame, for the thumbnail;"
        " null without frames"
    )


class Trash(BaseModel):
    """The trash, the scene deleted last first."""

    scenes: list[TrashedSceneSummary]
    size_bytes: int = Field(description="Bytes all of them take on disk")


def _summary(scene: TrashedScene) -> TrashedSceneSummary:
    first, last = scene.first, scene.last
    return TrashedSceneSummary(
        id=scene.id,
        title=scene.title,
        readable=scene.readable,
        hidden=scene.hidden,
        frame_count=scene.frame_count,
        size_bytes=scene.size_bytes,
        deleted_at=datetime.fromtimestamp(scene.deleted_at, timezone.utc),
        first_wall=first.wall if first else None,
        thumb_index=last.index if last else None,
    )


type _Key = tuple[int, int, FileSig | None, FileSig | None]


class TrashList:  # pylint: disable=too-few-public-methods
    """The trashed scenes, each read again only when its folder changed.

    Used on the event loop; the reading runs in a thread, one at a time.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._known: dict[str, tuple[_Key, TrashedScene]] = {}
        self._reading = asyncio.Lock()

    async def scenes(self) -> list[TrashedScene]:
        """The trashed scenes, the one deleted last first."""
        async with self._reading:
            known = await asyncio.to_thread(self._read, dict(self._known))
            self._known = known
        return sorted(
            (scene for _, scene in known.values()),
            key=lambda scene: (-scene.deleted_at, scene.id),
        )

    async def scene(self, trash_id: str) -> TrashedScene | None:
        """A trashed scene as the list last read it; reads the list only
        if it does not know the id, so a page of thumbnails does not
        restat the trash for each."""
        if trash_id not in self._known:
            await self.scenes()
        known = self._known.get(trash_id)
        return None if known is None else known[1]

    def _read(
        self, known: dict[str, tuple[_Key, TrashedScene]]
    ) -> dict[str, tuple[_Key, TrashedScene]]:
        found = {}
        for folder in trash.trashed(self._data_dir):
            try:
                key = _key(folder)
                if folder.name in known and known[folder.name][0] == key:
                    found[folder.name] = known[folder.name]
                else:
                    found[folder.name] = (key, trash.describe(folder))
            except OSError:
                continue  # purged meanwhile
        return found


def _key(folder: Path) -> _Key:
    """What changes when a trashed scene does: its folder's identity and
    mtime (a file added or removed), its frames.csv and its scene.toml."""
    stat = folder.stat()
    return (
        stat.st_ino,
        stat.st_mtime_ns,
        signature(folder / FRAMES_FILE),
        signature(folder / SCENE_FILE),
    )


router = APIRouter(prefix="/api")


@router.delete("/scenes/{scene_id}")
async def delete_scene(scene_id: str, request: Request) -> TrashedId:
    """Move a scene into the trash; its id there, for an undo.

    404 for an unknown id, 409 for the live scene: the recorder writes
    into it.
    """
    listed_scene(request, scene_id)
    try:
        trash_id = await on_disk(
            "Löschen",
            trash.trash_scene,
            request.app.state.config.data_dir,
            scene_id,
        )
    except LiveScene:
        raise HTTPException(409, detail=LIVE_SCENE) from None
    except NotFound:
        raise HTTPException(404, detail=UNKNOWN_SCENE) from None
    await request.app.state.hub.refresh_status()
    return TrashedId(id=trash_id)


@router.get("/trash")
async def list_trash(request: Request) -> Trash:
    """The scenes in the trash and the space they take."""
    scenes = await request.app.state.trash.scenes()
    return Trash(
        scenes=[_summary(scene) for scene in scenes],
        size_bytes=sum(scene.size_bytes for scene in scenes),
    )


@router.post("/trash/{trash_id}/restore")
async def restore_scene(trash_id: str, request: Request) -> TrashedId:
    """Put a scene back among the scenes; its id there. 404 if it is not
    in the trash."""
    try:
        scene_id = await on_disk(
            "Wiederherstellen",
            trash.restore_scene,
            request.app.state.config.data_dir,
            trash_id,
        )
    except NotFound:
        raise HTTPException(404, detail=NOT_IN_TRASH) from None
    await request.app.state.hub.refresh_status()
    return TrashedId(id=scene_id)


@router.delete("/trash/{trash_id}", status_code=204)
async def purge_scene(trash_id: str, request: Request) -> None:
    """Remove a scene from the trash for good; 404 if it is not there.

    Answers once its files are gone: a big scene takes a while.
    """
    try:
        await on_disk(
            "Löschen",
            trash.purge_scene,
            request.app.state.config.data_dir,
            trash_id,
        )
    except NotFound:
        raise HTTPException(404, detail=NOT_IN_TRASH) from None
    await request.app.state.hub.refresh_status()


class TrashIds(BaseModel):
    """The trashed scenes the person confirmed to remove."""

    ids: list[str]


@router.delete("/trash")
async def empty_trash(body: TrashIds, request: Request) -> TrashIds:
    """Remove these scenes from the trash for good; answers those removed.

    Ids no longer in the trash are skipped. Only those confirmed: a scene
    deleted meanwhile on another phone stays."""
    removed = await on_disk(
        "Leeren",
        trash.empty_trash,
        request.app.state.config.data_dir,
        set(body.ids),
    )
    await request.app.state.hub.refresh_status()
    return TrashIds(ids=removed)


@router.get(
    "/trash/{trash_id}/frames/{index}/thumb",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def get_trash_thumb(
    trash_id: str,
    index: int,
    w: ThumbWidth,
    request: Request,
    turn: Turn = Turn.NONE,
) -> Response:
    """A trashed scene's newest frame, as `GET /api/scenes/{id}/frames/
    {index}/thumb` gives a scene's; only that frame."""
    scene = await request.app.state.trash.scene(trash_id)
    if scene is None or scene.last is None or scene.last.index != index:
        raise HTTPException(404, detail="Dieses Bild gibt es nicht.")
    return await thumb_response(
        request,
        scene.path / scene.last.file,
        w,
        turn,
        TRASH_THUMB_CACHE_CONTROL,
    )
