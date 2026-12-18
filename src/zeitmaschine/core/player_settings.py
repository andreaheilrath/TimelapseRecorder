"""Player settings set on the phone: how long the title card shows (S6),
when each overlay element shows (O10), whether the hold that opens the
service mode shows its ring (E6) and how screen and camera picture are
turned.

The web service writes player.json in the data dir, the player rereads it
while it runs (docs/data-format.md). Here, not in the player package, so
the web service need not load the player and pygame for it.
"""

import dataclasses
import enum
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zeitmaschine.core.scenes.format import fsync_dir, write_atomic

PLAYER_FILE = "player.json"
# Longest title card the phone can set, in seconds.
MAX_PREVIEW_S = 10.0
# Clockwise degrees screen and camera picture can be turned by.
ROTATIONS = (0, 90, 180, 270)
# Kept by reset_settings: how the device is built, not what it shows.
ORIENTATION_KEYS = ("rotation", "frame_rotation")
_KEYS = ("preview_s", "overlay", "service_ring", *ORIENTATION_KEYS)


class Visibility(enum.Enum):
    """When an overlay element shows."""

    ALWAYS = "always"
    ON_PRESS = "on_press"
    NEVER = "never"

    @property
    def rank(self) -> int:
        """How much it shows: never 0, on press 1, always 2."""
        return _RANKS[self]


_RANKS = {Visibility.NEVER: 0, Visibility.ON_PRESS: 1, Visibility.ALWAYS: 2}


@dataclass(frozen=True)
class OverlaySettings:
    """One Visibility per element of the overlay.

    minutes never show more than hours: a clock time needs its hour, so a
    higher minutes comes down to hours.
    """

    title: Visibility = Visibility.NEVER
    symbol: Visibility = Visibility.ON_PRESS
    progress_bar: Visibility = Visibility.ON_PRESS
    day: Visibility = Visibility.ON_PRESS
    hours: Visibility = Visibility.ON_PRESS
    minutes: Visibility = Visibility.ON_PRESS

    def __post_init__(self) -> None:
        if self.minutes.rank > self.hours.rank:
            object.__setattr__(self, "minutes", self.hours)

    def values(self) -> tuple[Visibility, ...]:
        """Every element's Visibility, in field order."""
        return tuple(getattr(self, name) for name in OVERLAY_FIELDS)

    def to_mapping(self) -> dict[str, str]:
        """Field name to Visibility value, as player.json holds it."""
        return {name: getattr(self, name).value for name in OVERLAY_FIELDS}


OVERLAY_FIELDS = tuple(f.name for f in dataclasses.fields(OverlaySettings))


@dataclass(frozen=True)
class PlayerSettings:
    """preview_s: how long the title card shows before a scene plays, 0
    for none, None until a time button is pressed (S6); overlay: when each
    overlay element shows (O10); service_ring: whether holding both scene
    buttons shows a ring until the service mode opens (E6), off so
    visitors watching staff do not learn the way in; rotation turns the
    picture onto the screen and frame_rotation the camera's frames
    upright, both clockwise in degrees (renderer.DisplayConfig)."""

    preview_s: float | None = 3.0
    overlay: OverlaySettings = field(default_factory=OverlaySettings)
    service_ring: bool = True
    rotation: int = 0
    frame_rotation: int = 0

    def to_mapping(self) -> dict[str, Any]:
        """As player.json holds it."""
        return {
            "preview_s": self.preview_s,
            "overlay": self.overlay.to_mapping(),
            "service_ring": self.service_ring,
            "rotation": self.rotation,
            "frame_rotation": self.frame_rotation,
        }


def default_settings(
    progress_bar: bool = True,
    vorschau_dauer: float = 3.0,
    *,
    rotation: int = 0,
    frame_rotation: int = 0,
) -> PlayerSettings:
    """The settings without player.json.

    progress_bar, rotation and frame_rotation are of [display] and
    vorschau_dauer is [params] vorschau_dauer of config.toml, from before
    they were set here; the title card is bounded to what the phone can
    set.
    """
    overlay = OverlaySettings()
    if not progress_bar:
        overlay = OverlaySettings(progress_bar=Visibility.NEVER)
    preview_s = min(max(vorschau_dauer, 0.0), MAX_PREVIEW_S)
    return PlayerSettings(
        preview_s=preview_s,
        overlay=overlay,
        rotation=rotation,
        frame_rotation=frame_rotation,
    )


