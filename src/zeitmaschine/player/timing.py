"""What the player measures: lost frames at 1x (P1) and frame timing.

Fed by the player every refresh and read by the bench; nothing here draws.
"""

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

from zeitmaschine.player.frames import Frame, FrameLoader
from zeitmaschine.player.view import View

logger = logging.getLogger(__name__)

# Timing logs its numbers this often.
STATS_PERIOD_S = 60.0
# A refresh interval longer than this many display periods is judder.
JUDDER_PERIODS = 1.5
# Longest start-up after a jump: a decode on the Pi takes 25-50 ms, plus
# the frames queued before it.
STARTUP_MAX_S = 0.25


@dataclass(frozen=True)
class Refresh:
    """One pass of the loop: its time, the view and the frame drawn.

    end is the index of the scene's last frame, None without a scene.
    """

    t: float
    view: View
    frame: Frame | None
    end: int | None = None


@dataclass
class LostFrames:  # pylint: disable=too-many-instance-attributes
    """Frames lost while playing at 1x (P1); fed every refresh.

    Only refreshes at 1x count: speed GRUND_FPS x tempo, no preview card, not
    paused, no service screen; seconds is the time they cover. That
    includes the ENDE_HALTEN hold at the end of each loop and the live
    edge, where the transport keeps that speed and nothing can be
    lost. Lost are a refresh without the wanted frame (wrong: a fallback
    or none), pictures passed over (skipped) and refresh intervals over
    JUDDER_PERIODS display periods (judder). After a jump (another scene,
    the frame going back, 1x starting as after the Z16 rewind, or the first
    step past the end playback sat at, onto a frame new in the live scene)
    the loader holds the previous picture until the new frame is decoded,
    by design: refreshes until the first hit are start-up refreshes, not
    lost, for at most STARTUP_MAX_S; every refresh after that without a
    hit is wrong.
    """

    grund_fps: int
    period: float
    seconds: float = 0.0
    wrong: int = 0
    skipped: int = 0
    judder: int = 0
    startup: int = 0
    longest_startup: int = 0
    # Start-up refreshes since the jump; None once a hit ended them.
    _run: int | None = None
    _run_start: float = 0.0
    _last: Refresh | None = None
    # The scene's last frame when playback last sat on it, until a jump.
    _edge: int | None = None

    @property
    def lost(self) -> int:
        """All lost frames."""
        return self.wrong + self.skipped + self.judder

    def add(self, refresh: Refresh) -> None:
        """Count a refresh."""
        view, last = refresh.view, self._last
        at_1x = (
            view.preview is None
            and view.service is None
            and not view.paused
            and math.isclose(view.speed, self.grund_fps * view.tempo)
        )
        self._last = refresh if at_1x else None
        if not at_1x:
            return
        hit = refresh.frame is not None and refresh.frame.index == view.frame
        if (
            last is None
            or last.view.scene_id != view.scene_id
            or view.frame < last.view.frame
            # The loader hears of a new live frame only once it arrives.
            or (self._edge is not None and view.frame > self._edge)
        ):
            self._run, self._run_start = 0, refresh.t
            self._edge = None
        else:
            self.seconds += refresh.t - last.t
        if view.frame == refresh.end:
            self._edge = view.frame
        if self._run is not None:
            if hit:
                self._run = None
                return
            if refresh.t - self._run_start <= STARTUP_MAX_S:
                self._run += 1
                self.startup += 1
                self.longest_startup = max(self.longest_startup, self._run)
                return
            self._run = None
        if not hit:
            self.wrong += 1
        # At the end of a scene the last step is a shorter one.
        step = max(view.step, last.view.step)
        self.skipped += max(0, view.frame - last.view.frame - 1) // step
        if refresh.t - last.t > JUDDER_PERIODS * self.period:
            self.judder += 1


def percentiles(values: Sequence[float]) -> tuple[float, float]:
    """p50 and p99 of values; zeros for none."""
    if not values:
        return 0.0, 0.0
    ordered = sorted(values)

    def at(q: float) -> float:
        return ordered[min(len(ordered) - 1, int(q * len(ordered)))]

    return at(0.5), at(0.99)


class Timing:  # pylint: disable=too-few-public-methods
    """Frame intervals, lost frames and loader numbers, logged every
    STATS_PERIOD_S."""

    def __init__(
        self, loader: FrameLoader, lost_frames: LostFrames, now: float
    ) -> None:
        self._loader = loader
        self._lost_frames = lost_frames
        self._since = now
        self._last: float | None = None
        self._intervals: list[float] = []
        self._base = loader.stats()
        # Lost frames and start-up refreshes at the last log.
        self._base_counts = (0, 0)

    def presented(self, now: float) -> None:
        """A frame went to the screen at now."""
        if self._last is not None:
            self._intervals.append(now - self._last)
        self._last = now
        if now - self._since >= STATS_PERIOD_S:
            self._log(now)

    def _log(self, now: float) -> None:
        stats, base = self._loader.stats(), self._base
        lost, startup = self._lost_frames.lost, self._lost_frames.startup
        base_lost, base_startup = self._base_counts
        p50, p99 = percentiles(self._intervals)
        logger.info(
            "last %.0f s: frame interval p50 %.1f ms p99 %.1f ms; %d frames"
            " shown, %d lost at 1x, %d start-up refreshes, lag p50 %.1f p99"
            " %.1f refreshes; %d decodes, p50 %.1f ms p99 %.1f ms; %d errors",
            now - self._since,
            p50 * 1e3,
            p99 * 1e3,
            stats.shown - base.shown,
            lost - base_lost,
            startup - base_startup,
            stats.lag_p50,
            stats.lag_p99,
            stats.decodes - base.decodes,
            stats.decode_p50_s * 1e3,
            stats.decode_p99_s * 1e3,
            stats.errors - base.errors,
        )
        self._since, self._intervals, self._base = now, [], stats
        self._base_counts = (lost, startup)
