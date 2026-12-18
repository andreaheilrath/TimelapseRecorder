"""Import the old installation's projects as scenes that are not live.

The old recorder (removed; see the git history) wrote
projects/<name>/image_<n>.jpg and stamped into each frame's top-left
pixels the seconds since its start.
Each project folder becomes the scene of its folder name; each frame keeps
its number n as its index. A run imports the numbers above the scene's
highest index, so it can be repeated while frames keep arriving and changes
nothing when none did. The sources are only ever read: frames are
hard-linked, or copied where no link can be made, as `scene import-frames`
does.
"""

import logging
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

import simplejpeg

from zeitmaschine.core.scenes.catalog import Scene, load_scene
from zeitmaschine.core.scenes.format import (
    DEFAULT_INTERVAL_S,
    MAX_INTERVAL_S,
    MIN_INTERVAL_S,
    SCENE_FILE,
    SCENES_DIR,
    Crop,
    FrameEntry,
    SceneError,
    SceneMeta,
    append_frame,
    fsync_dir,
    slugify,
)
from zeitmaschine.importers.import_frames import (
    PROGRESS_EVERY,
    end_last_line,
    open_scene,
    place,
)
from zeitmaschine.recorder.recording_clock import (
    GAP_INTERVALS,
    MIN_RESTART_STEP_S,
)

logger = logging.getLogger(__name__)

# As the old recorder named them: no leading zeros.
_IMAGE_NAME = re.compile(r"image_(0|[1-9][0-9]*)\.jpg")
# The old config.json's pixels_for_timestamp. The stamp is four squares of
# this size down the left edge (days, hours, minutes, seconds), the last
# three repeated along the top edge.
STAMP_PX = 15
# The stamp's JPEG blocks (8 px, 16 px for colour at 4:2:0) carry its
# artefacts up to the next 16 px boundary.
LEGACY_CROP = Crop(left=16, top=16)
# Decoded at 1/8 scale, each pixel is the mean of one 8x8 block. Blocks 0,
# 2, 4 and 6 of the first column (rows 0-7, 16-23, 32-39, 48-55) lie wholly
# inside the days, hours, minutes and seconds squares (rows 0-14, 15-29,
# 30-44, 45-59); blocks 2, 4 and 6 of the first row inside the repeated
# ones. At quality 80, JPEG moves a block's mean by less than 0.5, so the
# decoded values are exact.
_DAYS_BLOCK = 0
# Hours, minutes, seconds: block, scale, offset, highest value.
_SQUARES = ((2, 10, 4, 23), (4, 4, 2, 59), (6, 4, 2, 59))
# The old player inferred the interval from this many first frames.
_INTERVAL_SAMPLE = 5


@dataclass(frozen=True)
class ProjectResult:  # pylint: disable=too-many-instance-attributes
    """What a run did, or with dry_run would do, with one project folder.

    copied counts the imported frames that could not be hard-linked;
    skipped the unreadable ones left out, unstamped those of them without
    a readable time stamp. error says why the project was refused or
    stopped.
    """

    project: str
    scene_id: str
    new_scene: bool
    imported: int
    copied: int
    skipped: int
    error: str | None = None
    unstamped: int = 0


@dataclass(frozen=True)
class LegacyFrame:
    """The last frame imported into a scene: what the next one follows."""

    number: int
    stamp: int
    elapsed_s: float


class StampError(ValueError):
    """A frame without a readable time stamp: older than the stamp, say."""


class _Frame(NamedTuple):
    """A source frame read: its bytes, stamp and wall time."""

    source: Path
    number: int
    data: bytes
    stamp: int
    wall: datetime


def import_legacy(
    data_dir: Path, projects_dir: Path, dry_run: bool = False
) -> list[ProjectResult]:
    """Import each project folder in projects_dir, sorted by name.

    A project whose scene cannot be continued, or that cannot be read, is
    refused with an error log line; the others are imported. Of projects
    with the same slug, the first that has or gets the scene takes it. With
    dry_run nothing is written.
    """
    results = []
    folders = (
        path
        for path in projects_dir.iterdir()
        if path.is_dir() and not path.name.startswith(".")
    )
    owners: dict[str, str] = {}
    for project_dir in sorted(folders):
        slug = slugify(project_dir.name)
        try:
            # A dry run creates no scene the next project would clash with.
            if slug in owners:
                raise ValueError(f"scene {slug} is taken by {owners[slug]}")
            result = import_project(data_dir, project_dir, dry_run)
            results.append(result)
            scene_file = data_dir / SCENES_DIR / slug / SCENE_FILE
            if result.imported or scene_file.exists():
                owners[slug] = project_dir.name
        except (OSError, ValueError, SceneError) as error:
            logger.error("project %s refused: %s", project_dir.name, error)
            results.append(
                ProjectResult(
                    project_dir.name, slug, False, 0, 0, 0, str(error)
                )
            )
    return results


