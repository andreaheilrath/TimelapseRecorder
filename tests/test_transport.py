"""Spec section 4 (Z1-Z13, Z16, Z17) and L2/L3: position and speed in one
scene."""

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from zeitmaschine.core.params import Params
from zeitmaschine.player.transport import Direction, Transport

# 1x shows every frame here: the rules are the same at any tempo
# (test_tempo.py has the others).
P = Params(tempo=1, spul_start=3.0)
FPS = P.grund_fps
START = P.spul_start * FPS
EASE = P.anfahren
# Frames covered while 1x starts up, or while it stops (Z17).
EASE_WAY = FPS * EASE / 2
# 4800 frames take 160 s at 1x; SPUL_MAX plays them in 8 s at 20x.
FRAMES = 4800
MID = 2400
TAP = 0.1
HOLD = 1.0
SETTLE = P.min_fahrt + P.ausrollen
FWD = Direction.FORWARD
BWD = Direction.BACKWARD


def started(playing=True, frame=MID, frame_count=FRAMES):
    """A transport at frame, reached by playing at 1x, and the time.

    The soft start costs half of ANFAHREN (Z17); frame is the first one, or
    past the start and the last one or before the soft stop.
    """
    transport = Transport(frame_count, P)
    transport.update(0.0)
    t = frame / FPS + EASE / 2 if frame else 0.0
    if frame == frame_count - 1:
        t = transport.time_to_end()
    transport.update(t)
    assert transport.position == pytest.approx(frame)
    if not playing:
        transport.toggle_play(t)
    return transport, t


def base(playing):
    """Speed of the base state in frames per second (Z7)."""
    return FPS if playing else 0.0


def test_s2_new_transport_starts_at_frame_0_with_play():
    transport = Transport(FRAMES, P)

    assert (transport.position, transport.frame) == (0.0, 0)
    assert transport.playing
    assert transport.speed == FPS
    assert not transport.riding


@pytest.mark.parametrize(
    ("toggles", "playing", "moved_in_1_s"),
    [(0, True, FPS), (1, False, 0.0), (2, True, FPS)],
)
def test_z1_play_pause_acts_on_press(toggles, playing, moved_in_1_s):
    transport, t = started()
    for _ in range(toggles):
        transport.toggle_play(t)

    transport.update(t + 1.0)

    assert transport.playing is playing
    assert transport.position == pytest.approx(MID + moved_in_1_s)


@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize("direction", list(Direction))
def test_z3_press_starts_at_spul_start_without_delay(playing, direction):
    transport, t = started(playing)

    transport.press(direction, t)

    assert transport.riding
    assert transport.speed == direction * START


@pytest.mark.parametrize(
    ("held_for", "multiple"),
    [
        (0.0, P.spul_start),
        (P.rampe / 2, (P.spul_start + 20.0) / 2),
        (P.rampe, 20.0),
        (2 * P.rampe, 20.0),
    ],
)
def test_z4_holding_ramps_up_to_spul_max_within_rampe(held_for, multiple):
    transport, t = started()
    transport.press(FWD, t)

    transport.update(t + held_for)

    assert transport.speed == pytest.approx(multiple * FPS)


def test_z4_ramp_starts_and_ends_softly():
    transport, t = started()
    transport.press(FWD, t)
    speeds = []
    for tenth in range(11):
        transport.update(t + P.rampe * tenth / 10)
        speeds.append(transport.speed)
    gains = [b - a for a, b in zip(speeds, speeds[1:])]

    assert all(gain > 0 for gain in gains)
    assert gains[0] < gains[5] and gains[-1] < gains[5]


@pytest.mark.parametrize(
    ("frame_count", "multiple"),
    [
        # 100 frames take 3.3 s at 1x: 8 s would be slower than SPUL_START.
        (100, P.spul_start),
        (FRAMES, 20.0),
        (24_000, 100.0),
    ],
)
def test_z4_spul_max_plays_whole_scene_in_8_s_at_least_spul_start(
    frame_count, multiple
):
    transport = Transport(frame_count, P)
    transport.update(0.0)
    transport.press(FWD, 0.0)

    transport.update(2 * P.rampe)

    assert transport.speed == pytest.approx(multiple * FPS)


