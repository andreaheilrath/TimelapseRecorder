"""Frame loader: prefetch, stale work, cache bound, fallback, close, and
the frames of a rewind loaded ahead (Z16, P2)."""

import contextlib
import itertools
import logging
import queue
import threading
import time
from dataclasses import dataclass
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest
import simplejpeg
from hypothesis import given
from hypothesis import strategies as st

from zeitmaschine.player import frames
from zeitmaschine.player.frames import FrameLoader, jpeg_decoder
from zeitmaschine.player.transport import Direction

FWD = Direction.FORWARD
BWD = Direction.BACKWARD
# Bounded waits: they only run out when a test fails.
TIMEOUT = 5.0
FRAMES = 100
CORRUPT = b"corrupt"
# Every frame of the fake decoder: 10 x 10 x 3 bytes.
FRAME_BYTES = 300


class FakeDecoder:
    """Records the (scene, index) of each decode; frames for which block is
    true wait in decode until release is set."""

    def __init__(self, block=lambda key: False):
        self.block = block
        self.calls = []
        self.entered = queue.Queue()
        self.release = threading.Event()

    def __call__(self, data):
        if data == CORRUPT:
            raise ValueError("corrupt JPEG")
        scene, index = data.decode().split(":")
        key = (scene, int(index))
        self.calls.append(key)
        if self.block(key):
            self.entered.put(key)
            self.release.wait(TIMEOUT)
        return np.zeros((10, 10, 3), np.uint8), 1.0

    def wait_blocked(self):
        """Wait for the next decode to block; returns its (scene, index)."""
        return self.entered.get(timeout=TIMEOUT)


@pytest.fixture(name="frames_dir")
def fixture_frames_dir(tmp_path):
    """Scenes a and b with FRAMES files each, holding `scene:index`."""
    for scene in ("a", "b"):
        (tmp_path / scene).mkdir()
        for index in range(FRAMES):
            path = tmp_path / scene / f"{index}.jpg"
            path.write_bytes(f"{scene}:{index}".encode())
    return tmp_path


@pytest.fixture(name="new_loader")
def fixture_new_loader(frames_dir):
    """Loaders over frames_dir at 10 Hz with 1 s lookahead, closed after."""
    loaders = []

    def new_loader(decoder, workers=1, cache_bytes=10**6):
        loader = FrameLoader(
            lambda scene, index: frames_dir / scene / f"{index}.jpg",
            decoder,
            workers,
            cache_bytes,
            display_hz=10,
            lookahead_s=1.0,
        )
        loaders.append(loader)
        return loader

    yield new_loader
    for loader in loaders:
        loader.close()


def wait_until(predicate):
    """Poll until predicate() is true; fail after TIMEOUT."""
    deadline = time.monotonic() + TIMEOUT
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.001)


def wait_for_decodes(loader, count):
    """Wait until the loader has decoded count frames in all."""
    wait_until(lambda: loader.stats().decodes == count)


@pytest.mark.parametrize(
    ("index", "direction", "speed", "expected"),
    [
        pytest.param(50, FWD, 5, [50, 51, 52, 53, 54, 55], id="forward"),
        pytest.param(50, BWD, -5, [50, 49, 48, 47, 46, 45], id="backward"),
        # 3 frames per refresh: the stride is the power of two below.
        pytest.param(50, FWD, 30, list(range(50, 81, 2)), id="stride"),
        # Grid points are multiples of the stride, wherever the index is,
        # so the next want, a few frames on, asks for the same frames. The
        # wanted frame comes first only while the scene has none cached.
        pytest.param(50, FWD, 40, [50, *range(52, 93, 4)], id="grid"),
        pytest.param(50, BWD, 40, [50, *range(48, 7, -4)], id="grid-back"),
        pytest.param(50, BWD, 0, [50, 51, 49, 52, 48], id="paused"),
        pytest.param(97, FWD, 5, [97, 98, 99], id="scene-end"),
        pytest.param(2, BWD, 5, [2, 1, 0], id="scene-start"),
    ],
)
def test_prefetch_is_nearest_first_in_travel_direction(
    new_loader, index, direction, speed, expected
):
    decoder = FakeDecoder()
    loader = new_loader(decoder)
    loader.want("a", index, direction, speed, FRAMES)
    wait_for_decodes(loader, len(expected))
    loader.close()
    stats = loader.stats()
    assert decoder.calls == [("a", i) for i in expected]
    assert (stats.dropped, stats.errors) == (0, 0)


