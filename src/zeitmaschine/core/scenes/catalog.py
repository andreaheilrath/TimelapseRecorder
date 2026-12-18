"""The scenes in memory: loading, the live scene and the display order.

The catalog loads everything into memory, so the director's calls in the
render loop never touch the disk (S10, L1, L7).
"""

import csv
import logging
import math
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from zeitmaschine.core.params import Params
from zeitmaschine.core.scenes.clock_file import (
    CLOCK_FILE,
    ClockLine,
    backfill,
    read_clock,
)
from zeitmaschine.core.scenes.format import (
    FORMAT_VERSION,
    FRAMES_FILE,
    SCENE_FILE,
    SCENES_DIR,
    VERSION_FILE,
    FileSig,
    FrameEntry,
    SceneError,
    SceneMeta,
    capture_interval,
    parse_frame,
    parse_header,
    read_recorder_status,
    read_scene_meta,
    signature,
)

logger = logging.getLogger(__name__)

_DAY_S = 86400.0


@dataclass(frozen=True)
class SceneInfo:  # pylint: disable=too-many-instance-attributes
    """A scene as the catalog knows it.

    live_fresh: the newest frame is younger than LIVE_FRISCH (L6).
    real_duration_s: recorded time from first to last frame, None without
    timestamps.
    hidden: hidden in the web interface; the player never gets such a
    scene (S11), only a catalog that includes hidden ones lists it.
    tempo: the scene's own, None for the player's default (Z1).
    """

    id: str
    title: str
    description: str | None
    frame_count: int
    is_live: bool
    live_fresh: bool
    real_duration_s: float | None
    hidden: bool = False
    tempo: int | None = None


@dataclass(frozen=True)
class FrameTime:
    """When a frame was recorded (O6, L9).

    day is the day of the recording, counted from 1; elapsed_s counts from
    the recording start; wall is local time and only shown when
    wall_confirmed.
    """

    day: int
    elapsed_s: float
    wall: datetime | None
    wall_confirmed: bool