@pytest.mark.parametrize("released_after", [0.0, TAP, P.min_fahrt - 0.01])
def test_z5_tap_moves_at_least_min_fahrt(released_after):
    transport, t = started(playing=False)
    transport.press(FWD, t)
    transport.release(FWD, t + released_after)

    transport.update(t + P.min_fahrt)

    assert transport.riding
    assert transport.position - MID >= START * P.min_fahrt


@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize("direction", list(Direction))
def test_z5_tap_brakes_smoothly_over_ausrollen(playing, direction):
    transport, t = started(playing)
    transport.press(direction, t)
    transport.release(direction, t + TAP)
    transport.update(t + P.min_fahrt)
    ride_speed = transport.speed
    gaps = []
    for tenth in range(1, 11):
        transport.update(t + P.min_fahrt + P.ausrollen * tenth / 10)
        gaps.append(abs(transport.speed - base(playing)))

    assert gaps[0] < abs(ride_speed - base(playing))
    assert all(b < a for a, b in zip(gaps, gaps[1:]))
    assert transport.speed == base(playing)
    assert not transport.riding


@pytest.mark.parametrize(
    ("updates_per_s", "playing", "direction", "frame"),
    [
        (rate, playing, direction, frame)
        for rate in (60, 1000)
        for playing in (True, False)
        for direction in Direction
        # Near the start a backward coast under Play turns forward.
        for frame in (MID, 10)
    ],
)
def test_z5_tap_lands_the_same_with_one_or_many_updates(
    updates_per_s, playing, direction, frame
):
    landings = []
    for steps in (1, updates_per_s * 2):
        transport, t = started(playing, frame)
        transport.press(direction, t)
        transport.release(direction, t + TAP)
        for step in range(1, steps + 1):
            transport.update(t + TAP + 2.0 * step / steps)
        landings.append(transport.position)

    assert landings[0] == pytest.approx(landings[1], abs=1.0)


@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize("direction", list(Direction))
def test_z6_release_after_min_fahrt_stops_at_once(playing, direction):
    transport, t = started(playing)
    transport.press(direction, t)
    transport.release(direction, t + HOLD)
    stopped_at = transport.position

    transport.update(t + HOLD + 1.0)

    assert not transport.riding
    assert transport.position == pytest.approx(stopped_at + base(playing))


# One row per line of the overview table under Z9. Presses are (down, up)
# offsets in seconds.
RAPID_TAPS = [(0.0, TAP), (0.3, 0.3 + TAP), (0.6, 0.6 + TAP)]


@pytest.mark.parametrize(
    ("playing", "direction", "presses"),
    [
        pytest.param(True, FWD, [(0.0, TAP)], id="play-forward-tap"),
        pytest.param(True, BWD, [(0.0, TAP)], id="play-back-tap"),
        pytest.param(True, FWD, [(0.0, HOLD)], id="play-forward-hold"),
        pytest.param(True, BWD, [(0.0, HOLD)], id="play-back-hold"),
        pytest.param(False, FWD, [(0.0, TAP)], id="pause-forward-tap"),
        pytest.param(False, BWD, [(0.0, TAP)], id="pause-back-tap"),
        pytest.param(False, FWD, [(0.0, HOLD)], id="pause-forward-hold"),
        pytest.param(False, BWD, [(0.0, HOLD)], id="pause-back-hold"),
        pytest.param(True, FWD, RAPID_TAPS, id="play-rapid-taps"),
        pytest.param(False, BWD, RAPID_TAPS, id="pause-rapid-taps"),
    ],
)
def test_z5_to_z8_overview_table(playing, direction, presses):
    transport, t = started(playing)
    for n, (down, up) in enumerate(presses):
        if n:
            transport.update(t + down)
            assert transport.riding, "taps join into one ride (Z8)"
        transport.press(direction, t + down)
        transport.release(direction, t + up)
    last_down, last_up = presses[-1]
    if last_up - last_down > P.min_fahrt:
        assert transport.speed == base(playing), "held: base at once (Z6)"

    transport.update(t + last_up + SETTLE)
    jump = direction * (transport.position - MID)
    after_ride = transport.position

    # A visible jump of at least half a second of video, also backward
    # under Play ("nochmal sehen").
    assert jump >= FPS / 2
    assert not transport.riding
    transport.update(t + last_up + SETTLE + 1.0)
    assert transport.position == pytest.approx(
        after_ride + base(playing)
    ), "then the base state (Z7)"


