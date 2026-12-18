"""Benchmark of spec P1 and P2: one scene played and scrubbed by script.

First the scene plays until p1_seconds at 1x are counted (P1: no lost
frames, as LostFrames counts them; previews do not count, the
ENDE_HALTEN hold at the end of each loop does, as 1x time in which nothing
can be lost). Then Forward is held so the ride ramps to SPUL_MAX, until
p2_seconds at SPUL_MAX are counted (P2: at least GRUND_FPS distinct frames
per second). A ride that reaches a bound turns around by holding the other
direction. Last, Forward rides to the end and lets go, so the scene ends
by itself and rewinds (Z16); P2 holds for the rewind too, between its
soft start and its braking. A fresh live scene has no rewind (L4). A
stretch shorter than asked for is NOT MEASURED and fails the bench.
"""

import copy
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from zeitmaschine.core.config import Config
from zeitmaschine.core.events import Button, RawEvent
from zeitmaschine.core.params import Params
from zeitmaschine.core.scenes.catalog import FrameTime, Scene, SceneInfo
from zeitmaschine.inputs.keyboard import KeyboardSource
from zeitmaschine.pi.system import log_only_actions
from zeitmaschine.player.app import Player, SceneCatalog, frame_oriented_size
from zeitmaschine.player.frames import jpeg_decoder
from zeitmaschine.player.renderer import DisplayConfig
from zeitmaschine.player.timing import LostFrames, Refresh, percentiles
from zeitmaschine.player.transport import Rewind
from zeitmaschine.player.view import View

_P2_GIVE_UP = 10
# The ride to the end, ENDE_HALTEN and the rewind take less than this.
_REWIND_GIVE_UP_S = 60.0


@dataclass(frozen=True)
class BenchResult:
    """The report lines; passed when P1 and P2 both pass."""

    lines: list[str]
    passed: bool


class _OneScene:
    """The catalog with only the benched scene in it."""

    def __init__(self, catalog: SceneCatalog, scene_id: str) -> None:
        self._catalog = catalog
        self._id = scene_id
        self.recorder_status = catalog.recorder_status
        self.live_age_s = catalog.live_age_s

    def scenes(self) -> Sequence[SceneInfo]:
        """The benched scene, if it is still there."""
        return [s for s in self._catalog.scenes() if s.id == self._id]

    def frame_time(self, scene_id: str, index: int) -> FrameTime | None:
        """As the catalog has it."""
        return self._catalog.frame_time(scene_id, index)

    def scene(self, scene_id: str) -> Scene | None:
        """As the catalog has it."""
        return self._catalog.scene(scene_id)

    def refresh(self) -> None:
        """As the catalog does it."""
        self._catalog.refresh()
        # Copied, not properties: the protocol declares plain attributes.
        self.recorder_status = self._catalog.recorder_status
        self.live_age_s = self._catalog.live_age_s


class _Script:
    """Scripted presses; the window still closes and Esc still quits."""

    def __init__(self, frame_count: int) -> None:
        self._last = frame_count - 1
        self._keyboard = KeyboardSource({})
        self._queue: list[tuple[Button, bool]] = []
        self.held: Button | None = None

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
        """Nothing is held at start."""
        return set()

    def close(self) -> None:
        """Nothing to release."""

    def scrub(self, frame: int) -> None:
        """Hold Forward, and turn around once a ride is at a bound (Z12)."""
        if self.held is None:
            self._hold(Button.FORWARD)
        elif self.held is Button.FORWARD and frame >= self._last:
            self._hold(Button.BACK)
        elif self.held is Button.BACK and frame <= 0:
            self._hold(Button.FORWARD)

    def run_out(self, frame: int) -> None:
        """Ride to the end and let go there: the scene ends by itself."""
        if self.held is Button.BACK:
            self._hold(Button.FORWARD)
        elif self.held is not None and frame >= self._last:
            self._queue.append((self.held, False))
            self.held = None

    def _hold(self, button: Button) -> None:
        if self.held is not None:
            self._queue.append((self.held, False))
        self._queue.append((button, True))
        self.held = button

    def poll(self, now: float) -> list[RawEvent]:
        """The queued edges; window events are drained as in play."""
        self._keyboard.poll(now)
        events = [
            RawEvent(b, pressed, False, now) for b, pressed in self._queue
        ]
        self._queue.clear()
        return events


def _verdict(passed: bool, short: bool, why_short: str) -> str:
    if passed:
        return "PASS"
    return f"NOT MEASURED ({why_short})" if short else "FAIL"