# The 5 requests still pending are dropped before decoding; a frame of a
# scene no longer wanted is also dropped once decoded.
@pytest.mark.parametrize(
    ("scene", "index", "dropped"),
    [
        pytest.param("b", 0, 6, id="other-scene"),
        pytest.param("a", 60, 5, id="jump"),
    ],
)
def test_stale_requests_are_dropped(new_loader, scene, index, dropped):
    decoder = FakeDecoder(block=lambda key: key == ("a", 0))
    loader = new_loader(decoder)
    loader.want("a", 0, FWD, 5, FRAMES)
    assert decoder.wait_blocked() == ("a", 0)
    loader.want(scene, index, FWD, 5, FRAMES)
    decoder.release.set()
    wait_for_decodes(loader, 7)
    assert decoder.calls == [("a", 0)] + [(scene, index + k) for k in range(6)]
    assert loader.stats().dropped == dropped
    assert (loader.get("a", 0) is None) == (scene == "b")


# Every load takes 0.125 s on the fake clock; at 50 frames/s the display
# passes 6 frames meanwhile, so the grid (stride 4) starts at 16, not 12.
@pytest.mark.parametrize(
    ("shown", "expected"),
    [
        pytest.param(2, list(range(16, 69, 4)), id="warm"),
        # With no cached frame at or before the wanted one, as on a restart
        # after the scene's end, get has nothing to fall back to.
        pytest.param(99, [10] + list(range(16, 69, 4)), id="cold"),
    ],
)
def test_slow_decodes_skip_frames_the_display_passes_meanwhile(
    new_loader, monkeypatch, shown, expected
):
    clock = itertools.count(step=0.125)
    monkeypatch.setattr(
        frames, "time", SimpleNamespace(perf_counter=lambda: next(clock))
    )
    decoder = FakeDecoder()
    loader = new_loader(decoder)
    # Paused on the scene's last frame: it and the two before are loaded.
    loader.want("a", shown, FWD, 0, shown + 1)
    wait_for_decodes(loader, 3)
    loader.get("a", shown)
    loader.want("a", 10, FWD, 50, FRAMES)
    wait_for_decodes(loader, 3 + len(expected))
    assert decoder.calls[3:] == [("a", i) for i in expected]


def test_cache_never_holds_more_than_cache_bytes(new_loader):
    loader = new_loader(FakeDecoder(), cache_bytes=3 * FRAME_BYTES + 100)
    loader.want("a", 0, FWD, 5, FRAMES)
    wait_for_decodes(loader, 6)
    stats = loader.stats()
    assert (stats.cached_frames, stats.cache_bytes) == (3, 3 * FRAME_BYTES)


def test_cache_evicts_least_recently_used_first(new_loader):
    loader = new_loader(FakeDecoder(), cache_bytes=4 * FRAME_BYTES)
    loader.want("a", 0, FWD, 2, FRAMES)
    wait_for_decodes(loader, 3)
    loader.get("a", 0)
    loader.get("a", 1)
    loader.want("a", 10, FWD, 1, FRAMES)
    wait_for_decodes(loader, 5)
    assert loader.get("a", 0).index == 0
    assert loader.get("a", 2).index == 1


@dataclass(frozen=True)
class Back:
    """A route back from frame start at speed, then forward at 5 frames/s."""

    start: int
    speed: float

    @property
    def duration(self):
        """Seconds until frame 0."""
        return self.start / self.speed

    def at(self, elapsed):
        """Position and signed speed."""
        if elapsed >= self.duration:
            return (elapsed - self.duration) * 5.0, 5.0
        return self.start - self.speed * elapsed, -self.speed


