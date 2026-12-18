"""The keyboard through pygame, and the player's input source.

The player reads the gpio-keys buttons (evdev_source.py) plus a real
keyboard for maintenance; the sources follow evdev_source.py's protocol.
"""

import glob
import logging
import os
import sys
from collections.abc import Mapping

import pygame

from zeitmaschine.core.config import Config
from zeitmaschine.core.events import Button, KeyEvent, RawEvent, ServiceKey
from zeitmaschine.inputs.evdev_source import (
    EvdevSource,
    evdev_codes,
    find_gpio_keys,
)

logger = logging.getLogger(__name__)

# A USB keyboard drives the service mode (E6); F1 opens it. A key named in
# [keys] stays that button instead.
SERVICE_KEYS = {
    pygame.K_F1: ServiceKey.OPEN,
    pygame.K_UP: ServiceKey.UP,
    pygame.K_LEFT: ServiceKey.UP,
    pygame.K_DOWN: ServiceKey.DOWN,
    pygame.K_RIGHT: ServiceKey.DOWN,
    pygame.K_RETURN: ServiceKey.ENTER,
    pygame.K_KP_ENTER: ServiceKey.ENTER,
    pygame.K_BACKSPACE: ServiceKey.CLOSE,
}


class KeyboardSource:
    """Keys from pygame's event queue; call after the window exists.

    The [keys] keys become raw button edges, the service keys KeyEvents
    (presses only). pygame's key repeat stays off, so every event is a
    real edge.
    """

    def __init__(self, keys: Mapping[int, Button]) -> None:
        self._keys = dict(keys)
        self.desktop_requested = False
        self.quit_requested = False

    def initially_down(self) -> set[Button]:
        """The mapped buttons whose keys are down now."""
        # The key state only follows processed events; pump keeps them
        # queued for poll.
        pygame.event.pump()
        pressed = pygame.key.get_pressed()
        return {button for code, button in self._keys.items() if pressed[code]}

    def poll(self, now: float) -> list[RawEvent | KeyEvent]:
        """The key edges since the last call, all stamped with now."""
        events: list[RawEvent | KeyEvent] = []
        # Drains the whole queue, so window events do not pile up.
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.quit_requested = True
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                self.desktop_requested = True
            elif event.type in (pygame.KEYDOWN, pygame.KEYUP):
                button = self._keys.get(event.key)
                if button is not None:
                    pressed = event.type == pygame.KEYDOWN
                    events.append(RawEvent(button, pressed, False, now))
                elif event.type == pygame.KEYDOWN and event.key in SERVICE_KEYS:
                    events.append(KeyEvent(SERVICE_KEYS[event.key], now))
        return events

    def close(self) -> None:
        """Nothing to release: the queue goes with the window."""


class ButtonsAndKeyboard:
    """The gpio-keys buttons, plus a keyboard for maintenance.

    Only the keyboard requests the desktop (Esc, E7), quits or sends
    service keys.
    """

    def __init__(self, buttons: EvdevSource, keyboard: KeyboardSource):
        self._buttons = buttons
        self._keyboard = keyboard

    @property
    def desktop_requested(self) -> bool:
        """Esc on the keyboard."""
        return self._keyboard.desktop_requested

    @desktop_requested.setter
    def desktop_requested(self, requested: bool) -> None:
        """The player clears a refused request."""
        self._keyboard.desktop_requested = requested

    @property
    def quit_requested(self) -> bool:
        """The window was closed."""
        return self._keyboard.quit_requested

    def initially_down(self) -> set[Button]:
        """Held on either device."""
        return self._buttons.initially_down() | self._keyboard.initially_down()

    def poll(self, now: float) -> list[RawEvent | KeyEvent]:
        """Buttons first: they are no later than now, the keys all at now."""
        return self._buttons.poll(now) + self._keyboard.poll(now)

    def close(self) -> None:
        """Stop reading the buttons."""
        self._buttons.close()


def play_source(config: Config) -> KeyboardSource | ButtonsAndKeyboard:
    """The keyboard, plus the gpio-keys buttons on Linux if there are any.

    Raises ValueError for a [keys] name that has no evdev key.
    """
    keyboard = KeyboardSource(config.keys)
    if sys.platform != "linux":
        return keyboard
    try:
        codes = evdev_codes(config.key_names)
    except ImportError as error:
        # Raising would restart the service into a black screen forever.
        logger.error(
            "no gpio-keys buttons, only the keyboard: %s; install the Debian"
            " package python3-evdev and make the venv with"
            " --system-site-packages (zm install does both)",
            error,
        )
        return keyboard
    grab_warned: set[str] = set()
    devices = find_gpio_keys(grab_warned)
    if not devices:
        # list_devices() leaves out every node the user cannot read and
        # write, so without group input it finds nothing and says nothing.
        nodes = glob.glob("/dev/input/event*")
        no_access = nodes and not any(
            os.access(node, os.R_OK | os.W_OK) for node in nodes
        )
        logger.warning(
            "no gpio-keys device could be grabbed%s, buttons only from the"
            " keyboard",
            (
                " (no /dev/input/event* is readable and writable: add the"
                " user to group input, zm install does)"
                if no_access
                else ""
            ),
        )
        return keyboard
    logger.info("buttons from %s", ", ".join(d.path for d in devices))
    return ButtonsAndKeyboard(
        EvdevSource(codes, devices, grab_warned), keyboard
    )