def import_project(
    data_dir: Path, project_dir: Path, dry_run: bool = False
) -> ProjectResult:
    """Import the new frames of one project folder into its scene.

    The scene is created, titled by the folder name, once a frame can be
    imported. Frames that cannot be read, or carry no readable stamp, are
    skipped and logged. Raises ValueError if a scene of the folder's slug
    exists that is live or was not imported from this folder.
    """
    scene_id = slugify(project_dir.name)
    found = _existing_scene(
        data_dir / SCENES_DIR / scene_id, project_dir, dry_run
    )
    last = None if found is None else _last_frame(found)
    numbers = _numbers(project_dir, -1 if last is None else last.number)
    scene = None
    imported = copied = unstamped = 0
    for number in numbers:
        try:
            frame = _read_frame(project_dir / f"image_{number}.jpg", number)
        except (OSError, ValueError) as error:
            logger.warning(
                "%s: image_%d.jpg skipped: %s", project_dir, number, error
            )
            unstamped += isinstance(error, StampError)
            continue
        imported += 1
        if dry_run:
            continue
        if scene is None:
            scene = open_scene(data_dir, _new_meta(project_dir, numbers))
        last, linked = _add(scene, frame, last)
        copied += not linked
        if imported % PROGRESS_EVERY == 0:
            logger.info("%s: %d frames imported", scene_id, imported)
    if unstamped:
        logger.warning(
            "%s: %d frames without a readable time stamp skipped",
            project_dir,
            unstamped,
        )
    return ProjectResult(
        project_dir.name,
        scene_id,
        found is None and imported > 0,
        imported,
        copied,
        len(numbers) - imported,
        unstamped=unstamped,
    )


def decode_stamp(data: bytes) -> int:
    """The seconds since the old recorder's start stamped into a frame.

    Read as the old player did (project_manager.py): the squares hold
    days and hours as v * 10 + 4, minutes and seconds as v * 4 + 2.
    Raises ValueError if data is no readable JPEG or too small for a stamp,
    StampError if the squares hold no such values: frames from before the
    stamp, or not stamped at all, would else decode as any time.
    """
    height, width, _, _ = simplejpeg.decode_jpeg_header(data)
    if height < 4 * STAMP_PX or width < 4 * STAMP_PX:
        raise ValueError(f"{width}x{height} is too small for a time stamp")
    # Only the stamp is needed: the smallest scale decodes fastest.
    gray = simplejpeg.decode_jpeg(
        data, colorspace="GRAY", min_height=1, min_width=1
    )
    hours, minutes, seconds = (
        _value(int(gray[block, 0, 0]), int(gray[0, block, 0]), *square)
        for block, *square in _SQUARES
    )
    days = _days(int(gray[_DAYS_BLOCK, 0, 0]))
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def _value(left: int, top: int, scale: int, offset: int, most: int) -> int:
    """v of a square stamped twice, left and top, as v * scale + offset."""
    value, rest = divmod(left - offset, scale)
    if left != top or rest or not 0 <= value <= most:
        raise StampError(
            f"no time stamp: {left} and {top} are not one v * {scale} +"
            f" {offset} up to v = {most}"
        )
    return value


def _days(level: int) -> int:
    """The days from their square, which may have wrapped at 256.

    From day 26 on, days * 10 + 4 exceeds a byte, and the old Pi's numpy 1.x
    stored it modulo 256. Of level + 256 k for k in 0..4, exactly one is
    days * 10 + 4 for an even level, which recovers days 0 to 127. Day 128
    reads as day 0 again.
    """
    for unwrapped in range(level, level + 5 * 256, 256):
        if unwrapped % 10 == 4:
            return unwrapped // 10
    raise StampError(f"no time stamp: days square {level}")


def next_time(
    last: LegacyFrame | None, number: int, stamp: int, interval_s: float
) -> tuple[float, bool]:
    """elapsed_s and gap_before of a frame after the scene's last (L8).

    The stamp counted the old Pi's wall clock, which a power cut could set
    back. Where the stamp steps back, the frame counts on from the last by
    the least a restart takes, as the recorder does, and later frames follow
    the stamp's steps until it catches up. Missing numbers, steps back and
    steps over two intervals are gaps.
    """
    if last is None:
        return float(stamp), False
    step = stamp - last.stamp
    if stamp >= last.elapsed_s:
        elapsed = float(stamp)
    else:
        elapsed = last.elapsed_s + (step if step >= 0 else MIN_RESTART_STEP_S)
    gap = (
        number > last.number + 1 or not 0 <= step <= GAP_INTERVALS * interval_s
    )
    return elapsed, gap


def _add(
    scene: Scene, frame: _Frame, last: LegacyFrame | None
) -> tuple[LegacyFrame, bool]:
    """Put a frame into scene and append its line; True if hard-linked."""
    elapsed, gap = next_time(
        last, frame.number, frame.stamp, scene.meta.interval_s
    )
    name = f"{frame.number:06d}.jpg"
    linked = _put(frame.source, frame.data, scene.path / name)
    # The JPEG must be durable before a line can point to it.
    fsync_dir(scene.path)
    append_frame(
        scene.path,
        FrameEntry(frame.number, name, elapsed, frame.wall, False, gap),
    )
    return LegacyFrame(frame.number, frame.stamp, elapsed), linked


