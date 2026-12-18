"""Which GPIO each arcade button is wired to, read from the Pi's config.txt.

`zm install` writes one gpio-key overlay line per button (keys a, s, d,
q, e; spec section 3), for example
`dtoverlay=gpio-key,gpio=2,keycode=30,label=a`. The guide page shows the
pins these lines name, so a Pi with ▶| on GPIO 27 shows 27. Where a
button has no line (on the Mac, on a fresh Pi), its pin is the default of
`deploy/config-txt.block` and it is marked as not found. A config.txt
that exists but cannot be read gives the defaults too, reported apart.

config.txt is read as it is: `[section]` filters are not evaluated, and
it may name a pin that takes effect only at the next boot.
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, Field

from zeitmaschine.core.events import Button

logger = logging.getLogger(__name__)

BOOT_CONFIG = Path("/boot/firmware/config.txt")

ButtonId = Literal["back", "play", "forward", "prev", "next"]

# read: the file was read; missing: there is none; unreadable: it exists
# but reading failed (permissions, a directory, an I/O error).
ConfigTxtState = Literal["read", "missing", "unreadable"]


@dataclass(frozen=True)
class _Default:
    symbol: str
    name: str
    keycode: int
    gpio: int


# In the order of the buttons on the machine. Keycodes are Linux input
# codes (KEY_A = 30, KEY_S, KEY_D, KEY_Q = 16, KEY_E); the pins are those
# of deploy/config-txt.block with NEXT_GPIO=18.
DEFAULTS: dict[Button, _Default] = {
    Button.BACK: _Default("◀◀", "Zurück", keycode=30, gpio=2),
    Button.PLAY: _Default("▶/❚❚", "Play/Pause", keycode=31, gpio=3),
    Button.FORWARD: _Default("▶▶", "Vor", keycode=32, gpio=4),
    Button.PREV: _Default("|◀", "Vorherige", keycode=16, gpio=17),
    Button.NEXT: _Default("▶|", "Nächste", keycode=18, gpio=18),
}

_BY_KEYCODE = {default.keycode: button for button, default in DEFAULTS.items()}


class ButtonPin(BaseModel):
    """One arcade button and the GPIO it is wired to."""

    button: ButtonId
    symbol: str = Field(description="As on the display, e.g. ◀◀")
    name: str = Field(description="German name, e.g. Zurück")
    gpio: int = Field(description="BCM GPIO number")
    keycode: int = Field(description="Linux key code the overlay sends")
    in_config: bool = Field(
        description="True: read from config.txt on this machine;"
        " false: no line found there, gpio is the default"
    )


def read_buttons(path: Path) -> tuple[list[ButtonPin], ConfigTxtState]:
    """The five buttons' pins and whether config.txt could be read; blocks
    on the file, call off the loop."""
    state: ConfigTxtState = "read"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError as error:
        logger.debug("no button pins from %s: %s", path, error)
        text, state = "", "missing"
    except OSError as error:
        logger.warning("cannot read button pins from %s: %s", path, error)
        text, state = "", "unreadable"
    return button_pins(text), state


def button_pins(config_txt: str) -> list[ButtonPin]:
    """The buttons in machine order; a missing line falls back alone."""
    found = parse_gpio_keys(config_txt)
    pins = []
    for button, default in DEFAULTS.items():
        gpio = found.get(button)
        pins.append(
            ButtonPin(
                button=cast(ButtonId, button.name.lower()),
                symbol=default.symbol,
                name=default.name,
                gpio=default.gpio if gpio is None else gpio,
                keycode=default.keycode,
                in_config=gpio is not None,
            )
        )
    return pins


def parse_gpio_keys(config_txt: str) -> dict[Button, int]:
    """Button → GPIO from the active `dtoverlay=gpio-key,…` lines.

    Commented lines, other overlays, lines without both `gpio=` and
    `keycode=`, and key codes that are no button are skipped. When two
    lines send the same key, the first counts.
    """
    pins: dict[Button, int] = {}
    for line in config_txt.splitlines():
        parsed = _gpio_key(line)
        if parsed is None:
            continue
        gpio, keycode = parsed
        button = _BY_KEYCODE.get(keycode)
        if button is not None:
            pins.setdefault(button, gpio)
    return pins


def _gpio_key(line: str) -> tuple[int, int] | None:
    """(gpio, keycode) of a gpio-key overlay line, else None."""
    line = line.split("#", 1)[0].strip()
    key, _, value = line.partition("=")
    if key.strip() != "dtoverlay":
        return None
    overlay, *params = value.split(",")
    if overlay.strip() != "gpio-key":
        return None
    values = {}
    for param in params:
        name, _, number = param.partition("=")
        values[name.strip()] = number.strip()
    try:
        return _number(values["gpio"]), _number(values["keycode"])
    except (KeyError, ValueError):
        return None


def _number(text: str) -> int:
    # Overlay parameters may be hex; a decimal "08" is still 8. Only ASCII
    # digits: int() alone would take "1_8" and other scripts' digits.
    if not re.fullmatch(r"0[xX][0-9a-fA-F]+|[0-9]+", text):
        raise ValueError(f"not a number: {text!r}")
    return int(text, 16) if text[:2] in ("0x", "0X") else int(text)