def hold(loader, route, loaded):
    """Show the frame a route starts from, as in the hold at the end of a
    scene (Z14), and wait for loaded frames of the route besides it."""
    last = route.start
    loader.want("a", last, FWD, 0, last + 1)
    wait_for_decodes(loader, 3)  # the frame and its paused neighbours
    loader.get("a", last)
    loader.want("a", last, FWD, 5, last + 1, route)
    wait_for_decodes(loader, 3 + loaded)


def test_z16_frames_of_a_route_are_loaded_in_the_order_they_are_shown(
    new_loader,
):
    decoder = FakeDecoder()
    loader = new_loader(decoder)
    # 2 frames per refresh for 2 s, then 1 s (the lookahead) forward: of
    # its frames 0 to 5, the even ones were loaded on the way back.
    back, forward = list(range(36, -1, -2)), [1, 3, 5]
    hold(loader, Back(40, 20), len(back) + len(forward))
    loader.close()
    assert decoder.calls[3:] == [("a", i) for i in back + forward]


@pytest.mark.parametrize(
    "off_grid",
    [
        pytest.param(0, id="on-the-planned-refreshes"),
        # The display's refreshes fall between those planned: it wants
        # frames 2 off the plan and is shown the planned frame before.
        pytest.param(2, id="half-a-refresh-off"),
    ],
)
def test_z16_p2_a_route_loaded_in_the_hold_shows_a_new_frame_every_refresh(
    new_loader, off_grid
):
    loader = new_loader(FakeDecoder())
    route = Back(96, 40)  # 4 frames per refresh at 10 Hz, for 2.4 s
    hold(loader, route, len(range(92, -1, -4)) + len([1, 2, 3, 5]))
    before = loader.stats()
    # Down to where the frames of the way forward again begin.
    wanted = range(92 - off_grid, 5, -4)

    shown = []
    for index in wanted:
        loader.want("a", index, BWD, 40, 97, route)
        shown.append(loader.get("a", index).index)

    stats = loader.stats()
    assert shown == [index + off_grid for index in wanted]
    assert stats.shown - before.shown == len(wanted)
    assert stats.decodes == before.decodes  # nothing was left to load
    assert stats.lag_p99 <= 0.5


# Every load takes 0.125 s on the fake clock, more than one refresh.
@pytest.mark.parametrize(
    ("index", "direction", "first"),
    [
        # In the hold nothing moves yet: the first frame back is loaded.
        pytest.param(96, FWD, 92, id="hold"),
        # At 54 on its way back the display shows 56 and is past 52
        # before a load is done.
        pytest.param(54, BWD, 48, id="on-the-way-back"),
    ],
)
def test_z16_slow_loads_skip_the_frames_of_a_route_passed_meanwhile(
    new_loader, monkeypatch, index, direction, first
):
    clock = itertools.count(step=0.125)
    monkeypatch.setattr(
        frames, "time", SimpleNamespace(perf_counter=lambda: next(clock))
    )
    decoder = FakeDecoder()
    loader = new_loader(decoder)
    loader.want("a", 96, FWD, 0, 97)
    wait_for_decodes(loader, 3)
    loader.get("a", 96)
    loader.want("a", index, direction, 40, 97, Back(96, 40))
    wait_until(lambda: len(decoder.calls) > 3)
    assert decoder.calls[3] == ("a", first)


def test_z16_a_route_longer_than_the_cache_is_loaded_as_far_as_it_fits(
    new_loader,
):
    decoder = FakeDecoder()
    loader = new_loader(decoder, cache_bytes=8 * FRAME_BYTES)
    # Next to the frame on screen 7 fit: it again, and the 6 after it.
    hold(loader, Back(96, 40), 6)
    loader.close()
    assert decoder.calls[3:] == [("a", i) for i in range(92, 71, -4)]


