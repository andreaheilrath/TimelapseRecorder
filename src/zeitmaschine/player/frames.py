"""Frame loader: JPEG frames decoded in worker threads, ahead of the display.

The render loop only calls want() and get(). Both do bookkeeping under a
short lock and never wait for a file read or a decode (P1, P2); simplejpeg
releases the GIL, so the workers decode in parallel.
"""

import bisect
import logging
import math
import threading
import time
from collections import Counter, OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic as _monotonic
from typing import Protocol

import numpy as np
import simplejpeg

logger = logging.getLogger(__name__)

# Kept ready each way around a paused frame, for a tap in either direction.
_PAUSED_NEIGHBOURS = 2
# Decode times and lags are kept for the last this many.
_SAMPLES = 500
_JOIN_TIMEOUT_S = 2.0
# A frame whose file was missing is tried again after this long.
MISSING_RETRY_S = 5.0

_Key = tuple[str, int]
# Returns the RGB pixels and their scale (see Frame).
Decoder = Callable[[bytes], tuple[np.ndarray, float]]


class Route(Protocol):  # pylint: disable=too-few-public-methods
    """A way back through a scene that is known in advance: the rewind
    (Z16).

    Comparable, so the loader plans a route once.
    """

    duration: float

    def at(self, elapsed: float) -> tuple[float, float]:
        """Position and signed speed, elapsed seconds after its start;
        past duration, how playback goes on."""


@dataclass(frozen=True, eq=False)
class Frame:
    """A decoded frame; pixels is an H x W x 3 RGB uint8 array.

    scale: decoded pixels per recorded pixel, for what is given in
    recorded pixels (the crop). Compared by identity, since numpy arrays
    have no single truth value.
    """

    scene_id: str
    index: int
    width: int
    height: int
    pixels: np.ndarray
    nbytes: int
    scale: float = 1.0


@dataclass(frozen=True)
class LoaderStats:  # pylint: disable=too-many-instance-attributes
    """Counters since the start, and the cache as it is now.

    The counters only grow; for a rate, take the difference of two
    snapshots. hits: get returned the wanted frame; fallbacks: another
    one; misses: None. shown: get returned another frame than the call
    before, so shown per second is the distinct frames on screen (P2).
    dropped: requests discarded before decoding, and decodes discarded
    because their scene is no longer wanted or was forgotten.

    Fallbacks and dropped are no measure of P1 or P2: at high speed most
    gets are fallbacks by design, since the index is mostly off the
    decoded grid, and dropped mostly counts pending requests that a later
    want planned anew. shown and the lags are the measures.

    Decode times are those of the whole load, read plus decode of one
    frame but not the wait in the queue, for the last 500 loads; lags are
    those of the last 500 get calls that returned a frame; both are 0
    before the first. A lag is the distance from the wanted to the
    returned frame, divided by the frames the display advances per
    refresh but by at least 1: in refreshes from display_hz frames per
    second up, in frames below.
    """

    hits: int
    fallbacks: int
    misses: int
    shown: int
    errors: int
    dropped: int
    decodes: int
    cache_bytes: int
    cached_frames: int
    decode_p50_s: float
    decode_p99_s: float
    lag_p50: float
    lag_p99: float


class JpegDecoder:  # pylint: disable=too-few-public-methods
    """Decode to RGB, shrinking frames larger than size, (width, height).

    libjpeg-turbo scales by n/8 inside the DCT, which is faster than a full
    decode. It picks the smallest size still covering size, so a frame
    never ends up smaller than the display needs. size is in the frame's
    own orientation; set it anew when the screen or frames turn, decodes
    from then on use it. Returns the pixels and the scale, decoded pixels
    per recorded pixel.
    """

    def __init__(self, max_width: int, max_height: int) -> None:
        # One tuple, replaced whole: worker threads read it.
        self.size = (max_width, max_height)

    def __call__(self, data: bytes) -> tuple[np.ndarray, float]:
        max_width, max_height = self.size
        recorded_width = simplejpeg.decode_jpeg_header(data)[1]
        pixels = simplejpeg.decode_jpeg(
            data, colorspace="RGB", min_width=max_width, min_height=max_height
        )
        # libjpeg rounds the decoded size up, so the plain ratio lies a bit
        # above the n/8 it scaled by.
        return pixels, round(8 * pixels.shape[1] / recorded_width) / 8


