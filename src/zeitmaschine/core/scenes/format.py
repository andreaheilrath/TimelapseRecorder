"""Scene folders on disk: the format, its writers and readers.

This package is the only code that knows the format;
docs/data-format.md describes it. catalog.py loads scenes into memory,
edit.py changes them.
"""

import csv
import errno
import fcntl
import io
import json
import logging
import math
import os
import re
import tomllib
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, TextIO

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
VERSION_FILE = "VERSION"
SCENES_DIR = "scenes"
# Inside SCENES_DIR; its dot keeps every reader of scenes from seeing it.
TRASH_DIR = ".papierkorb"
SCENE_FILE = "scene.toml"
FRAMES_FILE = "frames.csv"
FRAME_COLUMNS = (
    "index",
    "file",
    "elapsed_s",
    "wall",
    "wall_confirmed",
    "gap_before",
)
_JPEG_NAME = re.compile(r"([0-9]+)\.jpg")
# Above this an index is corrupt: <index:06d>.jpg would grow without bound.
_MAX_INDEX = 999_999_999
# Written by the recorder, read by the player (docs/data-format.md).
STATUS_FILE = "recorder-status.json"
# Written by the player, read by the web service. Here, not in the player
# package, so the web service need not load the player and pygame for it.
HEARTBEAT_FILE = "player-heartbeat.json"
# Written by zm update at each step, read by the player's service screen.
UPDATE_STATUS_FILE = "update-status.json"
# Written by the player: the update outcome it opened the service mode for.
UPDATE_SHOWN_FILE = "update-shown"
# Touched by the web service to ask the recorder, the only process that
# opens the camera, for a preview; the recorder answers in PREVIEW_FILE.
PREVIEW_REQUEST_FILE = "preview-request"
PREVIEW_FILE = "preview.jpg"
# The recorder rewrites it at least this often while it runs, unchanged or
# not; an older one is from a recorder that hangs or died (E6).
STATUS_REWRITE_S = 60.0
# Shorter would capture faster than a frame is stored on the Pi's SD card.
MIN_INTERVAL_S = 1.0
MAX_INTERVAL_S = 86400.0  # a day
DEFAULT_INTERVAL_S = 30.0
# A scene's own tempo: frames per picture shown at 1x (Z1).
MIN_TEMPO = 1
MAX_TEMPO = 10
# Held around every read-modify-write of a scene.toml.
META_LOCK = ".meta.lock"


class SceneError(Exception):
    """A scene folder that cannot be loaded."""


@dataclass(frozen=True)
class Crop:
    """Insets in pixels cut off each edge of a frame."""

    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0


@dataclass(frozen=True)
class SceneMeta:  # pylint: disable=too-many-instance-attributes
    """The contents of scene.toml.

    start_wall is the confirmed wall time of the recording start; hidden
    takes the scene out of the player's collection (S11); paused stops
    the recorder capturing into the live scene (L10); tempo is how fast
    the player shows it, None for the player's default (Z1).
    """

    title: str
    live: bool
    interval_s: float
    description: str | None = None
    order: int | None = None
    crop: Crop | None = None
    start_wall: datetime | None = None
    hidden: bool = False
    paused: bool = False
    tempo: int | None = None


@dataclass(frozen=True)
class FrameEntry:
    """One line of frames.csv.

    elapsed_s counts from the recording start; gap_before marks a frame
    after missing ones: after a restart or over two intervals late (L8).
    """

    index: int
    file: str
    elapsed_s: float | None
    wall: datetime | None
    wall_confirmed: bool
    gap_before: bool


# --- Writers ---------------------------------------------------------------


def write_data_version(data_dir: Path, version: int = FORMAT_VERSION) -> None:
    """Write VERSION, by default the current format version, atomically."""
    write_atomic(data_dir / VERSION_FILE, f"{version}\n")


def write_scene_meta(scene_dir: Path, meta: SceneMeta) -> None:
    """Write scene.toml atomically into an existing scene folder."""
    write_atomic(scene_dir / SCENE_FILE, _scene_toml(meta))


def create_frames_file(scene_dir: Path) -> None:
    """Create frames.csv with its header, as create_csv does."""
    create_csv(scene_dir / FRAMES_FILE, FRAME_COLUMNS)


