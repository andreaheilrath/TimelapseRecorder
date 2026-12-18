"""Recording clock (step 3.1): L8, L9."""

import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from zeitmaschine.recorder.recording_clock import (
    MIN_RESTART_STEP_S,
    Stamp,
    next_stamp,
)

CET = timezone(timedelta(hours=1))
START = datetime(2026, 7, 1, 12, 0, tzinfo=CET)
INTERVAL = 60.0
DAY = 86_400


def at(seconds):
    """The wall time this many seconds after START."""
    return START + timedelta(seconds=seconds)


# An hour into the scene, but elapsed lags: an earlier restart without a
# confirmed clock counted less than it took. So the wall clock since START
# (3a) and since the last frame (3b) give different results.
LAST = Stamp(3000.0, at(3600), wall_confirmed=True, gap_before=False)


def stamp(last=LAST, **now):
    """next_stamp with a plain restart one interval later as the default."""
    args = {
        "last_mono": None,
        "start_wall": None,
        "wall_now": at(3660),
        "wall_confirmed": True,
        "mono_now": 10.0,
        "interval_s": INTERVAL,
    } | now
    return next_stamp(last, **args)


@pytest.mark.parametrize("last_mono", [None, 5.0])
@pytest.mark.parametrize("confirmed", [True, False])
def test_l8_first_frame_of_scene_starts_at_zero(last_mono, confirmed):
    result = stamp(
        None, last_mono=last_mono, wall_now=at(0), wall_confirmed=confirmed
    )

    assert result == Stamp(0.0, at(0), confirmed, gap_before=False)


@pytest.mark.parametrize(
    "wall_now, confirmed",
    [
        pytest.param(at(3660), True, id="steady"),
        pytest.param(at(-30 * DAY), False, id="backwards"),
        pytest.param(at(30 * DAY), True, id="forwards"),
        pytest.param(at(3600), False, id="standing-still"),
    ],
)
def test_l8_same_run_follows_monotonic_clock_despite_wall_jumps(
    wall_now, confirmed
):
    result = stamp(
        last_mono=100.0,
        mono_now=160.0,
        wall_now=wall_now,
        wall_confirmed=confirmed,
    )

    assert result == Stamp(3060.0, wall_now, confirmed, gap_before=False)


@pytest.mark.parametrize(
    "step, gap",
    [(60.0, False), (2 * INTERVAL, False), (2 * INTERVAL + 0.001, True)],
)
def test_l8_same_run_marks_gap_over_two_intervals(step, gap):
    result = stamp(last_mono=100.0, mono_now=100.0 + step)

    assert result.gap_before is gap


COUNT_ON = LAST.elapsed_s + MIN_RESTART_STEP_S


@pytest.mark.parametrize(
    "last_confirmed, start_wall, wall_now, confirmed, elapsed",
    [
        pytest.param(False, START, at(7200), True, 7200, id="3a-start"),
        pytest.param(True, START, at(7200), True, 7200, id="3a-before-3b"),
        pytest.param(True, None, at(7200), True, 6600, id="3b-last-frame"),
        pytest.param(
            True, None, at(30 * DAY), True, 3000 + 30 * DAY - 3600, id="3b-fwd"
        ),
        pytest.param(
            True,
            START,
            at(LAST.elapsed_s + MIN_RESTART_STEP_S),
            True,
            LAST.elapsed_s + MIN_RESTART_STEP_S,
            id="3a-min-step",
        ),
        pytest.param(True, START, at(1000), True, COUNT_ON, id="3a-backwards"),
        pytest.param(True, None, at(3000), True, COUNT_ON, id="3b-backwards"),
        pytest.param(True, None, at(3600), True, COUNT_ON, id="3b-standing"),
        pytest.param(True, None, at(3600.5), True, COUNT_ON, id="3b-too-small"),
        pytest.param(True, START, at(7200), False, COUNT_ON, id="3c-forwards"),
        pytest.param(True, START, at(-DAY), False, COUNT_ON, id="3c-stale"),
        pytest.param(
            False, None, at(7200), True, COUNT_ON, id="5-first-confirmation"
        ),
    ],
)
def test_l8_restart_takes_confirmed_wall_clock_or_counts_on(
    last_confirmed, start_wall, wall_now, confirmed, elapsed
):
    last = Stamp(LAST.elapsed_s, LAST.wall, last_confirmed, gap_before=False)

    result = stamp(
        last, start_wall=start_wall, wall_now=wall_now, wall_confirmed=confirmed
    )

    assert result == Stamp(elapsed, wall_now, confirmed, gap_before=True)


BERLIN = ZoneInfo("Europe/Berlin")
OCT_24 = datetime(2026, 10, 24, 12, 0, tzinfo=BERLIN)  # CEST, +02:00
OCT_25 = datetime(2026, 10, 25, 12, 0, tzinfo=BERLIN)  # CET, +01:00, 25 h on


@pytest.mark.parametrize(
    "last, start_wall, wall_now, elapsed",
    [
        pytest.param(
            Stamp(
                3000.0,
                OCT_24.astimezone(timezone(timedelta(hours=2))),
                True,
                False,
            ),
            None,
            OCT_25.astimezone(CET),
            3000 + 25 * 3600,
            id="3b-fixed-offsets",
        ),
        pytest.param(
            Stamp(3600.0, OCT_24 + timedelta(hours=1), True, False),
            OCT_24,
            OCT_25,
            25 * 3600,
            id="3a-one-zoneinfo",
        ),
    ],
)
def test_l8_restart_measures_real_time_across_dst_change(
    last, start_wall, wall_now, elapsed
):
    result = stamp(last, start_wall=start_wall, wall_now=wall_now)

    assert result.elapsed_s == elapsed


