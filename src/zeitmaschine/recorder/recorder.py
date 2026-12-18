# One Recorder holds the capture's state, so it stays in one module; the
# frame file helpers (write_frame, read_last_stamp) are what to move out.
# pylint: disable=too-many-lines
"""The recorder service: one camera frame per interval into the live scene.

It runs apart from the player (decision 9), so a hanging camera never
stalls playback (P5). Its writes are ordered so a power cut at any point
leaves scenes the catalog loads (P7, docs/data-format.md).
"""

import csv
import dataclasses
import json
import logging
import math
import os
import select
import shutil
import signal
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from zeitmaschine.core.clock import (
    CLOCK_MARKER_FILE,
    TIMEDATECTL_TIMEOUT_S,
    boot_id,
    clock_confirmed,
)
from zeitmaschine.core.config import Config
from zeitmaschine.core.scenes.clock_file import (
    CLOCK_FILE,
    ConfirmedLine,
    RunLine,
    append_confirmed,
    append_run,
    backfill,
    read_clock,
)
from zeitmaschine.core.scenes.edit import live_scenes
from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    MAX_INTERVAL_S,
    META_LOCK,
    MIN_INTERVAL_S,
    PREVIEW_FILE,
    PREVIEW_REQUEST_FILE,
    SCENE_FILE,
    STATUS_FILE,
    STATUS_REWRITE_S,
    FrameEntry,
    SceneError,
    SceneMeta,
    append_frame,
    capture_interval,
    create_frames_file,
    fsync_dir,
    lock_file,
    next_index,
    parse_frame,
    read_scene_meta,
    write_scene_meta,
)
from zeitmaschine.recorder.camera import Camera, CameraError, OpenCvCamera
from zeitmaschine.recorder.recording_clock import (
    MIN_RESTART_STEP_S,
    Stamp,
    next_stamp,
)

logger = logging.getLogger(__name__)

# Held for the recorder's lifetime: a second one would reuse indices.
RECORDER_LOCK = ".recorder.lock"
JPEG_QUALITY = 80  # as the old recorder
# How often the recorder looks again for a (new) live scene, at the latest.
IDLE_RECHECK_S = 5.0
# Camera retries wait 1, 2, 4 ... seconds, at most this long.
MAX_BACKOFF_S = 60.0
# A preview runs while the request file's mtime is this close to the clock.
PREVIEW_WINDOW_S = 10.0
# About one preview frame per this many seconds: enough to aim the camera.
PREVIEW_PERIOD_S = 1.0
# Enough for a phone screen, small enough to fetch once a second.
PREVIEW_MAX_SIDE = 960
PREVIEW_JPEG_QUALITY = 70
# How often clock_confirmed in the status is asked anew besides at a
# capture: timedatectl is a process start, too dear for every tick, and
# the service screen re-reads the status only every 2 s anyway.
CLOCK_CHECK_S = 10.0
_MB = 1024 * 1024
# Stands in for a frame line's missing or naive wall time. next_stamp
# reads last.wall only when last.wall_confirmed, which such a line is not.
_NO_WALL = datetime.fromtimestamp(0, UTC)


# --- Machine -----------------------------------------------------------------


class Machine:
    """The clocks and the disk as the recorder reads them; tests fake it.

    boot_id is None where there is none (macOS): then no clock.csv line
    is written.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        # Read once: only a reboot changes it, and that ends this process.
        self.boot_id = boot_id()

    def monotonic(self) -> float:
        """Seconds on a clock that never jumps."""
        return time.monotonic()

    def wall_now(self) -> datetime:
        """The system clock with the UTC offset in force now."""
        return datetime.now().astimezone()

    def clock_confirmed(self, failed: Callable[[OSError], object]) -> bool:
        """Whether the system clock is confirmed in this boot (L9).

        failed gets the error of a marker that could not be written.
        """
        return clock_confirmed(self._data_dir, self.boot_id, failed=failed)

    def free_bytes(self, path: Path) -> int:
        """Free space on the file system holding path."""
        return shutil.disk_usage(path).free


# --- Frames on disk ----------------------------------------------------------


def _inode(folder: Path) -> int | None:
    """The folder's inode, None if it cannot be read."""
    try:
        return folder.stat().st_ino
    except OSError:
        return None