def append_frame(scene_dir: Path, entry: FrameEntry) -> None:
    """Append one line to an existing frames.csv and fsync it."""
    _check_file_name(entry.file)
    append_csv_line(
        scene_dir / FRAMES_FILE,
        FRAME_COLUMNS,
        (
            entry.index,
            entry.file,
            "" if entry.elapsed_s is None else repr(entry.elapsed_s),
            "" if entry.wall is None else entry.wall.isoformat(),
            int(entry.wall_confirmed),
            int(entry.gap_before),
        ),
    )


def create_csv(path: Path, columns: Sequence[str]) -> None:
    """Create a CSV file with its header; fails if it already exists.

    The header is made durable in a temp file and then linked into place,
    so a power cut never leaves the file without its whole header, and a
    link never replaces an existing file. Raises SceneError on a file
    system without hard links, such as FAT or exFAT.
    """
    tmp = _write_temp(path.parent, _csv_line(columns))
    try:
        os.link(tmp, path)
    except OSError as error:
        if error.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP):
            raise
        raise SceneError(
            f"{path.parent}: no hard links; the data folder must be on a"
            " POSIX file system with hard links, such as ext4"
        ) from error
    finally:
        tmp.unlink()
    fsync_dir(path.parent)


def append_csv_line(
    path: Path, columns: Sequence[str], fields: Sequence[object]
) -> None:
    """Append one line to an existing CSV file with columns and fsync it."""
    line = _csv_line(fields)
    # r+b, not a: appending must never create a file without its header.
    with path.open("r+b") as file:
        if file.seek(0, os.SEEK_END) == 0:
            # A frames.csv left empty by a power cut while an older version
            # created it.
            line = _csv_line(columns) + line
        else:
            file.seek(-1, os.SEEK_END)
            # A power cut can leave a partial last line. Ending it keeps this
            # line whole; the reader then skips the partial one.
            if file.read(1) != b"\n":
                line = b"\n" + line
        file.write(line)
        file.flush()
        os.fsync(file.fileno())


def next_index(scene_dir: Path) -> int:
    """The index for the next frame: above every index already on disk.

    Counts the lines of frames.csv, a last line without its newline too,
    and every <index>.jpg in the folder. A line or JPEG the reader cannot
    see still holds its index, so a new frame never takes over its file.
    """
    indices = [
        int(match[1])
        for match in map(_JPEG_NAME.fullmatch, os.listdir(scene_dir))
        if match
    ]
    try:
        lines = (scene_dir / FRAMES_FILE).read_bytes().split(b"\n")
    except FileNotFoundError:
        lines = []
    if lines:
        try:
            header = parse_row(lines[0])
        except (ValueError, csv.Error):
            header = []
        column = header.index("index") if "index" in header else 0
        for raw in lines[1:]:
            try:
                indices.append(int(parse_row(raw)[column]))
            except (ValueError, IndexError, csv.Error):
                continue
    corrupt = [index for index in indices if index > _MAX_INDEX]
    if corrupt:
        logger.warning(
            "%s: %d indices above %d ignored as corrupt",
            scene_dir.name,
            len(corrupt),
            _MAX_INDEX,
        )
    usable = [index for index in indices if index <= _MAX_INDEX]
    return max(usable, default=-1) + 1


def lock_file(path: Path, wait: bool = True) -> TextIO:
    """path opened and exclusively flocked; closing it releases the lock.

    Without wait, raises BlockingIOError if another process holds it.
    Opened read-only, so locking an existing file needs no write access.
    """
    file = os.fdopen(
        os.open(path, os.O_RDONLY | os.O_CREAT, 0o644), encoding="utf-8"
    )
    try:
        fcntl.flock(
            file, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB
        )
    except BaseException:
        file.close()
        raise
    return file


def slugify(title: str) -> str:
    """A folder name from a title: lower-case ASCII words joined by -."""
    text = title.lower()
    for umlaut, spelled in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(umlaut, spelled)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore")
    return re.sub(r"[^a-z0-9]+", "-", text.decode()).strip("-") or "szene"


def write_atomic(path: Path, text: str) -> None:
    """Replace path with text, so a reader sees the old or the new file."""
    tmp = _write_temp(path.parent, text.encode("utf-8"))
    tmp.replace(path)
    fsync_dir(path.parent)


