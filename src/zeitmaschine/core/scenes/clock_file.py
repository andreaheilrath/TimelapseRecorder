"""clock.csv: the recorder runs and clock confirmations of a scene (L9).

Frames taken while the clock was not confirmed get their real time back
when the clock is confirmed later in the same boot: the monotonic clock
runs on across recorder restarts within a boot, so a frame's monotonic
time, held against one confirmed (monotonic, wall) pair, gives its wall
time. frames.csv stays as written; back-filling happens when reading.
docs/data-format.md describes the file.
"""

import csv
import logging
import math
import re
from bisect import bisect_right
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from zeitmaschine.core.scenes.format import (
    FrameEntry,
    append_csv_line,
    create_csv,
    parse_row,
    usable_time,
)

logger = logging.getLogger(__name__)

CLOCK_FILE = "clock.csv"
CLOCK_COLUMNS = ("kind", "boot_id", "mono_s", "index", "elapsed_s", "wall")


@dataclass(frozen=True)
class RunLine:
    """A `run` line: the first frame of a recorder run.

    mono_s and elapsed_s are that frame's monotonic time and elapsed_s,
    index its index column.
    """

    boot_id: str
    mono_s: float
    index: int
    elapsed_s: float


@dataclass(frozen=True)
class ConfirmedLine:
    """A `confirmed` line: monotonic and wall time read together.

    Read on a confirmed clock; wall carries its UTC offset.
    """

    boot_id: str
    mono_s: float
    wall: datetime


ClockLine = RunLine | ConfirmedLine


# --- Writers ---------------------------------------------------------------


def append_run(
    scene_dir: Path, boot_id: str, mono_s: float, index: int, elapsed_s: float
) -> None:
    """Append a `run` line, creating clock.csv if missing; fsynced.

    Raises ValueError, writing nothing, for a value the reader would skip:
    a frame without its run line would count to the run before it.
    """
    _append(
        scene_dir,
        (
            "run",
            _checked(boot_id),
            repr(_finite("mono_s", float(mono_s))),
            _index(index),
            repr(_finite("elapsed_s", float(elapsed_s))),
            "",
        ),
    )


def append_confirmed(
    scene_dir: Path, boot_id: str, mono_s: float, wall: datetime
) -> None:
    """Append a `confirmed` line, creating clock.csv if missing; fsynced.

    Raises ValueError, writing nothing, if the reader would skip the line,
    such as for a wall without UTC offset: back-filled times keep the
    offset of this line.
    """
    text = wall.isoformat()
    _wall(text)
    _append(
        scene_dir,
        (
            "confirmed",
            _checked(boot_id),
            repr(_finite("mono_s", float(mono_s))),
            "",
            "",
            text,
        ),
    )


def _checked(boot_id: str) -> str:
    # A newline would split the line; the reader skips an empty boot id.
    if not boot_id or "\n" in boot_id:
        raise ValueError(f"bad boot id: {boot_id!r}")
    return boot_id


def _append(scene_dir: Path, fields: Sequence[object]) -> None:
    path = scene_dir / CLOCK_FILE
    if not path.exists():
        # The link never replaces a file; if one appeared, append to it.
        with suppress(FileExistsError):
            create_csv(path, CLOCK_COLUMNS)
    append_csv_line(path, CLOCK_COLUMNS, fields)


# --- Reader ----------------------------------------------------------------


def read_clock(scene_dir: Path) -> list[ClockLine]:
    """The lines of clock.csv in file order; [] without the file.

    A line that does not parse, and a last line without its newline, are
    skipped with a warning; a header that lacks a column skips them all
    (S10). Unknown columns are ignored. Raises OSError only if the file
    exists but cannot be read.
    """
    try:
        data = (scene_dir / CLOCK_FILE).read_bytes()
    except FileNotFoundError:
        return []
    *complete, partial = data.split(b"\n")
    if partial:
        _skipped(scene_dir, len(complete) + 1, "no newline at the end")
    if not complete:
        return []
    try:
        header = parse_row(complete[0])
    except (ValueError, csv.Error) as error:
        _skipped(scene_dir, 1, f"header: {error}")
        return []
    lacking = [name for name in CLOCK_COLUMNS if name not in header]
    if lacking:
        logger.warning(
            "%s: %s skipped: header lacks %s",
            scene_dir.name,
            CLOCK_FILE,
            lacking,
        )
        return []
    lines = []
    for number, raw in enumerate(complete[1:], start=2):
        try:
            lines.append(_parse_line(raw, header))
        except (ValueError, csv.Error) as error:
            _skipped(scene_dir, number, error)
    return lines