class Scene:  # pylint: disable=too-many-instance-attributes
    """A scene folder in memory: its meta and the frames that can be shown.

    frames holds the lines of frames.csv whose JPEG exists, in file order,
    back-filled from clock.csv (L9); a frame's position in this list is
    its index for the director.
    generation grows with every full read of frames.csv, not with appended
    lines: a position may then hold another frame than before.
    since_start holds each frame's shown seconds since the recording
    start (L8), built with frames so the render thread only looks it up.
    """

    def __init__(self, path: Path) -> None:
        """Load the folder; raises SceneError if scene.toml is unusable."""
        self.path = path
        self.frames: list[FrameEntry] = []
        # frames as frames.csv gives them, before back-filling.
        self._raw: list[FrameEntry] = []
        self.since_start: list[float | None] = []
        # Shown minus elapsed seconds at the last confirmed frame (L8).
        self._correction = 0.0
        self._meta_sig = signature(path / SCENE_FILE)
        self.meta = read_scene_meta(path / SCENE_FILE)
        self._frames_sig: FileSig | None = None
        # Bytes of frames.csv consumed so far: complete lines only.
        self._offset = 0
        # The last of those lines, to tell an append from a rewrite.
        self._tail = b""
        self._header: list[str] | None = None
        self._line_number = 0
        self.generation = 0
        self._clock_sig: FileSig | None = None
        self._clock_lines: list[ClockLine] = []
        self._clock_error: str | None = None
        self._read_clock()
        self._read_frames()

    @property
    def id(self) -> str:
        """The scene id, which is the folder name (slug)."""
        return self.path.name

    @property
    def frames_mtime(self) -> float:
        """Modification time of frames.csv in seconds, 0 without one."""
        sig = self._frames_sig
        return 0.0 if sig is None else sig.mtime_ns / 1e9

    def frame_path(self, index: int) -> Path:
        """Path of the JPEG at a position in frames."""
        return self.path / self.frames[index].file

    def reload_if_changed(self) -> bool:
        """Pick up changes on disk after a cheap stat; True if any.

        Lines appended to frames.csv are read from where the last read
        stopped. A shrunk or replaced file is read again in full. A
        changed clock.csv back-fills every frame again from its line as
        read (L9), without reading frames.csv again. Raises SceneError if
        scene.toml became unusable.
        """
        changed = retime = False
        meta_sig = signature(self.path / SCENE_FILE)
        if meta_sig != self._meta_sig:
            meta = read_scene_meta(self.path / SCENE_FILE)
            changed = meta != self.meta
            retime = meta.start_wall != self.meta.start_wall
            self.meta, self._meta_sig = meta, meta_sig
        # Before frames.csv, so frame lines read below see the run lines
        # written before them. A run line written between the two reads
        # changes clock.csv, so the next call fills that frame again.
        frames = self.frames
        if self._read_clock():
            # From the lines as read: no fill stays that the lines of a
            # shrunk or replaced clock.csv no longer give.
            frames = backfill(self._raw, self._clock_lines)
            retime = retime or frames != self.frames
        if retime:
            # New lists, not changed ones: the render thread reads them
            # without a lock. Positions stay, so generation does too.
            self.since_start = self._times(frames, 0.0)
            self.frames = frames
            changed = True
        return self._read_frames() or changed

    def _read_frames(self) -> bool:
        old, sig = self._frames_sig, signature(self.path / FRAMES_FILE)
        if sig == old:
            return False
        if (
            old
            and sig
            and sig.ino == old.ino
            and sig.size > old.size
            and self._tail_intact()
        ):
            raw = self._with_jpeg(self._read_lines(), self._has_file)
            new = backfill(raw, self._clock_lines)
            # Times first: the render thread looks up a frame's time only
            # for an index both lists hold.
            self.since_start.extend(self._times(new, self._correction))
            self.frames.extend(new)
            self._raw.extend(raw)
            changed = bool(new)
        else:
            previous = self.frames
            self.generation += 1
            self._offset, self._header, self._line_number = 0, None, 0
            self._tail = b""
            raw = []
            if sig is not None:
                lines = self._read_lines()
                # Listed after reading: the recorder renames each JPEG
                # before appending its line, so every line read has its
                # JPEG in this listing. One listing, not a stat per frame.
                names = set(os.listdir(self.path))
                raw = self._with_jpeg(lines, names.__contains__)
            frames = backfill(raw, self._clock_lines)
            self.since_start = self._times(frames, 0.0)
            self.frames, self._raw = frames, raw
            changed = self.frames != previous
        # Only after a successful read, so a failed one is tried again.
        self._frames_sig = sig
        return changed

    def _read_clock(self) -> bool:
        """Read clock.csv again if it changed; True if it was read.

        An unreadable file keeps the lines read before and is tried again
        on the next call; the scene still loads (S10).
        """
        try:
            sig = signature(self.path / CLOCK_FILE)
            if sig == self._clock_sig:
                return False
            lines = read_clock(self.path)
        except OSError as error:
            # Logged once, not on every refresh.
            if str(error) != self._clock_error:
                logger.warning(
                    "%s: %s not read, kept as it was: %s",
                    self.id,
                    CLOCK_FILE,
                    error,
                )
            self._clock_error = str(error)
            return False
        self._clock_sig, self._clock_lines = sig, lines
        self._clock_error = None
        return True

    def _times(
        self, entries: list[FrameEntry], correction: float
    ) -> list[float | None]:
        """L8: the shown seconds since the start, never running backwards.

        A confirmed frame shows its wall time since the start. elapsed_s
        lags behind by an outage counted without a confirmed clock, so a
        later unconfirmed frame adds the lag of the confirmed one before
        it: elapsed_s alone could show an earlier day than that frame.
        """
        start, times = self.meta.start_wall, []
        for entry in entries:
            shown = _wall_since_start(start, entry)
            if shown is None:
                if entry.elapsed_s is not None:
                    shown = entry.elapsed_s + correction
            elif entry.elapsed_s is not None:
                correction = shown - entry.elapsed_s
            times.append(shown)
        self._correction = correction
        return times

    def _has_file(self, name: str) -> bool:
        return (self.path / name).is_file()

    def _tail_intact(self) -> bool:
        """Whether the last line read still ends where reading stopped.

        Same inode and a larger size can also be a file rewritten in place
        or a recreated folder that got the old inode back.
        """
        with (self.path / FRAMES_FILE).open("rb") as file:
            file.seek(self._offset - len(self._tail))
            return file.read(len(self._tail)) == self._tail

    def _read_lines(self) -> list[FrameEntry]:
        """Parse the complete lines after the offset.

        A partial last line waits for a later call, once it is complete.
        """
        with (self.path / FRAMES_FILE).open("rb") as file:
            file.seek(self._offset)
            data = file.read()
        complete = data[: data.rfind(b"\n") + 1]
        self._offset += len(complete)
        if complete:
            self._tail = complete[complete.rfind(b"\n", 0, -1) + 1 :]
        entries = []
        for raw in complete.split(b"\n")[:-1]:
            self._line_number += 1
            if self._header is None:
                self._header = parse_header(raw)
                continue
            try:
                entry = parse_frame(raw, self._header)
            except (ValueError, csv.Error) as error:
                logger.warning(
                    "%s: line %d of %s skipped: %s",
                    self.id,
                    self._line_number,
                    FRAMES_FILE,
                    error,
                )
                continue
            entries.append(entry)
        return entries

    def _with_jpeg(
        self, entries: list[FrameEntry], exists: Callable[[str], bool]
    ) -> list[FrameEntry]:
        kept = [entry for entry in entries if exists(entry.file)]
        if len(kept) < len(entries):
            logger.warning(
                "%s: %d frame lines without their JPEG dropped",
                self.id,
                len(entries) - len(kept),
            )
        return kept


