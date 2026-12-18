"""`GET /api/status`: is the recorder working, and how long does the disk last.

The models are the contract with the frontend: codegen turns them into
TypeScript types, so field names stay stable. Ages are computed here from
the machine clock, so a phone's wrong clock does not matter.
"""

import json
import logging
import shutil
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from zeitmaschine.core.config import Config
from zeitmaschine.core.scenes.catalog import Catalog, Scene
from zeitmaschine.core.scenes.format import (
    HEARTBEAT_FILE,
    STATUS_FILE,
    STATUS_REWRITE_S,
    capture_interval,
)
from zeitmaschine.web.system import System, Throttled

logger = logging.getLogger(__name__)

# Three missed rewrites: the recorder hangs or died (docs/data-format.md).
STALE_STATUS_S = 3 * STATUS_REWRITE_S
FORECAST_FRAMES = 20
_MB = 1024 * 1024
_DAY_S = 86400.0


class RecorderStatus(BaseModel):
    """What the recorder does, from recorder-status.json and the scenes."""

    state: str | None = Field(
        description="recording, paused, no_live_scene, disk_low,"
        " disk_error, camera_error, write_error, error or stopped; null"
        " without a readable status file or before the recorder's first"
        " step. A recorder newer than this may report other values"
    )
    reporting: bool = Field(
        description="The status file is readable and was rewritten within"
        " the last 180 s; false means the recorder hangs or does not run"
    )
    live_scene_id: str | None
    live_scene_title: str | None
    paused: bool = Field(
        description="The live scene is paused (L10), from its scene.toml,"
        " so also while the recorder does not run; false without one"
    )
    interval_s: float | None = Field(
        description="The live scene's capture interval, bounded to 1 s … 1 day"
    )
    last_capture_age_s: float | None = Field(
        description="Seconds since the last stored frame"
    )
    last_error: str | None = Field(
        description="The latest problem, kept after it is resolved"
    )
    last_error_at: datetime | None
    camera_width: int | None
    camera_height: int | None


class DiskStatus(BaseModel):
    """Free space on the data file system and how long it lasts."""

    free_mb: int | None = Field(description="Free MiB; null if unreadable")
    min_free_mb: int = Field(
        description="The recorder stops capturing below this"
    )
    forecast_days: float | None = Field(
        description="Days of recording left at the live scene's rate; null"
        " without a live scene, with fewer than 2 frames or with empty frames"
    )


class SystemStatus(BaseModel):
    """Health of the machine; a probe that fails gives null."""

    cpu_temperature_c: float | None
    throttled: Throttled | None
    uptime_s: float | None
    version: str = Field(description="Package version and git commit")


class PlayerStatus(BaseModel):
    """Whether the player runs, from its heartbeat file."""

    heartbeat_age_s: float | None = Field(
        description="Seconds since the player's last heartbeat (every 5 s);"
        " null without a readable heartbeat"
    )


class Status(BaseModel):
    """Everything the status page shows; also the `status` event."""

    recorder: RecorderStatus
    disk: DiskStatus
    system: SystemStatus
    player: PlayerStatus


router = APIRouter(prefix="/api")


@router.get("/status")
async def get_status(request: Request) -> Status:
    """The latest status the poller read; 503 before its first good read."""
    status = request.app.state.hub.latest("status")
    if status is None:
        raise HTTPException(503, detail="Der Status ist noch nicht gelesen.")
    return status


def forecast_days(
    free_mb: int | None,
    min_free_mb: int,
    frame_sizes: Sequence[int],
    interval_s: float,
) -> float | None:
    """Days until free space falls to min_free_mb at the current rate.

    frame_sizes are the byte sizes of the newest frames; fewer than 2 say
    too little about the size of a frame, and empty ones give no rate.
    """
    if free_mb is None or len(frame_sizes) < 2 or not any(frame_sizes):
        return None
    frame_mb = sum(frame_sizes) / len(frame_sizes) / _MB
    mb_per_day = frame_mb * _DAY_S / interval_s
    return max(0.0, (free_mb - min_free_mb) / mb_per_day)