@pytest.mark.parametrize("interval", [0.2, P.min_fahrt + P.ausrollen / 2])
def test_z8_rapid_taps_accelerate_like_a_hold(interval):
    held, t = started()
    held.press(FWD, t)
    tapped, _ = started()

    for n in range(8):
        down = t + n * interval
        tapped.press(FWD, down)
        held.update(down)
        assert tapped.speed == pytest.approx(held.speed)
        tapped.release(FWD, down + 0.05)


def test_z8_press_during_ausrollen_resumes_without_speed_dip():
    transport, t = started()
    transport.press(FWD, t)
    transport.release(FWD, t + TAP)
    transport.update(t + P.min_fahrt)
    before_ausrollen = transport.speed

    transport.press(FWD, t + P.min_fahrt + P.ausrollen / 2)

    assert transport.speed >= before_ausrollen


def test_z8_min_fahrt_counts_from_latest_press():
    transport, t = started()
    transport.press(FWD, t)
    transport.release(FWD, t + TAP)
    transport.press(FWD, t + 0.3)
    transport.release(FWD, t + 0.3 + TAP)

    transport.update(t + 0.3 + P.min_fahrt)
    assert transport.speed > FPS * P.spul_start
    transport.update(t + 0.3 + P.min_fahrt + P.ausrollen)
    assert not transport.riding


@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize("released_after", [TAP, HOLD])
def test_z9_toggle_during_ride_changes_only_base_state(playing, released_after):
    transport, t = started(playing)
    transport.press(FWD, t)
    transport.update(t + TAP / 2)
    ride_speed = transport.speed

    transport.toggle_play(t + TAP / 2)

    assert transport.playing is not playing
    assert transport.riding
    assert transport.speed == ride_speed
    transport.release(FWD, t + released_after)
    transport.update(t + released_after + SETTLE)
    assert transport.speed == base(not playing)


@pytest.mark.parametrize("first", list(Direction))
@pytest.mark.parametrize("first_released", [False, True])
def test_z10_last_pressed_direction_wins(first, first_released):
    transport, t = started()
    transport.press(first, t)
    if first_released:
        transport.release(first, t + TAP)  # still coasting (Z5)

    transport.press(Direction(-first), t + 0.3)

    assert transport.speed == -first * START


def test_z10_releasing_the_earlier_key_changes_nothing():
    transport, t = started()
    transport.press(BWD, t)
    transport.press(FWD, t + HOLD)
    transport.update(t + 2 * HOLD)
    speed = transport.speed

    transport.release(BWD, t + 2 * HOLD)

    assert transport.speed == speed


@pytest.mark.parametrize("first", list(Direction))
@pytest.mark.parametrize("second_held_for", [TAP, HOLD])
def test_z11_other_held_key_takes_over_at_spul_start(first, second_held_for):
    transport, t = started()
    transport.press(first, t)
    transport.press(Direction(-first), t + HOLD)

    transport.release(Direction(-first), t + HOLD + second_held_for)

    assert transport.riding
    assert transport.speed == first * START


@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize(
    ("first", "second", "second_up", "first_up"),
    [
        # Both held past MIN_FAHRT, let go 50 ms apart.
        pytest.param(FWD, BWD, 2 * HOLD, 2 * HOLD + 0.05, id="long-holds"),
        # ◀◀ held, ▶▶ tapped, ◀◀ let go within MIN_FAHRT of the takeover.
        pytest.param(BWD, FWD, 0.2, 0.5, id="tap-over-hold"),
    ],
)
def test_z11_z6_key_held_past_min_fahrt_stops_at_once_after_takeover(
    playing, first, second, second_up, first_up
):
    transport, t = started(playing)
    transport.press(first, t)
    transport.press(second, t + 0.1)
    transport.release(second, t + second_up)

    transport.release(first, t + first_up)

    assert not transport.riding
    assert transport.speed == base(playing)


@pytest.mark.parametrize(
    ("direction", "frame", "bound"),
    [
        pytest.param(BWD, 30, 0.0, id="start"),
        pytest.param(FWD, FRAMES - 30, FRAMES - 1.0, id="end"),
    ],
)
def test_z12_ride_stops_at_bound_and_flags_the_bump(direction, frame, bound):
    transport, t = started(playing=False, frame=frame)
    transport.press(direction, t)

    transport.update(t + HOLD)

    assert transport.position == bound
    assert transport.at_start is (bound == 0.0)
    assert transport.at_end is (bound > 0.0)
    assert t < transport.last_bump_t <= t + HOLD


