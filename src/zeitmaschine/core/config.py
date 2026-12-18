"""Configuration of player, recorder and web service: the data dir and its
config.toml.

A missing config.toml means the defaults. An unknown section or key, or a
bad value, raises ValueError naming it, so a typo on site is loud.
"""

import dataclasses
import tomllib
import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zeitmaschine.core.events import Button
from zeitmaschine.core.params import Params

DEFAULT_DATA_DIR = Path("~/zeitmaschine-data")
CONFIG_FILE = "config.toml"

# The keys the Pi's gpio-key overlay sends (keycodes 30, 31, 32, 16, 18).
# Key names give both the pygame keys (Config.keys) and the evdev codes
# (inputs.evdev_codes), so one [keys] table configures both.
DEFAULT_KEYS = {
    Button.BACK: "a",
    Button.PLAY: "s",
    Button.FORWARD: "d",
    Button.PREV: "q",
    Button.NEXT: "e",
}
_ROTATIONS = (0, 90, 180, 270)
_CAMERA_BACKENDS = ("auto", "v4l2", "avfoundation")
_BUTTON_NAMES = {button.name.lower() for button in Button}


@dataclass(frozen=True)
class DisplaySettings:
    """The [display] section; size None means the display's own size.

    progress_bar: the progress bar's default in the overlay (O3), on a
    press or never, while player.json does not set it (O10).
    """

    size: tuple[int, int] | None = None
    fullscreen: bool = True
    rotation: int = 0
    frame_rotation: int = 0
    progress_bar: bool = True


@dataclass(frozen=True)
class CameraSettings:
    """The [camera] section; backend "auto" picks one by platform."""

    device: int = 0
    backend: str = "auto"
    width: int = 1920
    height: int = 1080


@dataclass(frozen=True)
class WebSettings:
    """The [web] section: where the web service listens."""

    host: str = "0.0.0.0"
    # Below 1024: the systemd unit grants CAP_NET_BIND_SERVICE.
    port: int = 80


@dataclass(frozen=True)
class Config:  # pylint: disable=too-many-instance-attributes
    """Everything player, recorder and web service read at start.

    key_names maps each button to its key's name; keys derives the pygame
    key codes from it.
    """

    data_dir: Path
    display: DisplaySettings = DisplaySettings()
    params: Params = Params()
    workers: int = 3
    cache_mb: int = 512
    key_names: Mapping[Button, str] = field(
        default_factory=lambda: dict(DEFAULT_KEYS)
    )
    camera: CameraSettings = CameraSettings()
    # Below this the recorder stops capturing, so the SD card never fills.
    min_free_mb: int = 500
    web: WebSettings = WebSettings()

    @property
    def keys(self) -> dict[int, Button]:
        """pygame key codes to buttons."""
        return _key_codes(self.key_names)


def load_config(data_dir: Path, *, check_keys: bool = True) -> Config:
    """Read config.toml in data_dir, if there is one.

    check_keys=False skips the check of the [keys] names, which loads
    pygame: only the player reads keys through it, the other processes
    need not pay its memory.
    """
    path = data_dir / CONFIG_FILE
    try:
        with path.open("rb") as file:
            document = tomllib.load(file)
    except FileNotFoundError:
        return Config(data_dir)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"{path}: {error}") from error
    try:
        return _config(data_dir, document, check_keys)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def _config(
    data_dir: Path, document: dict[str, Any], check_keys: bool
) -> Config:
    sections = {
        "display",
        "params",
        "loader",
        "keys",
        "camera",
        "recorder",
        "web",
    }
    for name, value in document.items():
        if name not in sections:
            raise ValueError(f"unknown section: {name}")
        if not isinstance(value, dict):
            raise ValueError(f"{name}: expected a section")
    display = document.get("display", {})
    loader = document.get("loader", {})
    display_keys = {f.name for f in dataclasses.fields(DisplaySettings)}
    _check_keys("display", display, display_keys)
    _check_keys("loader", loader, {"workers", "cache_mb"})
    recorder = document.get("recorder", {})
    _check_keys("recorder", recorder, {"min_free_mb"})
    try:
        params = Params.from_mapping(document.get("params", {}))
    except ValueError as error:
        raise ValueError(f"params: {error}") from error
    key_names = DEFAULT_KEYS | _buttons(document.get("keys", {}))
    if check_keys:
        _key_codes(key_names)  # refuses unknown names and keys taken twice
    return Config(
        data_dir=data_dir,
        display=_display(display),
        params=params,
        workers=_positive_int("loader.workers", loader.get("workers", 3)),
        cache_mb=_positive_int("loader.cache_mb", loader.get("cache_mb", 512)),
        key_names=key_names,
        camera=_camera(document.get("camera", {})),
        min_free_mb=_positive_int(
            "recorder.min_free_mb", recorder.get("min_free_mb", 500)
        ),
        web=_web(document.get("web", {})),
    )


