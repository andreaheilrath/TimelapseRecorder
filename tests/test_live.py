"""The live scene in the player (step 3.3): L2-L7, O6, O7, P1, E6."""

import dataclasses
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from zeitmaschine.core.clock import clock_confirmed
from zeitmaschine.core.events import Button, ButtonEvent
from zeitmaschine.core.params import Params
from zeitmaschine.core.scenes.catalog import (
    Catalog,
    FrameTime,
    NewestFrameAge,
    SceneInfo,
)
from zeitmaschine.core.scenes.edit import new_scene
from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    SCENES_DIR,
    STATUS_FILE,
    FrameEntry,
    SceneMeta,
    append_frame,
    create_frames_file,
    read_recorder_status,
    write_data_version,
    write_scene_meta,
)
from zeitmaschine.inputs.input_gate import InputGate
from zeitmaschine.player import app
from zeitmaschine.player.director import Director
from zeitmaschine.player.frames import Frame
from zeitmaschine.player.service import recorder_lines
from zeitmaschine.player.timing import LostFrames, Refresh
from zeitmaschine.player.view import View
from zeitmaschine.recorder.camera import FakeCamera
from zeitmaschine.recorder.recorder import Recorder
from zeitmaschine.recorder.recording_clock import (
    MIN_RESTART_STEP_S,
    next_stamp,
)

# 1x shows every frame here: the rules are the same at any tempo
# (test_tempo.py has the others).
P = Params(tempo=1, spul_start=3.0)
FPS = P.grund_fps
HZ = 60
DAY = 86400.0
START = datetime(2026, 7, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))


def play(director, t):
    """A tap on Play: visitor mode, and playback starts if it had not."""
    director.handle(ButtonEvent(Button.PLAY, True, t))
    director.handle(ButtonEvent(Button.PLAY, False, t))


# --- Freshness (L6, L7) ------------------------------------------------------


class FakeMachine:
    """Clocks that move only when told, a confirmed clock, a roomy disk."""

    def __init__(self):
        self.mono = 1000.0
        self.wall = START
        self.boot_id = None  # as on macOS: no clock.csv

    def monotonic(self):
        """The fake monotonic clock."""
        return self.mono

    def wall_now(self):
        """The fake system clock."""
        return self.wall

    def clock_confirmed(self, _failed):
        """Network time vouches for it."""
        return True

    def free_bytes(self, _path):
        """Plenty."""
        return 10**10

    def advance(self, seconds):
        """Let time pass on both clocks."""
        self.mono += seconds
        self.wall += timedelta(seconds=seconds)


def make_live(data_dir, frames, interval_s=10.0):
    """A live scene with that many frames."""
    scene_dir = data_dir / SCENES_DIR / "live"
    scene_dir.mkdir(parents=True)
    write_scene_meta(scene_dir, SceneMeta("Live", True, interval_s))
    create_frames_file(scene_dir)
    for index in range(frames):
        add_frame(scene_dir, index)
    return scene_dir


def add_frame(scene_dir, index, elapsed=None, wall=None, confirmed=False):
    """In the recorder's order: the JPEG first, then its line."""
    name = f"{index:06d}.jpg"
    (scene_dir / name).write_bytes(b"jpeg")
    elapsed = index * 10.0 if elapsed is None else elapsed
    append_frame(
        scene_dir, FrameEntry(index, name, elapsed, wall, confirmed, False)
    )


def frames_written_ago(scene_dir, seconds):
    """Set frames.csv's mtime; returns a system clock that far later."""
    written = 1_700_000_000.0
    os.utime(scene_dir / FRAMES_FILE, (written, written))
    return lambda: written + seconds


def live_info(catalog):
    """The live scene's SceneInfo."""
    return next(info for info in catalog.scenes() if info.is_live)


@pytest.fixture(name="data_dir")
def fixture_data_dir(tmp_path):
    """An empty data folder with VERSION and scenes/."""
    write_data_version(tmp_path)
    (tmp_path / SCENES_DIR).mkdir()
    return tmp_path