def load_scene(path: Path) -> Scene:
    """Load a scene folder; raises SceneError if scene.toml is unusable."""
    return Scene(path)


class NewestFrameAge:  # pylint: disable=too-few-public-methods
    """Age of the live scene's newest frame on the player's own clock (L6).

    Counted from when the player first saw it: the scene's frame count grew
    or the recorder's last_capture_index changed. Until the first such
    sighting the caller's estimate stands in. No wall clock is trusted
    beyond that estimate, which compares two times of the same clock.
    """

    def __init__(self) -> None:
        self._scene_id: str | None = None
        self._frame_count = 0
        self._capture_index: int | None = None
        self._seen_at: float | None = None

    def update(  # pylint: disable=too-many-arguments
        self,
        scene_id: str,
        frame_count: int,
        capture_index: int | None,
        now: float,
        estimate_s: float,
    ) -> float:
        """The age at now, from the live scene as it is now.

        capture_index is None when the status names no frame of this scene.
        """
        if scene_id != self._scene_id:
            self._scene_id, self._seen_at = scene_id, None
            self._capture_index = capture_index
        elif frame_count > self._frame_count or capture_index not in (
            None,
            self._capture_index,
        ):
            self._seen_at = now
        self._frame_count = frame_count
        if capture_index is not None:
            self._capture_index = capture_index
        return estimate_s if self._seen_at is None else now - self._seen_at


