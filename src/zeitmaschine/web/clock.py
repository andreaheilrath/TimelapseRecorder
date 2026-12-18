"""The phone sets the Pi's clock: `POST /api/system/clock` (L9).

At a festival the Pi has no network time. The first phone that opens the
web interface after a boot sets the clock, and the marker of this boot
confirms it until the next reboot. The battery clock, if there is one,
gets the phone's time too and keeps it without power; what it confirmed
at boot, the first phone still corrects.
"""

import asyncio
import logging
import threading
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from zeitmaschine.core.clock import CLOCK_FLOOR_S, write_marker
from zeitmaschine.web.system import System

logger = logging.getLogger(__name__)

# A phone earlier is wrong. No check against the Pi's clock: one wrong
# phone ahead would lock out every later phone until network time; this
# way a wrong phone spoils one boot (with a battery clock also the later
# ones), and a reboot and a right phone heal it.
UNIX_MS_FLOOR = CLOCK_FLOOR_S * 1000
# 2200-01-01 UTC: far beyond any phone, short of where the kernel and
# datetime refuse a time.
UNIX_MS_LIMIT = 7_258_118_400_000

Reason = Literal[
    "already_confirmed",
    "implausible",
    "not_supported",
    "failed",
    "not_confirmed",
]


class PhoneTime(BaseModel):
    """The phone's clock as the page read it."""

    # Strict: a JSON bool, float or string is no time.
    unix_ms: int = Field(
        strict=True,
        ge=0,
        lt=UNIX_MS_LIMIT,
        description="Milliseconds since 1970-01-01 UTC (Date.now())",
    )


class ClockAnswer(BaseModel):
    """Whether the Pi took the phone's time, and why not."""

    set: bool = Field(description="Whether the system clock was set")
    reason: Reason | None = Field(
        description="Why not: already_confirmed (in this boot, by network"
        " time or a phone), implausible (the phone's time before"
        " 2026-01-01 UTC), not_supported (no boot id: not a Pi), failed"
        " (the system refused). With set true, not_confirmed: the clock"
        " was set, but its confirmation not saved; the next request sets"
        " it again. Null when set and confirmed"
    )


router = APIRouter(prefix="/api/system")
# Two phones at once: the second must see the first one's marker.
_take_lock = threading.Lock()


@router.post("/clock")
async def set_clock(body: PhoneTime, request: Request) -> ClockAnswer:
    """Set the Pi's clock to the phone's, only while it is not confirmed
    in this boot by network time or a phone, and the phone's time is
    plausible (L9). The battery clock, if any, is set with it."""
    system: System = request.app.state.system
    pi_clock = request.app.state.clock
    data_dir = request.app.state.config.data_dir
    phone_s = body.unix_ms / 1000

    def take() -> ClockAnswer:
        boot = system.boot_id()
        if boot is None:
            return ClockAnswer(set=False, reason="not_supported")
        if system.clock_confirmed(data_dir, boot):
            return ClockAnswer(set=False, reason="already_confirmed")
        if body.unix_ms < UNIX_MS_FLOOR:
            return ClockAnswer(set=False, reason="implausible")
        pi_s = pi_clock()
        try:
            system.set_clock(phone_s)
        except OSError as error:
            logger.error(
                "setting the clock failed: errno %s: %s",
                error.errno,
                error.strerror,
            )
            return ClockAnswer(set=False, reason="failed")
        wall = datetime.fromtimestamp(phone_s, UTC).astimezone()
        logger.warning(
            "clock set from the phone to %s, was %s",
            wall.isoformat(),
            datetime.fromtimestamp(pi_s, UTC).astimezone().isoformat(),
        )
        try:
            if system.set_rtc(phone_s):
                logger.info("battery clock set from the phone")
        except OSError as error:
            # This boot's clock is right all the same.
            logger.error("setting the battery clock failed: %s", error)
        try:
            write_marker(data_dir, boot, "phone", wall)
        except OSError as error:
            logger.error("clock set, but not confirmed: %s", error)
            return ClockAnswer(set=True, reason="not_confirmed")
        return ClockAnswer(set=True, reason=None)

    def take_alone() -> ClockAnswer:
        with _take_lock:
            return take()

    return await asyncio.to_thread(take_alone)