def test_z16_frames_loaded_ahead_outlive_those_already_shown(new_loader):
    decoder = FakeDecoder()
    loader = new_loader(decoder, cache_bytes=8 * FRAME_BYTES)
    route = Back(96, 40)
    hold(loader, route, 6)

    for index in range(92, -1, -4):
        loader.want("a", index, BWD, 40, 97, route)
        # The workers load on as shown frames make room.
        wait_until(lambda i=index: loader.get("a", i).index == i)

    loader.close()
    # Nothing was pushed out before its turn and loaded again.
    assert len(set(decoder.calls)) == len(decoder.calls)
    assert loader.stats().cached_frames == 8


def test_frame_last_returned_by_get_is_never_evicted(new_loader):
    loader = new_loader(FakeDecoder(), cache_bytes=3 * FRAME_BYTES)
    loader.want("a", 0, FWD, 1, FRAMES)
    wait_for_decodes(loader, 2)
    shown = loader.get("a", 0)
    loader.want("a", 10, FWD, 5, FRAMES)
    wait_for_decodes(loader, 8)
    assert loader.get("a", 0) is shown


def test_frame_last_returned_of_another_scene_is_not_kept(new_loader):
    loader = new_loader(FakeDecoder(), cache_bytes=FRAME_BYTES)
    loader.want("a", 0, FWD, 0, 1)
    wait_for_decodes(loader, 1)
    loader.get("a", 0)
    loader.want("b", 0, FWD, 0, 1)
    wait_for_decodes(loader, 2)
    assert loader.get("b", 0).scene_id == "b"
    assert loader.get("a", 0) is None
    assert loader.stats().errors == 0


def test_frame_too_large_for_the_cache_fails_instead_of_looping(new_loader):
    decoder = FakeDecoder()
    loader = new_loader(decoder, cache_bytes=FRAME_BYTES - 1)
    loader.want("a", 0, FWD, 1, FRAMES)
    wait_until(lambda: loader.stats().errors == 2)
    loader.want("a", 0, FWD, 1, FRAMES)
    loader.close()
    stats = loader.stats()
    assert decoder.calls == [("a", 0), ("a", 1)]
    assert (stats.cached_frames, stats.dropped) == (0, 0)


@pytest.mark.parametrize(
    ("direction", "expected"),
    [pytest.param(FWD, 49, id="forward"), pytest.param(BWD, 52, id="backward")],
)
def test_get_returns_nearest_earlier_frame_while_wanted_one_is_pending(
    new_loader, direction, expected
):
    decoder = FakeDecoder(block=lambda key: key == ("a", 50))
    loader = new_loader(decoder)
    loader.want("a", 48, FWD, 1, FRAMES)
    wait_for_decodes(loader, 2)
    loader.want("a", 52, FWD, 1, FRAMES)
    wait_for_decodes(loader, 4)
    loader.want("a", 50, direction, 1, FRAMES)
    assert decoder.wait_blocked() == ("a", 50)
    frame = loader.get("a", 50)
    decoder.release.set()
    assert (frame.scene_id, frame.index) == ("a", expected)


def test_get_never_returns_a_frame_of_another_scene(new_loader):
    loader = new_loader(FakeDecoder())
    loader.want("b", 50, FWD, 1, FRAMES)
    wait_for_decodes(loader, 2)
    assert loader.get("a", 50) is None
    assert loader.get("a", 60) is None


def test_stats_count_hits_fallbacks_and_misses(new_loader):
    loader = new_loader(FakeDecoder())
    loader.want("a", 10, FWD, 1, FRAMES)
    wait_for_decodes(loader, 2)
    loader.get("a", 5)
    loader.get("a", 10)
    loader.get("a", 12)
    stats = loader.stats()
    assert (stats.hits, stats.fallbacks, stats.misses) == (1, 1, 1)


