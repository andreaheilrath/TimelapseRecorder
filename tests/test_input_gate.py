"""Spec section 7 (E2-E5) and S3: raw key events to clean button events."""

import logging

import pytest
from hypothesis import given
from hypothesis import strategies as st

from zeitmaschine.core.events import Button, ButtonEvent, RawEvent
from zeitmaschine.core.params import Params
from zeitmaschine.inputs.input_gate import InputGate

P = Params()
K = P.klemm_timeout
PLAY = Button.PLAY
NEXT = Button.NEXT
BACK = Button.BACK
FORWARD = Button.FORWARD


def press(button, t, repeat=False):
    """A raw key-down, by default a real one."""
    return RawEvent(button, True, repeat, t)


def release(button, t):
    """A raw key-up."""
    return RawEvent(button, False, False, t)


def pressed(button, t):
    """The clean press the gate should emit."""
    return ButtonEvent(button, True, t)


def released(button, t):
    """The clean release the gate should emit."""
    return ButtonEvent(button, False, t)


# The ignore rules (E3, E4, S3) show in a plain press while the key is still
# held, as a source that does not flag repeats sends: it must not pass.


def feed_all(gate, raws):
    """Feed raws in order and collect what the gate emits."""
    return [event for raw in raws for event in gate.feed(raw)]


@pytest.mark.parametrize(
    ("raws", "expected"),
    [
        pytest.param(
            [
                press(PLAY, 0.0),
                press(PLAY, 0.5, repeat=True),
                press(PLAY, 0.53, repeat=True),
                release(PLAY, 1.0),
            ],
            [pressed(PLAY, 0.0), released(PLAY, 1.0)],
            id="os-repeats",
        ),
        pytest.param(
            [press(PLAY, 0.0), press(PLAY, 0.2), release(PLAY, 1.0)],
            [pressed(PLAY, 0.0), released(PLAY, 1.0)],
            id="press-while-down",
        ),
        pytest.param(
            [press(PLAY, 0.0), release(PLAY, 1.0), release(PLAY, 1.1)],
            [pressed(PLAY, 0.0), released(PLAY, 1.0)],
            id="release-while-up",
        ),
        pytest.param(
            [
                press(PLAY, 0.0),
                press(NEXT, 0.1),
                release(PLAY, 0.2),
                release(NEXT, 0.3),
            ],
            [
                pressed(PLAY, 0.0),
                pressed(NEXT, 0.1),
                released(PLAY, 0.2),
                released(NEXT, 0.3),
            ],
            id="buttons-independent",
        ),
    ],
)
def test_e2_only_press_and_release_edges_pass(raws, expected):
    assert feed_all(InputGate(P), raws) == expected


@pytest.mark.parametrize(
    ("raws", "tick_t", "expected"),
    [
        pytest.param([press(PLAY, 0.0)], K, [], id="at-timeout"),
        pytest.param(
            [press(PLAY, 0.0)],
            K + 0.1,
            [released(PLAY, K + 0.1)],
            id="past-timeout",
        ),
        pytest.param(
            [press(PLAY, 0.0), press(NEXT, 10.0)],
            K + 1.0,
            [released(PLAY, K + 1.0)],
            id="only-the-stuck-one",
        ),
        pytest.param(
            [press(PLAY, 0.0), release(PLAY, 1.0)], K + 1.0, [], id="let-go"
        ),
    ],
)
def test_e3_tick_releases_keys_held_longer_than_klemm_timeout(
    raws, tick_t, expected
):
    gate = InputGate(P)
    feed_all(gate, raws)

    assert gate.tick(tick_t) == expected


def test_e3_stuck_key_logs_one_warning(caplog):
    gate = InputGate(P)
    gate.feed(press(PLAY, 0.0))

    with caplog.at_level(logging.WARNING):
        gate.tick(K + 1.0)
        gate.tick(K + 2.0)

    assert len(caplog.records) == 1
    assert "PLAY" in caplog.records[0].getMessage()


def test_e3_stuck_key_ignored_until_real_release_then_works():
    gate = InputGate(P)
    gate.feed(press(PLAY, 0.0))
    gate.tick(K + 1.0)

    raws = [
        press(PLAY, K + 2.0),
        release(PLAY, K + 5.0),
        press(PLAY, K + 6.0),
    ]

    assert feed_all(gate, raws) == [pressed(PLAY, K + 6.0)]


@pytest.mark.parametrize(
    ("initially_down", "raws", "expected"),
    [
        pytest.param(
            [PLAY],
            [
                press(PLAY, 0.5),
                release(PLAY, 1.0),
                press(PLAY, 2.0),
            ],
            [pressed(PLAY, 2.0)],
            id="ignored-until-released",
        ),
        pytest.param(
            [PLAY],
            [press(NEXT, 0.0), release(NEXT, 1.0)],
            [pressed(NEXT, 0.0), released(NEXT, 1.0)],
            id="other-buttons-unaffected",
        ),
        # A source that cannot read the start state reports nothing down.
        pytest.param(
            [],
            [release(PLAY, 1.0), press(PLAY, 2.0)],
            [pressed(PLAY, 2.0)],
            id="start-state-unknown",
        ),
    ],
)
def test_e4_keys_down_at_start_are_ignored_until_released(
    initially_down, raws, expected
):
    assert feed_all(InputGate(P, initially_down), raws) == expected


@pytest.mark.parametrize(
    ("raws", "expected"),
    [
        pytest.param(
            [press(FORWARD, 0.0)], [released(FORWARD, 5.0)], id="held"
        ),
        pytest.param([], [], id="not-held"),
        pytest.param(
            [press(FORWARD, 0.0), release(FORWARD, 1.0)], [], id="let-go"
        ),
    ],
)
def test_s3_suppress_releases_the_buttons_that_are_down(raws, expected):
    gate = InputGate(P)
    feed_all(gate, raws)

    assert gate.suppress_until_release([BACK, FORWARD], 5.0) == expected


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        pytest.param(
            [press(FORWARD, 0.0)],
            [
                press(FORWARD, 1.5),
                release(FORWARD, 2.0),
                press(FORWARD, 3.0),
            ],
            [pressed(FORWARD, 3.0)],
            id="held-until-real-release",
        ),
        pytest.param(
            [], [press(BACK, 2.0)], [pressed(BACK, 2.0)], id="not-held"
        ),
    ],
)
def test_s3_suppressed_button_is_ignored_until_real_release(
    before, after, expected
):
    gate = InputGate(P)
    feed_all(gate, before)
    gate.suppress_until_release([BACK, FORWARD], 1.0)

    assert feed_all(gate, after) == expected


buttons = st.sampled_from(Button)
times = st.floats(min_value=0.0, max_value=5 * K)
raw_steps = st.builds(RawEvent, buttons, st.booleans(), st.booleans(), times)
tick_steps = st.tuples(st.just("tick"), times)
suppress_steps = st.tuples(st.just("suppress"), st.sets(buttons), times)


@given(
    st.sets(buttons),
    st.lists(st.one_of(raw_steps, tick_steps, suppress_steps)),
)
def test_e5_any_stream_alternates_press_and_release_per_button(
    initially_down, steps
):
    gate = InputGate(P, initially_down)
    output = []
    for step in steps:
        match step:
            case RawEvent():
                output += gate.feed(step)
            case ("tick", t):
                output += gate.tick(t)
            case ("suppress", suppressed, t):
                output += gate.suppress_until_release(suppressed, t)

    for button in Button:
        states = [event.pressed for event in output if event.button == button]
        assert states == [i % 2 == 0 for i in range(len(states))]
