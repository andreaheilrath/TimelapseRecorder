# One module per service, as the source is; its rules share the fakes.
# pylint: disable=too-many-lines
"""Recorder service (step 3.2): FakeCamera, fake clocks, a temp data dir."""

import dataclasses
import errno
import fcntl
import json
import logging
import math
import os
import signal
import subprocess
import threading
from datetime import datetime, timedelta, timezone

import cv2
import numpy as np
import pytest
import simplejpeg

from zeitmaschine.__main__ import main
from zeitmaschine.core import clock
from zeitmaschine.core.clock import read_marker
from zeitmaschine.core.config import Config
from zeitmaschine.core.scenes import edit
from zeitmaschine.core.scenes.catalog import Catalog
from zeitmaschine.core.scenes.clock_file import (
    CLOCK_FILE,
    ConfirmedLine,
    RunLine,
    backfill,
    read_clock,
)
from zeitmaschine.core.scenes.edit import new_scene, pause_live
from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    META_LOCK,
    PREVIEW_FILE,
    PREVIEW_REQUEST_FILE,
    SCENE_FILE,
    SCENES_DIR,
    STATUS_FILE,
    STATUS_REWRITE_S,
    SceneError,
    SceneMeta,
    lock_file,
)
from zeitmaschine.core.scenes.format import next_index as next_free_index
from zeitmaschine.core.scenes.format import (
    read_scene_meta,
    slugify,
    write_scene_meta,
)
from zeitmaschine.recorder import recorder
from zeitmaschine.recorder.camera import FakeCamera
from zeitmaschine.recorder.recorder import (
    CLOCK_CHECK_S,
    IDLE_RECHECK_S,
    PREVIEW_WINDOW_S,
    RECORDER_LOCK,
    TIMEDATECTL_TIMEOUT_S,
    Recorder,
    read_last_stamp,
    record,
    serve,
)
from zeitmaschine.recorder.recording_clock import MIN_RESTART_STEP_S

MB = 1024 * 1024
START = datetime(2026, 7, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
HEADER = "index,file,elapsed_s,wall,wall_confirmed,gap_before\n"
WALL = START.isoformat()


class Crash(BaseException):
    """The process dies here; BaseException, so nothing catches it."""


class FakeMachine:
    """Clocks that move only when told, and a disk with set free space."""

    def __init__(self):
        self.mono = 1000.0
        self.wall = START
        self.confirmed = True
        self.free = 10_000 * MB
        self.boot_id = "boot-1"

    def monotonic(self):
        """The fake monotonic clock."""
        return self.mono

    def wall_now(self):
        """The fake system clock."""
        return self.wall

    def clock_confirmed(self, _failed):
        """Whether the clock is confirmed in this boot."""
        return self.confirmed

    def free_bytes(self, _path):
        """The set free space."""
        return self.free

    def advance(self, seconds):
        """Let time pass on both clocks."""
        self.mono += seconds
        self.wall += timedelta(seconds=seconds)


@pytest.fixture(name="machine")
def fixture_machine():
    """Fake clocks and disk."""
    return FakeMachine()


def frames(data_dir, scene_id):
    """The frames the catalog loads for a scene."""
    return Catalog(data_dir).scene(scene_id).frames


def meta(data_dir, scene_id):
    """A scene's scene.toml."""
    return read_scene_meta(data_dir / SCENES_DIR / scene_id / SCENE_FILE)


def status(data_dir):
    """The recorder status file."""
    return json.loads((data_dir / STATUS_FILE).read_text(encoding="utf-8"))


def tick_and_wait(rec, machine, ticks):
    """The delays tick() asked for, each waited on the fake clock."""
    delays = []
    for _ in range(ticks):
        delays.append(rec.tick())
        machine.advance(delays[-1])
    return delays


# --- scene new ---------------------------------------------------------------


def test_l1_scene_new_makes_the_new_scene_the_only_live_one(tmp_path):
    first = new_scene(tmp_path, "Erste")
    second = new_scene(tmp_path, "Zweite")

    assert not meta(tmp_path, first).live
    assert meta(tmp_path, second).live
    assert [s.id for s in Catalog(tmp_path).scenes() if s.is_live] == [second]


@pytest.mark.parametrize("crash_at", [1, 2, 3])
def test_l1_a_crash_during_scene_new_never_leaves_two_live_scenes(
    tmp_path, monkeypatch, crash_at
):
    new_scene(tmp_path, "Alt")
    real_write = edit.write_scene_meta
    writes = []

    def crashing_write(scene_dir, scene_meta):
        writes.append(scene_dir)
        if len(writes) == crash_at:
            raise Crash
        real_write(scene_dir, scene_meta)

    # The new scene, the old one ended by edit.end_live(), the new live.
    monkeypatch.setattr(
        "zeitmaschine.core.scenes.edit.write_scene_meta", crashing_write
    )
    with pytest.raises(Crash):
        new_scene(tmp_path, "Neu")

    live = []
    for scene_dir in (tmp_path / SCENES_DIR).iterdir():
        try:
            live.append(read_scene_meta(scene_dir / SCENE_FILE).live)
        except SceneError:
            pass
    assert sum(live) <= 1


def test_l1_scene_new_waits_while_the_recorder_writes_start_wall(
    tmp_path, machine, monkeypatch
):
    first = new_scene(tmp_path, "Erste", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    real_write = recorder.write_scene_meta
    racers = []

    def scene_new_meanwhile(scene_dir, scene_meta):
        if not racers:
            racers.append(
                threading.Thread(target=new_scene, args=(tmp_path, "B"))
            )
            racers[0].start()
            # Time enough for scene new to finish, were it not locked out.
            racers[0].join(0.5)
        real_write(scene_dir, scene_meta)

    monkeypatch.setattr(recorder, "write_scene_meta", scene_new_meanwhile)
    rec.tick()
    racers[0].join()

    assert meta(tmp_path, first).start_wall == START
    assert [s.id for s in Catalog(tmp_path).scenes() if s.is_live] == ["b"]
    assert not meta(tmp_path, first).live


@pytest.mark.parametrize(
    ("interval", "message"),
    [
        ("0.5", "below the minimum of 1 s"),
        ("86401", "above the maximum of 86400 s"),
    ],
)
def test_scene_new_rejects_an_interval_outside_one_second_to_one_day(
    tmp_path, capsys, interval, message
):
    with pytest.raises(SystemExit) as exit_info:
        main(
            ["scene", "new", "Szene", "--interval", interval]
            + ["--data-dir", str(tmp_path)]
        )
    assert exit_info.value.code == 2
    assert message in capsys.readouterr().err
    assert not (tmp_path / SCENES_DIR).exists()


def test_scene_new_with_a_title_in_use_gets_its_own_folder(tmp_path):
    assert [new_scene(tmp_path, "Test") for _ in range(3)] == [
        "test",
        "test-2",
        "test-3",
    ]


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Aufbau der Bühne", "aufbau-der-buehne"),
        ("Straße 1", "strasse-1"),
        ("Café", "cafe"),
        ("!!!", "szene"),
    ],
)
def test_slug_is_the_title_in_lower_case_ascii(title, slug):
    assert slugify(title) == slug


# --- Capture and schedule ----------------------------------------------------


