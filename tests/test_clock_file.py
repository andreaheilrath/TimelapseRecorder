"""clock.csv and back-filling (real time, step 2.1): L9, S10."""

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from zeitmaschine.core.scenes.clock_file import (
    CLOCK_FILE,
    ConfirmedLine,
    RunLine,
    append_confirmed,
    append_run,
    backfill,
    read_clock,
)
from zeitmaschine.core.scenes.format import FrameEntry

CET = timezone(timedelta(hours=1))
CEST = timezone(timedelta(hours=2))
CONFIRMED_AT = datetime(2026, 7, 3, 14, 0, tzinfo=CEST)
# The wall time an unconfirmed clock wrote: wrong, never shown.
RAW = datetime(2026, 1, 1, tzinfo=CET)

HEADER = b"kind,boot_id,mono_s,index,elapsed_s,wall\n"
RUN_RAW = b"run,b1,812.4,120,86412.0,\n"
RUN = RunLine("b1", 812.4, 120, 86412.0)
CONFIRMED_RAW = b"confirmed,b1,9301.2,,,2026-07-03T14:02:11+02:00\n"
CONFIRMED = ConfirmedLine(
    "b1", 9301.2, datetime(2026, 7, 3, 14, 2, 11, tzinfo=CEST)
)


def frame(index, elapsed, confirmed=False):
    """A frames.csv entry for <index:06d>.jpg with the raw wall time."""
    return FrameEntry(index, f"{index:06d}.jpg", elapsed, RAW, confirmed, False)


def filled(entry, seconds_before_confirmation):
    """entry as back-filling should return it."""
    wall = CONFIRMED_AT - timedelta(seconds=seconds_before_confirmation)
    return replace(entry, wall=wall, wall_confirmed=True)


# --- Format -----------------------------------------------------------------


def test_clock_file_has_the_layout_of_the_spec(tmp_path):
    append_run(tmp_path, "b1", 812.4, 120, 86412.0)
    append_confirmed(tmp_path, "b1", 9301.2, CONFIRMED.wall)
    assert (tmp_path / CLOCK_FILE).read_bytes() == (
        HEADER + RUN_RAW + CONFIRMED_RAW
    )


def test_appended_lines_read_back_in_file_order(tmp_path):
    append_confirmed(tmp_path, "b0", 5.0, CONFIRMED.wall)
    append_run(tmp_path, "b1", 812.4, 120, 86412.0)
    append_confirmed(tmp_path, "b1", 9301.2, CONFIRMED.wall)
    assert read_clock(tmp_path) == [
        ConfirmedLine("b0", 5.0, CONFIRMED.wall),
        RUN,
        CONFIRMED,
    ]


def test_a_confirmed_line_keeps_its_utc_offset(tmp_path):
    append_confirmed(tmp_path, "b1", 9301.2, CONFIRMED.wall)
    [line] = read_clock(tmp_path)
    assert line.wall.utcoffset() == timedelta(hours=2)


def test_a_confirmed_line_needs_a_wall_with_utc_offset(tmp_path):
    with pytest.raises(ValueError):
        append_confirmed(tmp_path, "b1", 1.0, datetime(2026, 7, 3, 14, 0))
    assert not (tmp_path / CLOCK_FILE).exists()


@pytest.mark.parametrize("boot_id", ["", "b\n1"])
def test_a_boot_id_the_reader_would_skip_is_refused(tmp_path, boot_id):
    with pytest.raises(ValueError):
        append_run(tmp_path, boot_id, 1.0, 0, 0.0)
    assert not (tmp_path / CLOCK_FILE).exists()


@pytest.mark.parametrize(
    "append",
    [
        pytest.param(
            lambda d: append_run(d, "b1", float("nan"), 0, 0.0), id="mono_s nan"
        ),
        pytest.param(
            lambda d: append_run(d, "b1", 1.0, 0, float("inf")),
            id="elapsed_s infinite",
        ),
        pytest.param(
            lambda d: append_run(d, "b1", 1.0, -1, 0.0), id="index negative"
        ),
        pytest.param(
            lambda d: append_run(d, "b1", 1.0, True, 0.0), id="index bool"
        ),
        pytest.param(
            lambda d: append_run(d, "b1", 1.0, 1.0, 0.0), id="index float"
        ),
        pytest.param(
            lambda d: append_confirmed(d, "b1", float("inf"), CONFIRMED.wall),
            id="confirmed mono_s infinite",
        ),
    ],
)
def test_a_value_the_reader_would_skip_is_refused(tmp_path, append):
    with pytest.raises(ValueError):
        append(tmp_path)
    assert not (tmp_path / CLOCK_FILE).exists()


def test_a_line_appended_after_a_cut_last_line_stays_whole(tmp_path, caplog):
    append_run(tmp_path, "b1", 812.4, 120, 86412.0)
    with (tmp_path / CLOCK_FILE).open("ab") as file:
        file.write(b"confirmed,b1,93")  # a power cut mid-line
    append_confirmed(tmp_path, "b1", 9301.2, CONFIRMED.wall)
    with caplog.at_level(logging.WARNING):
        assert read_clock(tmp_path) == [RUN, CONFIRMED]
    assert len(caplog.messages) == 1  # the cut line, now ended


# --- Reading and tolerance --------------------------------------------------


def bad(raw):
    """A file whose middle line is raw: it alone is skipped."""
    return HEADER + RUN_RAW + raw + b"\n" + CONFIRMED_RAW, [RUN, CONFIRMED], 1