def test_stats_count_distinct_frames_shown_and_lag_in_refreshes(new_loader):
    loader = new_loader(FakeDecoder())
    # 4 frames per refresh at 10 Hz: frames 0, 4, 8, ... are decoded.
    loader.want("a", 0, FWD, 40, FRAMES)
    wait_for_decodes(loader, 11)
    for index in (0, 0, 4, 6, 7):
        loader.get("a", index)
    stats = loader.stats()
    # Frame 4 stands in for 6 and 7: half and three quarters of a refresh.
    assert (stats.shown, stats.lag_p50, stats.lag_p99) == (2, 0.0, 0.75)


def test_forget_drops_cached_frames_and_decodes_them_anew(new_loader):
    loader = new_loader(FakeDecoder())
    loader.want("a", 0, FWD, 0, 1)
    wait_for_decodes(loader, 1)
    old = loader.get("a", 0)
    loader.forget("a")
    assert loader.get("a", 0) is None
    loader.want("a", 0, FWD, 0, 1)
    wait_for_decodes(loader, 2)
    assert loader.get("a", 0) not in (None, old)


def test_forget_drops_a_frame_decoded_meanwhile(new_loader):
    decoder = FakeDecoder(block=lambda key: key == ("a", 0))
    loader = new_loader(decoder)
    loader.want("a", 0, FWD, 0, 1)
    assert decoder.wait_blocked() == ("a", 0)
    loader.forget("a")
    decoder.release.set()
    wait_until(lambda: loader.stats().dropped == 1)
    assert loader.get("a", 0) is None


def test_redecode_decodes_anew_but_holds_the_frame_on_screen(new_loader):
    loader = new_loader(FakeDecoder())
    loader.want("a", 0, FWD, 0, 1)
    wait_for_decodes(loader, 1)
    shown = loader.get("a", 0)

    loader.redecode()

    # No black picture while the new decode runs.
    assert loader.get("a", 0) is shown
    assert loader.stats().cached_frames == 0
    loader.want("a", 0, FWD, 0, 1)
    wait_for_decodes(loader, 2)
    assert loader.get("a", 0) not in (None, shown)


def test_after_redecode_an_earlier_frame_does_not_step_back(new_loader):
    blocked = set()
    decoder = FakeDecoder(block=lambda key: key in blocked)
    loader = new_loader(decoder)
    loader.want("a", 5, FWD, 0, FRAMES)
    wait_until(lambda: loader.get("a", 5) is not None)
    shown = loader.get("a", 5)
    blocked.add(("a", 5))
    loader.redecode()

    # 4 is decoded anew while 5 still decodes.
    loader.want("a", 4, FWD, 0, FRAMES)
    wait_until(lambda: loader.stats().cached_frames > 0)
    assert loader.stats().cached_frames == 1

    assert loader.get("a", 5) is shown
    decoder.release.set()


def test_redecode_drops_a_frame_decoded_meanwhile(new_loader):
    decoder = FakeDecoder(block=lambda key: key == ("a", 0))
    loader = new_loader(decoder)
    loader.want("a", 0, FWD, 0, 1)
    assert decoder.wait_blocked() == ("a", 0)
    loader.redecode()
    decoder.release.set()
    wait_until(lambda: loader.stats().dropped == 1)
    assert loader.get("a", 0) is None


def _delete(path):
    path.unlink()


def _corrupt(path):
    path.write_bytes(CORRUPT)


@pytest.mark.parametrize("damage", [_delete, _corrupt])
def test_broken_frame_is_logged_once_counted_and_not_retried(
    new_loader, frames_dir, caplog, damage
):
    damage(frames_dir / "a" / "5.jpg")
    decoder = FakeDecoder()
    loader = new_loader(decoder)
    with caplog.at_level(logging.WARNING, logger="zeitmaschine.player.frames"):
        loader.want("a", 5, FWD, 1, FRAMES)
        wait_until(lambda: loader.stats().errors == 1)
        wait_for_decodes(loader, 1)
        loader.want("a", 5, FWD, 1, FRAMES)
        loader.close()
    stats = loader.stats()
    assert decoder.calls == [("a", 6)]
    assert (stats.errors, stats.dropped) == (1, 0)
    assert len(caplog.records) == 1


