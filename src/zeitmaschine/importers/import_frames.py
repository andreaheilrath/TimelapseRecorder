"""Import a folder of JPEG stills, shot elsewhere, as a scene that is not live.

Each still is hard-linked into the scene folder, so it stays byte-identical
with its source and takes no extra space; where a link cannot be made, it
is copied. The sources are only ever read. Wall times stay empty: the
stills carry no clock that can be trusted (L9).
"""

import errno
import logging
import os
from dataclasses import dataclass
from pathlib import Path

import simplejpeg

from zeitmaschine.core.scenes.catalog import Scene, load_scene
from zeitmaschine.core.scenes.format import (
    DEFAULT_INTERVAL_S,
    FRAMES_FILE,
    META_LOCK,
    SCENE_FILE,
    SCENES_DIR,
    VERSION_FILE,
    FrameEntry,
    SceneMeta,
    append_frame,
    create_frames_file,
    fsync_dir,
    lock_file,
    next_index,
    read_scene_meta,
    slugify,
    write_data_version,
    write_scene_meta,
)

logger = logging.getLogger(__name__)

JPEG_SUFFIXES = (".jpg", ".jpeg")
PROGRESS_EVERY = 100
# Another file system, or one that refuses links: copy instead.
_NO_LINK = (errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP)


@dataclass(frozen=True)
class ImportResult:
    """What one import run did."""

    scene_id: str
    linked: int
    copied: int
    skipped: int

    @property
    def imported(self) -> int:
        """Frames added to the scene in this run."""
        return self.linked + self.copied


def import_frames(
    data_dir: Path,
    source_dir: Path,
    title: str,
    interval_s: float | None = None,
) -> ImportResult:
    """Import the JPEGs directly in source_dir, sorted by name, as a scene.

    A frame's elapsed_s is its source's position among those files times
    the interval, so a skipped file leaves a gap. The scene of the title's
    slug is created, or continued after the file its last frame came from.
    Raises ValueError if that scene is live, has another interval than an
    interval_s given, or its last frame is not from source_dir.
    """
    files = _jpeg_files(source_dir)
    interval = DEFAULT_INTERVAL_S if interval_s is None else interval_s
    scene = open_scene(data_dir, SceneMeta(title, False, interval))
    if interval_s is not None and interval_s != scene.meta.interval_s:
        raise ValueError(
            f"scene {scene.id} has an interval of {scene.meta.interval_s:g} s,"
            f" not {interval_s:g} s"
        )
    return _append(scene, _pending(scene, files, source_dir))


def _append(scene: Scene, pending: list[tuple[int, Path]]) -> ImportResult:
    """Add the (source position, file) pairs that are readable JPEGs."""
    index = next_index(scene.path)
    linked = copied = skipped = 0
    gap = False
    for position, source in pending:
        data = _read_jpeg(source)
        if data is None:
            skipped, gap = skipped + 1, True
            continue
        name = f"{index:06d}.jpg"
        if place(source, data, scene.path / name):
            linked += 1
        else:
            copied += 1
        # The JPEG must be durable before a line can point to it.
        fsync_dir(scene.path)
        elapsed = position * scene.meta.interval_s
        append_frame(
            scene.path, FrameEntry(index, name, elapsed, None, False, gap)
        )
        index, gap = index + 1, False
        if (linked + copied) % PROGRESS_EVERY == 0:
            logger.info("%s: %d frames imported", scene.id, linked + copied)
    return ImportResult(scene.id, linked, copied, skipped)


def _jpeg_files(source_dir: Path) -> list[Path]:
    """The files directly in source_dir with a JPEG name, sorted by name.

    Hidden files, such as macOS's .DS_Store and ._ files, are left out
    silently; other names are left out with a warning. Neither counts as
    a missing frame.
    """
    files = []
    for name in sorted(os.listdir(source_dir)):
        path = source_dir / name
        if name.startswith(".") or not path.is_file():
            continue
        if name.lower().endswith(JPEG_SUFFIXES):
            files.append(path)
        else:
            logger.warning("%s skipped: not a JPEG by its name", name)
    return files


