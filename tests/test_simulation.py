"""Hours of random use against the director (S10, A2, A3, L2, L7, Z16)."""

import dataclasses

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from zeitmaschine.core.events import Button, RawEvent
from zeitmaschine.core.params import Params
from zeitmaschine.core.scenes.catalog import FrameTime, SceneInfo
from zeitmaschine.inputs.input_gate import InputGate
from zeitmaschine.player.director import PREVIEW_FADE, Director

# 1x shows every frame here: the rules are the same at any tempo
# (test_tempo.py has the others).
P = Params(tempo=1, spul_start=3.0)
# Time between two updates; coarser than the app's frame loop, as the
# director fires its timers at their own times whatever the cadence.
STEP = 2.0
MAX_FRAMES = 600

pytestmark = pytest.mark.slow


class GrowingCatalog:
    """In-memory catalog whose scenes appear, vanish and grow."""

    def __init__(self, frame_counts, live):
        self.scene_list = []
        self._next_id = 0
        for i, frames in enumerate(frame_counts):
            self.add(frames, live=live and i == 0)

    def scenes(self):
        """The current scene list, live scene first."""
        return self.scene_list

    def frame_time(self, _scene_id, index):
        """Every frame a minute after the one before."""
        return FrameTime(index // 1440 + 1, index * 60.0, None, False)

    def add(self, frames, live=False):
        """Append a scene."""
        self._next_id += 1
        self.scene_list.append(
            SceneInfo(
                id=f"s{self._next_id}",
                title="Titel",
                description=None,
                frame_count=frames,
                is_live=live,
                live_fresh=live,
                real_duration_s=frames * 60.0,
            )
        )

    def change_first(self, **changes):
        """Change the first scene, the live one if there is one."""
        if self.scene_list:
            first = self.scene_list[0]
            self.scene_list[0] = dataclasses.replace(first, **changes)

    def playable(self):
        """Scenes the director may show."""
        return {s.id: s for s in self.scene_list if s.frame_count >= 1}


class Simulation:
    """Drives a director through a real input gate, checking every view."""

    def __init__(self, catalog):
        self.catalog = catalog
        self.gate = InputGate(P)
        self.director = Director(catalog, P, self.gate)
        self.t = 0.0
        self.last_press_t = None
        self.director.update(self.t)

    def run_until(self, end, on_view=None):
        """Advance in steps, releasing stuck keys as the app does (E3)."""
        while self.t < end:
            self.t = min(self.t + STEP, end)
            self._handle(self.gate.tick(self.t))
            view = self.director.view(self.t)
            self.check(view)
            if on_view is not None:
                on_view(view)

    def key(self, button, pressed):
        """A raw key edge at the current time."""
        raw = RawEvent(button, pressed, False, self.t)
        self._handle(self.gate.feed(raw))

    def check(self, view):
        """The view shows a frame of a playable scene, in the right mode."""
        playable = self.catalog.playable()
        assert view.empty is not playable
        if playable:
            assert 0 <= view.frame < playable[view.scene_id].frame_count
        if view.rewind is not None and view.speed < 0:
            # Z16: a rewind shows only the picture.
            assert (view.overlay, view.preview, view.paused) == (
                None,
                None,
                False,
            )
        timed_out = (
            self.last_press_t is None
            or self.t >= self.last_press_t + P.inaktiv_timeout
        )
        assert self.director.attract is timed_out

    def _handle(self, events):
        for event in events:
            if event.pressed:
                self.last_press_t = event.t
            self.director.handle(event)


GAPS = st.one_of(
    st.floats(0.0, 2.0),
    st.floats(0.0, 15.0),
    st.floats(300.0, 1800.0),
)
ACTIONS = st.one_of(
    st.tuples(st.just("key"), st.sampled_from(Button), st.booleans()),
    st.tuples(st.just("add"), st.integers(0, MAX_FRAMES)),
    st.tuples(st.just("grow"), st.integers(1, 60)),
    st.tuples(st.just("fresh"), st.booleans()),
    st.tuples(st.just("remove"), st.integers(0, 20)),
)
USE = st.lists(st.tuples(GAPS, ACTIONS), min_size=10, max_size=40)
START = st.tuples(
    st.lists(st.integers(0, MAX_FRAMES), max_size=5), st.booleans()
)


def play(simulation, use):
    """Run the random use: actions separated by gaps."""
    catalog = simulation.catalog
    for gap, (kind, *args) in use:
        simulation.run_until(simulation.t + gap)
        if kind == "key":
            simulation.key(*args)
        elif kind == "add":
            catalog.add(*args)
        elif kind == "grow" and catalog.scene_list:
            frames = catalog.scene_list[0].frame_count + args[0]
            catalog.change_first(frame_count=frames)
        elif kind == "fresh":
            catalog.change_first(live_fresh=args[0])
        elif kind == "remove" and catalog.scene_list:
            del catalog.scene_list[args[0] % len(catalog.scene_list)]
        simulation.check(simulation.director.view(simulation.t))


@settings(deadline=None)
@given(start=START, use=USE)
def test_s10_a3_random_use_keeps_a_valid_view_and_the_right_mode(start, use):
    simulation = Simulation(GrowingCatalog(*start))

    play(simulation, use)
    simulation.run_until(simulation.t + P.inaktiv_timeout + 1.0)


@settings(deadline=None)
@given(start=START, use=USE)
def test_a2_after_random_use_attract_mode_visits_every_scene(start, use):
    simulation = Simulation(GrowingCatalog(*start))
    play(simulation, use)
    # A key left down rides until KLEMM_TIMEOUT lets it go (E3); then the
    # quiet time brings attract mode (A3).
    simulation.run_until(simulation.t + P.klemm_timeout + P.inaktiv_timeout)
    playable = simulation.catalog.playable()
    longest = max((s.frame_count for s in playable.values()), default=0)
    visit = (
        P.vorschau_dauer + PREVIEW_FADE + longest / P.grund_fps + P.ende_halten
    )
    seen = set()

    def note(view):
        assert simulation.director.attract
        seen.add(view.scene_id)

    simulation.run_until(simulation.t + (len(playable) + 1) * visit, note)

    assert seen >= playable.keys()
