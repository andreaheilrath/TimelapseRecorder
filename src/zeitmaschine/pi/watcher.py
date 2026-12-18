"""Back from the desktop: |◀ and ▶| held SERVICE_HALTEN start the player.

Runs only while the desktop runs (its unit is wanted by graphical.target,
spec E7). It grabs the gpio-keys devices as the player does, so the
buttons type nothing into the desktop's windows, and passes their keys
through the InputGate (E2-E4).
"""

import logging
import time
from collections.abc import Callable, Iterable

from zeitmaschine.core.config import Config
from zeitmaschine.core.events import Button, ButtonEvent, RawEvent
from zeitmaschine.core.params import Params
from zeitmaschine.inputs.evdev_source import (
    EvdevSource,
    evdev_codes,
    find_gpio_keys,
)
from zeitmaschine.inputs.input_gate import InputGate
from zeitmaschine.pi.system import start_festival

logger = logging.getLogger(__name__)

POLL_S = 0.05
# Without evdev the watcher can never work; its unit does not restart it
# on this status (RestartPreventExitStatus).
NO_EVDEV_EXIT = 3
_BOTH = frozenset({Button.PREV, Button.NEXT})


class ReturnHold:  # pylint: disable=too-few-public-methods
    """PREV and NEXT held together for SERVICE_HALTEN; time is passed in."""

    def __init__(self, params: Params, initially_down: Iterable[Button]):
        self._gate = InputGate(params, initially_down)
        self._hold_s = params.service_halten
        self._down: set[Button] = set()
        # When both were down, while they are.
        self._since: float | None = None

    def update(self, raw_events: Iterable[RawEvent], now: float) -> bool:
        """Feed the raw events since the last call; True once held long
        enough. Both then count as released until they are let go."""
        for raw in raw_events:
            self._apply(self._gate.feed(raw))
        self._apply(self._gate.tick(now))
        if self._since is None or now - self._since < self._hold_s:
            return False
        self._apply(self._gate.suppress_until_release(_BOTH, now))
        return True

    def _apply(self, events: Iterable[ButtonEvent]) -> None:
        for event in events:
            if event.pressed:
                self._down.add(event.button)
            else:
                self._down.discard(event.button)
            if not _BOTH <= self._down:
                self._since = None
            elif self._since is None:
                self._since = event.t


def watch_desktop(  # pylint: disable=too-many-arguments
    params: Params,
    source: EvdevSource,
    *,
    switch: Callable[[], bool] = start_festival,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Watch until the hold switched back to the player; closes source.

    A switch that fails is logged by switch; the watch goes on.
    """
    hold = ReturnHold(params, source.initially_down())
    try:
        while True:
            now = clock()
            if hold.update(source.poll(now), now) and switch():
                return
            sleep(POLL_S)
    finally:
        source.close()


def run(config: Config) -> int:
    """The watcher's command: grab the buttons and watch; Linux only."""
    try:
        codes = evdev_codes(config.key_names)
    except ImportError as error:
        logger.error("cannot read the buttons: %s", error)
        return NO_EVDEV_EXIT
    except ValueError as error:
        logger.error("cannot read the buttons: %s", error)
        return 1
    grab_warned: set[str] = set()
    devices = find_gpio_keys(grab_warned)
    if not devices:
        logger.warning("no gpio-keys device yet, looking for it")
    watch_desktop(config.params, EvdevSource(codes, devices, grab_warned))
    return 0