def _write_temp(folder: Path, data: bytes) -> Path:
    """A new uniquely named file in folder with data, fsynced.

    Not tempfile: it would create the file readable by its owner only.
    """
    tmp = folder / f".{uuid.uuid4().hex}.tmp"
    with tmp.open("xb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    return tmp


def fsync_dir(path: Path) -> None:
    """Make the renames and links in a folder durable."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _csv_line(fields: Sequence[object]) -> bytes:
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerow(fields)
    return buffer.getvalue().encode("utf-8")


def _scene_toml(meta: SceneMeta) -> str:
    lines = [f"title = {_toml_string(meta.title)}"]
    if meta.description is not None:
        lines.append(f"description = {_toml_string(meta.description)}")
    if meta.order is not None:
        lines.append(f"order = {meta.order}")
    lines.append(f"live = {'true' if meta.live else 'false'}")
    # Only when true, so the files of visible scenes stay as they were.
    if meta.hidden:
        lines.append("hidden = true")
    if meta.paused:
        lines.append("paused = true")
    if meta.tempo is not None:
        lines.append(f"tempo = {meta.tempo}")
    lines.append(f"interval_s = {float(meta.interval_s)!r}")
    if meta.crop is not None:
        crop = meta.crop
        lines.append(
            f"crop = {{ left = {crop.left}, top = {crop.top}, "
            f"right = {crop.right}, bottom = {crop.bottom} }}"
        )
    if meta.start_wall is not None:
        start = _toml_string(meta.start_wall.isoformat())
        lines.append(f"start_wall = {start}")
    return "\n".join(lines) + "\n"


def _toml_string(text: str) -> str:
    """A TOML basic string: quote, backslash and control chars escaped."""
    parts = []
    for char in text:
        if char in '"\\':
            parts.append("\\" + char)
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            parts.append(f"\\u{ord(char):04X}")
        else:
            parts.append(char)
    return '"' + "".join(parts) + '"'


# --- Readers ---------------------------------------------------------------


def read_scene_meta(path: Path) -> SceneMeta:
    """Read a scene.toml; raises SceneError if missing or invalid.

    Unknown keys are ignored, so a newer format stays readable.
    """
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except FileNotFoundError as error:
        raise SceneError(f"{path.name} missing") from error
    except (OSError, ValueError) as error:
        raise SceneError(f"{path.name}: {error}") from error
    try:
        interval_s = float(_typed(data, "interval_s", int, float))
        if not (math.isfinite(interval_s) and interval_s > 0):
            raise ValueError(f"interval_s must be positive: {interval_s}")
        title = _typed(data, "title", str)
        live = _typed(data, "live", bool)
    except (ValueError, OverflowError) as error:
        raise SceneError(f"{path.name}: {error}") from error
    # A bad optional key costs only that key, not the whole scene (S10).
    optional = {}
    for key, kinds, convert in (
        ("description", (str,), None),
        ("order", (int,), None),
        ("crop", (dict,), _crop),
        ("start_wall", (str, datetime), _start_wall),
        ("hidden", (bool,), None),
        ("paused", (bool,), None),
        ("tempo", (int,), checked_tempo),
    ):
        if key in data:
            try:
                value = _typed(data, key, *kinds)
                optional[key] = convert(value) if convert else value
            except ValueError as error:
                logger.warning("%s: %s ignored: %s", path, key, error)
    return SceneMeta(title, live, interval_s, **optional)


def read_data_version(data_dir: Path) -> int | None:
    """The number in VERSION, None if there is none.

    Raises ValueError if it holds no number.
    """
    try:
        text = (data_dir / VERSION_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        return int(text.strip())
    except ValueError:
        raise ValueError(
            f"{data_dir / VERSION_FILE} holds no version number: {text!r}"
        ) from None


def checked_tempo(tempo: int) -> int:
    """tempo; ValueError if it is out of bounds."""
    if not MIN_TEMPO <= tempo <= MAX_TEMPO:
        raise ValueError(
            f"tempo must be {MIN_TEMPO} to {MAX_TEMPO}, got {tempo}"
        )
    return tempo


def capture_interval(interval_s: float) -> float:
    """The interval the recorder captures at: interval_s within the bounds."""
    return min(max(interval_s, MIN_INTERVAL_S), MAX_INTERVAL_S)


def read_recorder_status(data_dir: Path) -> dict[str, Any] | None:
    """recorder-status.json; None if missing, empty or not a JSON object.

    Its values may be stale, missing or of any type: check each one.
    """
    try:
        text = (data_dir / STATUS_FILE).read_text(encoding="utf-8")
        status = json.loads(text)
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def _typed(
    table: dict[str, Any], key: str, *kinds: type, optional: bool = False
) -> Any:
    """table[key], checked against the exact types (a bool is no int)."""
    if key not in table:
        if optional:
            return None
        raise ValueError(f"{key} missing")
    value = table[key]
    if type(value) not in kinds:
        raise ValueError(f"{key}: unexpected value {value!r}")
    return value


def _crop(table: dict[str, Any]) -> Crop:
    insets = {}
    for side in ("left", "top", "right", "bottom"):
        value = _typed(table, side, int, optional=True) or 0
        if value < 0:
            raise ValueError(f"crop {side} is negative: {value}")
        insets[side] = value
    return Crop(**insets)


def _start_wall(value: str | datetime) -> datetime:
    # TOML has its own datetime type; an unquoted one is just as clear.
    return usable_time(
        datetime.fromisoformat(value) if isinstance(value, str) else value
    )


def usable_time(when: datetime) -> datetime:
    """when, if it converts to a timestamp; ordering needs one (L1)."""
    try:
        when.timestamp()
    except (OverflowError, OSError, ValueError) as error:
        raise ValueError(f"time out of range: {when.isoformat()}") from error
    return when


def _check_file_name(name: str) -> None:
    """A plain file name inside the scene folder, never a path elsewhere."""
    # A newline would split the line in frames.csv.
    if not name or Path(name).name != name or "\n" in name:
        raise ValueError(f"bad file name: {name!r}")


def parse_row(raw: bytes) -> list[str]:
    """The fields of one CSV line; raises ValueError or csv.Error."""
    rows = list(csv.reader([raw.decode("utf-8")]))
    return rows[0] if rows else []


def parse_frame(raw: bytes, header: list[str]) -> FrameEntry:
    """One frames.csv line; raises ValueError if malformed."""
    row = parse_row(raw)
    if len(row) != len(header):
        raise ValueError(f"{len(row)} fields, header has {len(header)}")
    fields = dict(zip(header, row))
    elapsed = float(fields["elapsed_s"]) if fields["elapsed_s"] else None
    if elapsed is not None and not math.isfinite(elapsed):
        raise ValueError(f"elapsed_s not finite: {elapsed}")
    wall = fields["wall"]
    name = fields["file"]
    _check_file_name(name)
    return FrameEntry(
        index=int(fields["index"]),
        file=name,
        elapsed_s=elapsed,
        wall=usable_time(datetime.fromisoformat(wall)) if wall else None,
        wall_confirmed=_flag(fields["wall_confirmed"]),
        gap_before=_flag(fields["gap_before"]),
    )


def _flag(text: str) -> bool:
    if text not in ("0", "1"):
        raise ValueError(f"flag must be 0 or 1: {text!r}")
    return text == "1"


class FileSig(NamedTuple):
    """What a stat tells of a file's identity and last change."""

    ino: int
    size: int
    mtime_ns: int


def signature(path: Path) -> FileSig | None:
    """The file's FileSig, None if it does not exist."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return FileSig(stat.st_ino, stat.st_size, stat.st_mtime_ns)


def parse_header(raw: bytes) -> list[str]:
    """The column names of frames.csv; SceneError if one is lacking."""
    try:
        header = parse_row(raw)
    except (ValueError, csv.Error) as error:
        raise SceneError(f"{FRAMES_FILE} header: {error}") from error
    lacking = [name for name in FRAME_COLUMNS if name not in header]
    if lacking:
        raise SceneError(f"{FRAMES_FILE} header lacks {lacking}")
    return header


def first_frame(scene_dir: Path) -> FrameEntry | None:
    """The first frame a Scene of this folder would hold, None without one.

    Reads frames.csv only up to that frame: a complete line that parses
    and whose JPEG exists, as Scene keeps them. Raises SceneError for a
    header Scene refuses, OSError if the file cannot be read.
    """
    try:
        file = (scene_dir / FRAMES_FILE).open("rb")
    except FileNotFoundError:
        return None
    with file:
        header = None
        for raw in file:
            if not raw.endswith(b"\n"):
                return None  # a partial last line, as Scene leaves it
            raw = raw[:-1]
            if header is None:
                header = parse_header(raw)
                continue
            try:
                entry = parse_frame(raw, header)
            except (ValueError, csv.Error):
                continue
            if (scene_dir / entry.file).is_file():
                return entry
    return None