def test_z12_every_press_against_the_bound_bumps():
    transport, t = started(playing=False, frame=0)

    for n in range(6):
        down = t + 0.3 * n
        transport.press(BWD, down)
        assert transport.last_bump_t == down
        transport.release(BWD, down + TAP)


def test_z12_bump_is_flagged_once_per_hit():
    transport, t = started(playing=False, frame=30)
    transport.press(BWD, t)
    transport.update(t + HOLD)
    first_bump = transport.last_bump_t

    for n in range(1, 60):
        transport.update(t + HOLD + n / 60)

    assert transport.last_bump_t == first_bump


def test_o9_pushing_names_the_bound_while_the_ride_presses_on_it():
    transport, t = started(playing=False, frame=30)
    transport.press(BWD, t)
    assert transport.pushing is None  # still on the way

    transport.update(t + HOLD)
    assert transport.pushing is BWD
    assert transport.push_end is None

    transport.release(BWD, t + 2 * HOLD)
    assert transport.pushing is None
    assert transport.push_end == (BWD, t + 2 * HOLD)


def test_o9_a_tap_pushes_until_its_ride_has_run_out():
    transport, t = started(playing=False, frame=0)
    transport.press(BWD, t)
    transport.release(BWD, t + TAP)
    assert transport.pushing is BWD  # Z5: the tap's ride runs on

    transport.update(t + 2 * SETTLE)
    assert transport.pushing is None
    assert transport.push_end[0] is BWD
    assert t + TAP < transport.push_end[1] <= t + 2 * SETTLE


def test_o9_turning_away_from_the_bound_ends_the_push():
    transport, t = started(playing=False, frame=FRAMES - 1)
    transport.press(FWD, t)
    transport.press(BWD, t + HOLD)  # Z10: the newer key drives

    assert transport.pushing is None
    assert transport.push_end == (FWD, t + HOLD)


def test_z12_playback_at_1x_reaching_the_end_is_no_bump():
    transport, t = started(frame=FRAMES - 30)

    transport.update(t + 2.0)

    assert transport.at_end
    assert transport.frame == FRAMES - 1
    assert transport.last_bump_t is None


@pytest.mark.parametrize("playing", [True, False])
def test_z13_ride_ending_at_start_continues_in_base_state(playing):
    transport, t = started(playing, frame=30)
    transport.press(BWD, t)
    transport.release(BWD, t + HOLD)
    assert transport.at_start

    transport.update(t + HOLD + 1.0)

    assert transport.position == pytest.approx(base(playing))


def at_end(frame_count=FRAMES):
    """A transport that played to its last frame, and the time."""
    return started(frame=frame_count - 1, frame_count=frame_count)


@pytest.mark.parametrize(
    ("frame_count", "duration"),
    [
        pytest.param(FRAMES, P.ruecklauf, id="ruecklauf"),
        # 90 frames back: 45 in the two ramps, 45 in 0.5 s at SPUL_START.
        pytest.param(91, 2 * EASE + 0.5, id="short-scene-at-spul-start"),
        # 9 frames back do not reach SPUL_START in ANFAHREN: the ramps
        # are as short as it takes to reach it once, in the middle.
        pytest.param(10, 2 * 9 / START, id="scene-shorter-than-the-ramps"),
    ],
)
def test_z16_z17_rewind_reaches_the_first_frame_then_starts_up_softly(
    frame_count, duration
):
    transport, t = at_end(frame_count)
    transport.start_rewind(t)

    transport.update(t + duration - 0.01)
    before = (transport.rewind is not None, transport.position > 0.0)
    transport.update(t + duration)
    arrived = (transport.rewind, transport.position)
    transport.update(t + duration + EASE)
    fresh = Transport(frame_count, P)
    fresh.update(0.0)
    fresh.update(EASE)

    assert before == (True, True)
    assert arrived == (None, 0.0)
    # On as a scene starts.
    assert 0.0 < transport.position == pytest.approx(fresh.position)