def _p1_line(one_x: LostFrames, p1_seconds: float) -> str:
    """The P1 report line."""
    verdict = _verdict(
        _p1_passed(one_x, p1_seconds),
        one_x.seconds < p1_seconds,
        "player ended",
    )
    return (
        f"P1 {verdict}: {one_x.seconds:.1f} s"
        f" at 1x, {one_x.lost} lost frames (wrong frame {one_x.wrong},"
        f" skipped {one_x.skipped}, judder {one_x.judder});"
        f" {one_x.startup} start-up refreshes, longest run"
        f" {one_x.longest_startup}"
    )


def _p1_passed(one_x: LostFrames, p1_seconds: float) -> bool:
    """Played p1_seconds at 1x and lost nothing."""
    return one_x.seconds >= p1_seconds and one_x.lost == 0


@dataclass
class _AtMax:  # pylint: disable=too-many-instance-attributes
    """P2: distinct frames shown while the ride is at SPUL_MAX.

    Also the lag, |wanted - shown| in refreshes, and the longest hold,
    refreshes in a row showing the same frame.
    """

    name = "P2"
    where = "at SPUL_MAX"
    why_short = "scene too short to reach SPUL_MAX"

    params: Params
    frame_count: int
    period: float
    goal_seconds: float
    seconds: float = 0.0
    shown: int = 0
    longest_hold: int = 0
    lags: list[float] = field(default_factory=list)
    _hold: int = 0

    def add(self, refresh: Refresh, previous: Refresh) -> None:
        """Count a refresh if the ride is at full speed."""
        view, frame = refresh.view, refresh.frame
        if not self.counts(view):
            self._hold = 0
            return
        self.seconds += refresh.t - previous.t
        if frame is previous.frame:
            self._hold += 1
        else:
            self.shown += 1
            self._hold = 1
        self.longest_hold = max(self.longest_hold, self._hold)
        if frame is not None:
            per_refresh = abs(view.speed) * self.period
            self.lags.append(abs(view.frame - frame.index) / per_refresh)

    def counts(self, view: View) -> bool:
        """The ride is at full speed."""
        params = self.params
        max_fps = params.spul_max(
            self.frame_count, view.tempo
        ) * params.play_fps(view.tempo)
        return view.preview is None and abs(view.speed) >= max_fps * 0.999

    @property
    def rate(self) -> float:
        """Distinct frames per second over the refreshes counted."""
        return self.shown / self.seconds if self.seconds > 0 else 0.0

    @property
    def passed(self) -> bool:
        """At least GRUND_FPS distinct frames per second over the goal."""
        return (
            self.seconds >= self.goal_seconds
            and self.rate >= self.params.grund_fps
        )

    def line(self, why_short: str) -> str:
        """The P2 report line."""
        p50, p99 = percentiles(self.lags)
        verdict = _verdict(
            self.passed, self.seconds < self.goal_seconds, why_short
        )
        return (
            f"{self.name} {verdict}: {self.rate:.1f}"
            f" distinct frames/s over {self.seconds:.1f} s {self.where}"
            f" (need {self.params.grund_fps}); lag p50 {p50:.1f} p99"
            f" {p99:.1f} refreshes, longest hold {self.longest_hold}"
            " refreshes"
        )


class _Rewinding(_AtMax):
    """P2 for the rewind at the end of the scene (Z16).

    Between its soft start and its braking: there it is at least as fast
    as SPUL_START, at both ends it passes through standstill.
    """

    name = "P2 rewind"
    where = "of rewind"
    why_short = "rewind too short to reach SPUL_START"

    def counts(self, view: View) -> bool:
        """The rewind is running at SPUL_START or faster."""
        rewind = view.rewind
        return rewind is not None and (
            view.speed <= -rewind.floor_speed * 0.999
        )


