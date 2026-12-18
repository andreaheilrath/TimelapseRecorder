"""Raw key events from the input sources, clean button events, and the
keyboard's service keys."""

import enum
from dataclasses import dataclass


class Button(enum.Enum):
    """The five arcade buttons of spec section 3."""

    BACK = enum.auto()
    PLAY = enum.auto()
    FORWARD = enum.auto()
    PREV = enum.auto()
    NEXT = enum.auto()


@dataclass(frozen=True)
class ButtonEvent:
    """A button went down (pressed) or up at time t, in seconds."""

    button: Button
    pressed: bool
    t: float


@dataclass(frozen=True)
class RawEvent:
    """A key edge as an input source reports it, mapped to its button.

    repeat marks the OS's key repeats while a key is held (E2).
    """

    button: Button
    pressed: bool
    repeat: bool
    t: float


class ServiceKey(enum.Enum):
    """A keyboard key for the service mode (E6), never a button.

    Only the director's service mode reads them, so they cannot reach
    playback, the input gate or the key test.
    """

    OPEN = enum.auto()  # F1 opens the service mode
    UP = enum.auto()  # ↑ and ←, like ◀◀
    DOWN = enum.auto()  # ↓ and →, like ▶▶
    ENTER = enum.auto()  # Enter, like Play
    CLOSE = enum.auto()  # Backspace, like |◀ or ▶|


@dataclass(frozen=True)
class KeyEvent:
    """A service key went down at time t, in seconds; releases don't count."""

    key: ServiceKey
    t: float