@pytest.mark.parametrize(
    "content, expected, warnings",
    [
        pytest.param(None, [], 0, id="missing file"),
        pytest.param(HEADER, [], 0, id="header only"),
        pytest.param(
            HEADER + RUN_RAW + b"confirmed,b1,9301.2,,,2026-07-0",
            [RUN],
            1,
            id="cut last line",
        ),
        pytest.param(
            b"kind,boot_id,mono_s,index,elapsed_s\n"
            b"run,b1,812.4,120,86412.0\n",
            [],
            1,
            id="header lacks a column",
        ),
        pytest.param(
            b"kind,boot_id,mono_s,index,elapsed_s,wall,note\n"
            b"run,b1,812.4,120,86412.0,,later\n",
            [RUN],
            0,
            id="unknown column ignored",
        ),
        pytest.param(*bad(b"run,b1,812.4,120,86412.0"), id="field missing"),
        pytest.param(*bad(b"run,b1,x,120,86412.0,"), id="mono_s unparsable"),
        pytest.param(*bad(b"run,b1,,120,86412.0,"), id="mono_s empty"),
        pytest.param(*bad(b"run,b1,nan,120,86412.0,"), id="mono_s nan"),
        pytest.param(*bad(b"run,b1,1.0,120,inf,"), id="elapsed_s infinite"),
        pytest.param(*bad(b"run,b1,1.0,120,,"), id="elapsed_s empty"),
        pytest.param(*bad(b"run,b1,1.0,-1,0.0,"), id="index negative"),
        pytest.param(*bad(b"run,b1,1.0,1.5,0.0,"), id="index not integer"),
        pytest.param(*bad(b"stop,b1,1.0,1,0.0,"), id="unknown kind"),
        pytest.param(*bad(b"run,,1.0,1,0.0,"), id="boot_id missing"),
        pytest.param(*bad(b"confirmed,b1,1.0,,,soon"), id="wall unparsable"),
        pytest.param(
            *bad(b"confirmed,b1,1.0,,,2026-07-03T14:02:11"), id="wall naive"
        ),
        pytest.param(*bad(b"confirmed,b1,1.0,,,"), id="wall empty"),
        pytest.param(
            *bad(b"confirmed,b1,1.0,,,2026-07-03T14:02:11+05"),
            id="wall offset cut after the hours",
        ),
        pytest.param(
            *bad(b"confirmed,b1,1.0,,,2026-07-03T14:02:11+05:3"),
            id="wall offset cut in the minutes",
        ),
        pytest.param(*bad(b"run,b1,1.0,\xff,0.0,"), id="not utf-8"),
    ],
)
def test_lines_that_do_not_parse_are_skipped_with_one_warning_each(
    tmp_path, caplog, content, expected, warnings
):
    if content is not None:
        (tmp_path / CLOCK_FILE).write_bytes(content)
    with caplog.at_level(logging.WARNING):
        assert read_clock(tmp_path) == expected
    assert len(caplog.messages) == warnings


# --- Back-filling -----------------------------------------------------------

# Boot b1: a run from index 10, a restart at index 20, two run lines for
# index 40 (the later one counts), confirmed at monotonic 1000 s. Boot b2:
# a run from index 30 that was never confirmed.
LINES = [
    RunLine("b1", 100.0, 10, 0.0),
    RunLine("b1", 500.0, 20, 1000.0),
    RunLine("b2", 50.0, 30, 2000.0),
    RunLine("b1", 600.0, 40, 3000.0),
    RunLine("b1", 700.0, 40, 3000.0),
    ConfirmedLine("b1", 1000.0, CONFIRMED_AT),
]


@pytest.mark.parametrize(
    "lines, entry, seconds_before",
    [
        pytest.param(LINES, frame(5, 0.0), None, id="before the first run"),
        pytest.param(LINES, frame(10, 0.0), 900, id="on a run's index"),
        pytest.param(LINES, frame(15, 50.0), 850, id="between runs"),
        pytest.param(LINES, frame(25, 1010.0), 490, id="after a restart"),
        pytest.param(LINES, frame(30, 2000.0), None, id="another boot"),
        pytest.param(LINES, frame(45, 3010.0), 290, id="later line wins"),
        pytest.param(LINES[:-1], frame(15, 50.0), None, id="no confirmed line"),
        pytest.param(
            LINES, frame(15, 50.0, True), None, id="confirmed already"
        ),
        pytest.param(LINES, frame(15, None), None, id="elapsed_s unknown"),
    ],
)
def test_a_frame_takes_its_time_from_its_runs_confirmation(
    lines, entry, seconds_before
):
    expected = (
        entry if seconds_before is None else filled(entry, seconds_before)
    )
    assert backfill([entry], lines) == [expected]


def test_backfilled_wall_keeps_the_utc_offset_of_the_confirmed_line():
    entry = backfill([frame(15, 50.0)], LINES)[0]
    assert entry.wall.utcoffset() == timedelta(hours=2)


def test_every_run_of_the_confirmed_boot_is_filled():
    entries = [frame(10, 0.0), frame(20, 1000.0), frame(21, 1010.0)]
    assert backfill(entries, LINES) == [
        filled(entries[0], 900),
        filled(entries[1], 500),
        filled(entries[2], 490),
    ]


def test_the_first_confirmed_line_of_a_boot_counts():
    later = ConfirmedLine("b1", 1000.0, CONFIRMED_AT + timedelta(hours=1))
    entry = frame(15, 50.0)
    assert backfill([entry], [*LINES, later]) == [filled(entry, 850)]


def test_a_time_out_of_range_leaves_the_frame_as_it_was():
    entry = frame(15, 1e12)
    assert backfill([entry], LINES) == [entry]
