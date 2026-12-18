"""Position and speed within one scene (spec Z1-Z13, Z16, Z17, L2, L3).

Pure logic: every call takes the current time, nothing reads a clock.
"""

import enum
import math
from dataclasses import dataclass
from typing import Self

from zeitmaschine.core.params import Params

# While riding, the position moves in steps of at most this many seconds, so
# a bound is flashed close to when it was hit, and a backward coast that
# turns forward under Play is not swallowed by the clamp at the start.
_MAX_STEP = 0.01


class Direction(enum.IntEnum):
    """Direction of a ride; the value is the sign of its speed."""

    BACKWARD = -1
    FORWARD = 1


@dataclass
class _Ride:
    direction: Direction
    # The ramp counts from the ride's first press, so rapid taps accelerate
    # like a hold (Z4, Z8).
    start_t: float
    # MIN_FAHRT counts from the latest press of the driving key (Z5, Z8),
    # also after it took over (Z6, Z11).
    press_t: float
    # Set when a tap let go of the key; the ride then runs out (Z5).
    release_t: float | None = None
    # The ride is pressing against a bound; a bump is flagged once per hit.
    pushing: bool = False


def _smoothstep(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3.0 - 2.0 * x)


def _ramp(x: float) -> float:
    """Way covered while a speed smoothsteps from 0 up to 1, until x of the
    ramp's time: the integral of _smoothstep, 0.5 for the whole ramp."""
    x = min(max(x, 0.0), 1.0)
    return x**3 * (1.0 - x / 2.0)


def _ramp_time(way: float) -> float:
    """Inverse of _ramp: the part of the ramp's time that covers way."""
    low, high = 0.0, 1.0
    # Bisection: Newton's steps go wild where the ramp is flat, at 0.
    for _ in range(50):
        middle = (low + high) / 2.0
        if _ramp(middle) < way:
            low = middle
        else:
            high = middle
    return high


@dataclass(frozen=True)
class Rewind:
    """Z16: the way from the end of a scene back to its first frame.

    It is known before it starts, so the frames it shows can be loaded
    during the hold at the end. Speeds are in frames per second: over
    ramp seconds the rewind starts from standstill up to floor_speed, for
    middle seconds it is at least that fast, and over ramp seconds it
    brakes to standstill on the first frame. Then the scene starts up to
    play_speed over ease seconds (Z17).
    """

    distance: float
    ramp: float
    middle: float
    floor_speed: float
    play_speed: float
    ease: float

    @classmethod
    def of(
        cls, position: float, params: Params, tempo: int | None = None
    ) -> Self:
        """The rewind from position: RUECKLAUF long, shorter where its
        middle would be slower than SPUL_START (Z2)."""
        play_speed = float(params.play_fps(tempo))
        floor = params.spul_start * play_speed
        # A scene too short to reach SPUL_START has shorter ramps instead
        # of a slower rewind.
        ramp = min(params.anfahren, position / floor)
        between = max(0.0, position / floor - ramp)
        room = params.ruecklauf - 2.0 * ramp
        middle = min(room, between) if room > 0.0 else between
        return cls(
            position,
            ramp,
            middle,
            floor,
            play_speed,
            params.anfahren,
        )

    @property
    def duration(self) -> float:
        """Seconds until the first frame."""
        return 2.0 * self.ramp + self.middle

    def at(self, elapsed: float) -> tuple[float, float]:
        """Position and signed speed, elapsed seconds after its start."""
        left = self.duration - elapsed
        floor, ramp = self.floor_speed, self.ramp
        if left <= 0.0:
            x = -left / self.ease
            if x < 1.0:
                way = self.ease * _ramp(x)
                return self.play_speed * way, self.play_speed * _smoothstep(x)
            return self.play_speed * (-left - self.ease / 2.0), self.play_speed
        if elapsed < ramp:
            x = elapsed / ramp
            way = floor * ramp * _ramp(x)
            return self.distance - way, -floor * _smoothstep(x)
        if left <= ramp:
            x = left / ramp
            return floor * ramp * _ramp(x), -floor * _smoothstep(x)
        # floor_speed all through the middle covers part of the distance;
        # the rest eases in and out on top of it.
        since = elapsed - ramp
        x = since / self.middle
        eased = self.distance - floor * (ramp + self.middle)
        position = (
            self.distance
            - floor * (ramp / 2.0 + since)
            - eased * _smoothstep(x)
        )
        speed = floor + eased / self.middle * 6.0 * x * (1.0 - x)
        return position, -speed