def test_failed_frame_is_tried_again_when_the_scene_length_changes(
    new_loader, frames_dir
):
    path = frames_dir / "a" / "5.jpg"
    path.unlink()
    loader = new_loader(FakeDecoder())
    loader.want("a", 5, FWD, 1, FRAMES)
    wait_until(lambda: loader.stats().errors == 1)
    path.write_bytes(b"a:5")
    loader.want("a", 5, FWD, 1, FRAMES + 1)
    wait_for_decodes(loader, 2)
    assert loader.get("a", 5).index == 5


def test_a_missing_frame_is_tried_again_after_a_while(
    new_loader, frames_dir, monkeypatch
):
    """A scene deleted and restored at once is back unchanged: its frame
    list never changed, so only the wait brings the frames back."""
    monkeypatch.setattr(frames, "MISSING_RETRY_S", 0.0)
    path = frames_dir / "a" / "5.jpg"
    data = path.read_bytes()
    path.unlink()
    (frames_dir / "a" / "6.jpg").write_bytes(CORRUPT)
    loader = new_loader(FakeDecoder())
    loader.want("a", 5, FWD, 1, FRAMES)
    wait_until(lambda: loader.stats().errors == 2)
    path.write_bytes(data)
    loader.want("a", 5, FWD, 1, FRAMES)
    wait_until(lambda: loader.get("a", 5) is not None)
    assert loader.get("a", 5).index == 5
    loader.close()
    assert loader.stats().errors == 2  # the corrupt one is not retried


def test_a_missing_frame_retried_is_counted_and_warned_once(
    frames_dir, monkeypatch, caplog
):
    monkeypatch.setattr(frames, "MISSING_RETRY_S", 0.0)
    (frames_dir / "a" / "5.jpg").unlink()
    tries = []

    def path_of(scene, index):
        if index == 5:
            tries.append(index)
        return frames_dir / scene / f"{index}.jpg"

    loader = FrameLoader(path_of, FakeDecoder(), 1, 10**6, display_hz=10)
    with caplog.at_level(logging.WARNING, logger="zeitmaschine.player.frames"):
        for count in range(1, 4):
            loader.want("a", 5, FWD, 1, FRAMES)
            wait_until(lambda n=count: len(tries) >= n)
            wait_until(lambda: loader.stats().errors >= 1)
        loader.close()
    assert loader.stats().errors == 1
    assert len(caplog.records) == 1


def test_no_decode_starts_after_close(new_loader):
    decoder = FakeDecoder(block=lambda key: key == ("a", 0))
    loader = new_loader(decoder)
    loader.want("a", 0, FWD, 5, FRAMES)
    assert decoder.wait_blocked() == ("a", 0)
    closer = threading.Thread(target=loader.close)
    closer.start()
    # close() counts the requests it discards, before it waits for workers.
    wait_until(lambda: loader.stats().dropped == 5)
    decoder.release.set()
    closer.join(TIMEOUT)
    loader.want("a", 20, FWD, 5, FRAMES)
    assert decoder.calls == [("a", 0)]


def test_want_and_get_return_while_every_worker_is_blocked_in_decode(
    new_loader,
):
    decoder = FakeDecoder(block=lambda key: True)
    loader = new_loader(decoder, workers=2)
    loader.want("a", 0, FWD, 5, FRAMES)
    decoder.wait_blocked()
    decoder.wait_blocked()

    def render_loop():
        for index in range(1, 60):
            loader.want("a", index, FWD, 5, FRAMES)
            loader.get("a", index)

    renderer = threading.Thread(target=render_loop, daemon=True)
    renderer.start()
    renderer.join(TIMEOUT)
    blocked = renderer.is_alive()
    decoder.release.set()
    assert not blocked