@pytest.mark.parametrize("frame_count", [FRAMES, 600, 91, 10])
def test_z16_rewind_starts_and_stops_softly_and_holds_spul_start_between(
    frame_count,
):
    transport, t = at_end(frame_count)
    transport.start_rewind(t)
    rewind = transport.rewind
    times = [rewind.duration * n / 100 for n in range(100)]
    speeds = []
    for elapsed in times:
        transport.update(t + elapsed)
        speeds.append(-transport.speed)

    assert speeds[0] == 0.0
    assert speeds[1] < START / 10
    # Fastest in the middle, and down again as it went up.
    assert max(speeds) == pytest.approx(speeds[50])
    assert speeds[1:] == pytest.approx(speeds[:0:-1])
    between = [
        speed
        for elapsed, speed in zip(times, speeds)
        if rewind.ramp <= elapsed <= rewind.duration - rewind.ramp
    ]
    assert min(between) >= START * (1 - 1e-9)


def test_z16_rewind_does_not_depend_on_the_update_rate():
    coarse, t = at_end()
    fine, _ = at_end()
    coarse.start_rewind(t)
    fine.start_rewind(t)

    for n in range(1, 101):
        fine.update(t + n / 100)
    coarse.update(t + 1.0)

    assert fine.position == pytest.approx(coarse.position)
    assert 0.0 < coarse.position < FRAMES - 1 - START


# Z17: soft start and soft stop of 1x


@pytest.mark.parametrize(
    ("elapsed", "position"),
    [
        (0.0, 0.0),
        # Half the time, a good sixth of the way: it starts from standstill.
        (EASE / 2, EASE_WAY * 0.1875),
        (EASE, EASE_WAY),
        (EASE + 1.0, EASE_WAY + FPS),
    ],
)
def test_z17_1x_starts_softly_from_the_first_frame(elapsed, position):
    transport = Transport(FRAMES, P)
    transport.update(0.0)

    transport.update(elapsed)

    assert transport.position == pytest.approx(position)


@pytest.mark.parametrize(
    ("before_the_end", "left"),
    [
        (EASE + 1.0, EASE_WAY + FPS),
        (EASE, EASE_WAY),
        (EASE / 2, EASE_WAY * 0.1875),
        (0.0, 0.0),
        (-1.0, 0.0),
    ],
)
def test_z17_1x_stops_softly_on_the_last_frame(before_the_end, left):
    transport, t = started(frame=FRAMES - 100)
    end = t + transport.time_to_end()

    transport.update(end - before_the_end)

    assert FRAMES - 1 - transport.position == pytest.approx(left, abs=1e-9)
    assert transport.at_end is (before_the_end <= 0.0)


@pytest.mark.parametrize("frame_count", [2, 5, 10, 16, 17, 40])
def test_z17_in_a_short_scene_the_start_runs_into_the_stop(frame_count):
    transport = Transport(frame_count, P)
    transport.update(0.0)
    whole = transport.time_to_end()
    positions = []
    for n in range(101):
        transport.update(whole * n / 100)
        positions.append(transport.position)

    last = frame_count - 1
    assert positions[-1] == last
    assert positions == sorted(positions)
    # It brakes as it sped up.
    assert positions == pytest.approx([last - p for p in positions[::-1]])
    assert whole <= last / FPS + EASE + 1e-9


def test_z17_does_not_depend_on_the_update_rate():
    coarse = Transport(40, P)
    fine = Transport(40, P)
    coarse.update(0.0)
    fine.update(0.0)
    whole = coarse.time_to_end()
    seen = []
    for step in (0.3, 0.6, 0.9, 1.0):
        for n in range(1, 8):
            fine.update(whole * (step - 0.3 + 0.3 * n / 7))
        coarse.update(whole * step)
        seen.append((fine.position, coarse.position))

    assert [a for a, _ in seen] == pytest.approx([b for _, b in seen])
    assert coarse.at_end and fine.at_end


def test_z17_z1_play_after_a_pause_runs_at_1x_at_once():
    transport = Transport(FRAMES, P)
    transport.update(0.0)
    transport.toggle_play(EASE / 2)  # paused while starting up
    position = transport.position

    transport.toggle_play(1.0)
    transport.update(1.1)

    assert transport.position == pytest.approx(position + FPS / 10)


def test_z17_l2_a_new_frame_at_the_end_is_reached_softly():
    transport, t = at_end(100)
    transport.set_frame_count(101)
    arrive = transport.time_to_end()

    transport.update(t + arrive / 2)
    halfway = transport.position
    transport.update(t + arrive)

    assert 0.0 < arrive < EASE / 2
    assert 99.5 < halfway < 100.0  # slower as it stops than as it left
    assert transport.position == 100.0


def test_z16_a_scene_of_one_frame_has_no_rewind():
    transport, t = at_end(1)

    transport.start_rewind(t)

    assert transport.rewind is None