def _checked_frame_count(frame_count: int) -> int:
    if frame_count < 1:
        raise ValueError(f"frame_count must be >= 1, got {frame_count}")
    return frame_count


# pylint: disable-next=too-many-instance-attributes,too-many-public-methods
class Transport:
    """Position and speed within one scene.

    Starts at frame 0 with Play (S2), softly (Z17). Every event first
    advances to its time t, then applies. A t earlier than the last one,
    or not finite, counts as no time passing. The first call with a finite
    t only sets the clock; a press before that is ignored, having no time
    to start at.

    At 1x only every tempo-th frame is shown, at the even pace of
    GRUND_FPS: showing them all would need more decodes than the Pi
    manages, and more than a display's refreshes can show evenly. tempo:
    the scene's own, None for the default.
    """

    def __init__(
        self, frame_count: int, params: Params, tempo: int | None = None
    ) -> None:
        self._params = params
        self._tempo = tempo or params.tempo
        # The frame the shown ones are counted from while 1x plays; None
        # otherwise, and in a live scene that crawls along its end (L2).
        self._anchor: int | None = None
        self._frame_count = _checked_frame_count(frame_count)
        self._position = 0.0
        self._playing = True
        self._t: float | None = None
        # Held directions with their press times, in press order; the last
        # one drives (Z10, Z11).
        self._held: dict[Direction, float] = {}
        self._ride: _Ride | None = None
        # The running rewind and when it started (Z16).
        self._rewind: tuple[Rewind, float] | None = None
        # When 1x started from the first frame, while it is starting up
        # (Z17); set with the clock.
        self._start_t: float | None = None
        self._last_bump_t: float | None = None
        # The bound the ride last pushed against, and when it stopped (O9).
        self._pushed: Direction | None = None
        self._push_end: tuple[Direction, float] | None = None

    @property
    def position(self) -> float:
        """Frame index, with fraction, within [0, frame_count - 1]."""
        return self._position

    @property
    def frame(self) -> int:
        """Index of the frame to show."""
        frame = math.floor(self._position)
        if self._anchor is None:
            return frame
        return frame - (frame - self._anchor) % self._tempo

    @property
    def tempo(self) -> int:
        """Frames of the scene per picture shown at 1x."""
        return self._tempo

    @property
    def step(self) -> int:
        """Distance of the frames shown now: tempo at 1x, 1 otherwise."""
        return 1 if self._anchor is None else self._tempo

    @property
    def speed(self) -> float:
        """Commanded speed in frames per second; negative is backward.

        The soft start and stop of 1x (Z17) do not show in it.
        """
        if self._t is None:
            return self._base_speed()
        return self._speed_at(self._t)

    @property
    def playing(self) -> bool:
        """Base state: Play (True) or Pause (False)."""
        return self._playing

    @property
    def riding(self) -> bool:
        """A ride is in progress, including its minimum and its coast."""
        return self._ride is not None

    @property
    def rewind(self) -> Rewind | None:
        """The rewind in progress (Z16), or None."""
        return None if self._rewind is None else self._rewind[0]

    @property
    def rewind_end(self) -> float | None:
        """When the rewind in progress reaches the first frame, or None."""
        if self._rewind is None:
            return None
        rewind, start_t = self._rewind
        return start_t + rewind.duration

    @property
    def at_start(self) -> bool:
        """The position is at the first frame."""
        return self._position <= 0.0

    @property
    def at_end(self) -> bool:
        """The position is at the last frame."""
        return self._position >= self._frame_count - 1

    @property
    def last_bump_t(self) -> float | None:
        """When a ride last hit a bound (Z12), or None."""
        return self._last_bump_t

    @property
    def pushing(self) -> Direction | None:
        """The direction of a ride pushing against its bound (Z12), or None."""
        ride = self._ride
        return ride.direction if ride is not None and ride.pushing else None

    @property
    def push_end(self) -> tuple[Direction, float] | None:
        """Direction and time of the latest push that ended (O9), or None."""
        return self._push_end

    def press(self, direction: Direction, t: float) -> None:
        """A direction key went down."""
        t = self._advance(t)
        if t is None:
            return
        self._leave_play()
        self._rewind = None  # Z16: the ride starts where the rewind was
        self._start_t = None
        self._held.pop(direction, None)
        self._held[direction] = t
        ride = self._ride
        if ride is not None and ride.direction == direction:
            ride.press_t = t  # Z8
            ride.release_t = None
        else:  # Z3, Z10
            ride = self._ride = _Ride(direction, start_t=t, press_t=t)
        forward = direction == Direction.FORWARD
        at_bound = self.at_end if forward else self.at_start
        if at_bound:
            # Every press against the bound flashes, not only the first (S9).
            self._last_bump_t = t  # Z12
            ride.pushing = True
        self._note_push(t)

    def release(self, direction: Direction, t: float) -> None:
        """A direction key went up; ignored if it was not down."""
        t = self._advance(t)
        if direction not in self._held:
            return
        was_driving = direction == next(reversed(self._held))
        del self._held[direction]
        if not was_driving:
            return
        if self._held:
            # Z11: the ramp restarts, but a key held longer than MIN_FAHRT
            # still stops at once when let go (Z6).
            driving = next(reversed(self._held))
            self._ride = _Ride(driving, start_t=t, press_t=self._held[driving])
        elif t - self._ride.press_t > self._params.min_fahrt:
            self._ride = None  # Z6
        else:
            self._ride.release_t = t  # Z5: a tap runs out on its own
        self._note_push(t)

    def toggle_play(self, t: float) -> None:
        """Play/Pause went down: flip the base state, a ride goes on (Z9).

        A rewind ends where it is (Z16).
        """
        self._advance(t)
        self._leave_play()
        self._rewind = None
        self._start_t = None  # Z1: a press acts at once, without a ramp
        self._playing = not self._playing

    def start_rewind(self, t: float) -> None:
        """Z16: run back to the first frame, then on with the base state.

        Nothing happens at the first frame or before the clock is set.
        """
        t = self._advance(t)
        if t is not None and not self.at_start:
            self._leave_play()
            rewind = Rewind.of(self._position, self._params, self._tempo)
            self._rewind = (rewind, t)

    def update(self, t: float) -> None:
        """Advance to time t."""
        self._advance(t)

    def set_frame_count(self, frame_count: int) -> None:
        """Change the scene length; the position stays unless cut off (L2)."""
        self._frame_count = _checked_frame_count(frame_count)
        self._position = min(self._position, frame_count - 1.0)

    def set_tempo(self, tempo: int | None) -> None:
        """Change how fast 1x is, from the picture shown; None for the
        default."""
        tempo = tempo or self._params.tempo
        if tempo != self._tempo:
            self._leave_play()
            self._tempo = tempo

    def _leave_play(self) -> None:
        """1x ends on the picture it shows, so a press never steps on."""
        if self._anchor is not None:
            self._position -= math.floor(self._position) - self.frame
            self._anchor = None

    def _play_fps(self) -> int:
        return self._params.play_fps(self._tempo)

    def _advance(self, t: float) -> float | None:
        """Move to time t; return the time an event at t applies at.

        None while the clock is not set.
        """
        if not math.isfinite(t):
            return self._t
        if self._t is None:
            self._t = self._start_t = t
        while t > self._t:
            end = t
            if self._rewind is not None:
                self._step_rewind(min(end, self.rewind_end))
            elif self._ride is not None:
                end = min(end, self._t + _MAX_STEP, self._next_change())
                self._step(end)
            elif self._playing:
                self._step_play(end)
            else:
                self._t = end
        return self._t

    def time_to_end(self) -> float:
        """Seconds of 1x until the last frame, with its soft stop (Z17)."""
        ease = self._params.anfahren
        full = self._play_fps() * ease
        left = self._frame_count - 1.0 - self._position
        started = self._started()
        if left <= 0.0:
            return 0.0
        if started is not None:
            meet = self._meet(started, left)
            if meet < 1.0:
                return (2.0 * meet - started) * ease
            # The rest of the start, then as from full speed.
            left -= full * (0.5 - _ramp(started))
            return (1.0 - started) * ease + self._time_from_1x(left)
        return self._time_from_1x(left)

    def _time_from_1x(self, left: float) -> float:
        ease = self._params.anfahren
        full = self._play_fps() * ease
        if left <= full / 2.0:
            return _ramp_time(left / full) * ease
        return (left - full / 2.0) / self._play_fps() + ease

    def _started(self) -> float | None:
        """How far the soft start is, 0..1 of its time; None once over."""
        if self._start_t is None:
            return None
        started = (self._t - self._start_t) / self._params.anfahren
        return started if started < 1.0 else None

    def _meet(self, started: float, left: float) -> float:
        """Where the soft start meets the soft stop, in parts of its time;
        1 if it reaches 1x first.

        The stop brakes as the start speeds up, so they meet where the way
        left is the way the start has covered.
        """
        full = self._play_fps() * self._params.anfahren
        half = (left / full + _ramp(started)) / 2.0
        return max(started, _ramp_time(half)) if half < 0.5 else 1.0

    def _step_play(self, end: float) -> None:
        """1x up to end or to where its shape changes (Z17).

        Its start from the first frame and its stop on the last one are
        smoothstep ramps of the speed, stepped in closed form: the result
        does not depend on how often update() is called.
        """
        ease = self._params.anfahren
        full = self._play_fps() * ease
        last = self._frame_count - 1.0
        left = last - self._position
        started = self._started()
        if self._anchor is None and (started is not None or left > full / 2.0):
            self._anchor = math.floor(self._position)
        if started is not None:
            meet = self._meet(started, left)
            change = self._start_t + meet * ease
            now = min((min(end, change) - self._start_t) / ease, meet)
            way = full * (_ramp(now) - _ramp(started))
            self._position = min(last, self._position + way)
            if end >= change:
                self._start_t = None
            self._t = max(self._t, min(end, change))
        elif left <= full / 2.0:
            # The way left tells how far the stop is: new frames of a live
            # scene (L2) only move it back up its ramp.
            stop = _ramp_time(left / full) - (end - self._t) / ease
            self._position = last - full * _ramp(stop)
            self._t = end
        else:
            brake = self._t + (left - full / 2.0) / self._play_fps()
            if end < brake:
                self._position += self._play_fps() * (end - self._t)
            else:
                self._position = last - full / 2.0
            self._t = min(end, brake)
        if self.at_end:
            # The last frame shows, whether the steps meet it or not.
            self._anchor = None

    def _step_rewind(self, end: float) -> None:
        rewind, start_t = self._rewind
        # Rounding must not leave it a hair before the first frame.
        done = end >= self.rewind_end
        position = 0.0 if done else rewind.at(end - start_t)[0]
        # Never forward: a scene cut short meanwhile stays cut (L2).
        self._position = max(0.0, min(position, self._position))
        self._t = end
        if done:
            self._rewind = None
            self._start_t = end  # Z17

    def _step(self, end: float) -> None:
        start = self._t
        # Between two phase changes the speed is a cubic polynomial in t,
        # which Simpson's rule integrates exactly. So the result does not
        # depend on how often update() is called.
        speeds = (
            self._speed_at(start)
            + 4.0 * self._speed_at((start + end) / 2.0)
            + self._speed_at(end)
        )
        target = self._position + (end - start) * speeds / 6.0
        self._position = min(max(target, 0.0), self._frame_count - 1.0)
        self._t = end
        ride = self._ride
        if ride is None:
            return
        pushing = self._position != target
        if pushing and not ride.pushing:
            self._last_bump_t = end  # Z12
        ride.pushing = pushing
        if ride.release_t is not None and end >= self._coast_end(ride):
            self._ride = None  # Z7
        self._note_push(end)

    def _note_push(self, t: float) -> None:
        """Remember when a push against a bound stopped (O9)."""
        pushing = self.pushing
        if self._pushed is not None and pushing != self._pushed:
            self._push_end = (self._pushed, t)
        self._pushed = pushing

    def _next_change(self) -> float:
        """Next time after now at which the speed curve changes shape."""
        ride = self._ride
        changes = (
            ride.start_t + self._params.rampe,
            self._coast_start(ride),
            self._coast_end(ride),
        )
        return min((c for c in changes if c > self._t), default=math.inf)

    def _speed_at(self, t: float) -> float:
        if self._rewind is not None:
            rewind, start_t = self._rewind
            return rewind.at(t - start_t)[1]
        base = self._base_speed()
        ride = self._ride
        if ride is None:
            return base
        if ride.release_t is None:
            return self._ride_speed(ride, t)
        # Z4 accelerates only while the key is held.
        top = self._ride_speed(ride, ride.release_t)
        coast_start = self._coast_start(ride)
        if t <= coast_start:
            return top
        # Z5: brake softly from the ride speed to the base speed.
        braking = _smoothstep((t - coast_start) / self._params.ausrollen)
        return top + (base - top) * braking

    def _ride_speed(self, ride: _Ride, t: float) -> float:
        """Z3, Z4: SPUL_START at the press, softly up to SPUL_MAX."""
        params = self._params
        top = params.spul_max(self._frame_count, self._tempo)
        ramp = _smoothstep((t - ride.start_t) / params.rampe)
        multiple = params.spul_start + (top - params.spul_start) * ramp
        return ride.direction * self._play_fps() * multiple

    def _base_speed(self) -> float:
        return float(self._play_fps()) if self._playing else 0.0

    def _coast_start(self, ride: _Ride) -> float:
        return ride.press_t + self._params.min_fahrt

    def _coast_end(self, ride: _Ride) -> float:
        return self._coast_start(ride) + self._params.ausrollen