def _existing_scene(
    scene_dir: Path, project_dir: Path, dry_run: bool
) -> Scene | None:
    """The scene project_dir was imported into before, None if none yet.

    Raises ValueError if the scene is live, or is not the project's: see
    _ours.
    """
    if not (scene_dir / SCENE_FILE).exists():
        return None
    scene = load_scene(scene_dir)
    if scene.meta.live:
        raise ValueError(f"scene {scene.id} is live")
    if scene.meta.crop != LEGACY_CROP or not _ours(scene, project_dir):
        raise ValueError(
            f"scene {scene.id} exists and was not imported from {project_dir}"
        )
    if not dry_run and end_last_line(scene_dir):
        scene = load_scene(scene_dir)
    return scene


def _ours(scene: Scene, project_dir: Path) -> bool:
    """Whether a legacy scene was imported from project_dir.

    The newest frame whose source is still there and the same file or bytes
    decides; sources deleted or rewritten since, by hand or by the old
    recorder, are passed over, so one of them does not refuse the project
    for good. Without any source left, a scene titled by the folder's name
    is the project's if it has no frame, or if the folder's lowest number
    above its last frame's follows that directly, or there is none.
    """
    sources = False
    for frame in reversed(scene.frames):
        source = project_dir / f"image_{frame.index}.jpg"
        try:
            if _same(source, scene.path / frame.file):
                return True
        except FileNotFoundError:
            continue
        sources = True
    if sources or scene.meta.title != project_dir.name:
        return False
    if not scene.frames:
        return True
    # A pruned folder numbers on; a jump is another series, such as the
    # same project's folder on another stick.
    after = scene.frames[-1].index + 1
    return min(_image_numbers(project_dir, after - 1), default=after) == after


def _last_frame(scene: Scene) -> LegacyFrame | None:
    if not scene.frames:
        return None
    last = scene.frames[-1]
    stamp = decode_stamp((scene.path / last.file).read_bytes())
    elapsed = float(stamp) if last.elapsed_s is None else last.elapsed_s
    return LegacyFrame(last.index, stamp, elapsed)


def _numbers(project_dir: Path, done: int) -> list[int]:
    """The image numbers above done in project_dir, ascending.

    Numbers missing in between are logged.
    """
    numbers = sorted(_image_numbers(project_dir, done))
    if numbers and (missing := numbers[-1] - numbers[0] + 1 - len(numbers)):
        logger.warning("%s: %d image numbers missing", project_dir, missing)
    return numbers


def _image_numbers(project_dir: Path, done: int) -> Iterator[int]:
    """The image numbers above done in project_dir; other files ignored."""
    return (
        number
        for match in map(_IMAGE_NAME.fullmatch, os.listdir(project_dir))
        if match and (number := int(match[1])) > done
    )


def _read_frame(source: Path, number: int) -> _Frame:
    """The frame in source; raises OSError or ValueError if unreadable.

    Its mtime is its wall time, unconfirmed (L9): the old Pi had no clock
    that network time vouched for.
    """
    data = source.read_bytes()
    stamp = decode_stamp(data)
    mtime = source.stat().st_mtime
    wall = datetime.fromtimestamp(mtime, timezone.utc).astimezone()
    return _Frame(source, number, data, stamp, wall)


def _new_meta(project_dir: Path, numbers: list[int]) -> SceneMeta:
    """The scene.toml of a new scene for project_dir, which has numbers."""
    interval = _interval(project_dir, numbers)
    return SceneMeta(project_dir.name, False, interval, crop=LEGACY_CROP)


def _interval(project_dir: Path, numbers: list[int]) -> float:
    """Seconds between frames, as the old player inferred them.

    The first step forward among the first frames' stamps, per number;
    the default if there is none.
    """
    stamps = []
    for number in numbers[:_INTERVAL_SAMPLE]:
        try:
            data = (project_dir / f"image_{number}.jpg").read_bytes()
            stamps.append((number, decode_stamp(data)))
        except (OSError, ValueError):
            continue  # logged when the import reaches it
    for (number, stamp), (later, then) in zip(stamps, stamps[1:]):
        if then > stamp:
            interval = (then - stamp) / (later - number)
            return min(max(interval, MIN_INTERVAL_S), MAX_INTERVAL_S)
    return DEFAULT_INTERVAL_S


def _put(source: Path, data: bytes, target: Path) -> bool:
    """place() it; True if hard-linked.

    A target already there was placed by a run that stopped before
    writing its line; it is kept if it holds the source's bytes.
    """
    if not target.exists():
        return place(source, data, target)
    if os.path.samefile(source, target):
        return True
    if target.read_bytes() == data:
        return False
    raise ValueError(f"{target} exists and differs from {source}")


def _same(source: Path, frame: Path) -> bool:
    """Whether frame was imported from source: linked or copied.

    Raises FileNotFoundError if source is gone. The bytes are read only
    when the sizes match, so a scene not from source is told quickly.
    """
    source_stat, frame_stat = source.stat(), frame.stat()
    return os.path.samestat(source_stat, frame_stat) or (
        source_stat.st_size == frame_stat.st_size
        and source.read_bytes() == frame.read_bytes()
    )
