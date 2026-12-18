"""Input gate: raw key events to clean button events (spec E2-E5, S3).

Per button the output alternates press and release, starting with a press,
whatever the raw stream looks like. Combinations of buttons are left to the
director.
"""

import logging
from collections.abc import Iterable

from zeitmaschine.core.events import Button, ButtonEvent, RawEvent
from zeitmaschine.core.params import Params

logger = logging.getLogger(__name__)


class InputGate:
    """Filters raw key events; time is passed in, never read."""

    def __init__(self, params: Params, initially_down: Iterable[Button] = ()):
        self._klemm_timeout = params.klemm_timeout
        # Buttons down as the director sees them, with their press time.
        self._down: dict[Button, float] = {}
        # Buttons physically down whose press the director must not see
        # (E3, E4, S3); their next real release is swallowed.
        self._ignored: set[Button] = set(initially_down)

    def feed(self, raw: RawEvent) -> list[ButtonEvent]:
        """Return the button event for raw, or nothing if it is dropped."""
        button = raw.button
        if raw.repeat:
            return []
        if button in self._ignored:
            if not raw.pressed:
                self._ignored.discard(button)
            return []
        if raw.pressed == (button in self._down):
            return []
        if raw.pressed:
            self._down[button] = raw.t
        else:
            del self._down[button]
        return [ButtonEvent(button, raw.pressed, raw.t)]

    def tick(self, t: float) -> list[ButtonEvent]:
        """Release every button held longer than klemm_timeout (E3)."""
        stuck = [
            button
            for button, since in self._down.items()
            if t - since > self._klemm_timeout
        ]
        for button in stuck:
            logger.warning(
                "%s held longer than %s s, treated as released until it is"
                " let go",
                button.name,
                self._klemm_timeout,
            )
        return self._release(stuck, t)

    def suppress_until_release(
        self, buttons: Iterable[Button], t: float
    ) -> list[ButtonEvent]:
        """Release the given buttons that are down and ignore them (S3)."""
        wanted = set(buttons)
        return self._release([b for b in self._down if b in wanted], t)

    def _release(self, buttons: list[Button], t: float) -> list[ButtonEvent]:
        for button in buttons:
            del self._down[button]
            self._ignored.add(button)
        return [ButtonEvent(button, False, t) for button in buttons]