@pytest.mark.parametrize(
    ("frame_count", "capture_index", "age"),
    [
        pytest.param(6, 4, 3.0, id="frame-count-grew"),
        pytest.param(5, 5, 3.0, id="capture-index-changed"),
        pytest.param(5, 4, 63.0, id="unchanged-keeps-the-estimate"),
        pytest.param(5, None, 63.0, id="status-without-index"),
    ],
)
def test_l6_age_counts_on_the_own_clock_from_when_a_new_frame_was_seen(
    frame_count, capture_index, age
):
    newest = NewestFrameAge()
    newest.update("live", 5, 4, now=100.0, estimate_s=50.0)
    newest.update("live", frame_count, capture_index, 110.0, 60.0)

    later = newest.update("live", frame_count, capture_index, 113.0, 63.0)

    assert later == age


def test_l6_before_a_new_frame_is_seen_age_is_system_time_minus_mtime(
    data_dir,
):
    scene_dir = make_live(data_dir, 3)
    wall_clock = frames_written_ago(scene_dir, 29.0)

    catalog = Catalog(data_dir, wall_clock=wall_clock)

    assert catalog.live_age_s == 29.0
    assert live_info(catalog).live_fresh


@pytest.mark.parametrize(
    ("interval_s", "age", "fresh"),
    [
        pytest.param(10.0, 29.9, True, id="below"),
        pytest.param(10.0, 30.0, False, id="at"),
        pytest.param(0.2, 2.9, True, id="below-raised-interval"),
        pytest.param(0.2, 3.0, False, id="at-raised-interval"),
    ],
)
def test_l6_live_frisch_is_three_capture_intervals(
    data_dir, interval_s, age, fresh
):
    scene_dir = make_live(data_dir, 3, interval_s)
    wall_clock = frames_written_ago(scene_dir, age)

    catalog = Catalog(data_dir, wall_clock=wall_clock)

    assert live_info(catalog).live_fresh == fresh


def test_l6_stopped_recorder_ends_live_after_live_frisch(data_dir):
    scene_dir = make_live(data_dir, 3)
    machine = FakeMachine()
    catalog = Catalog(data_dir, clock=machine.monotonic)
    add_frame(scene_dir, 3)
    catalog.refresh()  # the last frame the recorder writes
    seen = machine.mono

    freshness = []
    for age in (29.9, 30.0):
        machine.mono = seen + age
        catalog.refresh()
        freshness.append(live_info(catalog).live_fresh)

    assert freshness == [True, False]
    assert live_info(catalog).is_live


def test_l6_live_ends_after_live_frisch_when_scenes_cannot_be_listed(
    data_dir,
):
    scene_dir = make_live(data_dir, 3)
    machine = FakeMachine()
    catalog = Catalog(data_dir, clock=machine.monotonic)
    add_frame(scene_dir, 3)
    catalog.refresh()
    (data_dir / SCENES_DIR).rename(data_dir / "moved")

    machine.advance(30.0)
    catalog.refresh()

    assert not live_info(catalog).live_fresh
    assert catalog.live_age_s == 30.0


def test_l7_live_scene_without_frames_is_skipped_while_fresh(data_dir):
    make_live(data_dir, 0)
    other = data_dir / SCENES_DIR / "other"
    other.mkdir()
    write_scene_meta(other, SceneMeta("Other", False, 10.0))
    create_frames_file(other)
    add_frame(other, 0)
    catalog = Catalog(data_dir)
    director = Director(catalog, P, InputGate(P))

    assert live_info(catalog).live_fresh
    assert director.view(0.0).scene_id == "other"


# --- JETZT (L3, L4, O7) ------------------------------------------------------