@pytest.mark.parametrize(
    ("press", "playing", "speed"),
    [
        pytest.param(Transport.toggle_play, False, 0.0, id="play-pause"),
        pytest.param(
            lambda transport, t: transport.press(BWD, t),
            True,
            -START,
            id="back",
        ),
        pytest.param(
            lambda transport, t: transport.press(FWD, t), True, START, id="fwd"
        ),
    ],
)
def test_z16_a_press_ends_the_rewind_where_it_is(press, playing, speed):
    transport, t = at_end()
    transport.start_rewind(t)
    transport.update(t + 1.0)
    position = transport.position

    press(transport, t + 1.0)

    assert (transport.rewind, transport.position) == (None, position)
    assert (transport.playing, transport.speed) == (playing, speed)


@pytest.mark.parametrize(
    ("frame_count", "position"),
    [(FRAMES + 1, MID), (10 * FRAMES, MID), (MID - 99, MID - 100)],
)
def test_l2_frame_count_change_keeps_position_within_bounds(
    frame_count, position
):
    transport, _ = started()

    transport.set_frame_count(frame_count)

    assert transport.position == position


def test_l3_forward_to_the_bound_reaches_the_newest_frame():
    transport, t = started(playing=False, frame=FRAMES - 1)
    transport.set_frame_count(FRAMES + 100)
    transport.press(FWD, t)

    transport.update(t + HOLD)

    assert transport.position == FRAMES + 99
    assert transport.at_end
    assert transport.last_bump_t is not None


@pytest.mark.parametrize("frame_count", [0, -1])
def test_s10_scene_without_frames_is_rejected(frame_count):
    with pytest.raises(ValueError, match="frame_count"):
        Transport(frame_count, P)
    with pytest.raises(ValueError, match="frame_count"):
        Transport(1, P).set_frame_count(frame_count)


STEPS = st.lists(
    st.tuples(
        st.sampled_from(
            ["press", "release", "toggle", "update", "grow", "rewind"]
        ),
        st.sampled_from(list(Direction)),
        # Seconds since the previous step; negative means a late timestamp.
        st.floats(-0.2, 1.0),
        # Frames added by "grow".
        st.integers(1, 500),
    ),
    max_size=40,
)


# Above 720 frames SPUL_MAX exceeds SPUL_START, so the ramp really ramps.
@given(frame_count=st.integers(1, 100) | st.integers(1, 20_000), steps=STEPS)
def test_e5_random_input_stays_in_bounds_and_returns_to_base_state(
    frame_count, steps
):
    transport = Transport(frame_count, P)
    t = latest = 0.0
    toggles = 0
    for action, direction, dt, added in steps:
        t += dt
        latest = max(latest, t)
        match action:
            case "press":
                transport.press(direction, t)
            case "release":
                transport.release(direction, t)
            case "toggle":
                transport.toggle_play(t)
                toggles += 1
            case "update":
                transport.update(t)
            case "grow":
                frame_count += added
                transport.set_frame_count(frame_count)
            case "rewind":
                transport.start_rewind(t)
        # Also fails for NaN.
        assert 0.0 <= transport.position <= frame_count - 1
        assert not math.isnan(transport.speed)
    for direction in Direction:
        transport.release(direction, latest)

    transport.update(latest + P.ruecklauf + P.min_fahrt + P.ausrollen)

    assert not transport.riding
    assert transport.rewind is None
    assert transport.playing is (toggles % 2 == 0)
    assert transport.speed == base(transport.playing)


@pytest.mark.parametrize("bad", [math.inf, -math.inf, math.nan])
@pytest.mark.parametrize("clock_set", [False, True])
@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize("riding", [False, True])
def test_e5_non_finite_time_counts_as_no_time_passing(
    bad, clock_set, playing, riding
):
    transport = Transport(FRAMES, P)
    # Events at the last known time; with no clock yet a press is ignored.
    reference = Transport(FRAMES, P)
    reference.update(0.0)
    if clock_set:
        transport.update(0.0)
    if not playing:
        transport.toggle_play(bad)
        reference.toggle_play(0.0)
    if riding:
        transport.press(FWD, bad)
        if clock_set:
            reference.press(FWD, 0.0)

    transport.update(bad)
    transport.update(0.0)
    transport.update(1.0)
    reference.update(1.0)

    assert transport.position == reference.position