def jpeg_decoder(max_width: int, max_height: int) -> JpegDecoder:
    """A JpegDecoder for frames covering max_width x max_height."""
    return JpegDecoder(max_width, max_height)


class FrameLoader:  # pylint: disable=too-many-instance-attributes
    """Decodes frames in worker threads into a cache bounded by bytes.

    path_of(scene_id, index) and decode(data) run in the worker threads;
    decode returns the RGB pixel array and its scale (see Frame). Peak
    memory is cache_bytes plus up to one frame per worker being decoded.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        path_of: Callable[[str, int], Path],
        decode: Decoder,
        workers: int,
        cache_bytes: int,
        *,
        display_hz: float = 60.0,
        lookahead_s: float = 0.5,
    ) -> None:
        self._path_of = path_of
        self._decode = decode
        self._cache_limit = cache_bytes
        self._display_hz = display_hz
        self._lookahead_s = lookahead_s
        self._cond = threading.Condition()
        # Least recently used first.
        self._cache: OrderedDict[_Key, Frame] = OrderedDict()
        self._cache_bytes = 0
        # The frame get returned last stays while its scene is wanted, so
        # the display never jumps back.
        self._last: Frame | None = None
        self._pending: deque[_Key] = deque()
        self._in_flight: set[_Key] = set()
        # In flight when their scene was forgotten: not to be stored.
        self._forgotten: set[_Key] = set()
        # Failed frames and when to try each again: never, until the
        # scene's frames change, or after MISSING_RETRY_S for a missing
        # file, as a scene deleted and restored at once is back unchanged.
        self._failed: dict[_Key, float] = {}
        self._frame_counts: dict[str, int] = {}
        self._scene: str | None = None
        self._backward = False
        self._per_refresh = 1.0
        # The route planned last, its scene length and its frames in order.
        self._planned: tuple[Route, int] | None = None
        self._plan: list[int] = []
        self._closed = False
        self._counts: Counter[str] = Counter()
        self._load_times: deque[float] = deque(maxlen=_SAMPLES)
        # The same samples kept sorted, so the workers update the median
        # want needs every refresh without sorting under the lock.
        self._sorted_load_times: list[float] = []
        self._load_p50 = 0.0
        self._lags: deque[float] = deque(maxlen=_SAMPLES)
        self._threads = [
            threading.Thread(
                target=self._work, name=f"frame-loader-{n}", daemon=True
            )
            for n in range(workers)
        ]
        for thread in self._threads:
            thread.start()

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments,too-many-locals
    def want(
        self,
        scene_id: str,
        index: int,
        direction: int,
        speed: float,
        frame_count: int,
        route: Route | None = None,
        step: int = 1,
    ) -> None:
        """Schedule a frame and the frames the display will show next.

        direction: Direction or a plain +1/-1; it also sets what "earlier"
        means for get. speed: frames per second, only its size counts; 0 is
        paused. frame_count: frames in the scene; when it changes, frames
        that failed are tried again (a live scene grows). route: the way the
        picture will take from index, or is on once direction is backward;
        its frames are loaded as far ahead as the cache holds them, in
        place of those speed would ask for. step: distance of the frames
        the display shows, counted from index; 1 for every frame.
        """
        backward = direction < 0
        with self._cond:
            if self._closed:
                return
            if self._frame_counts.get(scene_id) != frame_count:
                self._frame_counts[scene_id] = frame_count
                self._failed = {
                    k: t for k, t in self._failed.items() if k[0] != scene_id
                }
            self._scene = scene_id
            self._backward = backward
            self._per_refresh = max(1.0, abs(speed) / self._display_hz)
            cold = self._at_or_before(scene_id, index) is None
            shown, late = self._last, 0
            if route is None or shown is None or shown.scene_id != scene_id:
                window = self._window(
                    index,
                    -step if backward else step,
                    speed,
                    frame_count,
                    cold,
                )
            else:
                window = self._ahead(route, index, frame_count)
                # More than fit next to the frame on screen would push
                # out the first of them, and be loaded again and again.
                del window[self._cache_limit // shown.nbytes - 1 :]
                if backward:
                    # On its way the display passes a frame per refresh:
                    # a load started now on the frame it shows, or on
                    # those it passes meanwhile, would finish too late.
                    late = 1 + int(self._load_p50 * self._display_hz)
            keys = [(scene_id, i) for i in window]
            # Least recently used are now the frames not asked for: frames
            # loaded seconds ahead must outlive those already shown.
            for key in reversed(keys):
                if key in self._cache:
                    self._cache.move_to_end(key)
            wanted = self._to_load(keys[late:])
            self._counts["dropped"] += len(set(self._pending) - set(wanted))
            self._pending = deque(wanted)
            self._cond.notify(len(wanted))

    def _to_load(self, keys: list[_Key]) -> list[_Key]:
        """Of keys, those neither cached, in flight nor failed for now."""
        now = _monotonic()
        return [
            key
            for key in keys
            if key not in self._cache
            and key not in self._in_flight
            and self._failed.get(key, -math.inf) <= now
        ]

    def get(self, scene_id: str, index: int) -> Frame | None:
        """The wanted frame, else the nearest earlier one in travel order.

        Else the frame get returned last, if it is of this scene: holding
        the picture beats a black one. None only before the scene has
        shown a frame.
        """
        with self._cond:
            frame = self._at_or_before(scene_id, index)
            last = self._last
            if last is not None and last.scene_id == scene_id:
                # Normally cached and pinned; after redecode() it is not,
                # and an older frame decoded first must not step back.
                sign = -1 if self._backward else 1
                if frame is None or (
                    0
                    <= (index - last.index) * sign
                    < (index - frame.index) * sign
                ):
                    frame = last
            if frame is None:
                self._counts["misses"] += 1
                return None
            self._counts["hits" if frame.index == index else "fallbacks"] += 1
            if frame is not last:
                self._counts["shown"] += 1
                self._last = frame
            if (scene_id, frame.index) in self._cache:
                self._cache.move_to_end((scene_id, frame.index))
            self._lags.append(abs(index - frame.index) / self._per_refresh)
            return frame

    def forget(self, scene_id: str) -> None:
        """Drop a scene's frames, requests and failures.

        For a frame list that was replaced rather than extended: an index
        may now name another file.
        """
        with self._cond:
            for key in [key for key in self._cache if key[0] == scene_id]:
                self._cache_bytes -= self._cache.pop(key).nbytes
            pending = deque(key for key in self._pending if key[0] != scene_id)
            self._counts["dropped"] += len(self._pending) - len(pending)
            self._pending = pending
            self._forgotten |= {k for k in self._in_flight if k[0] == scene_id}
            self._failed = {
                k: t for k, t in self._failed.items() if k[0] != scene_id
            }
            if self._last is not None and self._last.scene_id == scene_id:
                self._last = None

    def redecode(self) -> None:
        """Drop every frame and request, for frames decoded anew at
        another size; the frame shown last stays until a new one
        replaces it, so turning the screen shows no black picture."""
        with self._cond:
            self._cache.clear()
            self._cache_bytes = 0
            self._counts["dropped"] += len(self._pending)
            self._pending = deque()
            self._forgotten |= self._in_flight
            self._failed = {}

    def stats(self) -> LoaderStats:
        """A snapshot of the counters and the cache."""
        with self._cond:
            counts = self._counts.copy()
            times = self._sorted_load_times.copy()
            lags = sorted(self._lags)
            cache_bytes, cached_frames = self._cache_bytes, len(self._cache)
        return LoaderStats(
            hits=counts["hits"],
            fallbacks=counts["fallbacks"],
            misses=counts["misses"],
            shown=counts["shown"],
            errors=counts["errors"],
            dropped=counts["dropped"],
            decodes=counts["decodes"],
            cache_bytes=cache_bytes,
            cached_frames=cached_frames,
            decode_p50_s=_percentile(times, 0.5),
            decode_p99_s=_percentile(times, 0.99),
            lag_p50=_percentile(lags, 0.5),
            lag_p99=_percentile(lags, 0.99),
        )

    def close(self) -> None:
        """Stop the workers; a decode already running still finishes."""
        with self._cond:
            self._closed = True
            self._counts["dropped"] += len(self._pending)
            self._pending.clear()
            self._cond.notify_all()
        for thread in self._threads:
            thread.join(_JOIN_TIMEOUT_S)

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments,too-many-locals
    def _window(
        self, index: int, step: int, speed: float, frame_count: int, cold: bool
    ) -> list[int]:
        """Indices to have ready, in the order to decode them.

        step: its sign is the direction, its size the distance of the
        frames shown.
        cold: get has no frame of this scene to fall back to, so the
        wanted frame comes first, however late it will be.
        """
        speed = abs(speed)
        if speed == 0:
            indices = [index]
            for n in range(1, _PAUSED_NEIGHBOURS + 1):
                indices += [index + n, index - n]
        else:
            step, every = (1 if step > 0 else -1), abs(step)
            # Counted from index, as the display's steps are; without
            # steps on a grid that stays put while the speed changes.
            origin = index if every > 1 else 0
            stride = every if every > 1 else self._stride(speed)
            # Frames the display passes during one load: a load started on
            # them now would only finish once they are gone.
            passed = int(speed * self._load_p50)
            ahead = index + step * passed
            blocks = math.ceil(step * (ahead - origin) / stride)
            first = origin + step * blocks * stride
            count = math.ceil(speed * self._lookahead_s / stride)
            indices = [first + k * stride * step for k in range(count + 1)]
            if cold and first != index:
                indices.insert(0, index)
            # The display stops on the bound frame, and in a live scene it
            # is the newest picture; off the grid, it would never be loaded.
            bound = frame_count - 1 if step > 0 else 0
            if step * (indices[-1] - bound) > 0 and bound not in indices:
                indices.append(bound)
        return [i for i in indices if 0 <= i < frame_count]

    def _stride(self, speed: float) -> int:
        """Distance of the frames decoded at speed, a power of two.

        The display shows about one frame per refresh, so at high speed
        only the multiples of the stride are decoded. As powers of two the
        grid stays put over a range of speeds and its points stay on the
        grid when the stride halves or doubles, so frames decoded while
        the speed ramps stay useful.
        """
        per_refresh = int(abs(speed) / self._display_hz)
        return 1 << max(0, per_refresh.bit_length() - 1)

    def _ahead(self, route: Route, index: int, frame_count: int) -> list[int]:
        """The frames of route from the one the display shows at index.

        One per refresh, on the grid of the speed there, in the order the
        display shows them; where the route is over, the frames of the
        first lookahead of playing on.
        """
        if self._planned != (route, frame_count):
            self._planned = (route, frame_count)
            refreshes = (route.duration + self._lookahead_s) * self._display_hz
            plan = []
            for n in range(math.ceil(refreshes) + 1):
                position, speed = route.at(n / self._display_hz)
                stride = self._stride(speed)
                # Rounded against the travel: get shows the frame before.
                step = stride if speed > 0 else -stride
                plan.append(int(position) // step * step)
            self._plan = [i for i in plan if 0 <= i < frame_count]
        plan = self._plan
        # A route runs backward first; what follows the first frame at or
        # past index may be frames it showed, on the way forward again.
        # Off the grid, get shows the frame before that one.
        reached = next((n for n, i in enumerate(plan) if i <= index), len(plan))
        return list(dict.fromkeys(plan[max(0, reached - 1) :]))

    def _at_or_before(self, scene_id: str, index: int) -> Frame | None:
        """The cached frame at index, else the nearest earlier one."""
        frame = self._cache.get((scene_id, index))
        if frame is not None:
            return frame
        sign = -1 if self._backward else 1
        earlier = [
            frame
            for (scene, i), frame in self._cache.items()
            if scene == scene_id and (index - i) * sign > 0
        ]
        return min(
            earlier, key=lambda f: (index - f.index) * sign, default=None
        )

    def _work(self) -> None:
        while (key := self._take()) is not None:
            frame, elapsed, problem = None, 0.0, None
            try:
                frame, elapsed = self._load(key)
            # Whatever goes wrong with one frame must not stop a worker.
            except Exception as error:  # pylint: disable=broad-exception-caught
                problem = error
            with self._cond:
                self._in_flight.discard(key)
                forgotten = key in self._forgotten
                self._forgotten.discard(key)
                again = self._failed.pop(key, None) is not None
                if frame is not None:
                    self._counts["decodes"] += 1
                    self._add_load_time(elapsed)
                    if forgotten or key[0] != self._scene:
                        # Storing it would only evict wanted frames.
                        self._counts["dropped"] += 1
                    else:
                        problem = self._store(frame)
                if problem is not None and not forgotten:
                    # Not tried again until the scene's frames change; a
                    # missing file after MISSING_RETRY_S. Counted and
                    # logged once, not on every retry.
                    if not again:
                        self._counts["errors"] += 1
                    self._failed[key] = (
                        _monotonic() + MISSING_RETRY_S
                        if isinstance(problem, FileNotFoundError)
                        else math.inf
                    )
            if problem is not None:
                logger.log(
                    logging.DEBUG if again else logging.WARNING,
                    "frame %d of %s not loaded: %s",
                    key[1],
                    key[0],
                    problem,
                )

    def _add_load_time(self, elapsed: float) -> None:
        times, ordered = self._load_times, self._sorted_load_times
        if len(times) == times.maxlen:
            del ordered[bisect.bisect_left(ordered, times[0])]
        times.append(elapsed)
        bisect.insort(ordered, elapsed)
        self._load_p50 = _percentile(ordered, 0.5)

    def _take(self) -> _Key | None:
        """The next request to load, or None once closed."""
        with self._cond:
            while not self._pending and not self._closed:
                self._cond.wait()
            if self._closed:
                return None
            key = self._pending.popleft()
            self._in_flight.add(key)
            return key

    def _load(self, key: _Key) -> tuple[Frame, float]:
        """Read and decode a frame; returns it with the time both took."""
        start = time.perf_counter()
        data = self._path_of(*key).read_bytes()
        pixels, scale = self._decode(data)
        elapsed = time.perf_counter() - start
        height, width = pixels.shape[:2]
        frame = Frame(*key, width, height, pixels, pixels.nbytes, scale)
        return frame, elapsed

    def _store(self, frame: Frame) -> str | None:
        """Cache a frame, evicting the least recently used; None if done."""
        last, pinned = self._last, None
        # After a scene switch the old scene's frame is no longer on screen.
        if last is not None and last.scene_id == self._scene:
            pinned = (last.scene_id, last.index)
        shown = self._cache.get(pinned)
        if frame.nbytes > self._cache_limit - (shown.nbytes if shown else 0):
            # Retrying would decode it again and again; cache_bytes must
            # hold at least two frames.
            return f"{frame.nbytes} bytes do not fit in the cache"
        for old in list(self._cache):
            if self._cache_bytes + frame.nbytes <= self._cache_limit:
                break
            if old != pinned:
                self._cache_bytes -= self._cache.pop(old).nbytes
        self._cache[(frame.scene_id, frame.index)] = frame
        self._cache_bytes += frame.nbytes
        return None


def _percentile(ordered: list[float], q: float) -> float:
    if not ordered:
        return 0.0
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]
