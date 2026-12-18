"""Time stamps of recorded frames without a battery clock (L8, L9, O6).

The Pi has no real-time clock: after a power cut the system clock can be
stale or jump until network time confirms it. Within one recorder run the
recording time follows the monotonic clock; across a restart it follows
the wall clock only where network time vouches for both ends. Either way
elapsed_s never runs ahead of real time.
"""

import math
from dataclasses import dataclass
from datetime import datetime, timezone

# No restart is this fast (opening the camera alone takes longer), so a
# confirmed clock that claims less since the last frame is wrong, or the
# last line is. Without a usable clock a restart counts on just this much:
# elapsed_s keeps increasing but never gets ahead of real time (L8).
MIN_RESTART_STEP_S = 1.0
# A camera that hangs for longer than this leaves frames missing (L8).
GAP_INTERVALS = 2


@dataclass(frozen=True)
class Stamp:
    """The time columns of one frames.csv line, named as in FrameEntry.

    wall is the raw system clock, kept for diagnosis; it is shown only with
    wall_confirmed (L9). gap_before marks missing frames before this one.
    """

    elapsed_s: float
    wall: datetime
    wall_confirmed: bool
    gap_before: bool


def next_stamp(  # pylint: disable=too-many-arguments
    last: Stamp | None,
    *,
    last_mono: float | None,
    start_wall: datetime | None,
    wall_now: datetime,
    wall_confirmed: bool,
    mono_now: float,
    interval_s: float,
) -> Stamp:
    """The stamp of the frame taken now.

    last is the scene's last frame, None for its first. last_mono is the
    monotonic time of the previous frame of this recorder run, None for
    the first frame after the recorder started. start_wall is the scene's
    confirmed start (SceneMeta.start_wall). Wall times must carry a time
    zone; raises ValueError naming an argument that is unusable.
    """
    _check(last, last_mono, start_wall, wall_now, mono_now, interval_s)
    if last is None:
        return Stamp(0.0, wall_now, wall_confirmed, gap_before=False)
    if last_mono is not None:
        # Wall clock jumps within a run do not matter: mono is steady.
        step = mono_now - last_mono
        gap = step > GAP_INTERVALS * interval_s
        return Stamp(last.elapsed_s + step, wall_now, wall_confirmed, gap)
    # A restart: power was off or the recorder stopped, so frames are
    # missing whatever the clock says (L8).
    elapsed = None
    if wall_confirmed and start_wall is not None:
        elapsed = _seconds(start_wall, wall_now)
    elif wall_confirmed and last.wall_confirmed:
        elapsed = last.elapsed_s + _seconds(last.wall, wall_now)
    if elapsed is None or elapsed < last.elapsed_s + MIN_RESTART_STEP_S:
        # L8: the clock is not reliable. The least a restart takes keeps
        # elapsed_s from running ahead of real time, which more would.
        elapsed = last.elapsed_s + MIN_RESTART_STEP_S
    return Stamp(elapsed, wall_now, wall_confirmed, gap_before=True)


def _seconds(earlier: datetime, later: datetime) -> float:
    # Through UTC: two times sharing one tzinfo subtract as naive ones, an
    # hour off across a DST change.
    utc = timezone.utc
    return (later.astimezone(utc) - earlier.astimezone(utc)).total_seconds()


def _check(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    last: Stamp | None,
    last_mono: float | None,
    start_wall: datetime | None,
    wall_now: datetime,
    mono_now: float,
    interval_s: float,
) -> None:
    if not (math.isfinite(interval_s) and interval_s > 0):
        raise ValueError(f"interval_s must be positive: {interval_s}")
    # Only differences of monotonic times count, so negative ones are fine.
    if not math.isfinite(mono_now):
        raise ValueError(f"mono_now must be finite: {mono_now}")
    if last_mono is not None and not last_mono <= mono_now:
        raise ValueError(f"last_mono must not be after mono_now: {last_mono}")
    # A frames.csv line with an empty field gives None in last.
    if last is not None and not (
        isinstance(last.elapsed_s, (int, float))
        and math.isfinite(last.elapsed_s)
        and last.elapsed_s >= 0
    ):
        raise ValueError(f"last.elapsed_s must be >= 0: {last.elapsed_s!r}")
    walls = {"wall_now": wall_now}
    if start_wall is not None:
        walls["start_wall"] = start_wall
    if last is not None:
        walls["last.wall"] = last.wall
    for name, when in walls.items():
        # Naive and aware times cannot be subtracted from each other.
        if not (isinstance(when, datetime) and when.utcoffset() is not None):
            raise ValueError(f"{name} needs a time zone: {when!r}")