@pytest.mark.parametrize(
    ("display", "expected"),
    [
        pytest.param((320, 240), (320, 240), id="shrunk-to-display"),
        pytest.param((400, 300), (400, 300), id="five-eighths"),
        pytest.param((1920, 1080), (640, 480), id="smaller-than-display"),
    ],
)
def test_jpeg_decoder_shrinks_frames_larger_than_the_display(
    tmp_path, display, expected
):
    pixels = np.full((480, 640, 3), 128, np.uint8)
    path = tmp_path / "0.jpg"
    path.write_bytes(simplejpeg.encode_jpeg(pixels, colorspace="RGB"))
    loader = FrameLoader(
        lambda scene, index: path, jpeg_decoder(*display), 1, 10**7
    )
    try:
        loader.want("a", 0, FWD, 0, 1)
        wait_for_decodes(loader, 1)
        frame = loader.get("a", 0)
    finally:
        loader.close()
    width, height = expected
    assert (frame.width, frame.height) == expected
    assert frame.pixels.shape == (height, width, 3)
    assert frame.pixels.dtype == np.uint8
    assert frame.nbytes == width * height * 3


def test_jpeg_decoder_scale_is_the_n_8_libjpeg_scaled_by():
    # 33 x 17 at 3/8 decodes to 13 x 7, rounded up from 12.375 x 6.375.
    data = simplejpeg.encode_jpeg(
        np.zeros((17, 33, 3), np.uint8), colorspace="RGB"
    )

    pixels, scale = jpeg_decoder(13, 7)(data)

    assert pixels.shape[:2] == (7, 13)
    assert scale == 3 / 8


_clock = threading.local()


def _thread_clock():
    return getattr(_clock, "now", 0.0)


class TimedDecoder:
    """Decodes `scene:index`, taking delays[index % len(delays)] on the
    calling thread's fake clock. Gated, each decode first waits for a
    token: finish_one() lets one of them through."""

    def __init__(self, delays, gated=False):
        self.delays = delays
        self.gated = gated
        self.tokens = threading.Semaphore(0)
        self.waiting = queue.Queue()
        self.calls = []

    def __call__(self, data):
        scene, index = data.decode().split(":")
        if self.gated:
            self.waiting.put(index)
            # The token is used up, not borrowed: no with.
            self.tokens.acquire(  # pylint: disable=consider-using-with
                timeout=TIMEOUT
            )
            self.waiting.get_nowait()
        self.calls.append((scene, int(index)))
        _clock.now = (
            _thread_clock() + self.delays[int(index) % len(self.delays)]
        )
        return np.zeros((10, 10, 3), np.uint8), 1.0

    def finish_one(self, loader):
        """Let one waiting decode through and wait until it is stored."""
        if self.waiting.empty():
            return
        decodes = loader.stats().decodes
        self.tokens.release()
        wait_until(lambda: loader.stats().decodes > decodes)


@contextlib.contextmanager
def timed_loader(decoder, workers):
    """A 60 Hz loader on the fake clocks, with room for 20 frames."""

    def source(scene, index):
        return SimpleNamespace(read_bytes=f"{scene}:{index}".encode)

    fake_time = SimpleNamespace(perf_counter=_thread_clock)
    with mock.patch.object(frames, "time", fake_time):
        loader = FrameLoader(source, decoder, workers, 20 * FRAME_BYTES)
        try:
            yield loader
        finally:
            # No requests left, then every blocked decode may finish.
            loader.want("a", 0, FWD, 0, 0)
            decoder.tokens.release(workers)
            loader.close()


SPEEDS = st.one_of(st.sampled_from([0.0, 30.0, 2400.0]), st.floats(0, 2400))
LOAD_TIMES = st.lists(st.floats(0, 0.1), min_size=1, max_size=5)


@st.composite
def _want(draw):
    frame_count = draw(st.integers(1, 6000))
    index = draw(
        st.one_of(
            st.just(0),
            st.just(frame_count - 1),
            st.integers(0, frame_count - 1),
        )
    )
    direction = draw(st.sampled_from([FWD, BWD]))
    return ("want", frame_count, index, direction, draw(SPEEDS))


