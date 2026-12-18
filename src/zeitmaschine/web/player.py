"""`/api/player`: title card, overlay and service ring of the player
(S6, O10, E6), and how screen and camera picture are turned.

Stored in player.json in the data dir (docs/data-format.md); the player
rereads it within a few seconds, without a restart.
"""

import asyncio
import logging
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from zeitmaschine.core.player_settings import (
    MAX_PREVIEW_S,
    OverlaySettings,
    PlayerSettings,
    Visibility,
    default_settings,
    read_settings,
    reset_settings,
    write_settings,
)
from zeitmaschine.web.recording import in_german, written

logger = logging.getLogger(__name__)

PreviewSeconds = Annotated[
    Annotated[float, Field(ge=0, le=MAX_PREVIEW_S, allow_inf_nan=False)] | None,
    in_german(
        f"Die Titelkarte dauert 0 bis {MAX_PREVIEW_S:g} Sekunden oder bis"
        " zum Tastendruck."
    ),
]

Rotation = Annotated[
    Literal[0, 90, 180, 270],
    in_german("Gedreht wird um 0, 90, 180 oder 270 Grad."),
]


class Overlay(BaseModel):
    """When each element of the overlay shows: always, on a press or never.

    minutes never show more than hours; a higher minutes is stored and
    answered as hours.
    """

    title: Visibility = Field(description="The scene's title, at the top")
    symbol: Visibility = Field(description="Play, pause and ride symbol")
    progress_bar: Visibility = Field(description="Progress bar at the bottom")
    day: Visibility = Field(description="Day of the recording, `Tag 03`")
    hours: Visibility = Field(description="Hour of the time, `14 h`")
    minutes: Visibility = Field(description="Minutes of the time, `14:32`")


class Player(BaseModel):
    """What the player shows: title card, overlay and service ring; how
    it turns the screen and the camera's frames."""

    preview_s: PreviewSeconds = Field(
        description="Seconds the title card shows before a scene plays;"
        " 0 starts it at once, null holds it until a time button is pressed"
        " (in attract mode it shows for the default)"
    )
    overlay: Overlay
    service_ring: bool = Field(
        description="Whether holding both scene buttons shows a ring until"
        " the service mode opens; off, nothing shows until it opens, so"
        " visitors watching do not learn the way in"
    )
    rotation: Rotation = Field(
        description="Clockwise degrees the picture is turned onto the"
        " screen, for a screen mounted turned"
    )
    frame_rotation: Rotation = Field(
        description="Clockwise degrees the camera's frames are turned"
        " upright, for a camera mounted turned; the player, the camera"
        " preview and the thumbnails turn them alike"
    )

    @classmethod
    def of(cls, settings: PlayerSettings) -> "Player":
        """The model of settings."""
        return cls(
            preview_s=settings.preview_s,
            overlay=Overlay(**settings.overlay.to_mapping()),
            service_ring=settings.service_ring,
            rotation=settings.rotation,
            frame_rotation=settings.frame_rotation,
        )

    def settings(self) -> PlayerSettings:
        """The settings of the model."""
        return PlayerSettings(
            preview_s=self.preview_s,
            overlay=OverlaySettings(**dict(self.overlay)),
            service_ring=self.service_ring,
            rotation=self.rotation,
            frame_rotation=self.frame_rotation,
        )


router = APIRouter(prefix="/api/player")


@router.get("")
async def get_player(request: Request) -> Player:
    """The current settings; the defaults without any stored."""
    return Player.of(await _current(request))


@router.put("")
async def set_player(request: Request, player: Player) -> Player:
    """Store new settings; returns them as stored."""
    settings = player.settings()
    await written(write_settings, request.app.state.config.data_dir, settings)
    return Player.of(settings)


@router.delete("")
async def reset_player(request: Request) -> Player:
    """Back to the defaults, but screen and camera stay turned as they
    are; returns the settings now."""
    await written(reset_settings, request.app.state.config.data_dir)
    return Player.of(await _current(request))


async def _current(request: Request) -> PlayerSettings:
    data_dir: Path = request.app.state.config.data_dir
    default = _default(request)
    try:
        return await asyncio.to_thread(read_settings, data_dir, default)
    except (OSError, ValueError) as error:
        # The player shows the defaults then too; a change replaces it.
        logger.warning("player settings: %s", error)
        return default


def _default(request: Request) -> PlayerSettings:
    config = request.app.state.config
    return default_settings(
        config.display.progress_bar,
        config.params.vorschau_dauer,
        rotation=config.display.rotation,
        frame_rotation=config.display.frame_rotation,
    )