def read_system(system: System) -> SystemStatus:
    """Run the probes; blocks, so call it off the event loop."""
    bits = system.throttled()
    return SystemStatus(
        cpu_temperature_c=system.cpu_temperature_c(),
        throttled=Throttled.of(bits),
        uptime_s=system.uptime_s(),
        version=system.version(),
    )


class StatusReader:  # pylint: disable=too-few-public-methods
    """Reads the files behind Status; blocks, so call it off the loop.

    Reads the catalog as the poller last refreshed it, which reloads only
    what changed, so a read costs a few stats. Not thread-safe: one poller
    calls it.
    """

    def __init__(
        self, config: Config, catalog: Catalog, clock: Callable[[], float]
    ) -> None:
        self._config = config
        self._catalog = catalog
        self._clock = clock

    def read(self, system: SystemStatus) -> Status:
        """The status now, with the system part as last probed."""
        live = _live_scene(self._catalog)
        free_mb = self._free_mb()
        forecast = None
        if live is not None:
            forecast = forecast_days(
                free_mb,
                self._config.min_free_mb,
                _frame_sizes(live),
                capture_interval(live.meta.interval_s),
            )
        return Status(
            recorder=self._recorder(self._catalog.recorder_status, live),
            disk=DiskStatus(
                free_mb=free_mb,
                min_free_mb=self._config.min_free_mb,
                forecast_days=forecast,
            ),
            system=system,
            player=PlayerStatus(heartbeat_age_s=self._heartbeat_age()),
        )

    def _recorder(
        self, status: dict[str, Any] | None, live: Scene | None
    ) -> RecorderStatus:
        status = status or {}
        status_age = self._file_age(STATUS_FILE)
        capture_wall = _time(status.get("last_capture_wall"))
        return RecorderStatus(
            state=_typed(status.get("state"), str),
            reporting=bool(status)
            and status_age is not None
            and status_age <= STALE_STATUS_S,
            live_scene_id=None if live is None else live.id,
            live_scene_title=None if live is None else live.meta.title,
            paused=live is not None and live.meta.paused,
            interval_s=(
                None if live is None else capture_interval(live.meta.interval_s)
            ),
            last_capture_age_s=(
                None
                if capture_wall is None
                else self._clock() - capture_wall.timestamp()
            ),
            last_error=_typed(status.get("last_error"), str),
            last_error_at=_time(status.get("last_error_wall")),
            camera_width=_typed(status.get("camera_width"), int),
            camera_height=_typed(status.get("camera_height"), int),
        )

    def _free_mb(self) -> int | None:
        try:
            return shutil.disk_usage(self._config.data_dir).free // _MB
        except OSError:
            return None

    def _heartbeat_age(self) -> float | None:
        path = self._config.data_dir / HEARTBEAT_FILE
        try:
            heartbeat = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(heartbeat, dict):
            return None
        return self._file_age(HEARTBEAT_FILE)

    def _file_age(self, name: str) -> float | None:
        """Seconds since the file in the data dir was written."""
        try:
            mtime = (self._config.data_dir / name).stat().st_mtime
        except OSError:
            return None
        return self._clock() - mtime


def _live_scene(catalog: Catalog) -> Scene | None:
    for info in catalog.scenes():
        if info.is_live:
            return catalog.scene(info.id)
    return None


def _frame_sizes(scene: Scene) -> list[int]:
    """Byte sizes of the scene's newest frames that are still there."""
    sizes = []
    for entry in scene.frames[-FORECAST_FRAMES:]:
        try:
            sizes.append((scene.path / entry.file).stat().st_size)
        except OSError:
            continue
    return sizes


def _typed(value: Any, kind: type) -> Any:
    """value if it has the type, else None; a bool is no int here."""
    if isinstance(value, bool) and kind is not bool:
        return None
    return value if isinstance(value, kind) else None


def _time(value: Any) -> datetime | None:
    """An ISO 8601 time with offset from the status file, else None."""
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else None