def test_one_frame_per_interval_on_the_monotonic_clock(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)

    assert rec.tick() == 10
    machine.advance(4)
    machine.wall -= timedelta(hours=1)  # a wall clock jump does not count
    assert rec.tick() == pytest.approx(6)
    machine.advance(6)
    rec.tick()

    assert [
        (f.index, f.elapsed_s, f.gap_before) for f in frames(tmp_path, scene)
    ] == [
        (0, 0.0, False),
        (1, 10.0, False),
    ]


def test_after_a_hang_the_next_capture_is_one_interval_after_the_last(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    machine.advance(35)

    assert rec.tick() == 10
    assert rec.tick() == 10

    late = frames(tmp_path, scene)[-1]
    assert (late.index, late.elapsed_s, late.gap_before) == (1, 35.0, True)


def test_frame_pixels_carry_no_time_stamp(tmp_path, machine):
    scene = new_scene(tmp_path, "Live")
    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    jpeg = (tmp_path / SCENES_DIR / scene / "000000.jpg").read_bytes()
    image = simplejpeg.decode_jpeg(jpeg)

    # The fake frame is one flat gray; the old pixel time code was not.
    assert image.shape == (48, 64, 3)
    assert int(image.max()) - int(image.min()) <= 2


def test_recorder_follows_a_new_live_scene(tmp_path, machine):
    first = new_scene(tmp_path, "Erste", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    second = new_scene(tmp_path, "Zweite", interval_s=10)
    machine.advance(10)

    rec.tick()

    assert len(frames(tmp_path, first)) == 1
    [frame] = frames(tmp_path, second)
    assert (frame.elapsed_s, frame.gap_before) == (0.0, False)
    assert status(tmp_path)["live_scene"] == second


def test_a_long_interval_does_not_delay_noticing_a_new_live_scene(
    tmp_path, machine
):
    new_scene(tmp_path, "Langsam", interval_s=3600)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    waits, started = [], []

    def wait(delay):
        waits.append(delay)
        if not started:
            started.append(new_scene(tmp_path, "Neu", interval_s=3600))
        else:
            rec.stop()
        machine.advance(delay)

    rec.run(wait)

    assert waits == [IDLE_RECHECK_S] * 2
    assert len(frames(tmp_path, started[0])) == 1


def test_a_live_scene_without_frames_csv_gets_one_and_its_frames(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live")
    (tmp_path / SCENES_DIR / scene / FRAMES_FILE).unlink()

    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    assert len(frames(tmp_path, scene)) == 1


def test_without_a_live_scene_the_recorder_idles_and_logs_once(
    tmp_path, machine, caplog
):
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.recorder.recorder"
    ):
        assert tick_and_wait(rec, machine, 3) == [IDLE_RECHECK_S] * 3
    assert status(tmp_path)["state"] == "no_live_scene"
    assert len([r for r in caplog.records if "no live scene" in r.message]) == 1

    scene = new_scene(tmp_path, "Live")
    rec.tick()
    assert len(frames(tmp_path, scene)) == 1


def test_status_reports_capture_camera_and_disk(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    assert status(tmp_path) == {
        "state": "recording",
        "live_scene": scene,
        "interval_s": 10.0,
        "last_capture_wall": WALL,
        "last_capture_wall_confirmed": True,
        "last_capture_index": 0,
        "last_error": None,
        "last_error_wall": None,
        "free_disk_mb": 10_000,
        "clock_confirmed": True,
        "camera_backend": "fake",
        "camera_width": 64,
        "camera_height": 48,
        "preview_active": False,
        "preview_index": 0,
    }


# --- Crash safety ------------------------------------------------------------


def make_crash(monkeypatch, stage):
    """Make target.name kill the process, before or after it ran."""
    target, name, after = stage
    real = getattr(target, name)

    def crashing(*args, **kwargs):
        if after:
            real(*args, **kwargs)
        raise Crash

    monkeypatch.setattr(target, name, crashing)


@pytest.mark.parametrize(
    ("stage", "lines_left", "next_index"),
    [
        pytest.param((os, "fsync", False), 1, 1, id="after temp write"),
        pytest.param((os, "rename", False), 1, 1, id="after fsync"),
        pytest.param(
            (recorder, "fsync_dir", False), 1, 2, id="before the dir fsync"
        ),
        # An orphan JPEG: its index is skipped, never reused.
        pytest.param(
            (recorder, "append_frame", False), 1, 2, id="after rename"
        ),
        pytest.param((recorder, "append_frame", True), 2, 2, id="after append"),
    ],
)
def test_p7_a_crash_at_any_write_stage_leaves_a_scene_that_loads_and_continues(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    tmp_path,
    machine,
    monkeypatch,
    caplog,
    stage,
    lines_left,
    next_index,
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    scene_dir = tmp_path / SCENES_DIR / scene
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    machine.advance(10)
    with monkeypatch.context() as patch:
        make_crash(patch, stage)
        with pytest.raises(Crash):
            rec.tick()

    with caplog.at_level(logging.WARNING, logger="zeitmaschine.core.scenes"):
        loaded = frames(tmp_path, scene)
    assert len(loaded) == lines_left
    assert not caplog.records
    machine.advance(100)
    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    after_restart = frames(tmp_path, scene)
    assert after_restart[-1].index == next_index
    assert after_restart[-1].gap_before
    elapsed = [f.elapsed_s for f in after_restart]
    assert elapsed == sorted(elapsed) and len(set(elapsed)) == len(elapsed)
    assert not list(scene_dir.glob(".*"))


@pytest.mark.parametrize("cut", [1, 2, 20, 48])
def test_p7_a_torn_last_line_leaves_a_scene_that_loads_and_continues(
    tmp_path, machine, cut
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    scene_dir = tmp_path / SCENES_DIR / scene
    tick_and_wait(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 3)
    path = scene_dir / FRAMES_FILE
    # The last line is 49 bytes; cut off its end, as a power cut would.
    path.write_bytes(path.read_bytes()[:-cut])
    jpegs = {jpeg: jpeg.read_bytes() for jpeg in scene_dir.glob("*.jpg")}

    frames(tmp_path, scene)
    machine.advance(100)
    tick_and_wait(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 2)

    after = frames(tmp_path, scene)
    indices = [f.index for f in after]
    elapsed = [f.elapsed_s for f in after]
    assert len(set(indices)) == len(indices)
    assert elapsed == sorted(elapsed)
    assert {jpeg: jpeg.read_bytes() for jpeg in jpegs} == jpegs


def test_a_second_recorder_on_the_same_data_dir_refuses_to_start(
    tmp_path, monkeypatch, caplog
):
    started = []
    monkeypatch.setattr(recorder, "OpenCvCamera", lambda _: FakeCamera())
    monkeypatch.setattr(recorder, "serve", lambda rec: started.append(rec) or 0)

    with lock_file(tmp_path / RECORDER_LOCK):
        with caplog.at_level(
            logging.ERROR, logger="zeitmaschine.recorder.recorder"
        ):
            assert record(Config(tmp_path)) == 1
    assert not started
    assert RECORDER_LOCK in caplog.text

    assert record(Config(tmp_path)) == 0
    assert len(started) == 1


def test_recorder_lock_errors_end_record_with_one_line(
    tmp_path, monkeypatch, caplog
):
    def no_locks(_file, _operation):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(fcntl, "flock", no_locks)

    with caplog.at_level(
        logging.ERROR, logger="zeitmaschine.recorder.recorder"
    ):
        assert record(Config(tmp_path)) == 1
    [line] = caplog.messages
    assert RECORDER_LOCK in line and "No locks available" in line


def test_locking_an_existing_file_needs_only_read_access(tmp_path):
    path = tmp_path / RECORDER_LOCK
    path.touch(mode=0o444)

    with lock_file(path, wait=False):
        with pytest.raises(BlockingIOError):
            lock_file(path, wait=False)


def test_a_failed_meta_lock_for_start_wall_shows_in_the_status(
    tmp_path, machine
):
    new_scene(tmp_path, "Live")
    (tmp_path / META_LOCK).unlink()
    (tmp_path / META_LOCK).mkdir()  # cannot be opened as a file

    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    assert status(tmp_path)["state"] == "recording"
    assert "start_wall not written" in status(tmp_path)["last_error"]


def test_sigterm_finishes_the_write_under_way_and_exits_0(
    tmp_path, machine, monkeypatch
):
    scene = new_scene(tmp_path, "Live")
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    real_rename = os.rename

    def rename_after_sigterm(source, target):
        os.kill(os.getpid(), signal.SIGTERM)
        real_rename(source, target)

    monkeypatch.setattr(os, "rename", rename_after_sigterm)

    assert serve(rec) == 0
    assert len(frames(tmp_path, scene)) == 1
    assert status(tmp_path)["state"] == "stopped"


# --- Disk and camera ---------------------------------------------------------


def test_capture_pauses_below_the_free_space_threshold_and_resumes_above(
    tmp_path, machine, caplog
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), min_free_mb=500, machine=machine)
    machine.free = 400 * MB

    with caplog.at_level(
        logging.ERROR, logger="zeitmaschine.recorder.recorder"
    ):
        tick_and_wait(rec, machine, 3)
    assert frames(tmp_path, scene) == []
    assert len(caplog.records) == 1
    assert status(tmp_path)["state"] == "disk_low"
    assert status(tmp_path)["free_disk_mb"] == 400

    machine.free = 600 * MB
    rec.tick()
    assert len(frames(tmp_path, scene)) == 1
    assert status(tmp_path)["state"] == "recording"


def test_a_failing_camera_is_retried_with_backoff_without_exiting(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    rec.tick()
    machine.advance(10)
    camera.unplugged = True

    assert tick_and_wait(rec, machine, 8) == [1, 2, 4, 8, 16, 32, 60, 60]
    assert status(tmp_path)["state"] == "camera_error"
    assert "unplugged" in status(tmp_path)["last_error"]

    camera.unplugged = False
    rec.tick()
    assert len(frames(tmp_path, scene)) == 2


def test_l6_a_new_live_scene_clears_the_previous_scenes_capture(
    tmp_path, machine
):
    new_scene(tmp_path, "Erste", interval_s=10)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    rec.tick()
    second = new_scene(tmp_path, "Zweite", interval_s=10)
    camera.unplugged = True

    rec.tick()

    expected = {
        "live_scene": second,
        "last_capture_index": None,
        "last_capture_wall": None,
        "last_capture_wall_confirmed": None,
    }
    assert {key: status(tmp_path)[key] for key in expected} == expected


def test_e6_status_is_rewritten_unchanged_every_rewrite_period(
    tmp_path, machine
):
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()  # no live scene: nothing in the status changes from here
    path = tmp_path / STATUS_FILE
    rewrites = []
    for _ in range(2):
        os.utime(path, (0, 0))
        machine.advance(STATUS_REWRITE_S / 2)
        rec.tick()
        rewrites.append(path.stat().st_mtime != 0)

    assert rewrites == [False, True]


def free_space_unknown(machine, _camera):
    """The disk cannot say how much space is free."""

    def fail(_path):
        raise OSError(errno.EIO, "Input/output error")

    machine.free_bytes = fail


def empty_frame(_machine, camera):
    """The camera delivers a frame without pixels."""
    camera.read = lambda: np.zeros((0, 0, 3), np.uint8)


def unforeseen_error(_machine, camera):
    """Something raises that nobody planned for."""

    def fail():
        # A real OpenCV assertion (cv2.error).
        cv2.imencode(".jpg", np.zeros((0, 0, 3), np.uint8))

    camera.read = fail


@pytest.mark.parametrize(
    ("fault", "state"),
    [
        (free_space_unknown, "disk_error"),
        (empty_frame, "write_error"),
        (unforeseen_error, "error"),
    ],
)
def test_the_recorder_survives_an_error_logs_it_once_and_recovers(
    tmp_path, machine, caplog, fault, state
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    rec.tick()
    machine.advance(10)
    fault(machine, camera)

    with caplog.at_level(
        logging.ERROR, logger="zeitmaschine.recorder.recorder"
    ):
        tick_and_wait(rec, machine, 3)
    assert status(tmp_path)["state"] == state
    assert len(caplog.records) == 1

    vars(machine).pop("free_bytes", None)
    vars(camera).pop("read", None)
    machine.advance(60)
    rec.tick()
    assert len(frames(tmp_path, scene)) == 2
    assert status(tmp_path)["state"] == "recording"


@pytest.mark.parametrize(("interval", "used"), [(0.2, 1.0), (1e10, 86400.0)])
def test_an_interval_outside_one_second_to_one_day_is_clamped_with_a_warning(
    tmp_path, machine, caplog, interval, used
):
    new_scene(tmp_path, "Szene", interval_s=interval)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.recorder.recorder"
    ):
        assert tick_and_wait(rec, machine, 2) == [used, used]
    assert status(tmp_path)["interval_s"] == used
    assert len([r for r in caplog.records if "outside" in r.message]) == 1


def live_choices(data_dir):
    """The live scene as the recorder and as the catalog choose it."""
    infos = Catalog(data_dir).scenes()
    return (
        recorder.live_scenes(data_dir)[0][0].name,
        next(info.id for info in infos if info.is_live),
    )


@pytest.mark.parametrize(
    ("case", "chosen"),
    [
        ("equal mtimes", "alpha"),
        ("newer wall, older mtime", "beta"),
        ("no frames.csv", "alpha"),
    ],
)
def test_l1_recorder_and_catalog_choose_the_same_of_several_live_scenes(
    tmp_path, case, chosen
):
    for title in ("alpha", "beta"):
        new_scene(tmp_path, title)
    alpha, beta = (tmp_path / SCENES_DIR / slug for slug in ("alpha", "beta"))
    write_scene_meta(
        alpha, dataclasses.replace(meta(tmp_path, "alpha"), live=True)
    )
    os.utime(alpha / FRAMES_FILE, (1e9, 1e9))
    os.utime(beta / FRAMES_FILE, (1e9, 1e9))
    if case == "newer wall, older mtime":
        (alpha / "000000.jpg").write_bytes(b"jpeg")
        with (alpha / FRAMES_FILE).open("a", encoding="utf-8") as file:
            file.write("0,000000.jpg,0.0,2040-01-01T00:00:00+00:00,1,0\n")
        os.utime(alpha / FRAMES_FILE, (1e9, 1e9))
        os.utime(beta / FRAMES_FILE, (2e9, 2e9))
    if case == "no frames.csv":
        (beta / FRAMES_FILE).unlink()

    assert live_choices(tmp_path) == (chosen, chosen)


def test_of_several_live_scenes_the_one_written_last_gets_the_frames(
    tmp_path, machine
):
    older, newer = new_scene(tmp_path, "Neu"), new_scene(tmp_path, "Alt")
    scene_dir = tmp_path / SCENES_DIR / older
    write_scene_meta(
        scene_dir, dataclasses.replace(meta(tmp_path, older), live=True)
    )
    # The slug alone would pick "neu", the frames.csv changed last "alt".
    os.utime(scene_dir / FRAMES_FILE, (1, 1))

    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    assert (len(frames(tmp_path, newer)), len(frames(tmp_path, older))) == (
        1,
        0,
    )


# --- Time stamps -------------------------------------------------------------


class SyncingMachine(FakeMachine):
    """Network time sets the clock right after the recorder asked."""

    def clock_confirmed(self, _failed):
        answer = self.confirmed
        self.confirmed, self.wall = True, START
        return answer


def no_capture(tmp_path, machine, situation):
    """A recorder that cannot capture, for the reason named."""
    camera = FakeCamera()
    if situation != "no live scene":
        new_scene(tmp_path, "Live", interval_s=10)
    if situation == "camera unplugged":
        camera.unplugged = True
    if situation == "disk low":
        machine.free = 0
    return Recorder(tmp_path, camera, machine=machine)


@pytest.mark.parametrize(
    "situation", ["no live scene", "camera unplugged", "disk low"]
)
@pytest.mark.parametrize("confirmed", [True, False])
def test_l9_status_reports_the_clock_without_captures(
    tmp_path, machine, situation, confirmed
):
    rec = no_capture(tmp_path, machine, situation)
    machine.confirmed = confirmed

    rec.tick()

    assert status(tmp_path)["last_capture_wall_confirmed"] is None
    assert status(tmp_path)["clock_confirmed"] is confirmed


class CountingMachine(FakeMachine):
    """Counts the clock checks, each a timedatectl process on the Pi."""

    def __init__(self):
        super().__init__()
        self.checks = 0

    def clock_confirmed(self, failed):
        self.checks += 1
        return super().clock_confirmed(failed)


def test_l9_the_clock_is_checked_every_clock_check_period_not_every_tick(
    tmp_path,
):
    machine = CountingMachine()
    rec = no_capture(tmp_path, machine, "no live scene")
    machine.confirmed = False
    rec.tick()
    machine.confirmed = True  # network time arrives
    seen = []
    for _ in range(int(CLOCK_CHECK_S)):
        machine.advance(1)
        rec.tick()
        seen.append(status(tmp_path)["clock_confirmed"])

    assert machine.checks == 2
    assert seen[-1] is True


class HangingClockMachine(FakeMachine):
    """timedatectl hangs until its timeout on every call."""

    def clock_confirmed(self, failed):
        self.advance(TIMEDATECTL_TIMEOUT_S)
        return super().clock_confirmed(failed)


@pytest.mark.parametrize("interval_s", [12, 14, 60])
def test_l9_a_hanging_clock_check_never_delays_a_capture(
    tmp_path, monkeypatch, interval_s
):
    def run_an_hour(data_dir):
        machine = HangingClockMachine()
        scene = new_scene(data_dir, "Live", interval_s=interval_s)
        rec = Recorder(data_dir, FakeCamera(), machine=machine)
        end = machine.mono + 3600

        def wait(seconds):
            machine.advance(seconds)
            if machine.mono >= end:
                rec.stop()

        rec.run(wait)
        return [(f.index, f.elapsed_s) for f in frames(data_dir, scene)]

    checked = run_an_hour(tmp_path / "a")
    # Only the checks at the captures are left.
    monkeypatch.setattr(recorder, "CLOCK_CHECK_S", math.inf)

    assert checked == run_an_hour(tmp_path / "b")


def test_l9_a_pause_with_short_waits_still_checks_the_clock(tmp_path):
    machine = CountingMachine()
    new_scene(tmp_path, "Live", interval_s=1)
    machine.free = 0  # disk low: no captures, a wait of 1 s
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    machine.confirmed = False
    tick_and_wait(rec, machine, 1)
    machine.confirmed = True  # network time arrives

    tick_and_wait(rec, machine, int(2 * CLOCK_CHECK_S))

    assert status(tmp_path)["clock_confirmed"] is True


def test_l9_a_clock_sync_during_capture_never_marks_a_stale_wall_confirmed(
    tmp_path,
):
    scene = new_scene(tmp_path, "Live")
    machine = SyncingMachine()
    machine.confirmed, machine.wall = False, datetime(
        1970, 1, 1, tzinfo=timezone.utc
    )

    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    [frame] = frames(tmp_path, scene)
    assert (frame.wall, frame.wall_confirmed) == (START, False)


@pytest.mark.parametrize(
    ("confirmed", "start_wall"), [(True, START), (False, None)]
)
def test_l9_without_a_boot_id_start_wall_needs_a_confirmed_first_frame(
    tmp_path, machine, confirmed, start_wall
):
    machine.boot_id = None  # as on macOS: nothing to back-fill from
    scene = new_scene(tmp_path, "Live", interval_s=10)
    assert meta(tmp_path, scene).start_wall is None
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    machine.confirmed = confirmed
    rec.tick()
    machine.confirmed = True
    machine.advance(10)
    rec.tick()

    assert meta(tmp_path, scene).start_wall == start_wall


@pytest.mark.parametrize(
    "failure", [Crash, OSError(errno.EIO, "I/O")], ids=["crash", "write error"]
)
def test_l9_start_wall_lost_after_the_first_frame_comes_from_that_frame(
    tmp_path, machine, monkeypatch, failure
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    real_write = recorder.write_scene_meta
    calls = []

    def failing_once(scene_dir, scene_meta):
        calls.append(scene_dir)
        if len(calls) == 1:
            raise failure
        real_write(scene_dir, scene_meta)

    monkeypatch.setattr(recorder, "write_scene_meta", failing_once)
    try:
        rec.tick()
    except Crash:
        rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    assert meta(tmp_path, scene).start_wall is None
    machine.advance(100)
    rec.tick()

    assert meta(tmp_path, scene).start_wall == START


@pytest.mark.parametrize(
    ("body", "elapsed", "confirmed", "has_lines"),
    [
        # empty elapsed_s: the line before counts
        (
            f"0,000000.jpg,0.0,{WALL},1,0\n1,000001.jpg,,{WALL},1,0\n",
            0.0,
            True,
            True,
        ),
        # naive, unparsable or empty wall: not confirmed
        ("0,000000.jpg,5.0,2026-07-01T12:00:00,1,0\n", 5.0, False, True),
        ("0,000000.jpg,5.0,gestern,1,0\n", 5.0, False, True),
        ("0,000000.jpg,5.0,,1,0\n", 5.0, False, True),
        # a whole last line without its newline counts, a cut one does not
        (
            f"0,000000.jpg,5.0,{WALL},1,0\n1,000001.jpg,15.0,{WALL},1,0",
            15.0,
            True,
            True,
        ),
        (
            f"0,000000.jpg,5.0,{WALL},1,0\n1,000001.jpg,15.0,{WALL},1,",
            5.0,
            True,
            True,
        ),
        (f"0,000000.jpg,5.0,{WALL},1,0\n1,000001.jpg,15", 5.0, True, True),
        # no line with a usable time
        ("0,000000.jpg,,,0,0\n", None, None, True),
        ("", None, None, False),
    ],
)
def test_l8_last_stamp_comes_from_the_last_line_with_a_usable_time(
    tmp_path, body, elapsed, confirmed, has_lines
):
    (tmp_path / FRAMES_FILE).write_text(HEADER + body, encoding="utf-8")

    stamp, lines = read_last_stamp(tmp_path)

    assert lines is has_lines
    if elapsed is None:
        assert stamp is None
    else:
        assert (stamp.elapsed_s, stamp.wall_confirmed) == (elapsed, confirmed)


def test_l8_first_timed_frame_after_untimed_lines_marks_a_gap(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live")
    with (tmp_path / SCENES_DIR / scene / FRAMES_FILE).open("a") as file:
        file.write("0,000000.jpg,,,0,0\n")

    Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    frame = frames(tmp_path, scene)[-1]
    assert (frame.index, frame.elapsed_s, frame.gap_before) == (1, 0.0, True)


def test_l8_unusable_last_stamp_counts_on_the_least_step(
    tmp_path, machine, caplog
):
    scene = new_scene(tmp_path, "Live")
    with (tmp_path / SCENES_DIR / scene / FRAMES_FILE).open("a") as file:
        # Confirmed, but out of range in UTC: next_stamp cannot use it.
        file.write("0,000000.jpg,5.0,0001-01-01T00:00:00+01:00,1,0\n")

    with caplog.at_level(
        logging.ERROR, logger="zeitmaschine.recorder.recorder"
    ):
        Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    frame = frames(tmp_path, scene)[-1]
    assert (frame.elapsed_s, frame.gap_before) == (
        5.0 + MIN_RESTART_STEP_S,
        True,
    )
    assert "time stamp from the last frame on" in caplog.text


def test_l8_naive_start_wall_is_ignored_with_a_log_line(
    tmp_path, machine, caplog
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    scene_dir = tmp_path / SCENES_DIR / scene
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    machine.confirmed = False
    rec.tick()
    naive = START.replace(tzinfo=None) - timedelta(hours=5)
    write_scene_meta(scene_dir, SceneMeta("Live", True, 10.0, start_wall=naive))
    machine.confirmed = True
    machine.advance(1000)

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.recorder.recorder"
    ):
        Recorder(tmp_path, FakeCamera(), machine=machine).tick()

    # Without a usable start the restart counts on the least step (L8).
    assert frames(tmp_path, scene)[-1].elapsed_s == MIN_RESTART_STEP_S
    assert "without UTC offset" in caplog.text


# --- Back-filling: clock.csv ------------------------------------------------

# The system clock before network time confirms it: wrong, never shown.
STALE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def real_time(mono):
    """The real time at a monotonic time of FakeMachine (START at 1000 s)."""
    return START + timedelta(seconds=mono - 1000.0)


def unconfirmed(machine):
    """A Pi booted without network: its clock is stale."""
    machine.confirmed, machine.wall = False, STALE


def network_time(machine):
    """Network time sets the clock right and confirms it."""
    machine.confirmed, machine.wall = True, real_time(machine.mono)


def capture(rec, machine, count):
    """count frames, 10 s apart in a scene of that interval; their
    monotonic times."""
    monos = []
    for _ in range(count):
        monos.append(machine.mono)
        rec.tick()
        machine.advance(10)
    return monos


def clock_lines(data_dir, scene):
    """A scene's clock.csv."""
    return read_clock(data_dir / SCENES_DIR / scene)


def run_indices(data_dir, scene):
    """The index of each run line in a scene's clock.csv."""
    return [
        line.index
        for line in clock_lines(data_dir, scene)
        if isinstance(line, RunLine)
    ]


def backfilled(data_dir, scene):
    """(wall, wall_confirmed) of a scene's frames, back-filled."""
    entries = backfill(frames(data_dir, scene), clock_lines(data_dir, scene))
    return [(entry.wall, entry.wall_confirmed) for entry in entries]


def test_l9_the_first_frame_after_a_take_up_gets_a_run_line_before_its_line(
    tmp_path, machine, monkeypatch
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    real_write = recorder.write_frame
    seen = []

    def write_frame(scene_dir, index, jpeg, stamp):
        seen.append((index, index in run_indices(tmp_path, scene)))
        real_write(scene_dir, index, jpeg, stamp)

    monkeypatch.setattr(recorder, "write_frame", write_frame)
    capture(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 2)
    machine.advance(100)
    capture(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 2)

    assert seen == [(0, True), (1, False), (2, True), (3, False)]
    assert run_indices(tmp_path, scene) == [0, 2]


def test_l9_a_frame_after_the_stamp_fallback_gets_a_run_line(
    tmp_path, machine, monkeypatch
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    real_next = recorder.next_stamp
    calls = []

    def failing_second(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise ValueError("unusable")
        return real_next(*args, **kwargs)

    monkeypatch.setattr(recorder, "next_stamp", failing_second)
    capture(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 3)

    assert run_indices(tmp_path, scene) == [0, 1]


def test_l9_after_a_fallback_frame_that_failed_the_next_frame_starts_a_run(
    tmp_path, machine, monkeypatch
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    unconfirmed(machine)
    real_next, real_write = recorder.next_stamp, recorder.write_frame
    calls = []

    def failing_third(*args, **kwargs):
        calls.append(args)
        if len(calls) == 3:
            raise ValueError("unusable")
        return real_next(*args, **kwargs)

    def write_frame(scene_dir, index, jpeg, stamp):
        if len(calls) == 3:
            raise OSError(errno.ENOSPC, "No space left on device")
        real_write(scene_dir, index, jpeg, stamp)

    monkeypatch.setattr(recorder, "next_stamp", failing_third)
    monkeypatch.setattr(recorder, "write_frame", write_frame)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    monos = capture(rec, machine, 5)
    del monos[2]  # the frame not written
    network_time(machine)
    monos += capture(rec, machine, 1)

    assert run_indices(tmp_path, scene) == [0, 2, 2]
    assert backfilled(tmp_path, scene) == [(real_time(m), True) for m in monos]


def test_l9_a_confirmation_fills_every_run_of_its_boot(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    unconfirmed(machine)
    monos = capture(
        Recorder(tmp_path, FakeCamera(), machine=machine), machine, 2
    )
    machine.advance(100)  # the recorder restarts
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    monos += capture(rec, machine, 2)
    network_time(machine)
    monos += capture(rec, machine, 1)

    assert backfilled(tmp_path, scene) == [(real_time(m), True) for m in monos]


def test_l9_a_reboot_before_the_confirmation_leaves_its_frames_unconfirmed(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    unconfirmed(machine)
    capture(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 2)
    # The monotonic clock starts anew with the boot.
    machine.boot_id, machine.mono = "boot-2", 50.0
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    capture(rec, machine, 1)
    machine.confirmed, machine.wall = True, START + timedelta(days=1)
    capture(rec, machine, 1)

    assert [confirmed for _, confirmed in backfilled(tmp_path, scene)] == [
        False,
        False,
        True,
        True,
    ]
    assert meta(tmp_path, scene).start_wall is None


def test_l9_one_confirmed_line_per_boot_also_across_a_restart(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    capture(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 2)
    machine.advance(100)
    capture(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 3)

    confirmed = [
        line
        for line in clock_lines(tmp_path, scene)
        if isinstance(line, ConfirmedLine)
    ]
    assert len(confirmed) == 1


class SettingMachine(FakeMachine):
    """Network time sets the clock right while the recorder asks."""

    network = False

    def clock_confirmed(self, _failed):
        if self.network and not self.confirmed:
            network_time(self)
        return self.confirmed


@pytest.mark.parametrize("at", ["capture", "clock check"])
def test_l9_the_confirmed_line_reads_the_clock_after_the_check(tmp_path, at):
    machine = SettingMachine()
    unconfirmed(machine)
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    machine.network = True
    if at == "clock check":
        machine.free = 0  # no capture
    machine.advance(10)
    rec.tick()

    [confirmed] = [
        line
        for line in clock_lines(tmp_path, scene)
        if isinstance(line, ConfirmedLine)
    ]
    assert confirmed == ConfirmedLine(
        "boot-1", machine.mono, real_time(machine.mono)
    )


@pytest.mark.parametrize("restart", [False, True])
def test_l9_start_wall_comes_from_the_back_filled_first_frame(
    tmp_path, machine, restart
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    unconfirmed(machine)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    first = capture(rec, machine, 2)[0]
    if restart:
        machine.advance(100)
        rec = Recorder(tmp_path, FakeCamera(), machine=machine)
        capture(rec, machine, 1)
    assert meta(tmp_path, scene).start_wall is None
    network_time(machine)
    capture(rec, machine, 2)

    assert meta(tmp_path, scene).start_wall == real_time(first)


def test_l9_without_a_boot_id_no_clock_file_is_written(tmp_path, machine):
    machine.boot_id = None  # as on macOS
    scene = new_scene(tmp_path, "Live", interval_s=10)
    unconfirmed(machine)
    capture(Recorder(tmp_path, FakeCamera(), machine=machine), machine, 2)
    machine.advance(100)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    capture(rec, machine, 1)
    network_time(machine)
    capture(rec, machine, 2)

    assert not (tmp_path / SCENES_DIR / scene / CLOCK_FILE).exists()
    assert [f.wall_confirmed for f in frames(tmp_path, scene)] == [
        False,
        False,
        False,
        True,
        True,
    ]


def full_disk_once(module, name, monkeypatch):
    """Make module.name raise a full disk on its first call only."""
    real = getattr(module, name)
    calls = []

    def failing(*args):
        calls.append(args)
        if len(calls) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(*args)

    monkeypatch.setattr(module, name, failing)


def test_l9_a_run_line_that_fails_is_written_before_the_next_frame(
    tmp_path, machine, monkeypatch
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    unconfirmed(machine)
    full_disk_once(recorder, "append_run", monkeypatch)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    monos = capture(rec, machine, 1)
    assert len(frames(tmp_path, scene)) == 1
    assert status(tmp_path)["state"] == "recording"
    assert CLOCK_FILE in status(tmp_path)["last_error"]
    monos += capture(rec, machine, 1)
    assert clock_lines(tmp_path, scene) == [RunLine("boot-1", monos[0], 0, 0.0)]
    network_time(machine)
    monos += capture(rec, machine, 1)

    assert backfilled(tmp_path, scene) == [(real_time(m), True) for m in monos]


class NtpMachine(FakeMachine):
    """Asks the real check, and systemd says network time confirmed it."""

    def __init__(self, data_dir):
        super().__init__()
        self.data_dir = data_dir

    def clock_confirmed(self, failed):
        return clock.clock_confirmed(
            self.data_dir,
            self.boot_id,
            failed=failed,
            platform="linux",
            run=lambda command, **_: subprocess.CompletedProcess(
                command, 0, "NTPSynchronized=yes\n", ""
            ),
            wall_now=self.wall_now,
        )


def has_confirmed_line(data_dir, scene):
    """Whether the scene's clock.csv has a confirmed line."""
    lines = clock_lines(data_dir, scene)
    return any(isinstance(line, ConfirmedLine) for line in lines)


def has_marker(data_dir, _scene):
    """Whether the data folder has a clock marker."""
    return read_marker(data_dir) is not None


@pytest.mark.parametrize(
    ("module", "name", "written"),
    [
        (recorder, "append_confirmed", has_confirmed_line),
        (clock, "write_atomic", has_marker),
    ],
    ids=["confirmed line", "marker"],
)
def test_l9_a_failed_clock_write_is_retried_at_the_next_check(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    tmp_path, monkeypatch, module, name, written
):
    machine = NtpMachine(tmp_path)
    scene = new_scene(tmp_path, "Live", interval_s=10)
    full_disk_once(module, name, monkeypatch)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    capture(rec, machine, 1)
    assert status(tmp_path)["state"] == "recording"
    assert "No space left" in status(tmp_path)["last_error"]
    assert not written(tmp_path, scene)
    capture(rec, machine, 1)

    assert written(tmp_path, scene)
    assert len(frames(tmp_path, scene)) == 2


# --- Preview -----------------------------------------------------------------


def request_preview(data_dir, machine, age=0.0):
    """Touch the request file as the web service does, age seconds ago."""
    path = data_dir / PREVIEW_REQUEST_FILE
    path.touch()
    stamp = machine.wall.timestamp() - age
    os.utime(path, (stamp, stamp))


def run_for(rec, machine, seconds, before_tick=lambda: None):
    """Tick for seconds of fake time, each tick waited on the fake clock."""
    end = machine.mono + seconds
    while machine.mono < end:
        before_tick()
        machine.advance(rec.tick())


def test_preview_frames_appear_once_per_period_without_a_live_scene(
    tmp_path, machine
):
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    request_preview(tmp_path, machine)

    assert tick_and_wait(rec, machine, 5) == [1.0] * 5
    assert status(tmp_path)["preview_active"]
    assert status(tmp_path)["preview_index"] == 5
    assert status(tmp_path)["state"] == "no_live_scene"
    assert (tmp_path / PREVIEW_FILE).exists()


@pytest.mark.parametrize(
    ("camera_size", "preview_size"),
    [
        ((1920, 1080), (960, 540)),
        ((1080, 1920), (540, 960)),
        ((1000, 750), (960, 720)),
        ((640, 480), (640, 480)),
    ],
)
def test_preview_is_at_most_960_px_on_the_long_side_and_never_upscaled(
    tmp_path, machine, camera_size, preview_size
):
    rec = Recorder(tmp_path, FakeCamera(*camera_size), machine=machine)
    request_preview(tmp_path, machine)
    rec.tick()

    image = simplejpeg.decode_jpeg((tmp_path / PREVIEW_FILE).read_bytes())
    assert (image.shape[1], image.shape[0]) == preview_size


class SlowCamera(FakeCamera):
    """A camera whose reads take time on the fake clock, as real ones do."""

    def __init__(self, machine, read_s):
        super().__init__()
        self.machine, self.read_s = machine, read_s

    def read(self):
        self.machine.advance(self.read_s)
        return super().read()


@pytest.mark.parametrize("read_s", [0.0, 0.05], ids=["instant", "50ms-reads"])
def test_preview_never_delays_or_moves_a_capture(tmp_path, read_s):
    def frame_times(data_dir, preview):
        machine = FakeMachine()
        scene = new_scene(data_dir, "Live", interval_s=7)
        rec = Recorder(data_dir, SlowCamera(machine, read_s), machine=machine)

        def ask():
            if preview:
                request_preview(data_dir, machine)

        run_for(rec, machine, 300, ask)
        return [(f.index, f.elapsed_s) for f in frames(data_dir, scene)]

    with_preview = frame_times(tmp_path / "a", preview=True)

    assert with_preview == frame_times(tmp_path / "b", preview=False)
    assert len(with_preview) == 43
    assert status(tmp_path / "a")["preview_index"] >= 250


def test_preview_frames_never_enter_the_live_scene(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    scene_dir = tmp_path / SCENES_DIR / scene
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)

    run_for(rec, machine, 25, lambda: request_preview(tmp_path, machine))

    assert status(tmp_path)["preview_index"] == 25
    assert [f.index for f in frames(tmp_path, scene)] == [0, 1, 2]
    assert next_free_index(scene_dir) == 3
    assert sorted(p.name for p in scene_dir.glob("*.jpg")) == [
        "000000.jpg",
        "000001.jpg",
        "000002.jpg",
    ]


def test_without_a_live_scene_the_camera_closes_once_the_request_is_stale(
    tmp_path, machine
):
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    request_preview(tmp_path, machine)

    tick_and_wait(rec, machine, int(PREVIEW_WINDOW_S))
    assert camera.is_open

    assert rec.tick() == IDLE_RECHECK_S
    assert not camera.is_open
    assert camera.opens == 1
    assert not status(tmp_path)["preview_active"]


def test_a_camera_error_during_a_preview_backs_off_and_recovers(
    tmp_path, machine
):
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    camera.unplugged = True

    delays = []
    for _ in range(3):
        request_preview(tmp_path, machine)
        delays.append(rec.tick())
        machine.advance(delays[-1])
    assert delays == [1, 2, 4]
    assert camera.opens == 3
    assert status(tmp_path)["state"] == "camera_error"
    assert "unplugged" in status(tmp_path)["last_error"]

    camera.unplugged = False
    request_preview(tmp_path, machine)
    rec.tick()
    assert status(tmp_path)["preview_index"] == 1
    assert status(tmp_path)["state"] == "no_live_scene"


def test_preview_error_never_moves_a_due_capture(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    rec.tick()
    camera.unplugged = True
    run_for(rec, machine, 10, lambda: request_preview(tmp_path, machine))

    camera.unplugged = False
    rec.tick()
    assert len(frames(tmp_path, scene)) == 2
    assert frames(tmp_path, scene)[1].elapsed_s == 10


def test_preview_ending_without_live_scene_restores_no_live_scene(
    tmp_path, machine
):
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    camera.unplugged = True
    request_preview(tmp_path, machine)
    run_for(rec, machine, PREVIEW_WINDOW_S)
    assert status(tmp_path)["state"] == "camera_error"

    rec.tick()  # the request is stale now
    assert not status(tmp_path)["preview_active"]
    assert status(tmp_path)["state"] == "no_live_scene"

    # No backoff left over: a new request gets a frame at once.
    camera.unplugged = False
    request_preview(tmp_path, machine)
    rec.tick()
    assert status(tmp_path)["preview_index"] == 1


@pytest.mark.parametrize(
    ("scene", "free_mb", "state"),
    [
        (True, 10_000, "recording"),
        (True, 1, "disk_low"),
        (False, 10_000, "no_live_scene"),
    ],
)
def test_a_good_preview_frame_restores_the_state_a_preview_error_hid(
    tmp_path, machine, scene, free_mb, state
):
    if scene:
        new_scene(tmp_path, "Live", interval_s=3600)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    machine.free = free_mb * MB
    rec.tick()
    camera.unplugged = True
    request_preview(tmp_path, machine)
    machine.advance(rec.tick())
    assert status(tmp_path)["state"] == "camera_error"

    camera.unplugged = False
    request_preview(tmp_path, machine)
    rec.tick()
    assert status(tmp_path)["preview_index"] == 1
    assert status(tmp_path)["state"] == state


@pytest.mark.parametrize(
    "age",
    [None, PREVIEW_WINDOW_S, -PREVIEW_WINDOW_S - 3600],
    ids=["absent", "stale", "from-a-clock-set-back"],
)
@pytest.mark.parametrize(
    ("interval", "expected"), [(None, IDLE_RECHECK_S), (10, 10.0)]
)
def test_an_absent_or_stale_request_leaves_the_waits_unchanged(
    tmp_path, machine, age, interval, expected
):
    if interval is not None:
        new_scene(tmp_path, "Live", interval_s=interval)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    if age is not None:
        request_preview(tmp_path, machine, age)

    assert tick_and_wait(rec, machine, 3) == [expected] * 3
    assert not (tmp_path / PREVIEW_FILE).exists()
    assert camera.reads == (0 if interval is None else 3)


def test_sigterm_during_a_preview_exits_0_with_the_camera_closed(
    tmp_path, machine, monkeypatch
):
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    request_preview(tmp_path, machine)
    real_replace = os.replace

    def replace_after_sigterm(source, target):
        if str(target).endswith(PREVIEW_FILE):
            os.kill(os.getpid(), signal.SIGTERM)
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_after_sigterm)

    assert serve(rec) == 0
    assert (tmp_path / PREVIEW_FILE).exists()
    assert not camera.is_open
    assert status(tmp_path)["state"] == "stopped"


# --- Pause (L10) --------------------------------------------------------------


def times_and_gaps(data_dir, scene):
    """(elapsed_s, gap_before) of each frame of a scene."""
    return [(f.elapsed_s, f.gap_before) for f in frames(data_dir, scene)]


def test_l10_no_frames_while_paused_and_the_status_says_so(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    pause_live(tmp_path, True)

    assert tick_and_wait(rec, machine, 12) == [IDLE_RECHECK_S] * 12
    assert len(frames(tmp_path, scene)) == 1
    assert status(tmp_path)["state"] == "paused"
    assert status(tmp_path)["live_scene"] == scene


def test_l10_a_recorder_started_on_a_paused_scene_captures_nothing(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    pause_live(tmp_path, True)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)

    tick_and_wait(rec, machine, 3)

    assert frames(tmp_path, scene) == []
    assert status(tmp_path)["state"] == "paused"


def test_l10_a_short_pause_keeps_the_schedule(tmp_path, machine):
    scene = new_scene(tmp_path, "Lang", interval_s=3600)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()  # the next capture is due an hour later
    pause_live(tmp_path, True)
    tick_and_wait(rec, machine, 2)
    pause_live(tmp_path, False)

    assert rec.tick() == 3600 - 10
    assert times_and_gaps(tmp_path, scene) == [(0.0, False)]
    assert status(tmp_path)["state"] == "recording"


def test_l10_toggling_faster_than_the_interval_gives_no_extra_frame(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=30)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    for second in range(61):
        pause_live(tmp_path, second % 2 == 1)
        rec.tick()
        machine.advance(1)

    elapsed = [f.elapsed_s for f in frames(tmp_path, scene)]
    assert elapsed == [0.0, 30.0, 60.0]


def test_l10_a_pause_longer_than_the_interval_captures_at_the_resume(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=30)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    pause_live(tmp_path, True)
    run_for(rec, machine, 47)
    pause_live(tmp_path, False)

    assert rec.tick() == 30
    assert times_and_gaps(tmp_path, scene) == [(0.0, False), (50.0, False)]


@pytest.mark.parametrize(
    ("before", "kept"),
    [("recording", "recording"), ("disk_low", "disk_low")],
)
def test_l10_the_resume_gives_back_the_state_the_pause_hid(
    tmp_path, machine, before, kept
):
    new_scene(tmp_path, "Live", interval_s=60)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    if before == "disk_low":
        machine.free = 0
    rec.tick()
    assert status(tmp_path)["state"] == before
    pause_live(tmp_path, True)
    machine.advance(rec.tick())
    assert status(tmp_path)["state"] == "paused"
    pause_live(tmp_path, False)

    rec.tick()  # long before the next capture is due

    assert status(tmp_path)["state"] == kept


def test_l10_paused_again_after_an_unexpected_error_while_paused(
    tmp_path, machine, monkeypatch
):
    new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    pause_live(tmp_path, True)
    machine.advance(rec.tick())
    real_paused = rec._paused  # pylint: disable=protected-access

    def failing_once():
        monkeypatch.setattr(rec, "_paused", real_paused)
        raise RuntimeError("einmal")

    monkeypatch.setattr(rec, "_paused", failing_once)
    machine.advance(rec.tick())
    assert status(tmp_path)["state"] == "error"

    rec.tick()

    assert status(tmp_path)["state"] == "paused"


def test_l10_the_resume_after_an_unexpected_error_is_not_error(
    tmp_path, machine, monkeypatch
):
    new_scene(tmp_path, "Live", interval_s=3600)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    pause_live(tmp_path, True)
    machine.advance(rec.tick())
    real_paused = rec._paused  # pylint: disable=protected-access

    def failing_once():
        monkeypatch.setattr(rec, "_paused", real_paused)
        raise RuntimeError("einmal")

    monkeypatch.setattr(rec, "_paused", failing_once)
    machine.advance(rec.tick())
    assert status(tmp_path)["state"] == "error"
    machine.advance(rec.tick())
    pause_live(tmp_path, False)

    rec.tick()  # long before the next capture is due

    assert status(tmp_path)["state"] == "recording"


def test_l10_a_preview_error_before_the_pause_is_not_given_back_once_fixed(
    tmp_path, machine
):
    new_scene(tmp_path, "Live", interval_s=3600)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    rec.tick()
    machine.advance(1)
    camera.unplugged = True
    request_preview(tmp_path, machine)
    rec.tick()
    assert status(tmp_path)["state"] == "camera_error"
    pause_live(tmp_path, True)
    machine.advance(1)
    rec.tick()  # paused; the preview fails again
    camera.unplugged = False
    machine.advance(5)
    request_preview(tmp_path, machine)
    rec.tick()  # a good preview frame
    assert status(tmp_path)["preview_index"] == 1
    assert status(tmp_path)["state"] == "paused"
    pause_live(tmp_path, False)
    machine.advance(1)

    rec.tick()  # long before the next capture is due

    assert status(tmp_path)["state"] == "recording"


def test_l10_a_short_pause_just_before_a_capture_does_not_delay_it(
    tmp_path, machine
):
    scene = new_scene(tmp_path, "Live", interval_s=60)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    machine.advance(57)
    pause_live(tmp_path, True)
    wait = rec.tick()
    assert wait == 3
    machine.advance(1)
    pause_live(tmp_path, False)  # at 58
    machine.advance(wait - 1)

    rec.tick()

    assert [f.elapsed_s for f in frames(tmp_path, scene)] == [0.0, 60.0]


def test_l10_pause_and_resume_keep_the_camera_retry_delay(tmp_path, machine):
    new_scene(tmp_path, "Live", interval_s=10)
    camera = FakeCamera()
    rec = Recorder(tmp_path, camera, machine=machine)
    rec.tick()
    machine.advance(10)
    camera.unplugged = True
    tick_and_wait(rec, machine, 5)  # retries after 1, 2, 4, 8, 16 s
    assert rec.tick() == 32  # the next retry 32 s later
    opened = camera.opens

    for _ in range(10):  # 4 s, far within the 32 s retry delay
        pause_live(tmp_path, True)
        rec.tick()
        machine.advance(0.2)
        pause_live(tmp_path, False)
        rec.tick()
        machine.advance(0.2)

    assert camera.opens == opened
    assert status(tmp_path)["state"] == "camera_error"
    # The retry delay holds off captures, not previews while paused.
    pause_live(tmp_path, True)
    camera.unplugged = False
    request_preview(tmp_path, machine)
    rec.tick()
    assert status(tmp_path)["preview_index"] == 1


def test_l10_resume_is_noticed_within_one_idle_recheck(tmp_path, machine):
    new_scene(tmp_path, "Live", interval_s=3600)
    pause_live(tmp_path, True)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    waits = []

    def wait(delay):
        waits.append(delay)
        if len(waits) == 3:
            rec.stop()
        machine.advance(delay)

    rec.run(wait)

    # run() waits at most this long, so a resume is seen that soon.
    assert waits == [IDLE_RECHECK_S] * 3


def test_l10_no_catch_up_burst_after_a_long_pause(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    pause_live(tmp_path, True)
    run_for(rec, machine, 100)
    pause_live(tmp_path, False)

    run_for(rec, machine, 35)

    elapsed = [f.elapsed_s for f in frames(tmp_path, scene)]
    assert elapsed == [0.0, 100.0, 110.0, 120.0, 130.0]


def test_l10_preview_is_served_while_paused(tmp_path, machine):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    pause_live(tmp_path, True)

    run_for(rec, machine, 5, lambda: request_preview(tmp_path, machine))

    assert status(tmp_path)["preview_index"] == 5
    assert status(tmp_path)["state"] == "paused"
    assert len(frames(tmp_path, scene)) == 1


@pytest.mark.parametrize(
    ("pause_s", "gap"), [(15, False), (20, False), (25, True), (300, True)]
)
def test_l8_l10_a_pause_over_two_intervals_shows_as_a_gap(
    tmp_path, machine, pause_s, gap
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    rec.tick()
    pause_live(tmp_path, True)
    rec.tick()
    machine.advance(pause_s)
    pause_live(tmp_path, False)

    rec.tick()

    assert times_and_gaps(tmp_path, scene) == [(0.0, False), (pause_s, gap)]


def test_l10_paused_survives_the_recorder_writing_start_wall(
    tmp_path, machine, monkeypatch
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)
    real_write_frame = recorder.write_frame

    def paused_from_the_web_meanwhile(*args):
        real_write_frame(*args)
        pause_live(tmp_path, True)

    monkeypatch.setattr(recorder, "write_frame", paused_from_the_web_meanwhile)
    rec.tick()  # captures, the web pauses, then start_wall is written

    written = meta(tmp_path, scene)
    assert (written.start_wall, written.paused) == (START, True)


@pytest.mark.parametrize("value", ['"ja"', "1", "{ a = 1 }", "[true]"])
def test_l10_a_bad_paused_value_is_ignored_with_a_warning(
    tmp_path, machine, caplog, value
):
    scene = new_scene(tmp_path, "Live", interval_s=10)
    toml = tmp_path / SCENES_DIR / scene / SCENE_FILE
    toml.write_text(toml.read_text() + f"paused = {value}\n")
    rec = Recorder(tmp_path, FakeCamera(), machine=machine)

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.core.scenes.format"
    ):
        tick_and_wait(rec, machine, 2)

    assert any("paused ignored" in r.message for r in caplog.records)
    assert len(frames(tmp_path, scene)) == 2
    assert status(tmp_path)["state"] == "recording"