def settings_from_mapping(
    table: Mapping[str, Any], default: PlayerSettings
) -> PlayerSettings:
    """Settings as player.json holds them; what is missing keeps default's.

    An unknown key or a bad value raises ValueError naming it.
    """
    for key in table:
        if key not in _KEYS:
            raise ValueError(f"{key}: unknown key")
    preview_s = table.get("preview_s", default.preview_s)
    if preview_s is not None and (
        isinstance(preview_s, bool)
        or not isinstance(preview_s, (int, float))
        or not math.isfinite(preview_s)
        or not 0 <= preview_s <= MAX_PREVIEW_S
    ):
        raise ValueError(
            f"preview_s: expected 0 to {MAX_PREVIEW_S:g} seconds or null,"
            f" got {preview_s!r}"
        )
    overlay = table.get("overlay", {})
    if not isinstance(overlay, dict):
        raise ValueError("overlay: expected an object")
    try:
        overlay_settings = _overlay(overlay, default.overlay)
    except ValueError as error:
        raise ValueError(f"overlay.{error}") from error
    service_ring = table.get("service_ring", default.service_ring)
    if not isinstance(service_ring, bool):
        raise ValueError(
            f"service_ring: expected true or false, got {service_ring!r}"
        )
    rotations = {}
    for key in ORIENTATION_KEYS:
        value = table.get(key, getattr(default, key))
        if isinstance(value, bool) or value not in ROTATIONS:
            raise ValueError(
                f"{key}: expected one of {', '.join(map(str, ROTATIONS))},"
                f" got {value!r}"
            )
        rotations[key] = int(value)
    if preview_s is not None:
        preview_s = float(preview_s)
    return PlayerSettings(
        preview_s=preview_s,
        overlay=overlay_settings,
        service_ring=service_ring,
        **rotations,
    )


def _overlay(
    table: Mapping[str, Any], default: OverlaySettings
) -> OverlaySettings:
    values = {}
    for name, value in table.items():
        if name not in OVERLAY_FIELDS:
            raise ValueError(f"{name}: unknown key")
        try:
            values[name] = Visibility(value)
        except ValueError:
            choices = ", ".join(v.value for v in Visibility)
            raise ValueError(
                f"{name}: expected one of {choices}, got {value!r}"
            ) from None
    return dataclasses.replace(default, **values)


def read_settings(data_dir: Path, default: PlayerSettings) -> PlayerSettings:
    """player.json in data_dir; default without one.

    A file that is no JSON object, or holds an unknown key or a bad value,
    raises ValueError naming it.
    """
    path = data_dir / PLAYER_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        table = json.loads(text)
        if not isinstance(table, dict):
            raise ValueError("expected a JSON object")
        return settings_from_mapping(table, default)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def write_settings(data_dir: Path, settings: PlayerSettings) -> None:
    """Replace player.json in data_dir with settings."""
    text = json.dumps(settings.to_mapping(), indent=2) + "\n"
    write_atomic(data_dir / PLAYER_FILE, text)


def reset_settings(data_dir: Path) -> None:
    """Back to the defaults, but for how screen and camera are turned.

    player.json keeps only the good ORIENTATION_KEYS it holds, or goes if
    it holds none or cannot be read.
    """
    path = data_dir / PLAYER_FILE
    try:
        table = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        table = None
    kept = {}
    if isinstance(table, dict):
        kept = {
            key: table[key]
            for key in ORIENTATION_KEYS
            if not isinstance(table.get(key), bool)
            and table.get(key) in ROTATIONS
        }
    if kept:
        write_atomic(path, json.dumps(kept, indent=2) + "\n")
        return
    path.unlink(missing_ok=True)
    fsync_dir(data_dir)