class Catalog:  # pylint: disable=too-many-instance-attributes
    """The director's catalog of the scenes in a data folder.

    The constructor and refresh() read the disk; scenes() and frame_time()
    only read memory. Problems are logged when they first appear.
    recorder_status and live_age_s are as the last refresh() found them.
    clock is monotonic, wall_clock the system clock; both for tests.
    Hidden scenes are left out (S11) unless include_hidden, which the web
    interface sets; live_age_s follows the live scene either way.
    """

    def __init__(
        self,
        data_dir: Path,
        *,
        live_frisch_intervalle: float = Params.live_frisch_intervalle,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        include_hidden: bool = False,
    ) -> None:
        self._data_dir = data_dir
        self._include_hidden = include_hidden
        self._scenes_dir = data_dir / SCENES_DIR
        self._scenes: dict[str, Scene] = {}
        self._infos: tuple[SceneInfo, ...] = ()
        self._problems: set[str] = set()
        self._live_frisch_intervalle = live_frisch_intervalle
        self._clock = clock
        self._wall_clock = wall_clock
        self._newest_age = NewestFrameAge()
        self.recorder_status: dict[str, Any] | None = None
        # Seconds since the live scene's newest frame; None without one.
        self.live_age_s: float | None = None
        _check_version(data_dir)
        self.refresh()

    def scenes(self) -> Sequence[SceneInfo]:
        """The scenes in display order, live scene first (L1)."""
        return self._infos

    def frame_time(self, scene_id: str, index: int) -> FrameTime | None:
        """Time info of a frame, None without a known elapsed time."""
        scene = self._scenes.get(scene_id)
        # Bound once: a full reload in the background thread may replace
        # the lists between the check and the lookup.
        frames = scene.frames if scene is not None else []
        times = scene.since_start if scene is not None else []
        if not 0 <= index < min(len(frames), len(times)):
            return None
        entry, since_start = frames[index], times[index]
        if since_start is None:
            return None
        day = _day(scene.meta.start_wall, since_start)
        return FrameTime(day, since_start, entry.wall, entry.wall_confirmed)

    def scene(self, scene_id: str) -> Scene | None:
        """The loaded scene with this id, for frame paths and live reloads."""
        return self._scenes.get(scene_id)

    def refresh(self) -> None:
        """Rescan the scenes folder and reload the scenes that changed."""
        problems: set[str] = set()
        try:
            folders = sorted(
                p
                for p in self._scenes_dir.iterdir()
                if p.is_dir() and not p.name.startswith(".")
            )
        except OSError as error:
            # Keep what is loaded: a passing error must not empty the show.
            # The status and the freshness are still reread below (L6).
            problems.add(f"scenes not listed, kept as they were: {error}")
        else:
            self._reload(folders, problems)
        self.recorder_status = read_recorder_status(self._data_dir)
        self._infos = self._build_infos(problems)
        self._report(problems)

    def _reload(self, folders: list[Path], problems: set[str]) -> None:
        slugs = {path.name for path in folders}
        for slug in self._scenes.keys() - slugs:
            del self._scenes[slug]
        for path in folders:
            try:
                if path.name in self._scenes:
                    self._scenes[path.name].reload_if_changed()
                else:
                    self._scenes[path.name] = load_scene(path)
            except (SceneError, OSError) as error:
                self._scenes.pop(path.name, None)
                problems.add(f"scene {path.name} skipped: {error}")  # S10

    def _report(self, problems: set[str]) -> None:
        """Log the problems that are new since the last refresh."""
        for message in sorted(problems - self._problems):
            logger.warning(message)
        self._problems = problems

    def _build_infos(self, problems: set[str]) -> tuple[SceneInfo, ...]:
        live = _live_scene(list(self._scenes.values()), problems)
        self.live_age_s = None
        fresh = live is not None and self._live_fresh(live)
        shown = []
        for scene in self._scenes.values():
            if scene.meta.hidden and not self._include_hidden:
                continue  # S11
            # A live scene without frames still counts: it gets frames (L7).
            if scene.frames or scene is live:
                shown.append(scene)
            else:
                problems.add(f"scene {scene.id} skipped: no readable frames")
        shown.sort(key=lambda scene: _sort_key(scene, scene is live))
        return tuple(
            _info(scene, scene is live, fresh and scene is live)
            for scene in shown
        )

    def _live_fresh(self, live: Scene) -> bool:
        """L6: the newest frame is younger than LIVE_FRISCH."""
        status = self.recorder_status or {}
        index = status.get("last_capture_index")
        if (
            status.get("live_scene") != live.id
            or isinstance(index, bool)
            or not isinstance(index, int)
        ):
            index = None
        age = self._newest_age.update(
            live.id,
            len(live.frames),
            index,
            self._clock(),
            # One clock on both sides, so it need not be confirmed.
            self._wall_clock() - live.frames_mtime,
        )
        self.live_age_s = age if live.frames else None
        interval = capture_interval(live.meta.interval_s)
        return age < self._live_frisch_intervalle * interval