def write_frame(scene_dir: Path, index: int, jpeg: bytes, stamp: Stamp) -> None:
    """Store a frame so that a power cut at any point leaves it loadable.

    The JPEG is whole under its final name before its line is appended. A
    crash before the rename leaves a dot temp file that the reader ignores
    and the next frame of the same index overwrites; one after it leaves an
    orphan JPEG that the reader ignores and next_index() skips, so its
    index is never used again.
    """
    name = f"{index:06d}.jpg"
    tmp = scene_dir / f".{name}.tmp"
    with tmp.open("wb") as file:
        file.write(jpeg)
        file.flush()
        os.fsync(file.fileno())
    os.rename(tmp, scene_dir / name)
    # The rename must be durable before a line can point to the file.
    fsync_dir(scene_dir)
    append_frame(
        scene_dir,
        FrameEntry(
            index,
            name,
            stamp.elapsed_s,
            stamp.wall,
            stamp.wall_confirmed,
            stamp.gap_before,
        ),
    )


def read_last_stamp(scene_dir: Path) -> tuple[Stamp | None, bool]:
    """The stamp of the last frame line with a usable elapsed_s.

    Also whether frames.csv has any frame line at all. A last line without
    its newline counts if it is whole: its last field, gap_before, is one
    character, so a cut line lacks it. A missing or naive wall time makes
    the stamp unconfirmed. Bad content never raises.
    """
    try:
        lines = (scene_dir / FRAMES_FILE).read_bytes().split(b"\n")
    except FileNotFoundError:
        return None, False
    header = _row(lines[0]) or []
    rows = [raw for raw in lines[1:] if raw.strip()]
    for raw in reversed(rows):
        stamp = _line_stamp(header, raw)
        if stamp is not None:
            return stamp, True
    return None, bool(rows)


def _line_stamp(header: list[str], raw: bytes) -> Stamp | None:
    row = _row(raw)
    if row is None or len(row) != len(header):
        return None
    return _stamp(dict(zip(header, row)))


def _row(raw: bytes) -> list[str] | None:
    try:
        return next(csv.reader([raw.decode("utf-8")]), None)
    except (UnicodeDecodeError, csv.Error):
        return None


def _stamp(fields: dict[str, str]) -> Stamp | None:
    gap = fields.get("gap_before")
    try:
        elapsed = float(fields.get("elapsed_s", ""))
    except ValueError:
        return None
    if gap not in ("0", "1") or not (math.isfinite(elapsed) and elapsed >= 0):
        return None
    wall = _aware_time(fields.get("wall", ""))
    confirmed = wall is not None and fields.get("wall_confirmed") == "1"
    return Stamp(elapsed, wall or _NO_WALL, confirmed, gap == "1")


def _aware_time(text: str) -> datetime | None:
    """text as a time with a UTC offset, else None."""
    try:
        when = datetime.fromisoformat(text)
        when.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return when if when.utcoffset() is not None else None


# --- Recorder ----------------------------------------------------------------


