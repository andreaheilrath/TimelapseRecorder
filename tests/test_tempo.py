"""1x at more than one frame per picture (Z1), and a scene's own tempo."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from zeitmaschine.core.params import Params
from zeitmaschine.player.frames import FrameLoader
from zeitmaschine.player.timing import LostFrames, Refresh
from zeitmaschine.player.transport import Direction, Transport
from zeitmaschine.player.view import View

P = Params()
HZ = 60
FRAMES = 3000


def shown(transport, seconds, start=0.0):
    """The frames shown at each refresh over seconds from start."""
    frames = []
    for n in range(int(seconds * HZ) + 1):
        transport.update(start + n / HZ)
        frames.append(transport.frame)
    return frames


def test_z1_1x_runs_at_the_speed_a_ride_used_to_start_with():
    transport = Transport(FRAMES, P)
    transport.update(0.0)
    transport.update(10.0)

    # 90 frames a second, less what the soft start costs (Z17).
    assert transport.speed == 90.0
    assert transport.position == pytest.approx(90 * (10 - P.anfahren / 2))


def test_z1_1x_shows_every_third_frame_for_two_refreshes_each():
    transport = Transport(FRAMES, P)
    shown(transport, 1.0)

    frames = shown(transport, 2.0, start=1.0)

    assert {frame % 3 for frame in frames} == {0}
    steps = [b - a for a, b in zip(frames, frames[1:])]
    assert set(steps) == {0, 3}
    assert sum(steps) == pytest.approx(180, abs=3)


def test_z3_a_ride_starts_at_twice_1x():
    transport = Transport(FRAMES, P)
    transport.update(5.0)
    transport.press(Direction.FORWARD, 6.0)

    assert transport.speed == 180.0


@pytest.mark.parametrize("tempo", [1, 2, 6])
def test_a_scene_plays_at_its_own_tempo(tempo):
    transport = Transport(FRAMES, P, tempo)
    transport.update(0.0)

    assert transport.speed == 30 * tempo
    assert transport.time_to_end() == pytest.approx(
        (FRAMES - 1) / (30 * tempo) + P.anfahren
    )


def test_a_tempo_changed_while_playing_goes_on_from_the_picture_shown():
    transport = Transport(FRAMES, P)
    transport.update(0.0)
    transport.update(5.0)
    before = transport.frame

    transport.set_tempo(6)

    assert transport.frame == before
    assert transport.speed == 180.0


@pytest.mark.parametrize("frame_count", [1, 2, 3, 50, 1000, 1001, 1002])
def test_z17_1x_ends_on_the_last_frame(frame_count):
    transport = Transport(frame_count, P)
    transport.update(0.0)
    transport.update(transport.time_to_end() + 0.001)

    assert transport.at_end
    assert transport.frame == frame_count - 1


def test_l2_a_new_frame_at_the_end_never_steps_back():
    transport = Transport(1001, P)
    transport.update(0.0)
    t = transport.time_to_end() + 1.0
    transport.update(t)
    frames = [transport.frame]
    for count in (1002, 1003, 1004):
        transport.set_frame_count(count)
        frames += shown(transport, 1.0, start=t)
        t += 1.0

    assert frames == sorted(frames)
    assert frames[-1] == 1003


# A press or a tempo change must not move the picture by itself, and 1x
# only ever goes forward.
@given(
    frame_count=st.integers(1, 3000),
    tempo=st.integers(1, 10),
    steps=st.lists(
        st.tuples(
            st.sampled_from(["update", "toggle", "forward", "back", "tempo"]),
            st.floats(0.0, 0.7),
        ),
        max_size=25,
    ),
)
def test_presses_keep_the_picture_and_1x_never_steps_back(
    frame_count, tempo, steps
):
    transport = Transport(frame_count, P, tempo)
    transport.update(0.0)
    t = 0.0
    for action, dt in steps:
        before = transport.frame
        riding = transport.riding
        t += dt
        transport.update(t)
        if not riding:
            assert transport.frame >= before
        before = transport.frame
        match action:
            case "toggle":
                transport.toggle_play(t)
            case "forward" | "back":
                way = Direction.FORWARD
                if action == "back":
                    way = Direction.BACKWARD
                transport.press(way, t)
                assert transport.frame == before
                transport.release(way, t)
            case "tempo":
                transport.set_tempo(tempo % 10 + 1)
        assert transport.frame == before
        assert 0 <= transport.frame < frame_count


def test_p1_every_third_frame_is_no_lost_frame():
    lost = LostFrames(P.grund_fps, 1 / HZ)
    frames = [0, 0, 3, 3, 6, 6, 12, 12, 13]
    for n, frame in enumerate(frames):
        step = 1 if frame == 13 else 3
        view = View("a", frame, speed=90.0, tempo=3, step=step)
        lost.add(Refresh(n / HZ, view, _Frame(frame), end=13))

    # Only the picture between 6 and 12.
    assert (lost.skipped, lost.wrong) == (1, 0)


class _Frame:  # pylint: disable=too-few-public-methods
    def __init__(self, index):
        self.index = index


def test_the_loader_loads_only_the_frames_1x_shows():
    loader = FrameLoader(None, None, workers=0, cache_bytes=1)
    try:
        loader.want("a", 7, 1, 90.0, 1000, step=3)
        # pylint: disable-next=protected-access
        wanted = [index for _, index in loader._pending]
    finally:
        loader.close()

    assert wanted == list(range(7, 7 + 3 * 16, 3))