NAIVE = datetime(2026, 7, 1, 12, 0)


@pytest.mark.parametrize(
    "last, now, name",
    [
        (LAST, {"interval_s": 0.0}, "interval_s"),
        (LAST, {"interval_s": -60.0}, "interval_s"),
        (LAST, {"interval_s": math.inf}, "interval_s"),
        (LAST, {"mono_now": math.nan}, "mono_now"),
        (LAST, {"last_mono": 11.0, "mono_now": 10.0}, "last_mono"),
        (LAST, {"last_mono": math.nan}, "last_mono"),
        (Stamp(-1.0, at(0), True, False), {}, "last.elapsed_s"),
        (Stamp(math.nan, at(0), True, False), {}, "last.elapsed_s"),
        (Stamp(None, at(0), True, False), {}, "last.elapsed_s"),
        (LAST, {"wall_now": NAIVE}, "wall_now"),
        (LAST, {"start_wall": NAIVE}, "start_wall"),
        (Stamp(0.0, NAIVE, True, False), {}, "last.wall"),
        (Stamp(0.0, None, True, False), {}, "last.wall"),
    ],
)
def test_unusable_input_raises_naming_the_argument(last, now, name):
    with pytest.raises(ValueError, match=name):
        stamp(last, **now)


clock_steps = st.lists(
    st.tuples(
        st.booleans(),  # the recorder restarted before this frame
        # Wall clock step in microseconds, any direction: a jump, or one
        # near the minimum restart step.
        st.integers(-(10**12), 10**12) | st.integers(-(2 * 10**6), 2 * 10**6),
        st.booleans(),  # clock confirmed now
        st.floats(0, 1e4),  # monotonic step
    ),
    max_size=30,
)


@given(start_confirmed=st.booleans(), steps=clock_steps)
def test_l8_l9_any_restarts_and_clocks_follow_the_rules(start_confirmed, steps):
    wall_us, mono = 0, 0.0  # the wall clock in microseconds since START
    last = stamp(
        None,
        start_wall=START if start_confirmed else None,
        wall_now=START,
        wall_confirmed=start_confirmed,
        mono_now=mono,
    )
    last_mono, last_us = mono, wall_us
    for restart, wall_step, confirmed, mono_step in steps:
        wall_us += wall_step
        wall = START + timedelta(microseconds=wall_us)
        mono += mono_step
        if restart:
            last_mono = None
        result = stamp(
            last,
            last_mono=last_mono,
            start_wall=START if start_confirmed else None,
            wall_now=wall,
            wall_confirmed=confirmed,
            mono_now=mono,
        )

        assert result.elapsed_s >= last.elapsed_s
        if not restart:
            assert result.elapsed_s == last.elapsed_s + (mono - last_mono)
        else:
            by_wall = None
            if confirmed and start_confirmed:
                by_wall = wall_us / 1e6
            elif confirmed and last.wall_confirmed:
                by_wall = last.elapsed_s + (wall_us - last_us) / 1e6
            if by_wall is None or by_wall < last.elapsed_s + MIN_RESTART_STEP_S:
                assert result.elapsed_s == last.elapsed_s + MIN_RESTART_STEP_S
            else:
                assert result.elapsed_s == pytest.approx(by_wall, abs=1e-6)
        late = not restart and mono - last_mono > 2 * INTERVAL
        assert result.gap_before == (restart or late)
        assert (result.wall, result.wall_confirmed) == (wall, confirmed)
        last, last_mono, last_us = result, mono, wall_us


MIN_RESTART_US = int(MIN_RESTART_STEP_S * 10**6)

recordings = st.lists(
    st.tuples(
        st.booleans(),  # the recorder restarted before this frame
        # Real microseconds since the frame before, beyond the least a
        # restart takes: long, or near that least step.
        st.integers(0, 10**12) | st.integers(0, 2 * 10**6),
        st.booleans(),  # network time confirms the clock
        st.integers(-(10**12), 10**12),  # how far off an unconfirmed clock is
    ),
    max_size=30,
)


@given(first_confirmed=st.booleans(), steps=recordings)
def test_l8_elapsed_never_runs_ahead_of_real_time(first_confirmed, steps):
    def wall(real_us, confirmed, off_us):
        return START + timedelta(
            microseconds=real_us + (0 if confirmed else off_us)
        )

    # The recorder takes the start from a confirmed first frame only.
    start_wall = START if first_confirmed else None
    real_us = 0
    last = stamp(
        None,
        start_wall=start_wall,
        wall_now=START,
        wall_confirmed=first_confirmed,
        mono_now=0.0,
    )
    for restart, extra_us, confirmed, off_us in steps:
        last_mono = None if restart else real_us / 1e6
        real_us += extra_us + (MIN_RESTART_US if restart else 0)
        result = stamp(
            last,
            last_mono=last_mono,
            start_wall=start_wall,
            wall_now=wall(real_us, confirmed, off_us),
            wall_confirmed=confirmed,
            mono_now=real_us / 1e6,
        )

        assert result.elapsed_s >= last.elapsed_s
        # Within a run elapsed sums float steps: allow their rounding.
        assert result.elapsed_s <= real_us / 1e6 + 1e-6
        last = result