class Recorder:  # pylint: disable=too-many-instance-attributes
    """Captures into the live scene; tick() does one step, run() loops.

    Problems (no live scene, disk low, camera, write errors) are logged when
    they change and shown in recorder-status.json; none ends the run.
    """

    def __init__(
        self,
        data_dir: Path,
        camera: Camera,
        min_free_mb: int = 500,
        machine: Machine | None = None,
    ) -> None:
        self._data_dir = data_dir
        self._camera = camera
        self._min_free = min_free_mb * _MB
        self._machine = machine or Machine(data_dir)
        self.stop_requested = False
        self._camera_open = False
        self._backoff = 0.0
        self._retry_at = -math.inf
        # Per scene: taken up anew whenever the live scene changes. "" is
        # no slug, so the first tick takes up the live scene or its lack.
        self._scene_id: str | None = ""
        # The live folder's inode: a scene deleted in the web interface
        # frees its slug, and a new scene may take it before the next tick.
        self._scene_ino: int | None = None
        self._scene_dir: Path | None = None
        self._due = -math.inf
        self._index: int | None = None
        self._last: Stamp | None = None
        self._last_mono: float | None = None
        self._earlier_lines = False
        self._start_pending = False
        # The first frame is unconfirmed and its run is of this boot: the
        # start comes once this recorder confirms the run (L9).
        self._start_waits = False
        # clock.csv of the live scene for this boot: whether it has a run
        # line and a confirmed line, and the runs not written yet, as
        # append_run() takes them, retried before each frame line.
        self._run_written = False
        self._confirmed_written = False
        self._pending_runs: list[tuple[float, int, float]] = []
        # Until a frame line is written, each frame announces its run anew:
        # one on the index of a failed frame never counts to that one's run.
        self._run_due = False
        # Whether the live scene's pause was taken up (L10), and the state
        # it hides, given back on the resume.
        self._in_pause = False
        self._before_pause: str | None = None
        # What was logged last, so a repeat is not logged again.
        self._ignored_start: datetime | None = None
        self._clamped_interval: float | None = None
        self._several_live = ""
        self._start_error = ""
        self._clock_error = ""
        self._preview_error = ""
        self._preview_due = -math.inf
        # Apart from the capture's, so a preview error never moves a capture.
        self._preview_backoff = 0.0
        self._preview_retry_at = -math.inf
        # The state a preview's camera_error hides, given back once the
        # camera works for the preview again.
        self._before_preview_error: str | None = None
        self.status: dict[str, Any] = dict.fromkeys(
            (
                "state",
                "live_scene",
                "interval_s",
                "last_capture_wall",
                "last_capture_wall_confirmed",
                "last_capture_index",
                "last_error",
                "last_error_wall",
                "free_disk_mb",
                "clock_confirmed",
                "camera_backend",
                "camera_width",
                "camera_height",
            )
        )
        self.status.update(preview_active=False, preview_index=0)
        self._written_status: dict[str, Any] = {}
        self._status_due = -math.inf
        self._clock_due = -math.inf

    def stop(self) -> None:
        """Ask run() to return after the step under way; signal-safe."""
        self.stop_requested = True

    def run(self, wait: Callable[[float], object] = time.sleep) -> None:
        """Tick until stop(); wait(seconds) sleeps between ticks."""
        try:
            while not self.stop_requested:
                delay = self.tick()
                if not self.stop_requested:
                    # Never longer, so a `scene new` is noticed soon even
                    # in a scene with a long interval.
                    wait(min(delay, IDLE_RECHECK_S))
        finally:
            self._camera.close()
            self.status["state"] = "stopped"
            self._write_status()

    def tick(self) -> float:
        """Capture if a frame is due; returns the seconds to the next tick."""
        try:
            delay = self._step()
            if self._start_pending:
                self._start_pending = not self._write_start_wall()
            delay = self._check_clock(delay)
            # After the capture, so a preview grab never delays one due now.
            return self._preview(delay)
        except Exception as error:  # pylint: disable=broad-exception-caught
            # The last resort: an error nobody foresaw must not end the
            # service, or the installation stops recording unnoticed.
            self._problem("error", f"unexpected: {error!r}", error)
            self._backoff = min(2 * self._backoff or 1.0, MAX_BACKOFF_S)
            return self._backoff
        finally:
            self._write_status()

    # One return per reason to wait, each with its own delay.
    def _step(self) -> float:  # pylint: disable=too-many-return-statements
        scene = self._live_scene()
        if scene is None:
            return IDLE_RECHECK_S
        scene_dir, meta = scene
        if meta.paused:
            return self._paused()
        if self._in_pause:
            self._resumed()
        now = self._machine.monotonic()
        if now < self._due:
            return self._due - now
        interval = self._interval(meta.interval_s)
        self.status["interval_s"] = interval
        if not self._disk_ok():
            self._due = now + interval
            return interval
        if now < self._retry_at:
            return self._retry_at - now
        # Before the wall clock: a sync in between then gives a correct
        # wall time marked unconfirmed, never a stale one marked confirmed.
        confirmed = self._clock_confirmed(now)
        try:
            frame = self._read_frame()
        except CameraError as error:
            self._before_preview_error = None  # the capture's error now
            self._backoff = self._camera_failed(error, self._backoff)
            self._retry_at = now + self._backoff
            return self._backoff
        self._backoff, self._retry_at = 0.0, -math.inf
        wall, mono = self._machine.wall_now(), self._machine.monotonic()
        # Scheduled from the capture, so a late one is followed by the next
        # one an interval later, not by a burst to catch up.
        self._due = mono + interval
        stamp, starts_run = self._stamp(
            meta.start_wall, interval, wall, confirmed, mono
        )
        self._capture(scene_dir, frame, stamp, mono, starts_run)
        if confirmed:
            self._confirm()  # after the frame's run line
        return interval

    def _check_clock(self, delay: float) -> float:
        """Keep clock_confirmed in the status fresh without captures, for
        the service screen (E6, L9): no camera, disk low or no scene.

        Returns the delay less the check's time, so the next capture keeps
        its time. A check that might run into it waits instead, as the
        capture checks the clock itself; for one period at most, so short
        waits without captures (disk low, 1 s interval) cannot starve it.
        """
        now = self._machine.monotonic()
        soon = delay <= TIMEDATECTL_TIMEOUT_S
        if now < self._clock_due or (
            soon and now < self._clock_due + CLOCK_CHECK_S
        ):
            return delay
        if self._clock_confirmed(now):
            self._confirm()
        return max(0.0, delay - (self._machine.monotonic() - now))

    def _clock_confirmed(self, now: float) -> bool:
        confirmed = self._machine.clock_confirmed(self._marker_failed)
        self.status["clock_confirmed"] = confirmed
        self._clock_due = now + CLOCK_CHECK_S
        return confirmed

    def _marker_failed(self, error: OSError) -> None:
        # The clock counts as confirmed anyway; the next check retries.
        self._clock_error = self._report_aside(
            f"{CLOCK_MARKER_FILE} not written: {error}", self._clock_error
        )

    def _confirm(self) -> None:
        """Write this boot's confirmed line into the live scene, once.

        Only once the scene has a run line of this boot, which back-filling
        anchors its frames to (L9). Called after a check found the clock
        confirmed, so the wall time read here is a confirmed one.
        """
        if not self._run_written or self._confirmed_written:
            return
        mono, wall = self._machine.monotonic(), self._machine.wall_now()
        if self._append_clock(append_confirmed, mono, wall) is None:
            self._confirmed_written = True
            if self._start_waits:
                self._start_pending, self._start_waits = True, False

    def _write_runs(self) -> None:
        """Append the pending run lines in order; the rest stay pending. One
        refused (ValueError) is dropped: a retry would only block the rest."""
        while self._pending_runs:
            error = self._append_clock(append_run, *self._pending_runs[0])
            if error is not None and not isinstance(error, ValueError):
                return
            del self._pending_runs[0]
            self._run_written = self._run_written or error is None

    def _append_clock(
        self, append: Callable[..., None], *fields: Any
    ) -> Exception | None:
        """append(scene_dir, boot_id, *fields) into clock.csv; its error.

        A failure never stops capturing: it is reported, and the caller
        decides whether to keep the line for the next try.
        """
        scene_dir = self._scene_dir
        assert scene_dir is not None
        try:
            append(scene_dir, self._machine.boot_id, *fields)
        except (OSError, SceneError, ValueError) as error:
            self._clock_error = self._report_aside(
                f"{scene_dir.name}: {CLOCK_FILE} not written: {error}",
                self._clock_error,
            )
            return error
        return None

    def _paused(self) -> float:
        """L10: no capture while the live scene is paused.

        The schedule stays: after a pause shorter than the time left to the
        next capture, that capture comes when it was due anyway, so pausing
        and resuming never brings a frame forward. After a longer one it is
        overdue, and the first tick after the resume captures. _last_mono
        stays, so a pause of more than two intervals marks the gap (L8).
        """
        state = self.status["state"]
        if not self._in_pause:
            # Once, not per tick: a preview's camera_error stays until a
            # good preview frame gives "paused" back.
            logger.info("%s paused; no capture until resumed", self._scene_id)
            if state == "camera_error" and self._before_preview_error:
                # A preview's error: the state it hides is the one to give
                # back. If the camera still fails, the next preview says so.
                state = self._before_preview_error
            self._before_pause = state
            self.status["state"] = "paused"
            self._in_pause = True
        elif state == "error":
            # An unexpected error in a paused tick (tick()): "paused" again
            # for the rest of the pause, and what it hid stays for later.
            self.status["state"] = "paused"
        # _retry_at stays, so a capture after the resume still waits for
        # it; previews ignore it meanwhile (_next_grab). A capture due
        # before the next recheck is not delayed by a resume in between.
        now = self._machine.monotonic()
        if now < self._due:
            return min(IDLE_RECHECK_S, self._due - now)
        return IDLE_RECHECK_S

    def _resumed(self) -> None:
        """Give back the state the pause hid; the next capture sets its own.

        Else "paused" would stay until the next capture, up to an interval.
        """
        logger.info("%s resumed", self._scene_id)
        if self.status["state"] == "paused":
            self.status["state"] = self._before_pause
        if self._before_preview_error == "paused":
            self._before_preview_error = self._before_pause
        self._in_pause = False

    def _camera_failed(self, error: CameraError, backoff: float) -> float:
        """Close the camera and report; returns the next, doubled backoff."""
        self._close_camera()
        self._problem("camera_error", f"camera: {error}")
        return min(2 * backoff or 1.0, MAX_BACKOFF_S)

    def _close_camera(self) -> None:
        self._camera.close()
        self._camera_open = False

    def _preview(self, delay: float) -> float:
        """Grab a preview frame if requested and due; returns the wait.

        Never through _capture, so no preview frame reaches a scene. Without
        a request the wait is the capture's, unchanged.
        """
        requested = self._preview_requested()
        if requested != self.status["preview_active"]:
            logger.info("preview %s", "on" if requested else "off")
            self.status["preview_active"] = requested
            self._preview_backoff, self._preview_retry_at = 0.0, -math.inf
            if not requested and self._scene_id is None:
                self._close_camera()  # opened for the preview alone
                self._end_preview_error()
        if not requested:
            return delay
        now = self._machine.monotonic()
        if now >= self._next_grab():
            self._preview_due = now + PREVIEW_PERIOD_S
            try:
                frame = self._read_frame()
            except CameraError as error:
                if self.status["state"] != "camera_error":
                    self._before_preview_error = self.status["state"]
                self._preview_backoff = self._camera_failed(
                    error, self._preview_backoff
                )
                self._preview_retry_at = now + self._preview_backoff
            else:
                self._preview_backoff, self._preview_retry_at = 0.0, -math.inf
                self._end_preview_error()
                self._write_preview(frame)
        # The capture's delay was measured before the grab; without taking
        # the grab off, every capture would come that much later.
        later = self._machine.monotonic()
        return max(0.0, min(delay - (later - now), self._next_grab() - later))

    def _next_grab(self) -> float:
        # A capture error holds off grabs too: it closed the camera. Not
        # while paused, when no capture is tried that the grab could hurt.
        retry_at = -math.inf if self._in_pause else self._retry_at
        return max(self._preview_due, retry_at, self._preview_retry_at)

    def _end_preview_error(self) -> None:
        """Give back the state a preview error hid, unless a newer one is set.

        Else one failed preview read could show camera_error until the next
        capture, up to a day away.
        """
        if (
            self.status["state"] == "camera_error"
            and self._before_preview_error
        ):
            self.status["state"] = self._before_preview_error
        self._before_preview_error = None

    def _preview_requested(self) -> bool:
        try:
            mtime = (self._data_dir / PREVIEW_REQUEST_FILE).stat().st_mtime
        except OSError:
            return False
        # Both sides read the one system clock. A stamp far ahead of it
        # dates from before the clock was set back: it must not keep the
        # camera busy until the clock catches up.
        age = self._machine.wall_now().timestamp() - mtime
        return abs(age) < PREVIEW_WINDOW_S

    def _write_preview(self, frame: np.ndarray) -> None:
        """Replace preview.jpg atomically; not fsynced, it is a moment."""
        path = self._data_dir / PREVIEW_FILE
        tmp = path.with_name(f".{PREVIEW_FILE}.tmp")
        try:
            height, width = frame.shape[:2]
            long_side = max(height, width)
            if long_side > PREVIEW_MAX_SIDE:
                scale = PREVIEW_MAX_SIDE / long_side
                size = (round(width * scale), round(height * scale))
                frame = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
            ok, jpeg = cv2.imencode(
                ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, PREVIEW_JPEG_QUALITY]
            )
            if not ok:
                raise ValueError("JPEG encoding failed")
            tmp.write_bytes(jpeg.tobytes())
            tmp.replace(path)
        # pylint: disable-next=catching-non-exception
        except (OSError, ValueError, cv2.error) as error:
            # Once per distinct error, not once a second.
            message = f"{path} not written: {error}"
            if message != self._preview_error:
                logger.warning("%s", message)
            self._preview_error = message
            return
        self._preview_error = ""
        self.status["preview_index"] += 1

    def _disk_ok(self) -> bool:
        try:
            free = self._machine.free_bytes(self._data_dir)
        except OSError as error:
            self._problem("disk_error", f"free space unknown: {error}")
            return False
        self.status["free_disk_mb"] = free // _MB
        if free < self._min_free:
            self._problem(
                "disk_low",
                f"capture paused: {free // _MB} MB free, below"
                f" {self._min_free // _MB} MB",
            )
            return False
        return True

    def _live_scene(self) -> tuple[Path, SceneMeta] | None:
        live = live_scenes(self._data_dir)
        several = ", ".join(folder.name for folder, _ in live[1:])
        if several and several != self._several_live:
            logger.warning(
                "several live scenes: recording into %s, not into %s",
                live[0][0].name,
                several,
            )
        self._several_live = several
        scene = live[0] if live else None
        name = scene[0].name if scene else None
        ino = _inode(scene[0]) if scene else None
        if name == self._scene_id and None in (ino, self._scene_ino):
            # Unreadable for once, now or at the take-up: no change.
            ino = ino if ino is not None else self._scene_ino
            self._scene_ino = ino
        if (name, ino) != (self._scene_id, self._scene_ino):
            self._take_up(scene)
            self._scene_ino = ino
        return scene

    def _take_up(self, scene: tuple[Path, SceneMeta] | None) -> None:
        """Start on a newly live scene, or idle without one."""
        if scene is None:
            logger.warning("no live scene; idle until `scene new`")
            self.status["state"] = "no_live_scene"
            self._start_pending = False
        else:
            scene_dir, meta = scene
            # Before anything is set: if this fails, the next tick takes
            # the scene up anew.
            if not (scene_dir / FRAMES_FILE).exists():
                create_frames_file(scene_dir)  # live, so it gets frames (L7)
            self._last, self._earlier_lines = read_last_stamp(scene_dir)
            self._start_pending = meta.start_wall is None
            logger.info("recording into scene %s", scene_dir.name)
        self._scene_dir = scene[0] if scene else None
        self._scene_id = scene[0].name if scene else None
        self._due, self._index, self._last_mono = -math.inf, None, None
        self._start_waits = False
        self._pending_runs, self._run_due = [], False
        self._run_written, self._confirmed_written = self._clock_lines()
        self._in_pause = False
        # The capture keys describe a frame of the live scene; another
        # scene's index would read as a new frame here (L6).
        self.status.update(
            live_scene=self._scene_id,
            last_capture_wall=None,
            last_capture_wall_confirmed=None,
            last_capture_index=None,
        )

    def _clock_lines(self) -> tuple[bool, bool]:
        """Whether the live scene's clock.csv has a run line and a confirmed
        line of this boot; read once per take-up, so a recorder restart
        never writes a second confirmed line (L9)."""
        boot = self._machine.boot_id
        if self._scene_dir is None or boot is None:
            return False, False
        try:
            lines = read_clock(self._scene_dir)
        except OSError as error:
            # As if empty: a second confirmed line only repeats the first.
            self._clock_error = self._report_aside(
                f"{self._scene_dir.name}: {CLOCK_FILE} not read: {error}",
                self._clock_error,
            )
            return False, False
        ours = [line for line in lines if line.boot_id == boot]
        return (
            any(isinstance(line, RunLine) for line in ours),
            any(isinstance(line, ConfirmedLine) for line in ours),
        )

    def _interval(self, interval_s: float) -> float:
        interval = capture_interval(interval_s)
        if interval_s not in (interval, self._clamped_interval):
            logger.warning(
                "interval_s %g outside %g..%g s; capturing every %g s",
                interval_s,
                MIN_INTERVAL_S,
                MAX_INTERVAL_S,
                interval,
            )
            self._clamped_interval = interval_s
        return interval

    def _read_frame(self) -> np.ndarray:
        if not self._camera_open:
            info = self._camera.open()
            self._camera_open = True
            logger.info(
                "camera open: %s, %dx%d, %d driver buffer(s)",
                info.backend,
                info.width,
                info.height,
                info.buffers,
            )
            self.status.update(
                camera_backend=info.backend,
                camera_width=info.width,
                camera_height=info.height,
            )
        return self._camera.read()

    def _stamp(
        self,
        start: datetime | None,
        interval: float,
        wall: datetime,
        confirmed: bool,
        mono: float,
    ) -> tuple[Stamp, bool]:
        """The stamp of the frame taken now, and whether it starts a run.

        A run is a stretch of frames whose elapsed_s follows the monotonic
        clock; clock.csv anchors each run for back-filling (L9).
        """
        if start is not None and start.utcoffset() is None:
            if start != self._ignored_start:
                logger.warning(
                    "%s: start_wall %s without UTC offset ignored",
                    self._scene_id,
                    start.isoformat(),
                )
                self._ignored_start = start
            start = None
        try:
            stamp = next_stamp(
                self._last,
                last_mono=self._last_mono,
                start_wall=start,
                wall_now=wall,
                wall_confirmed=confirmed,
                mono_now=mono,
                interval_s=interval,
            )
        except (ValueError, TypeError, OverflowError) as error:
            # L8 without trusting anything else: count on the least step.
            logger.error("time stamp from the last frame on: %s", error)
            elapsed = (
                self._last.elapsed_s + MIN_RESTART_STEP_S if self._last else 0.0
            )
            stamp = Stamp(elapsed, wall, confirmed, gap_before=True)
            starts_run = True
        else:
            starts_run = self._last_mono is None
        if self._last is None and self._earlier_lines:
            # Frames without a usable time came before: mark the gap.
            stamp = dataclasses.replace(stamp, gap_before=True)
        return stamp, starts_run

    def _capture(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        scene_dir: Path,
        frame: np.ndarray,
        stamp: Stamp,
        mono: float,
        starts_run: bool,
    ) -> None:
        self._run_due = self._run_due or starts_run
        try:
            if self._index is None:
                self._index = next_index(scene_dir)
            ok, jpeg = cv2.imencode(
                ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]
            )
            if not ok:
                raise ValueError("JPEG encoding failed")
            if self._run_due and self._machine.boot_id is not None:
                self._pending_runs.append((mono, self._index, stamp.elapsed_s))
            # Before the frame line, so a power cut never leaves a frame
            # without its run. One written late, after a failure, still
            # anchors its frames: readers go by index, not line order.
            self._write_runs()
            write_frame(scene_dir, self._index, jpeg.tobytes(), stamp)
            self._run_due = False
        # pylint: disable-next=catching-non-exception
        except (OSError, ValueError, cv2.error) as error:
            # Take the index from the disk again: the frame may be half there.
            self._index = None
            self._problem("write_error", f"frame not written: {error}")
            return
        self.status.update(
            last_capture_wall=stamp.wall.isoformat(timespec="seconds"),
            last_capture_wall_confirmed=stamp.wall_confirmed,
            last_capture_index=self._index,
        )
        if self.status["state"] != "recording":
            logger.info("capturing into %s", scene_dir.name)
            self.status["state"] = "recording"
        self._last, self._last_mono = stamp, mono
        self._index += 1

    def _write_start_wall(self) -> bool:
        """Record the confirmed start from the first frame; whether done.

        From the first frame line only, so restarts measure from when the
        recording began, not from `scene new` or a later frame. Retried
        each tick until written, so a crash or failed write after the
        first frame does not lose it (P7). An unconfirmed first frame
        gives it once back-filling dates the frame (L9); while its run
        waits for this boot's confirmation, _confirm() asks again. Under
        the meta lock and read again, so a live flag changed by `scene
        new` is kept (L1).
        """
        scene_dir = self._scene_dir
        assert scene_dir is not None
        try:
            with (scene_dir / FRAMES_FILE).open("rb") as file:
                header, first = _row(file.readline()) or [], file.readline()
            if not first:
                return False  # no frame yet
            stamp = _line_stamp(header, first)
            if not (stamp and stamp.elapsed_s == 0):
                return True  # the start is unknown for good
            if not stamp.wall_confirmed and self._pending_runs:
                return False  # its run line may come with the next frame
            start = (
                stamp.wall
                if stamp.wall_confirmed
                else self._backfilled_start(scene_dir, header, first)
            )
            if start is None:
                return True  # unknown for good, or waits for _confirm()
            with lock_file(self._data_dir / META_LOCK):
                meta = read_scene_meta(scene_dir / SCENE_FILE)
                if meta.start_wall is None:
                    write_scene_meta(
                        scene_dir, dataclasses.replace(meta, start_wall=start)
                    )
        except (SceneError, OSError) as error:
            self._start_error = self._report_aside(
                f"{scene_dir.name}: start_wall not written: {error}",
                self._start_error,
            )
            return False
        return True

    def _backfilled_start(
        self, scene_dir: Path, header: list[str], first: bytes
    ) -> datetime | None:
        """The back-filled wall time of the unconfirmed first frame line.

        None if clock.csv cannot date it (yet); sets _start_waits while
        its run is of this boot and this boot has no confirmed line.
        """
        boot = self._machine.boot_id
        if boot is None:
            return None
        try:
            entry = parse_frame(first, header)
        except (KeyError, ValueError, csv.Error):
            return None
        if entry.wall_confirmed:
            return None  # confirmed, but without a usable wall time
        lines = read_clock(scene_dir)
        filled = backfill([entry], lines)[0]
        if filled.wall_confirmed:
            return filled.wall
        # Its run, as backfill() finds it: the later of equal indices.
        runs = sorted(
            (
                line
                for line in lines
                if isinstance(line, RunLine) and line.index <= entry.index
            ),
            key=lambda run: run.index,
        )
        self._start_waits = (
            bool(runs)
            and runs[-1].boot_id == boot
            and not any(
                isinstance(line, ConfirmedLine) and line.boot_id == boot
                for line in lines
            )
        )
        return None

    def _report_aside(self, message: str, logged: str) -> str:
        """Report a failed read or write beside capturing; returns it.

        Logged unless it is the message logged last; not a state of its
        own, as capture goes on meanwhile.
        """
        if message != logged:
            logger.error("%s", message)
        self.status.update(
            last_error=message,
            last_error_wall=self._machine.wall_now().isoformat(
                timespec="seconds"
            ),
        )
        return message

    def _problem(
        self, state: str, message: str, error: Exception | None = None
    ) -> None:
        # Once per problem, not per retry; the status has the latest text.
        # An unforeseen error is logged once per distinct error, with its
        # traceback.
        if state != self.status["state"] or (
            error is not None and message != self.status["last_error"]
        ):
            logger.error("%s", message, exc_info=error)
        self.status.update(
            state=state,
            last_error=message,
            last_error_wall=self._machine.wall_now().isoformat(
                timespec="seconds"
            ),
        )

    def _write_status(self) -> None:
        """Replace the status file when it changed or is due; atomic.

        Not fsynced: it only describes the moment, and after a power cut
        the next tick writes it anew. Rewritten unchanged every
        STATUS_REWRITE_S, so its mtime tells a reader the recorder runs.
        """
        now = self._machine.monotonic()
        if self.status == self._written_status and now < self._status_due:
            return
        path = self._data_dir / STATUS_FILE
        tmp = path.with_name(f".{STATUS_FILE}.tmp")
        try:
            tmp.write_text(json.dumps(self.status, indent=2) + "\n", "utf-8")
            tmp.replace(path)
        except OSError as error:
            logger.warning("%s not written: %s", path, error)
            return
        self._written_status = dict(self.status)
        self._status_due = now + STATUS_REWRITE_S


