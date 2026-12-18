"""Back from the desktop with |◀ and ▶| held (step 4.3): E3, E4, E7."""

from pathlib import Path

import pytest

from zeitmaschine.core.config import Config
from zeitmaschine.core.events import Button, RawEvent
from zeitmaschine.core.params import Params
from zeitmaschine.pi import watcher
from zeitmaschine.pi.watcher import NO_EVDEV_EXIT, POLL_S, watch_desktop

UNIT = Path(__file__).parents[1] / "deploy/zeitmaschine-watcher.service"

P = Params()
HOLD = P.service_halten
PREV, NEXT, PLAY = Button.PREV, Button.NEXT, Button.PLAY
# Long enough for every case to end, shorter than KLEMM_TIMEOUT after
# the first press (E3).
UNTIL = 18.0


class FakeSource:
    """The gpio-keys buttons: edges at scripted times."""

    def __init__(self, edges, initially=()):
        self.edges = sorted(edges, key=lambda edge: edge[0])
        self.initially = set(initially)
        self.closed = False

    def initially_down(self):
        """Held as the watcher starts (E4)."""
        return set(self.initially)

    def poll(self, now):
        """The edges up to now, each once."""
        due = [edge for edge in self.edges if edge[0] <= now]
        self.edges = self.edges[len(due) :]
        return [RawEvent(button, down, False, t) for t, button, down in due]

    def close(self):
        """The watcher released the buttons."""
        self.closed = True


class _Stop(Exception):
    """The fake time ran out."""


def watch(edges, initially=(), results=(True,)):
    """Run the watcher on fake time; the times it switched, and the source.

    switch returns results in turn.
    """
    now = [0.0]
    switched = []
    answers = iter(results)
    source = FakeSource(edges, initially)

    def switch():
        switched.append(now[0])
        return next(answers)

    def sleep(seconds):
        now[0] += seconds
        if now[0] > UNTIL:
            raise _Stop

    try:
        watch_desktop(
            P, source, switch=switch, clock=lambda: now[0], sleep=sleep
        )
    except _Stop:
        pass
    return switched, source


def both(t):
    """|◀ and ▶| pressed at t."""
    return [(t, PREV, True), (t, NEXT, True)]


@pytest.mark.parametrize(
    "edges, initially, at",
    [
        pytest.param(both(1.0), (), [1.0 + HOLD], id="e7-held"),
        pytest.param(
            both(1.0) + [(1.0 + HOLD - 0.1, NEXT, False)],
            (),
            [],
            id="e7-let-go-too-early",
        ),
        pytest.param([(1.0, PREV, True)], (), [], id="e7-only-one"),
        pytest.param(
            [(1.0, PREV, True), (1.0, PLAY, True)], (), [], id="e7-other-pair"
        ),
        pytest.param(
            [(1.0, NEXT, True), (3.0, PREV, True)],
            (),
            [3.0 + HOLD],
            id="e7-from-the-second-press",
        ),
        pytest.param(
            both(1.0) + [(2.0, PREV, False), (4.0, PREV, True)],
            (),
            [4.0 + HOLD],
            id="e7-again-after-a-let-go",
        ),
        pytest.param(both(1.0), (PREV, NEXT), [], id="e4-held-at-start"),
        pytest.param(
            [(1.0, PREV, False), (1.0, NEXT, False)] + both(2.0),
            (PREV, NEXT),
            [2.0 + HOLD],
            id="e4-counts-after-a-let-go",
        ),
    ],
)
def test_e7_prev_and_next_held_service_halten_return_to_the_player(
    edges, initially, at
):
    switched, source = watch(edges, initially)

    assert switched == pytest.approx(at, abs=1.5 * POLL_S)
    assert source.closed


def test_e7_a_failed_switch_is_retried_only_after_a_new_hold():
    let_go = [(7.0, PREV, False), (7.0, NEXT, False)]
    edges = both(1.0) + let_go + both(8.0)

    switched, source = watch(edges, results=(False, True))

    assert switched == pytest.approx([1.0 + HOLD, 8.0 + HOLD], abs=1.5 * POLL_S)
    assert source.closed


def test_without_evdev_the_watcher_exits_with_a_status_its_unit_keeps(
    tmp_path, monkeypatch
):
    def no_evdev(_names):
        raise ImportError("No module named 'evdev'")

    monkeypatch.setattr(watcher, "evdev_codes", no_evdev)

    status = watcher.run(Config(tmp_path))

    assert status == NO_EVDEV_EXIT
    assert f"\nRestartPreventExitStatus={status}\n" in UNIT.read_text()