def _check_version(data_dir: Path) -> None:
    path = data_dir / VERSION_FILE
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        logger.warning("%s missing, loading anyway", path)
        return
    except OSError as error:
        logger.warning("%s unreadable, loading anyway: %s", path, error)
        return
    if text != str(FORMAT_VERSION):
        # A rolled-back player must still read data a newer one migrated.
        logger.warning(
            "%s is %r, this player knows %d; loading anyway",
            path,
            text,
            FORMAT_VERSION,
        )


def pick_live(frames_mtimes: dict[str, float]) -> str | None:
    """L1: of the scenes flagged live, the slug of the one that stays live.

    The one whose frames.csv changed last (0 for a missing one, the
    oldest); a tie goes to the slug first in order. Recorder and catalog
    both choose by this, from inputs a stat gives, so they never disagree.
    """
    return min(
        frames_mtimes,
        key=lambda slug: (-frames_mtimes[slug], slug),
        default=None,
    )


def _live_scene(scenes: list[Scene], problems: set[str]) -> Scene | None:
    """The one live scene (L1), as pick_live() chooses it."""
    marked = {scene.id: scene for scene in scenes if scene.meta.live}
    slug = pick_live({s.id: s.frames_mtime for s in marked.values()})
    if slug is None:
        return None
    if len(marked) > 1:
        others = ", ".join(s for s in marked if s != slug)
        problems.add(f"several live scenes: {slug} stays live, not {others}")
    return marked[slug]


def _sort_key(scene: Scene, is_live: bool) -> tuple[Any, ...]:
    """L1: live first, then order, then start time, then slug."""
    first = scene.frames[0] if scene.frames else None
    return order_key(scene.id, scene.meta, first, is_live)


def order_key(
    slug: str, meta: SceneMeta, first: FrameEntry | None, is_live: bool
) -> tuple[Any, ...]:
    """_sort_key() from what it reads: the meta and the first frame."""
    order = meta.order
    start = meta.start_wall
    if start is None and first is not None:
        start = first.wall
    return (
        not is_live,
        order is None,
        order or 0,
        start is None,
        0.0 if start is None else start.timestamp(),
        slug,
    )


def _wall_since_start(
    start: datetime | None, entry: FrameEntry
) -> float | None:
    """Seconds from the recording start to a frame on the confirmed clock.

    None unless the start and the frame's wall time are both confirmed.
    After a restart with an unconfirmed clock elapsed_s lags behind (L8);
    a confirmed clock next to a day count that lags would be wrong.
    """
    if start is None or not entry.wall_confirmed or entry.wall is None:
        return None
    # Timestamps, not datetimes: two times sharing one tzinfo subtract as
    # naive ones, an hour off across a DST change. A clock corrected back
    # a little after the start must not give day 0.
    return max(0.0, entry.wall.timestamp() - start.timestamp())


def _day(start: datetime | None, since_start: float) -> int:
    """O6: the calendar day of a frame, 1 on the date of the start.

    Without a start there is no date to count from, so a day is 24 h of
    the time since the recording start.
    """
    if start is not None:
        # Dates in the Pi's time zone, not in the offset the start was
        # stored with; from a timestamp, so the frame's date follows a DST
        # change.
        try:
            shown = datetime.fromtimestamp(start.timestamp() + since_start)
            return (shown.date() - start.astimezone().date()).days + 1
        except (OverflowError, OSError, ValueError):
            # A local date outside years 1-9999 has no calendar day, and
            # broken scene data must not stop the player (S10).
            pass
    return math.floor(since_start / _DAY_S) + 1


def _info(scene: Scene, is_live: bool, live_fresh: bool) -> SceneInfo:
    duration = None
    times = scene.since_start
    if times:
        first, duration = times[0], times[-1]
        # Without a start the first frame stands in for it.
        if scene.meta.start_wall is None:
            duration = None if None in (first, duration) else duration - first
    return SceneInfo(
        id=scene.id,
        title=scene.meta.title,
        description=scene.meta.description,
        frame_count=len(scene.frames),
        is_live=is_live,
        live_fresh=live_fresh,
        real_duration_s=duration,
        hidden=scene.meta.hidden,
        tempo=scene.meta.tempo,
    )