class FakeCatalog:
    """One live scene in memory; tests change its frame count."""

    def __init__(self, frames):
        self.info = SceneInfo("live", "LIVE", None, frames, True, True, None)

    def scenes(self):
        """The live scene."""
        return [self.info]

    def frame_time(self, _scene_id, index):
        """An hour per frame, without a wall time."""
        return FrameTime(index // 24 + 1, index * 3600.0, None, False)

    def grow(self, frames):
        """New frames arrived."""
        self.info = dataclasses.replace(self.info, frame_count=frames)


# Z17: 1x reaches a new frame softly, within ANFAHREN.
REFRESHES = round(P.anfahren * HZ) + 1


@pytest.mark.parametrize(
    ("pause", "label"),
    [
        pytest.param(False, "JETZT", id="catching-up-at-1x"),
        pytest.param(True, "Tag 02", id="paused-on-the-way"),
    ],
)
def test_o7_l4_jetzt_stays_while_1x_catches_up_with_several_new_frames(
    pause, label
):
    catalog = FakeCatalog(30)
    director = Director(catalog, P, InputGate(P))
    director.update(0.0)
    play(director, 1.0)
    at_end = 1.0 + 29 / FPS + P.anfahren + 0.1
    director.update(at_end)
    catalog.grow(33)
    if pause:
        play(director, at_end)

    views = [director.view(at_end + k / HZ) for k in range(REFRESHES)]

    assert views[-1].frame == (29 if pause else 32)
    assert [v.overlay.time_label for v in views] == [label] * REFRESHES


# --- Lost frames at the live edge (P1) ---------------------------------------


def test_p1_a_step_onto_a_new_live_frame_is_start_up_not_lost():
    # (display period, wanted, shown, last frame of the scene)
    rows = [
        (0, 9, 9, 9),
        (1, 9, 9, 10),  # frame 10 arrived; the transport still sits at 9
        (2, 9, 9, 10),
        (3, 10, 9, 10),  # stepped onto it before it was decoded
        (4, 10, 9, 10),
        (5, 10, 10, 10),
        (6, 10, 10, 10),
    ]
    lost_frames = LostFrames(FPS, 1 / HZ)

    for t, wanted, shown, end in rows:
        lost_frames.add(
            Refresh(
                t / HZ,
                View(scene_id="live", frame=wanted, speed=FPS),
                Frame("live", shown, 1, 1, None, 3),
                end,
            )
        )

    assert (lost_frames.startup, lost_frames.lost) == (2, 0)


def test_p1_z17_the_soft_start_and_stop_of_1x_lose_no_frame():
    catalog = FakeCatalog(40)
    catalog.info = dataclasses.replace(
        catalog.info, is_live=False, live_fresh=False
    )
    director = Director(catalog, P, InputGate(P))
    director.update(0.0)
    play(director, 1.0)
    lost_frames = LostFrames(FPS, 1 / HZ)

    # The scene twice from start to end, with the rewind in between.
    for k in range(8 * HZ):
        view = director.view(1.0 + k / HZ)
        shown = Frame("live", view.frame, 1, 1, None, 3)
        lost_frames.add(Refresh(1.0 + k / HZ, view, shown, 39))

    assert lost_frames.seconds > 6.0
    assert (lost_frames.lost, lost_frames.startup) == (0, 0)


# --- Real time since the start (O6, L9) --------------------------------------

# The restart a day after the start had no confirmed clock: elapsed_s went
# on from the last frame and lags a day behind the confirmed wall time.
LAGGING = 1 * DAY + 3600.0
WALL = START + timedelta(days=2, hours=2, minutes=30)


def make_restarted(data_dir, start_wall, confirmed):
    """A scene whose second frame came after a restart."""
    scene_dir = data_dir / SCENES_DIR / "a"
    scene_dir.mkdir()
    meta = SceneMeta("A", False, 10.0, start_wall=start_wall)
    write_scene_meta(scene_dir, meta)
    create_frames_file(scene_dir)
    add_frame(scene_dir, 0, 0.0, START, confirmed=True)
    add_frame(scene_dir, 1, LAGGING, WALL, confirmed)
    return Catalog(data_dir)


RESTARTS = [
    pytest.param(START, True, "Tag 03 · 14:30", 2 * DAY + 9000, id="start"),
    pytest.param(None, True, "Tag 02 · 14:30", LAGGING, id="no-start-wall"),
    pytest.param(START, False, "Tag 02", LAGGING, id="l9-unconfirmed"),
]


@pytest.mark.parametrize(("start_wall", "confirmed", "label", "_"), RESTARTS)
@pytest.mark.usefixtures("berlin")
def test_o6_day_counts_from_start_wall_when_the_wall_time_is_confirmed(
    data_dir, start_wall, confirmed, label, _
):
    director = Director(
        make_restarted(data_dir, start_wall, confirmed), P, InputGate(P)
    )
    director.update(0.0)
    play(director, 1.0)  # playback starts
    paused_t = 1.0 + P.anfahren  # Z17: softly from frame 0 to frame 1
    play(director, paused_t)  # paused at frame 1

    view = director.view(paused_t + 0.05)

    assert (view.frame, view.overlay.time_label) == (1, label)


@pytest.mark.parametrize(("start_wall", "confirmed", "_", "duration"), RESTARTS)
def test_s6_real_duration_counts_from_start_wall_when_confirmed(
    data_dir, start_wall, confirmed, _, duration
):
    catalog = make_restarted(data_dir, start_wall, confirmed)

    assert catalog.scenes()[0].real_duration_s == duration


recordings = st.lists(
    st.tuples(
        st.booleans(),  # the recorder restarted before this frame
        st.floats(0, 1e5),  # real seconds since the frame before, beyond
        # the least a restart or a capture interval takes
        st.booleans(),  # network time confirms the clock
        st.floats(-1e7, 1e7),  # how far off an unconfirmed clock is
    ),
    max_size=20,
)


def record_frames(scene_dir, start_wall, steps):
    """Frames as the recorder stamps them, every 60 s or after a restart."""
    real, last = 0.0, None
    for index, (restart, extra, confirmed, off) in enumerate(steps):
        step = (MIN_RESTART_STEP_S if restart else 60.0) + extra
        real += step if index else 0.0
        wall = START + timedelta(seconds=real + (0 if confirmed else off))
        last = next_stamp(
            last,
            last_mono=None if restart else real - step,
            start_wall=start_wall,
            wall_now=wall,
            wall_confirmed=confirmed,
            mono_now=real,
            interval_s=60.0,
        )
        add_frame(scene_dir, index, last.elapsed_s, wall, confirmed)


@given(first_confirmed=st.booleans(), steps=recordings)
# A restart without network a second after a confirmed frame, then a
# confirmed one a second later: once counted on a whole interval, the
# shown time went 0 s, 60 s, 2 s.
@example(
    first_confirmed=True,
    steps=[(True, 0.0, False, 0.0), (True, 0.0, True, 0.0)],
)
def test_l8_shown_time_never_runs_backwards(
    tmp_path_factory, first_confirmed, steps
):
    data_dir = tmp_path_factory.mktemp("data")
    write_data_version(data_dir)
    scene_dir = data_dir / SCENES_DIR / "a"
    scene_dir.mkdir(parents=True)
    # The recorder takes the start from a confirmed first frame only.
    start_wall = START if first_confirmed else None
    write_scene_meta(
        scene_dir, SceneMeta("A", False, 60.0, start_wall=start_wall)
    )
    create_frames_file(scene_dir)
    record_frames(
        scene_dir, start_wall, [(True, 0.0, first_confirmed, 0.0), *steps]
    )

    catalog = Catalog(data_dir)

    times = [catalog.frame_time("a", i) for i in range(len(steps) + 1)]
    shown = [time.elapsed_s for time in times]
    assert shown == sorted(shown)
    if start_wall is not None:
        assert all(
            time.elapsed_s == time.wall.timestamp() - START.timestamp()
            for time in times
            if time.wall_confirmed
        )


# --- A festival day (L9, O6) -------------------------------------------------

CEST = timezone(timedelta(hours=2))
FESTIVAL_INTERVAL_S = 1800.0


class FestivalMachine:
    """A Pi without battery clock: its wall clock lags the real time until
    network time sets it, and timedatectl answers as told. The real
    clock_confirmed decides, so the per-boot marker takes part."""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.boot_id = "b1"
        self.mono = 40.0
        self.real = datetime(2026, 7, 3, 21, 30, tzinfo=CEST)
        # After a power cut the clock comes back at the last saved time,
        # behind the real one.
        self.lag = timedelta(days=4, hours=7, minutes=3, seconds=17)
        self.ntp = False

    def monotonic(self):
        """The fake monotonic clock."""
        return self.mono

    def wall_now(self):
        """The Pi's system clock."""
        return self.real - self.lag

    def clock_confirmed(self, failed):
        """As on the Pi, with the marker in the test's data folder."""
        return clock_confirmed(
            self.data_dir,
            self.boot_id,
            failed=failed,
            platform="linux",
            run=self._timedatectl,
            wall_now=self.wall_now,
        )

    def _timedatectl(self, args, **_):
        answer = "yes" if self.ntp else "no"
        return subprocess.CompletedProcess(
            args, 0, f"NTPSynchronized={answer}\n", ""
        )

    def free_bytes(self, _path):
        """Plenty."""
        return 10**10

    def advance(self, seconds):
        """Let real time pass; both clocks of the Pi run along."""
        self.mono += seconds
        self.real += timedelta(seconds=seconds)


@pytest.mark.usefixtures("berlin")
def test_l9_o6_a_confirmation_dates_its_boot_and_a_later_boot_shows_days(
    data_dir,
):
    machine, camera = FestivalMachine(data_dir), FakeCamera()
    scene_id = new_scene(data_dir, "Festival", FESTIVAL_INTERVAL_S)
    catalog = Catalog(data_dir, clock=machine.monotonic)
    reals = []  # the real local time of each frame: the test's truth

    def capture(recorder, frames, every=FESTIVAL_INTERVAL_S):
        for _ in range(frames):
            recorder.tick()
            reals.append(machine.real)
            machine.advance(every)
        catalog.refresh()  # as the player does
        times = [catalog.frame_time(scene_id, i) for i in range(len(reals))]
        assert None not in times  # each tick took a frame
        return times

    # Boot b1 from 21:30, unconfirmed; the recorder restarts at 23:00.
    capture(Recorder(data_dir, camera, machine=machine), 3)
    machine.advance(300.0)
    recorder = Recorder(data_dir, camera, machine=machine)
    before = capture(recorder, 3)
    # Network time at 00:35; it drops at 01:35 while the clock stays good.
    machine.lag, machine.ntp = timedelta(0), True
    capture(recorder, 2)
    machine.ntp = False
    after = capture(recorder, 2)
    # A power cut at 02:35, back an hour later: boot b2 never confirms.
    machine.advance(3600.0)
    machine.boot_id, machine.mono = "b2", 30.0
    machine.lag = timedelta(hours=1, minutes=12)
    times = capture(Recorder(data_dir, camera, machine=machine), 6, 5 * 3600)

    assert not any(time.wall_confirmed for time in before)
    start = reals[0].date()
    assert [(t.wall_confirmed, t.wall, t.day) for t in after] == [
        (True, real, (real.date() - start).days + 1)
        for real in reals[: len(after)]
    ]
    days = [time.day for time in times]
    assert not any(time.wall_confirmed for time in times[len(after) :])
    assert days == sorted(days)
    assert days[-1] == 3  # b2 runs into the next day


# --- Service screen (E6) -----------------------------------------------------

MISSING = ("Recorder-Status fehlt",)


@pytest.mark.parametrize(
    ("content", "lines"),
    [
        pytest.param(None, MISSING, id="missing"),
        pytest.param("", MISSING, id="empty"),
        pytest.param('{"state": "recor', MISSING, id="garbage"),
        pytest.param("[1, 2]", MISSING, id="no-object"),
        pytest.param(
            {
                "state": "camera_error",
                "live_scene": "aufbau",
                "last_capture_index": 7,
                "last_error": "camera: fake camera unplugged",
                "free_disk_mb": 41230,
                "camera_backend": "v4l2",
            },
            (
                "Recorder: Kamerafehler",
                "Letzte Aufnahme: vor 2 Minuten",
                "Letzter Fehler: camera: fake camera unplugged",
            ),
            id="valid",
        ),
        pytest.param(
            {"state": "warming_up", "future_key": [1]},
            ("Recorder: warming_up", "Letzte Aufnahme: vor 2 Minuten"),
            id="other-recorder-version",
        ),
    ],
)
def test_e6_service_screen_shows_the_recorder_status(data_dir, content, lines):
    if content is not None:
        text = content if isinstance(content, str) else json.dumps(content)
        (data_dir / STATUS_FILE).write_text(text, encoding="utf-8")

    status = read_recorder_status(data_dir)

    assert recorder_lines(status, 0.0, 125.0) == lines


@pytest.mark.parametrize(
    ("state", "status_age_s", "line"),
    [
        pytest.param("recording", 180.0, "Recorder: nimmt auf", id="fresh"),
        pytest.param("paused", 180.0, "Recorder: pausiert", id="paused"),
        pytest.param(
            "recording",
            181.0,
            "Recorder: meldet sich nicht (zuletzt: nimmt auf)",
            id="stale",
        ),
        pytest.param(
            "stopped", 10_000.0, "Recorder: beendet", id="stopped-stays-true"
        ),
    ],
)
def test_e6_a_stale_recorder_status_is_not_shown_as_current(
    state, status_age_s, line
):
    lines = recorder_lines({"state": state}, status_age_s, None)

    assert lines[0] == line


# --- Recorder and player together (L2, L4, L6, O7, Z14) ----------------------


@pytest.mark.slow
def test_l2_l4_l6_player_follows_the_recording_and_lets_go_when_it_stops(
    tmp_path,
):  # pylint: disable=too-many-locals
    machine, camera = FakeMachine(), FakeCamera()
    new_scene(tmp_path, "Live", interval_s=1.0)
    recorder = Recorder(tmp_path, camera, machine=machine)
    recorder.tick()  # the first frame
    catalog = Catalog(tmp_path, clock=machine.monotonic)
    director = Director(catalog, P, InputGate(P))
    director.update(machine.mono)
    play(director, machine.mono)  # a visitor at JETZT
    refresh_every = round(app.CATALOG_REFRESH_S * HZ)
    live_frisch = P.live_frisch_intervalle * 1.0
    seen = []  # (when the catalog showed a new frame, frame count)
    record = []  # (t, frame shown, live_fresh)

    for step in range(round(25 * HZ)):
        machine.advance(1 / HZ)
        if step == round(10 * HZ):
            camera.unplugged = True  # the camera dies; the recorder goes on
        recorder.tick()
        if step % refresh_every == 0:
            catalog.refresh()
            count = live_info(catalog).frame_count
            if not seen or count > seen[-1][1]:
                seen.append((machine.mono, count))
        view = director.view(machine.mono)
        record.append((machine.mono, view.frame, live_info(catalog).live_fresh))

    stale_at = next(t for t, _, fresh in record if not fresh)
    growing = [frame for t, frame, _ in record if t < stale_at]
    # Z14, Z16: after ENDE_HALTEN at the end the scene rewinds.
    rewind_at = next(
        t
        for (t, frame, _), (_, before, _) in zip(record[1:], record)
        if frame < before
    )
    last_seen, frames = seen[-1]
    assert frames >= 10
    assert set(growing) == set(range(frames))  # L4: every new frame shows
    assert all(0 <= b - a <= 1 for a, b in zip(growing, growing[1:]))  # L2
    refresh_s = app.CATALOG_REFRESH_S
    assert live_frisch <= stale_at - last_seen <= live_frisch + refresh_s
    assert rewind_at - stale_at == pytest.approx(P.ende_halten, abs=1 / HZ)