def open_scene(data_dir: Path, meta: SceneMeta) -> Scene:
    """The scene for meta.title, created with meta if missing; never live.

    Only what is missing is written, so a run after a crash completes the
    scene and a run on an existing one changes nothing here. Raises
    ValueError if the scene is live.
    """
    scene_dir = data_dir / SCENES_DIR / slugify(meta.title)
    scene_dir.mkdir(parents=True, exist_ok=True)
    # As `scene new` does, so the two never write scene.toml files at once.
    with lock_file(data_dir / META_LOCK):
        if not (data_dir / VERSION_FILE).exists():
            write_data_version(data_dir)
        if not (scene_dir / SCENE_FILE).exists():
            write_scene_meta(scene_dir, meta)
        live = read_scene_meta(scene_dir / SCENE_FILE).live
    if live:
        raise ValueError(
            f"scene {scene_dir.name} is live; import under another title"
        )
    if not (scene_dir / FRAMES_FILE).exists():
        create_frames_file(scene_dir)
    end_last_line(scene_dir)
    return load_scene(scene_dir)


def end_last_line(scene_dir: Path) -> bool:
    """End a last line of frames.csv that lacks its newline; True if so.

    A power cut can take just the newline. The reader leaves that line out
    until it ends, so an import would add its frame again, and its own
    append would then end the line: the frame twice. A truly partial line,
    once ended, is skipped by the reader, as after any append.
    """
    with (scene_dir / FRAMES_FILE).open("r+b") as file:
        if file.seek(0, os.SEEK_END) == 0:
            return False
        file.seek(-1, os.SEEK_END)
        if file.read(1) == b"\n":
            return False
        file.write(b"\n")
        file.flush()
        os.fsync(file.fileno())
    return True


def _pending(
    scene: Scene, files: list[Path], source_dir: Path
) -> list[tuple[int, Path]]:
    """The files still to import, each with its source position.

    The last frame's elapsed_s gives the position its source had when it
    was imported. Files added since that sort before it would shift every
    later position, so the source is found by its content instead, and
    those files are ignored.
    """
    if not scene.frames:
        return list(enumerate(files))
    last = scene.frames[-1]
    found = None
    if last.elapsed_s is not None:
        expected = round(last.elapsed_s / scene.meta.interval_s)
        found = _source_of(scene.path / last.file, files, expected)
    if found is None:
        raise ValueError(
            f"the last frame of scene {scene.id} is not from {source_dir}"
        )
    if found > expected:
        logger.warning(
            "%d files sort before the last imported one and are ignored",
            found - expected,
        )
    return list(enumerate(files[found + 1 :], expected + 1))


def _source_of(frame: Path, files: list[Path], expected: int) -> int | None:
    """The position in files of the file frame was imported from, or None.

    A link shares the inode; a copy has the same bytes. The positions
    nearest the expected one are tried first, so a duplicate still
    elsewhere in files does not match.
    """
    frame_stat = frame.stat()
    for position in sorted(range(len(files)), key=lambda p: abs(p - expected)):
        stat = files[position].stat()
        if os.path.samestat(stat, frame_stat) or (
            stat.st_size == frame_stat.st_size
            and files[position].read_bytes() == frame.read_bytes()
        ):
            return position
    return None


def _read_jpeg(source: Path) -> bytes | None:
    """source's bytes if it is a readable JPEG, else None with a warning."""
    try:
        data = source.read_bytes()
        simplejpeg.decode_jpeg_header(data)
    except (OSError, ValueError) as error:
        logger.warning("%s skipped: %s", source.name, error)
        return None
    return data


def place(source: Path, data: bytes, target: Path) -> bool:
    """Put source's bytes at target, whole; True if hard-linked.

    Linked straight to the final name, never to a temp name: a temp name
    is opened for writing again after a crash, and a link shares its
    inode with the source.
    """
    try:
        os.link(source, target)
        return True
    except OSError as error:
        if error.errno not in _NO_LINK:
            raise
    tmp = target.with_name(f".{target.name}.tmp")
    with tmp.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.rename(tmp, target)
    return False