def serve(recorder: Recorder) -> int:
    """Run until SIGTERM or SIGINT; the write under way finishes first."""
    # The handler only sets a flag, so no write is cut short; the wakeup
    # pipe ends the wait between ticks at once.
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_write, False)
    old_fd = signal.set_wakeup_fd(wake_write)
    old_handlers = {
        signum: signal.signal(signum, lambda *_: recorder.stop())
        for signum in (signal.SIGTERM, signal.SIGINT)
    }
    try:
        recorder.run(lambda delay: select.select([wake_read], [], [], delay))
    finally:
        for signum, handler in old_handlers.items():
            signal.signal(signum, handler)
        signal.set_wakeup_fd(old_fd)
        os.close(wake_read)
        os.close(wake_write)
    return 0


def record(config: Config) -> int:
    """The `record` command: capture with the configured camera.

    Refuses to start while another recorder runs on the same data folder.
    """
    config.data_dir.mkdir(parents=True, exist_ok=True)
    path = config.data_dir / RECORDER_LOCK
    try:
        lock = lock_file(path, wait=False)
    except BlockingIOError:
        logger.error("another recorder holds %s; not starting", path)
        return 1
    except OSError as error:
        logger.error("%s not locked, not starting: %s", path, error)
        return 1
    with lock:
        # The player needs the other cores (P5).
        cv2.setNumThreads(1)
        camera = OpenCvCamera(config.camera)
        return serve(Recorder(config.data_dir, camera, config.min_free_mb))