def bench(  # pylint: disable=too-many-arguments
    config: Config,
    catalog: SceneCatalog,
    display: DisplayConfig,
    p1_seconds: float,
    p2_seconds: float,
    *,
    scene_id: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> BenchResult:
    """Run the bench on scene_id, by default the longest scene.

    Raises ValueError if there is no such scene.
    """
    info = _pick(catalog.scenes(), scene_id)
    script = _Script(info.frame_count)
    player = Player(
        config,
        _OneScene(catalog, info.id),
        display,
        script,
        log_only_actions(),
        clock=clock,
        sleep=sleep,
    )
    shown = _shown(info, config.params, player.lost_frames.period, p2_seconds)
    try:
        one_x, intervals = _measure(
            player, script, (p1_seconds, p2_seconds), shown
        )
    finally:
        player.close()
    measured = [stretch for stretch in shown if stretch is not None]
    return BenchResult(
        [
            _p1_line(one_x, p1_seconds),
            *(
                stretch.line(
                    "player ended" if player.done else stretch.why_short
                )
                for stretch in measured
            ),
            _interval_line(intervals),
            _cache_line(config.cache_mb, catalog.scene(info.id), display),
        ],
        _p1_passed(one_x, p1_seconds)
        and all(stretch.passed for stretch in measured),
    )


def _shown(
    info: SceneInfo, params: Params, period: float, p2_seconds: float
) -> tuple[_AtMax, _Rewinding | None]:
    """What P2 counts: the ride at SPUL_MAX, and the rewind if the scene
    has one; a fresh live scene stays at its end (L4)."""
    at_max = _AtMax(params, info.frame_count, period, p2_seconds)
    if info.is_live and info.live_fresh:
        return at_max, None
    # The rewind between its ramps, but the refreshes those end and start
    # within; a rewind without that is not measured.
    middle = Rewind.of(info.frame_count - 1, params).middle
    goal = max(middle - 2 * period, period)
    return at_max, _Rewinding(params, info.frame_count, period, goal)


def _cache_line(
    cache_mb: int, scene: Scene | None, display: DisplayConfig
) -> str:
    """Total RAM, cache_mb and how many decoded frames of the scene fit.

    The frame is decoded as the player decodes it, for this display.
    """
    ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    head = f"RAM {ram / 2**20:.0f} MB, cache_mb {cache_mb}"
    if scene is None:
        return f"{head}; the scene is gone"
    try:
        data = scene.frame_path(0).read_bytes()
        pixels, _ = jpeg_decoder(*frame_oriented_size(display))(data)
    except (OSError, ValueError, IndexError) as error:
        return f"{head}; frame 0 not decoded: {error}"
    fit = cache_mb * 2**20 // pixels.nbytes
    return (
        f"{head}: {fit} decoded frames of {pixels.nbytes / 2**20:.1f} MB fit"
        f" in the cache, the scene has {len(scene.frames)}"
    )


def _interval_line(intervals: list[float]) -> str:
    p50, p99 = percentiles(intervals)
    return f"frame interval p50 {p50 * 1e3:.1f} ms, p99 {p99 * 1e3:.1f} ms"


def _measure(
    player: Player,
    script: _Script,
    seconds: tuple[float, float],
    shown: tuple[_AtMax, _Rewinding | None],
) -> tuple[LostFrames, list[float]]:
    """Play P1, scrub P2, then let the scene end and rewind.

    Returns P1's count and the frame intervals. P2 gives up after
    _P2_GIVE_UP times its seconds of scrubbing: a short scene turns around
    before the ride reaches SPUL_MAX.
    """
    p1_seconds, p2_seconds = seconds
    at_max, rewinding = shown
    intervals: list[float] = []
    previous = player.step()
    one_x: LostFrames | None = None
    # Start of the scrubbing, then of the way to the rewind.
    since, scrubbed = 0.0, False
    while not player.done:
        refresh = player.step()
        intervals.append(refresh.t - previous.t)
        if one_x is None:
            if player.lost_frames.seconds >= p1_seconds:
                one_x = copy.copy(player.lost_frames)
                since = refresh.t
        elif not scrubbed:
            script.scrub(refresh.view.frame)
            at_max.add(refresh, previous)
            scrubbed = (
                at_max.seconds >= p2_seconds
                or refresh.t - since >= _P2_GIVE_UP * p2_seconds
            )
            since = refresh.t if scrubbed else since
        elif rewinding is None:
            break
        else:
            script.run_out(refresh.view.frame)
            rewinding.add(refresh, previous)
            if (
                previous.view.rewind is not None and refresh.view.rewind is None
            ) or refresh.t - since >= _REWIND_GIVE_UP_S:
                break
        previous = refresh
    return one_x or copy.copy(player.lost_frames), intervals


def _pick(infos: Sequence[SceneInfo], scene_id: str | None) -> SceneInfo:
    if scene_id is None:
        if not infos:
            raise ValueError("no scene to bench")
        return max(infos, key=lambda s: s.frame_count)
    info = next((s for s in infos if s.id == scene_id), None)
    if info is None:
        raise ValueError(f"no scene {scene_id}")
    return info