# The scene starts paused on a frame it shows; then decodes finish one at a
# time between wants, in whichever order the three workers get the tokens.
# The rule must hold for every such order.
@given(
    paused=_want(),
    load_times=LOAD_TIMES,
    steps=st.lists(st.one_of(_want(), st.just(("finish",))), max_size=40),
)
def test_get_never_returns_none_once_the_scene_has_shown_a_frame(
    paused, load_times, steps
):
    _, frame_count, start, direction, _ = paused
    decoder = TimedDecoder(load_times, gated=True)
    with timed_loader(decoder, workers=3) as loader:
        loader.want("a", start, direction, 0, frame_count)
        loaded = len(range(max(0, start - 2), min(frame_count, start + 3)))
        decoder.tokens.release(loaded)
        wait_for_decodes(loader, loaded)
        assert loader.get("a", start).index == start
        for step in steps:
            if step[0] == "finish":
                decoder.finish_one(loader)
                continue
            _, frame_count, index, direction, speed = step
            loader.want("a", index, direction, speed, frame_count)
            assert loader.get("a", index) is not None


# Bound: the display stopped on the scene's bound frame (the last going
# forward, the first going backward) gets it from the first load that
# starts after the stop, however far the latency skip reaches past it.
@given(
    frame_count=st.integers(4, 6000),
    direction=st.sampled_from([FWD, BWD]),
    speed=SPEEDS,
    load_times=LOAD_TIMES,
    data=st.data(),
)
def test_bound_frame_is_loaded_first_once_the_display_stops_on_it(
    frame_count, direction, speed, load_times, data
):
    forward = direction == FWD
    bound = frame_count - 1 if forward else 0
    # Paused short of the bound, so its frames are cached before it.
    start = data.draw(
        st.integers(0, frame_count - 4)
        if forward
        else st.integers(3, frame_count - 1)
    )
    decoder = TimedDecoder(load_times)
    with timed_loader(decoder, workers=1) as loader:
        loader.want("a", start, direction, 0, frame_count)
        loaded = len(range(max(0, start - 2), min(frame_count, start + 3)))
        wait_for_decodes(loader, loaded)
        loader.get("a", start)
        loader.want("a", bound, direction, speed, frame_count)
        wait_until(lambda: loader.stats().decodes > loaded)
        assert decoder.calls[loaded] == ("a", bound)
        assert loader.get("a", bound).index == bound


# Rule 2(a): a want on an index with no frame of its scene cached at or
# before it, in travel order, puts that index first in the request queue,
# whatever wants came before. Frames around start are cached, then the one
# worker is held on frame 0 so nothing more is cached; once it goes on,
# the next frame it takes is the head of the queue.
@given(
    start=st.integers(1000, 5000),
    load_times=LOAD_TIMES,
    wants=st.lists(_want(), max_size=20),
    direction=st.sampled_from([FWD, BWD]),
    speed=SPEEDS,
    distance=st.integers(1, 900),
)
def test_a_want_with_no_frame_cached_before_it_is_loaded_first(
    start, load_times, wants, direction, speed, distance
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    decoder = TimedDecoder(load_times, gated=True)
    with timed_loader(decoder, workers=1) as loader:
        loader.want("a", start, FWD, 0, 6000)
        decoder.tokens.release(5)
        wait_for_decodes(loader, 5)  # start - 2 to start + 2
        loader.want("a", 0, FWD, 0, 6000)
        wait_until(lambda: not decoder.waiting.empty())
        for _, frame_count, index, want_direction, want_speed in wants:
            loader.want("a", index, want_direction, want_speed, frame_count)
        if direction == FWD:
            target = start - 2 - distance
        else:
            target = start + 2 + distance

        loader.want("a", target, direction, speed, 6000)
        decoder.tokens.release(2)

        wait_until(lambda: len(decoder.calls) == 7)
        assert decoder.calls[5:] == [("a", 0), ("a", target)]