def _skipped(scene_dir: Path, number: int, reason: object) -> None:
    logger.warning(
        "%s: line %d of %s skipped: %s",
        scene_dir.name,
        number,
        CLOCK_FILE,
        reason,
    )


def _parse_line(raw: bytes, header: list[str]) -> ClockLine:
    row = parse_row(raw)
    if len(row) != len(header):
        raise ValueError(f"{len(row)} fields, header has {len(header)}")
    fields = dict(zip(header, row))
    boot_id = fields["boot_id"]
    if not boot_id:
        raise ValueError("boot_id missing")
    mono_s = _finite("mono_s", float(fields["mono_s"]))
    kind = fields["kind"]
    if kind == "run":
        return RunLine(
            boot_id,
            mono_s,
            _index(int(fields["index"])),
            _finite("elapsed_s", float(fields["elapsed_s"])),
        )
    if kind == "confirmed":
        return ConfirmedLine(boot_id, mono_s, _wall(fields["wall"]))
    raise ValueError(f"unknown kind: {kind!r}")


# --- Checks shared by writers and reader ------------------------------------


def _finite(name: str, value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} not finite: {value}")
    return value


def _index(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"bad index: {value!r}")
    return value


# isoformat() always ends in a full offset. A power cut can leave "+05"
# of "+05:30", which fromisoformat would read as "+05:00".
_FULL_OFFSET = re.compile(r"[+-]\d\d:\d\d\Z")


def _wall(text: str) -> datetime:
    if not _FULL_OFFSET.search(text):
        raise ValueError(f"wall without full UTC offset: {text!r}")
    return usable_time(datetime.fromisoformat(text))


# --- Back-filling ----------------------------------------------------------


def backfill(
    entries: Sequence[FrameEntry], clock_lines: Sequence[ClockLine]
) -> list[FrameEntry]:
    """entries with the wall time of each frame its boot confirmed later.

    A frame belongs to the run with the greatest index not above its own,
    the later line on equal indices. An unconfirmed frame with elapsed_s
    whose run's boot has a confirmed line (the first one counts) gets
    wall = confirmed.wall - (confirmed.mono_s - frame_mono), in the UTC
    offset of that line, and counts as confirmed (L9). Every other entry
    is returned as it is.
    """
    # Stable sort: of equal indices the later line stays last, so it wins.
    runs = sorted(
        (line for line in clock_lines if isinstance(line, RunLine)),
        key=lambda run: run.index,
    )
    run_indices = [run.index for run in runs]
    confirmed: dict[str, ConfirmedLine] = {}
    for line in clock_lines:
        if isinstance(line, ConfirmedLine):
            confirmed.setdefault(line.boot_id, line)
    filled = []
    for entry in entries:
        position = bisect_right(run_indices, entry.index) - 1
        if entry.wall_confirmed or entry.elapsed_s is None or position < 0:
            filled.append(entry)
            continue
        run = runs[position]
        confirm = confirmed.get(run.boot_id)
        filled.append(
            entry if confirm is None else _filled(entry, run, confirm)
        )
    return filled


def _filled(
    entry: FrameEntry, run: RunLine, confirm: ConfirmedLine
) -> FrameEntry:
    frame_mono = run.mono_s + (entry.elapsed_s - run.elapsed_s)
    try:
        wall = usable_time(
            confirm.wall - timedelta(seconds=confirm.mono_s - frame_mono)
        )
    except (OverflowError, ValueError):
        return entry
    return replace(entry, wall=wall, wall_confirmed=True)