def _check_keys(section: str, table: dict[str, Any], known: set[str]) -> None:
    for key in table:
        if key not in known:
            raise ValueError(f"{section}.{key}: unknown key")


def _display(table: dict[str, Any]) -> DisplaySettings:
    defaults = DisplaySettings()
    size = table.get("size")
    if size is not None:
        if not (
            isinstance(size, list)
            and len(size) == 2
            and all(_is_positive_int(n) for n in size)
        ):
            raise ValueError(
                f"display.size: expected [width, height], got {size!r}"
            )
        size = (size[0], size[1])
    flags = {}
    for key in ("fullscreen", "progress_bar"):
        value = table.get(key, getattr(defaults, key))
        if not isinstance(value, bool):
            raise ValueError(
                f"display.{key}: expected true or false, got {value!r}"
            )
        flags[key] = value
    rotations = {}
    for key in ("rotation", "frame_rotation"):
        value = table.get(key, 0)
        if isinstance(value, bool) or value not in _ROTATIONS:
            raise ValueError(
                f"display.{key}: expected one of {_ROTATIONS}, got {value!r}"
            )
        rotations[key] = value
    return DisplaySettings(size=size, **flags, **rotations)


def _camera(table: dict[str, Any]) -> CameraSettings:
    defaults = CameraSettings()
    _check_keys("camera", table, {f.name for f in dataclasses.fields(defaults)})
    device = table.get("device", defaults.device)
    if isinstance(device, bool) or not isinstance(device, int) or device < 0:
        raise ValueError(
            f"camera.device: expected a device number, got {device!r}"
        )
    backend = table.get("backend", defaults.backend)
    if backend not in _CAMERA_BACKENDS:
        raise ValueError(
            f"camera.backend: expected one of {_CAMERA_BACKENDS}, got"
            f" {backend!r}"
        )
    return CameraSettings(
        device=device,
        backend=backend,
        width=_positive_int("camera.width", table.get("width", 1920)),
        height=_positive_int("camera.height", table.get("height", 1080)),
    )


def _web(table: dict[str, Any]) -> WebSettings:
    defaults = WebSettings()
    _check_keys("web", table, {f.name for f in dataclasses.fields(defaults)})
    host = table.get("host", defaults.host)
    if not isinstance(host, str) or not host:
        raise ValueError(f"web.host: expected an address, got {host!r}")
    port = table.get("port", defaults.port)
    if not _is_positive_int(port) or port > 65535:
        raise ValueError(f"web.port: expected 1 to 65535, got {port!r}")
    return WebSettings(host=host, port=port)


def _buttons(table: dict[str, Any]) -> dict[Button, str]:
    """The [keys] section: lower-case button name to pygame key name."""
    mapping = {}
    for name, key_name in table.items():
        if name not in _BUTTON_NAMES:
            raise ValueError(f"keys.{name}: unknown button")
        if not isinstance(key_name, str):
            raise ValueError(f"keys.{name}: expected a key name")
        mapping[Button[name.upper()]] = key_name
    return mapping


def _key_codes(names: Mapping[Button, str]) -> dict[int, Button]:
    # Here, not at the top: the web service loads this module but no pygame.
    import pygame  # pylint: disable=import-outside-toplevel

    codes: dict[int, Button] = {}
    for button, name in names.items():
        # key_code only looks the name up in SDL's table, which needs no
        # display; pygame warns about the missing init all the same.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                code = pygame.key.key_code(name)
            except ValueError as error:
                raise ValueError(
                    f"keys.{button.name.lower()}: unknown key name {name!r}"
                ) from error
        if code == pygame.K_ESCAPE:
            raise ValueError(
                f"keys.{button.name.lower()}: escape is taken, it requests"
                " the desktop (E7)"
            )
        if code in codes:
            raise ValueError(
                f"keys.{button.name.lower()}: key {name!r} is already"
                f" {codes[code].name.lower()}"
            )
        codes[code] = button
    return codes


def _positive_int(key: str, value: Any) -> int:
    if not _is_positive_int(value):
        raise ValueError(f"{key}: expected a positive integer, got {value!r}")
    return value


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0
