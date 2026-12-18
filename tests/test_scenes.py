# One module per format, as the source is; its rules share the helpers.
# pylint: disable=too-many-lines
"""Scene format and catalog (step 2.1): S10, L1, L7, O6.

Hidden scenes and scene.toml updates (step 5.1): S11.
Pause and ending (step 5.7d-1): L10, L11.
"""

import logging
import os
import shutil
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from zeitmaschine.core.scenes import catalog as catalog_module
from zeitmaschine.core.scenes import edit
from zeitmaschine.core.scenes.catalog import (
    Catalog,
    FrameTime,
    Scene,
    load_scene,
)
from zeitmaschine.core.scenes.clock_file import (
    CLOCK_FILE,
    append_confirmed,
    append_run,
)
from zeitmaschine.core.scenes.edit import (
    catalog_order,
    live_scenes,
    new_scene,
    pause_live,
    retime_live,
    set_scene_order,
    stop_live,
    update_scene_meta,
)
from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    META_LOCK,
    SCENE_FILE,
    SCENES_DIR,
    VERSION_FILE,
    Crop,
    FrameEntry,
    SceneError,
    SceneMeta,
    append_frame,
    create_frames_file,
    lock_file,
    next_index,
    read_scene_meta,
    write_data_version,
    write_scene_meta,
)
from zeitmaschine.recorder import recorder
from zeitmaschine.recorder.camera import FakeCamera
from zeitmaschine.recorder.recorder import Machine, Recorder

CET = timezone(timedelta(hours=1))
START = datetime(2026, 7, 1, 12, 0, tzinfo=CET)
META = SceneMeta(title="Szene", live=False, interval_s=10.0)


def entry(index, elapsed=None, wall=None, confirmed=False, gap=False):
    """A frame line for <index:06d>.jpg."""
    return FrameEntry(index, f"{index:06d}.jpg", elapsed, wall, confirmed, gap)


def timed(index, start=START, interval=10.0):
    """A frame with elapsed and a confirmed wall time."""
    elapsed = index * interval
    wall = start + timedelta(seconds=elapsed)
    return entry(index, elapsed, wall, confirmed=True)


def make_scene(data_dir, slug, meta=META, frames=(), jpegs=True):
    """A scene folder written with the format writers."""
    scene_dir = data_dir / SCENES_DIR / slug
    scene_dir.mkdir(parents=True)
    write_scene_meta(scene_dir, meta)
    create_frames_file(scene_dir)
    for frame in frames:
        add_frame(scene_dir, frame, jpeg=jpegs)
    return scene_dir


def add_frame(scene_dir, frame, jpeg=True):
    """In the recorder's order: the JPEG first, then its line."""
    if jpeg:
        (scene_dir / frame.file).write_bytes(b"jpeg")
    append_frame(scene_dir, frame)


def append_raw(scene_dir, data):
    """Bytes appended to frames.csv as they are, e.g. a partial line."""
    with (scene_dir / FRAMES_FILE).open("ab") as file:
        file.write(data)


def ids(catalog):
    """Scene ids in display order."""
    return [info.id for info in catalog.scenes()]


@pytest.fixture(name="data_dir")
def fixture_data_dir(tmp_path):
    """An empty data folder with VERSION and scenes/."""
    write_data_version(tmp_path)
    (tmp_path / SCENES_DIR).mkdir()
    return tmp_path


# --- Format round-trip ------------------------------------------------------


@pytest.mark.parametrize(
    "meta",
    [
        SceneMeta(title="Plain", live=False, interval_s=5.0),
        SceneMeta(
            title='Grüße "aus" C:\\Bühne\\ – ok',
            live=True,
            interval_s=0.5,
            description="Zeile 1\nZeile 2\tmit Tab \x7f und \x00",
            order=-3,
            crop=Crop(left=0, top=15, right=0, bottom=0),
            start_wall=START,
            hidden=True,
        ),
        SceneMeta(
            title="Naive start",
            live=False,
            interval_s=300.0,
            start_wall=datetime(2026, 7, 1, 12, 0, 30, 250000),
        ),
    ],
)
def test_scene_toml_round_trips_through_tomllib(tmp_path, meta):
    write_scene_meta(tmp_path, meta)
    assert read_scene_meta(tmp_path / SCENE_FILE) == meta


def test_frames_csv_round_trips(data_dir):
    frames = [
        entry(0, 0.0, START, confirmed=True),
        entry(1, 10.25, START + timedelta(seconds=10.25)),
        entry(2, 3600.125, None, gap=True),
        entry(3),
        FrameEntry(4, "frame, with comma.jpg", 1e-3, None, False, False),
    ]
    scene_dir = make_scene(data_dir, "a", frames=frames)
    assert load_scene(scene_dir).frames == frames


def test_newer_format_with_extra_keys_and_columns_stays_readable(data_dir):
    scene_dir = data_dir / SCENES_DIR / "a"
    scene_dir.mkdir()
    (scene_dir / SCENE_FILE).write_text(
        'title = "A"\nlive = false\ninterval_s = 5\nfuture = [1, 2]\n'
    )
    (scene_dir / FRAMES_FILE).write_text(
        "extra,index,file,elapsed_s,wall,wall_confirmed,gap_before\n"
        "x,0,000000.jpg,0.0,,0,0\n"
    )
    (scene_dir / "000000.jpg").write_bytes(b"jpeg")
    scene = load_scene(scene_dir)
    assert scene.meta == SceneMeta("A", live=False, interval_s=5.0)
    assert scene.frames == [entry(0, 0.0)]


@pytest.mark.parametrize(
    "toml",
    [
        'start_wall = "2026-07-01T12:00:00+01:00"',
        "start_wall = 2026-07-01T12:00:00+01:00",
    ],
    ids=["string", "toml datetime"],
)
def test_start_wall_is_an_iso_string_or_a_toml_datetime(tmp_path, toml):
    (tmp_path / SCENE_FILE).write_text(
        f'title = "A"\nlive = false\ninterval_s = 5\n{toml}\n'
    )
    assert read_scene_meta(tmp_path / SCENE_FILE).start_wall == START


@pytest.mark.parametrize(
    "toml, key",
    [
        ("description = 1", "description"),
        ('order = "1"', "order"),
        ("crop = { left = -1 }", "crop"),
        ('crop = { top = "15" }', "crop"),
        ('start_wall = "gestern"', "start_wall"),
        ("start_wall = 2026-07-01", "start_wall"),
        ("start_wall = 0001-01-01T00:00:00", "start_wall"),
        ('hidden = "ja"', "hidden"),
    ],
)
def test_bad_optional_key_is_ignored_with_a_warning(
    tmp_path, caplog, toml, key
):
    (tmp_path / SCENE_FILE).write_text(
        f'title = "A"\nlive = false\ninterval_s = 5\n{toml}\n'
    )
    with caplog.at_level(logging.WARNING):
        meta = read_scene_meta(tmp_path / SCENE_FILE)
    assert meta == SceneMeta("A", live=False, interval_s=5.0)
    assert [m for m in caplog.messages if f"{key} ignored" in m]


# --- Writers ----------------------------------------------------------------


def test_frames_file_appears_only_with_its_whole_header(tmp_path, monkeypatch):
    def power_cut(_fd):
        raise OSError("power cut")

    monkeypatch.setattr(os, "fsync", power_cut)
    with pytest.raises(OSError):
        create_frames_file(tmp_path)
    assert not (tmp_path / FRAMES_FILE).exists()


def test_frames_file_is_never_created_over_an_existing_one(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    before = (scene_dir / FRAMES_FILE).read_bytes()
    with pytest.raises(FileExistsError):
        create_frames_file(scene_dir)
    assert (scene_dir / FRAMES_FILE).read_bytes() == before


def test_append_to_an_empty_frames_file_writes_the_header_first(data_dir):
    scene_dir = make_scene(data_dir, "a")
    (scene_dir / FRAMES_FILE).write_bytes(b"")
    add_frame(scene_dir, timed(0))
    add_frame(scene_dir, timed(1))
    assert load_scene(scene_dir).frames == [timed(0), timed(1)]


@pytest.mark.parametrize("name", ["", "../a.jpg", "sub/a.jpg", "a\nb.jpg"])
def test_append_rejects_a_file_name_the_reader_would_refuse(data_dir, name):
    scene_dir = make_scene(data_dir, "a")
    with pytest.raises(ValueError):
        append_frame(scene_dir, FrameEntry(0, name, None, None, False, False))


def cut_last_newline(scene_dir):
    """A power cut just before the newline of the last line."""
    path = scene_dir / FRAMES_FILE
    path.write_bytes(path.read_bytes()[:-1])


@pytest.mark.parametrize(
    "damage, expected",
    [
        pytest.param(lambda d: None, 2, id="intact"),
        pytest.param(cut_last_newline, 2, id="last line without newline"),
        pytest.param(
            lambda d: (d / "000007.jpg").write_bytes(b"jpeg"),
            8,
            id="jpeg without line",
        ),
        pytest.param(
            lambda d: append_raw(d, b"9" * 400 + b",x.jpg,,,0,0\n"),
            2,
            id="corrupt line index",
        ),
        pytest.param(
            lambda d: (d / "1000000000.jpg").write_bytes(b"jpeg"),
            2,
            id="corrupt jpeg index",
        ),
    ],
)
def test_next_index_is_above_every_index_on_disk(data_dir, damage, expected):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0), timed(1)])
    damage(scene_dir)
    assert next_index(scene_dir) == expected


def test_next_index_of_a_new_scene_is_zero(data_dir):
    assert next_index(make_scene(data_dir, "a")) == 0


# --- Tolerance --------------------------------------------------------------


def test_truncated_last_line_is_ignored(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0), timed(1)])
    (scene_dir / "000002.jpg").write_bytes(b"jpeg")
    append_raw(scene_dir, b"2,000002.jpg,20.0,2026-07-01T12:0")
    assert load_scene(scene_dir).frames == [timed(0), timed(1)]


def test_malformed_line_is_skipped_with_a_log_line(data_dir, caplog):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    append_raw(scene_dir, b"1,000001.jpg,not a number,,0,0\n")
    add_frame(scene_dir, timed(2))
    with caplog.at_level(logging.WARNING):
        frames = load_scene(scene_dir).frames
    assert frames == [timed(0), timed(2)]
    assert len(caplog.messages) == 1
    assert caplog.messages[0].startswith("a: line 3 of frames.csv skipped")


def test_append_after_a_truncated_line_keeps_the_new_frame(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    append_raw(scene_dir, b"1,000001.jp")
    add_frame(scene_dir, timed(2))
    assert load_scene(scene_dir).frames == [timed(0), timed(2)]


@pytest.mark.parametrize(
    "wall", [datetime(1, 1, 1), datetime(9999, 12, 31, 23, 59, 59)]
)
def test_line_with_a_wall_time_out_of_range_is_skipped(data_dir, caplog, wall):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    add_frame(scene_dir, entry(1, 10.0, wall))
    add_frame(scene_dir, timed(2))
    with caplog.at_level(logging.WARNING):
        infos = Catalog(data_dir).scenes()
    assert [(i.id, i.frame_count) for i in infos] == [("a", 2)]
    assert [m for m in caplog.messages if "line 3 of frames.csv skipped" in m]


def test_lines_without_their_jpeg_are_dropped_with_a_log_line(data_dir, caplog):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    add_frame(scene_dir, timed(1), jpeg=False)
    add_frame(scene_dir, timed(2), jpeg=False)
    with caplog.at_level(logging.WARNING):
        frames = load_scene(scene_dir).frames
    assert frames == [timed(0)]
    assert caplog.messages == ["a: 2 frame lines without their JPEG dropped"]


def test_file_names_outside_the_scene_folder_are_rejected(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    (data_dir / SCENES_DIR / "outside.jpg").write_bytes(b"jpeg")
    append_raw(scene_dir, b"1,../outside.jpg,10.0,,0,0\n")
    assert load_scene(scene_dir).frames == [timed(0)]


# --- reload_if_changed ------------------------------------------------------


def test_reload_if_changed_reads_only_appended_lines(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0), timed(1)])
    scene = load_scene(scene_dir)
    loaded = list(scene.frames)
    add_frame(scene_dir, timed(2))
    add_frame(scene_dir, timed(3))
    assert scene.reload_if_changed()
    assert scene.frames == [timed(0), timed(1), timed(2), timed(3)]
    # The frames read before are kept, not parsed again.
    assert all(a is b for a, b in zip(scene.frames, loaded))


def test_reload_if_changed_without_change_returns_false(data_dir):
    scene = load_scene(make_scene(data_dir, "a", frames=[timed(0)]))
    assert not scene.reload_if_changed()


def test_reload_takes_a_partial_line_once_it_is_complete(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    scene = load_scene(scene_dir)
    (scene_dir / "000001.jpg").write_bytes(b"jpeg")
    append_raw(scene_dir, b"1,000001.jpg,10.0,")
    assert not scene.reload_if_changed()
    append_raw(scene_dir, b",0,0\n")
    assert scene.reload_if_changed()
    assert scene.frames == [timed(0), entry(1, 10.0)]


def replace_frames_file(scene_dir):
    """A new frames.csv holding only frame 1."""
    (scene_dir / FRAMES_FILE).unlink()
    create_frames_file(scene_dir)
    append_frame(scene_dir, timed(1))


def test_reload_reads_a_replaced_file_in_full(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0), timed(1)])
    scene = load_scene(scene_dir)
    replace_frames_file(scene_dir)
    assert scene.reload_if_changed()
    assert scene.frames == [timed(1)]


def test_reload_reads_a_file_rewritten_in_place_in_full(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0), timed(1)])
    scene = load_scene(scene_dir)
    other = make_scene(data_dir, "b", frames=[timed(5), timed(6), timed(7)])
    for name in ("000005.jpg", "000006.jpg", "000007.jpg"):
        (scene_dir / name).write_bytes(b"jpeg")
    inode = (scene_dir / FRAMES_FILE).stat().st_ino
    # Truncate and write: the inode stays, the file only grows.
    (scene_dir / FRAMES_FILE).write_bytes((other / FRAMES_FILE).read_bytes())
    assert (scene_dir / FRAMES_FILE).stat().st_ino == inode
    assert scene.reload_if_changed()
    assert scene.frames == [timed(5), timed(6), timed(7)]


@pytest.mark.parametrize(
    "change, generations",
    [
        pytest.param(lambda d: add_frame(d, timed(2)), 0, id="append"),
        pytest.param(replace_frames_file, 1, id="replace"),
    ],
)
def test_generation_grows_only_when_frames_are_read_in_full(
    data_dir, change, generations
):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0), timed(1)])
    scene = load_scene(scene_dir)
    before = scene.generation
    change(scene_dir)
    assert scene.reload_if_changed()
    assert scene.generation - before == generations


def test_reload_picks_up_a_changed_scene_toml(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    scene = load_scene(scene_dir)
    write_scene_meta(scene_dir, SceneMeta("Neu", live=True, interval_s=2.0))
    assert scene.reload_if_changed()
    assert scene.meta.title == "Neu"


# --- Catalog ----------------------------------------------------------------


def test_l1_live_first_then_order_then_start_time_then_slug(data_dir):
    later = START + timedelta(days=1)
    make_scene(data_dir, "a-nothing", frames=[entry(0)])
    make_scene(data_dir, "b-nothing", frames=[entry(0)])
    make_scene(data_dir, "c-first-wall", frames=[timed(0, start=later)])
    make_scene(
        data_dir,
        "d-start-wall",
        SceneMeta("d", live=False, interval_s=1.0, start_wall=START),
        frames=[entry(0)],
    )
    make_scene(
        data_dir,
        "e-order-2",
        SceneMeta("e", live=False, interval_s=1.0, order=2),
        frames=[entry(0)],
    )
    make_scene(
        data_dir,
        "f-order-1",
        SceneMeta("f", live=False, interval_s=1.0, order=1),
        frames=[entry(0)],
    )
    make_scene(
        data_dir,
        "g-live",
        SceneMeta("g", live=True, interval_s=1.0, order=9),
        frames=[entry(0)],
    )
    assert ids(Catalog(data_dir)) == [
        "g-live",
        "f-order-1",
        "e-order-2",
        "d-start-wall",
        "c-first-wall",
        "a-nothing",
        "b-nothing",
    ]


def test_l1_of_several_live_scenes_the_one_written_last_stays_live(
    data_dir, caplog
):
    live = SceneMeta("Live", live=True, interval_s=10.0)
    # The slug alone would pick "alt", the frames.csv written last "neu".
    alt = make_scene(data_dir, "alt", live, frames=[timed(0)])
    make_scene(data_dir, "neu", live, frames=[timed(0)])
    os.utime(alt / FRAMES_FILE, (1, 1))
    with caplog.at_level(logging.WARNING):
        infos = Catalog(data_dir).scenes()
    assert [(i.id, i.is_live) for i in infos] == [
        ("neu", True),
        ("alt", False),
    ]
    assert caplog.messages == ["several live scenes: neu stays live, not alt"]


@pytest.mark.parametrize(
    "break_scene, reason",
    [
        pytest.param(
            lambda d: (d / SCENE_FILE).unlink(),
            "scene.toml missing",
            id="no scene.toml",
        ),
        pytest.param(
            lambda d: (d / SCENE_FILE).write_text("title = "),
            "scene.toml: ",
            id="broken scene.toml",
        ),
        pytest.param(
            lambda d: (d / SCENE_FILE).write_text(
                "title = 1\nlive = false\ninterval_s = 1.0\n"
            ),
            "title: unexpected value 1",
            id="wrong type",
        ),
        pytest.param(
            lambda d: (d / SCENE_FILE).write_text(
                f'title = "x"\nlive = false\ninterval_s = {"9" * 400}\n'
            ),
            "int too large to convert to float",
            id="interval_s overflows",
        ),
        pytest.param(
            lambda d: (d / FRAMES_FILE).write_text("index,file\n"),
            "header lacks",
            id="bad header",
        ),
        pytest.param(lambda d: None, "no readable frames", id="no frames"),
        pytest.param(
            lambda d: append_frame(d, timed(0)),
            "no readable frames",
            id="no jpegs",
        ),
    ],
)
def test_s10_unloadable_scene_is_skipped_with_a_log_line(
    data_dir, caplog, break_scene, reason
):
    make_scene(data_dir, "good", frames=[timed(0)])
    break_scene(make_scene(data_dir, "broken"))
    with caplog.at_level(logging.WARNING):
        catalog = Catalog(data_dir)
    assert ids(catalog) == ["good"]
    assert any(
        m.startswith("scene broken skipped") and reason in m
        for m in caplog.messages
    ), caplog.messages


def test_s10_skipped_scene_is_logged_once_across_refreshes(data_dir, caplog):
    make_scene(data_dir, "empty")
    with caplog.at_level(logging.WARNING):
        catalog = Catalog(data_dir)
        catalog.refresh()
    assert caplog.messages == ["scene empty skipped: no readable frames"]


def test_dot_folders_are_not_scenes(data_dir):
    make_scene(data_dir, "a", frames=[timed(0)])
    make_scene(data_dir, ".trash", frames=[timed(0)])
    assert ids(Catalog(data_dir)) == ["a"]


def test_scenes_stay_when_the_scenes_folder_cannot_be_listed(data_dir, caplog):
    make_scene(data_dir, "a", frames=[timed(0)])
    catalog = Catalog(data_dir)
    (data_dir / SCENES_DIR).rename(data_dir / "moved")
    with caplog.at_level(logging.WARNING):
        catalog.refresh()
    assert ids(catalog) == ["a"]
    assert [m for m in caplog.messages if m.startswith("scenes not listed")]


def test_l7_live_scene_without_frames_is_listed_with_zero_frames(data_dir):
    make_scene(data_dir, "live", SceneMeta("Live", live=True, interval_s=5.0))
    infos = Catalog(data_dir).scenes()
    assert [(i.id, i.is_live, i.frame_count) for i in infos] == [
        ("live", True, 0)
    ]


def test_refresh_picks_up_added_removed_and_grown_scenes(data_dir):
    make_scene(data_dir, "gone", frames=[timed(0)])
    grows = make_scene(data_dir, "grows")
    catalog = Catalog(data_dir)
    assert ids(catalog) == ["gone"]
    for path in (data_dir / SCENES_DIR / "gone").iterdir():
        path.unlink()
    (data_dir / SCENES_DIR / "gone").rmdir()
    add_frame(grows, timed(0))
    make_scene(data_dir, "new", frames=[timed(0)])
    catalog.refresh()
    assert ids(catalog) == ["grows", "new"]


def test_scene_info_maps_the_loaded_frames(data_dir):
    make_scene(
        data_dir,
        "a",
        SceneMeta("Titel", live=False, interval_s=10.0, description="Text"),
        frames=[timed(0), timed(1), timed(6)],
    )
    make_scene(data_dir, "b", frames=[entry(0), entry(1)])
    a, b = Catalog(data_dir).scenes()
    assert (a.title, a.description, a.frame_count) == ("Titel", "Text", 3)
    assert (a.real_duration_s, b.real_duration_s) == (60.0, None)
    assert not a.live_fresh


def test_o6_frame_time_carries_what_the_frame_line_knows(data_dir):
    frames = [
        entry(0, 0.0, START, confirmed=True),
        entry(1, 10.0, START + timedelta(seconds=10)),
        entry(2, None, START + timedelta(seconds=20)),
    ]
    make_scene(data_dir, "a", frames=frames)
    catalog = Catalog(data_dir)
    assert [catalog.frame_time("a", i) for i in range(4)] == [
        FrameTime(1, 0.0, START, True),
        FrameTime(1, 10.0, START + timedelta(seconds=10), False),
        None,
        None,
    ]
    assert catalog.frame_time("unknown", 0) is None


CEST = timezone(timedelta(hours=2))


@pytest.mark.parametrize(
    ("start", "wall", "day"),
    [
        pytest.param(
            datetime(2026, 7, 1, 22, 0, tzinfo=CEST),
            datetime(2026, 7, 2, 1, 0, tzinfo=CEST),
            2,
            id="after-midnight",
        ),
        pytest.param(
            datetime(2026, 7, 1, 8, 0, tzinfo=CEST),
            datetime(2026, 7, 1, 23, 59, tzinfo=CEST),
            1,
            id="before-midnight",
        ),
        pytest.param(
            datetime(2026, 10, 25, 0, 30, tzinfo=CEST),
            datetime(2026, 10, 25, 23, 59, tzinfo=CET),
            1,
            id="dst-ends-24.5-h-later-same-date",
        ),
        pytest.param(
            datetime(2026, 3, 28, 23, 30, tzinfo=CET),
            datetime(2026, 3, 29, 23, 45, tzinfo=CEST),
            2,
            id="dst-starts-23-h-later-next-date",
        ),
        pytest.param(
            datetime(2026, 7, 1, 20, 0, tzinfo=timezone.utc),
            datetime(2026, 7, 2, 1, 0, tzinfo=CEST),
            2,
            id="start-stored-in-utc-counts-in-local-time",
        ),
    ],
)
@pytest.mark.usefixtures("berlin")
def test_o6_the_day_counts_calendar_days_from_the_start_date(
    data_dir, start, wall, day
):
    elapsed = wall.timestamp() - start.timestamp()
    frames = [entry(0, elapsed, wall, confirmed=True)]
    make_scene(data_dir, "a", replace(META, start_wall=start), frames)

    assert Catalog(data_dir).frame_time("a", 0).day == day


@pytest.mark.usefixtures("berlin")
def test_o6_an_unconfirmed_frame_takes_the_day_of_its_shown_time(data_dir):
    start = datetime(2026, 7, 1, 22, 0, tzinfo=CEST)
    after_midnight = 3 * 3600.0
    frames = [
        entry(0, 0.0, start, confirmed=True),
        entry(1, after_midnight, start + timedelta(hours=3), confirmed=True),
        # A restart without network: the clock went back a day and
        # elapsed_s went on from the frame before.
        entry(2, after_midnight + 10.0, start - timedelta(days=1)),
        entry(3, 35 * 3600.0, datetime(2026, 7, 3, 9, 0, tzinfo=CEST), True),
    ]
    make_scene(data_dir, "a", replace(META, start_wall=start), frames)
    catalog = Catalog(data_dir)

    assert [catalog.frame_time("a", i).day for i in range(4)] == [1, 2, 2, 3]


@pytest.mark.parametrize(
    ("start", "elapsed", "day"),
    [
        pytest.param(
            datetime(9999, 12, 31, 23, 0, tzinfo=timezone.utc),
            90000.0,
            2,
            id="unconfirmed-frame-past-year-9999",
        ),
        pytest.param(
            datetime(9999, 12, 31, 20, 0, tzinfo=timezone(-timedelta(hours=5))),
            0.0,
            1,
            id="start-past-year-9999-in-local-time",
        ),
        pytest.param(
            datetime(1, 1, 1, 3, 0, tzinfo=CEST),
            0.0,
            1,
            id="start-before-year-1-in-local-time",
        ),
    ],
)
@pytest.mark.usefixtures("berlin")
def test_o6_a_date_out_of_range_falls_back_to_24_h_days(
    data_dir, start, elapsed, day
):
    frames = [entry(0, elapsed)]
    make_scene(data_dir, "a", replace(META, start_wall=start), frames)

    assert Catalog(data_dir).frame_time("a", 0).day == day


@pytest.mark.parametrize(
    ("elapsed", "day"), [(86399.0, 1), (86400.0, 2), (99 * 86400.0, 100)]
)
def test_o6_without_a_start_a_day_is_24_h_since_the_start(
    data_dir, elapsed, day
):
    # The confirmed wall time is past midnight already; without a start
    # there is no date to count from.
    wall = START + timedelta(seconds=elapsed)
    make_scene(data_dir, "a", frames=[entry(0, elapsed, wall, True)])

    assert Catalog(data_dir).frame_time("a", 0).day == day


# --- Back-filled times (L9) -------------------------------------------------

# The wall time an unconfirmed clock wrote: wrong, never shown.
RAW = datetime(2026, 1, 1, tzinfo=CET)


def unconfirmed(index, elapsed):
    """A frame taken on an unconfirmed clock."""
    return entry(index, elapsed, RAW + timedelta(seconds=elapsed))


@pytest.mark.usefixtures("berlin")
def test_l9_a_confirmed_line_appended_later_fills_its_boot_on_refresh(
    data_dir,
):
    start = datetime(2026, 7, 1, 22, 0, tzinfo=CEST)
    scene_dir = make_scene(data_dir, "a", replace(META, start_wall=start))
    add_frame(scene_dir, entry(0, 0.0, start, confirmed=True))
    # A day without power: after the reboot elapsed_s went on from 0.0.
    append_run(scene_dir, "b2", mono_s=50.0, index=1, elapsed_s=10.0)
    add_frame(scene_dir, unconfirmed(1, 10.0))
    add_frame(scene_dir, unconfirmed(2, 3610.0))
    catalog = Catalog(data_dir)
    assert catalog.frame_time("a", 1) == FrameTime(
        1, 10.0, RAW + timedelta(seconds=10), False
    )

    confirmed = datetime(2026, 7, 3, 9, 0, 5, tzinfo=CEST)
    append_confirmed(scene_dir, "b2", mono_s=3655.0, wall=confirmed)
    catalog.refresh()

    assert [catalog.frame_time("a", i) for i in (1, 2)] == [
        FrameTime(
            3, 34 * 3600.0, datetime(2026, 7, 3, 8, 0, tzinfo=CEST), True
        ),
        FrameTime(
            3, 35 * 3600.0, datetime(2026, 7, 3, 9, 0, tzinfo=CEST), True
        ),
    ]


def test_l9_frames_appended_to_a_confirmed_boot_are_filled_incrementally(
    data_dir,
):
    scene_dir = make_scene(data_dir, "a")
    append_run(scene_dir, "b1", mono_s=100.0, index=0, elapsed_s=0.0)
    append_confirmed(scene_dir, "b1", mono_s=100.0, wall=START)
    add_frame(scene_dir, unconfirmed(0, 0.0))
    scene = load_scene(scene_dir)
    generation = scene.generation

    add_frame(scene_dir, unconfirmed(1, 10.0))

    assert scene.reload_if_changed()
    assert scene.frames == [timed(0), timed(1)]
    assert scene.generation == generation


def test_l9_a_clock_file_replaced_by_a_shorter_one_unfills_the_frames(
    data_dir,
):
    scene_dir = make_scene(data_dir, "a")
    append_run(scene_dir, "b1", mono_s=100.0, index=0, elapsed_s=0.0)
    append_confirmed(scene_dir, "b1", mono_s=100.0, wall=START)
    add_frame(scene_dir, unconfirmed(0, 0.0))
    scene = load_scene(scene_dir)
    assert scene.frames == [timed(0)]
    generation = scene.generation

    (scene_dir / CLOCK_FILE).unlink()
    append_run(scene_dir, "b1", mono_s=100.0, index=0, elapsed_s=0.0)

    assert scene.reload_if_changed()
    assert scene.frames == [unconfirmed(0, 0.0)]
    assert scene.generation == generation


def test_l9_a_run_line_written_while_frames_csv_is_read_counts_next_refresh(
    data_dir, monkeypatch
):
    scene_dir = make_scene(data_dir, "a")
    append_run(scene_dir, "b1", mono_s=100.0, index=0, elapsed_s=0.0)
    append_confirmed(scene_dir, "b1", mono_s=100.0, wall=START)
    add_frame(scene_dir, unconfirmed(0, 0.0))
    scene = load_scene(scene_dir)
    stat = catalog_module.signature

    def recorder_restarts_after_the_clock_stat(path):
        sig = stat(path)
        if path.name == CLOCK_FILE:
            monkeypatch.setattr(catalog_module, "signature", stat)
            # A reboot: boot b2 is not confirmed yet.
            append_run(scene_dir, "b2", mono_s=30.0, index=1, elapsed_s=10.0)
            add_frame(scene_dir, unconfirmed(1, 10.0))
        return sig

    monkeypatch.setattr(
        catalog_module, "signature", recorder_restarts_after_the_clock_stat
    )
    scene.reload_if_changed()
    # Filled from the run of boot b1, read without the run line of b2.
    assert scene.frames[1].wall_confirmed

    assert scene.reload_if_changed()
    assert scene.frames == [timed(0), unconfirmed(1, 10.0)]


@pytest.mark.usefixtures("berlin")
def test_l8_frames_appended_after_a_filled_boot_keep_its_lag(data_dir):
    start = datetime(2026, 7, 1, 22, 0, tzinfo=CEST)
    scene_dir = make_scene(data_dir, "a", replace(META, start_wall=start))
    add_frame(scene_dir, entry(0, 0.0, start, confirmed=True))
    # A day without power; boot b2 is confirmed later, so it is filled.
    append_run(scene_dir, "b2", mono_s=50.0, index=1, elapsed_s=10.0)
    add_frame(scene_dir, unconfirmed(1, 10.0))
    add_frame(scene_dir, unconfirmed(2, 3610.0))
    confirmed = datetime(2026, 7, 3, 9, 0, 5, tzinfo=CEST)
    append_confirmed(scene_dir, "b2", mono_s=3655.0, wall=confirmed)
    catalog = Catalog(data_dir)
    # Boot b3 is never confirmed; its frames are read incrementally.
    append_run(scene_dir, "b3", mono_s=20.0, index=3, elapsed_s=3620.0)
    add_frame(scene_dir, unconfirmed(3, 3620.0))
    catalog.refresh()

    # elapsed_s alone would put frame 3 on day 1.
    assert [catalog.frame_time("a", i).day for i in (1, 2, 3)] == [3, 3, 3]
    assert not catalog.frame_time("a", 3).wall_confirmed


def test_s10_an_unreadable_clock_file_leaves_the_frames_as_written(
    data_dir, caplog
):
    scene_dir = make_scene(data_dir, "a", frames=[unconfirmed(0, 0.0)])
    (scene_dir / CLOCK_FILE).mkdir()

    catalog = Catalog(data_dir)
    catalog.refresh()

    assert catalog.scene("a").frames == [unconfirmed(0, 0.0)]
    assert caplog.text.count(f"{CLOCK_FILE} not read") == 1


def test_s10_a_clock_file_that_cannot_be_statted_still_lists_the_scene(
    data_dir,
):
    make_scene(data_dir, "a", frames=[timed(0)])
    scene_dir = make_scene(data_dir, "b", frames=[timed(0, START + HOUR)])
    # A symlink to itself: stat raises ELOOP, not FileNotFoundError.
    os.symlink(CLOCK_FILE, scene_dir / CLOCK_FILE)

    assert ids(Catalog(data_dir)) == ["a", "b"]
    assert catalog_order(data_dir) == ["a", "b"]


@pytest.mark.parametrize(
    "version, expected",
    [
        (None, "missing, loading anyway"),
        ("2", "is '2', this player knows 1; loading anyway"),
        ("eins", "is 'eins', this player knows 1; loading anyway"),
    ],
)
def test_unexpected_version_warns_and_loads_anyway(
    data_dir, caplog, version, expected
):
    make_scene(data_dir, "a", frames=[timed(0)])
    if version is None:
        os.remove(data_dir / VERSION_FILE)
    else:
        (data_dir / VERSION_FILE).write_text(version)
    with caplog.at_level(logging.WARNING):
        catalog = Catalog(data_dir)
    assert ids(catalog) == ["a"]
    assert [m for m in caplog.messages if expected in m]


# --- Hidden scenes (S11) ------------------------------------------------------

LIVE = SceneMeta("Live", live=True, interval_s=10.0)


@pytest.mark.parametrize("live", [False, True], ids=["scene", "live scene"])
def test_s11_hidden_scene_is_not_in_the_collection(data_dir, live):
    make_scene(data_dir, "shown", frames=[timed(0)])
    make_scene(
        data_dir,
        "hidden",
        SceneMeta("Hidden", live=live, interval_s=10.0, hidden=True),
        frames=[timed(0)],
    )
    assert ids(Catalog(data_dir)) == ["shown"]


def test_s11_web_catalog_lists_hidden_scenes_and_the_hidden_live_one_first(
    data_dir,
):
    make_scene(data_dir, "shown", frames=[timed(0)])
    make_scene(data_dir, "live", replace(LIVE, hidden=True), frames=[timed(0)])
    infos = Catalog(data_dir, include_hidden=True).scenes()
    assert [(i.id, i.is_live, i.hidden) for i in infos] == [
        ("live", True, True),
        ("shown", False, False),
    ]


def test_s11_hidden_live_scene_is_still_recorded(data_dir):
    make_scene(data_dir, "live", replace(LIVE, hidden=True))
    assert [path.name for path, _ in live_scenes(data_dir)] == ["live"]


def test_s11_scene_hidden_at_runtime_leaves_and_rejoins_the_catalog(data_dir):
    make_scene(data_dir, "shown", frames=[timed(0)])
    scene_dir = make_scene(data_dir, "toggled", frames=[timed(0)])
    catalog = Catalog(data_dir)
    update_scene_meta(scene_dir, hidden=True)
    catalog.refresh()
    assert ids(catalog) == ["shown"]
    update_scene_meta(scene_dir, hidden=False)
    catalog.refresh()
    assert ids(catalog) == ["shown", "toggled"]


def test_s6_title_and_description_changed_from_the_web_reach_the_player(
    data_dir,
):
    scene_dir = make_scene(data_dir, "garten", frames=[timed(0)])
    catalog = Catalog(data_dir)
    update_scene_meta(scene_dir, title="Neuer Titel", description="Neu")
    catalog.refresh()
    [info] = catalog.scenes()
    assert (info.title, info.description) == ("Neuer Titel", "Neu")


def test_visible_scene_toml_has_no_hidden_key(tmp_path):
    write_scene_meta(tmp_path, META)
    assert "hidden" not in (tmp_path / SCENE_FILE).read_text()


# --- scene.toml updates -------------------------------------------------------

ODD_TEXT = 'Grüße "aus" C:\\Bühne\\ \x00\x1f\x7f – ok'


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ODD_TEXT},
        {"description": "Zeile 1\nZeile 2\r\n\t" + ODD_TEXT},
        {"description": None},
        {"order": 3, "hidden": True},
        {"hidden": False},
        {"interval_s": 60},
        {"live": False},
    ],
)
def test_update_scene_meta_round_trips(data_dir, changes):
    old = replace(LIVE, description="Alt", order=1, hidden=True)
    scene_dir = make_scene(data_dir, "a", old)
    written = update_scene_meta(scene_dir, **changes)
    assert written == replace(old, **changes)
    assert read_scene_meta(scene_dir / SCENE_FILE) == written


@pytest.mark.parametrize(
    "changes",
    [
        {"start_wall": None},
        {"crop": None},
        {"live": True},
        {"title": " \n\t"},
        {"title": None},
        {"title": "\ud800"},
        {"order": True},
        {"hidden": 1},
        {"interval_s": 0.5},
        {"interval_s": 86401},
        {"interval_s": float("nan")},
        {"interval_s": 10**400},
    ],
)
def test_update_scene_meta_refuses_what_it_must_not_write(data_dir, changes):
    scene_dir = make_scene(data_dir, "a", LIVE)
    before = (scene_dir / SCENE_FILE).read_bytes()
    with pytest.raises(ValueError):
        update_scene_meta(scene_dir, **changes)
    assert (scene_dir / SCENE_FILE).read_bytes() == before


class ConfirmedMachine(Machine):
    """The real clocks, confirmed by network time, so start_wall is written."""

    def clock_confirmed(self, _failed):
        """Always confirmed."""
        return True


@pytest.mark.parametrize("first", ["recorder", "web"])
def test_web_update_and_recorder_start_wall_lose_neither_change(
    data_dir, monkeypatch, first
):
    scene_dir = data_dir / SCENES_DIR / new_scene(data_dir, "Alt")
    rec = Recorder(data_dir, FakeCamera(), machine=ConfirmedMachine(data_dir))

    def web():
        update_scene_meta(scene_dir, title="Neu")

    # The first writer starts the other one just before it writes.
    module, racer = (recorder, web) if first == "recorder" else (edit, rec.tick)
    real_write = module.write_scene_meta
    racers = []

    def write_with_racer(path, meta):
        if not racers:
            racers.append(threading.Thread(target=racer))
            racers[0].start()
            # Time enough for the racer to finish, were it not locked out.
            racers[0].join(0.5)
        real_write(path, meta)

    monkeypatch.setattr(module, "write_scene_meta", write_with_racer)
    if first == "recorder":
        rec.tick()
    else:
        web()
    racers[0].join()

    meta = read_scene_meta(scene_dir / SCENE_FILE)
    assert meta.title == "Neu"
    assert meta.start_wall is not None


def test_l1_set_scene_order_numbers_every_scene_hidden_ones_too(data_dir):
    make_scene(data_dir, "a", frames=[timed(0)])
    make_scene(data_dir, "b", replace(META, order=1), frames=[timed(0)])
    make_scene(data_dir, "c", replace(META, hidden=True), frames=[timed(0)])
    set_scene_order(data_dir, ["c", "a", "b"])
    assert ids(Catalog(data_dir, include_hidden=True)) == ["c", "a", "b"]
    assert ids(Catalog(data_dir)) == ["a", "b"]


@pytest.mark.parametrize(
    "order",
    [["a"], ["a", "b", "c"], ["a", "b", "b"], ["a", "x"], []],
    ids=["missing", "unknown", "twice", "unknown instead", "empty"],
)
def test_l1_set_scene_order_refuses_ids_other_than_the_scenes(data_dir, order):
    make_scene(data_dir, "a", frames=[timed(0)])
    make_scene(data_dir, "b", replace(META, hidden=True), frames=[timed(0)])
    with pytest.raises(ValueError):
        set_scene_order(data_dir, order)
    assert ids(Catalog(data_dir, include_hidden=True)) == ["a", "b"]


@pytest.mark.parametrize(
    "live, recording",
    [([], None), (["a"], "a"), (["a", "b", "c"], "b")],
    ids=["none", "one", "several"],
)
def test_l1_stop_live_stops_every_live_scene_and_names_the_recording_one(
    data_dir, live, recording
):
    for slug in ("a", "b", "c", "d"):
        make_scene(
            data_dir, slug, replace(META, live=slug in live), frames=[timed(0)]
        )
    # b's frames.csv changed last, so of several live ones b records.
    for mtime, slug in ((1, "a"), (3, "b"), (2, "c")):
        os.utime(data_dir / SCENES_DIR / slug / FRAMES_FILE, (mtime, mtime))
    assert stop_live(data_dir) == recording
    assert live_scenes(data_dir) == []


@pytest.mark.parametrize(
    "live, retimed", [([], None), (["a"], "a")], ids=["none", "one"]
)
def test_retime_live_changes_only_the_live_scenes_interval(
    data_dir, live, retimed
):
    for slug in ("a", "b"):
        make_scene(
            data_dir, slug, replace(META, live=slug in live), frames=[timed(0)]
        )
    assert retime_live(data_dir, 60.0) == retimed
    assert [
        read_scene_meta(data_dir / SCENES_DIR / slug / SCENE_FILE).interval_s
        for slug in ("a", "b")
    ] == [60.0 if retimed else 10.0, 10.0]


def test_l1_retime_live_retimes_the_scene_live_when_it_gets_the_lock(
    data_dir,
):
    make_scene(data_dir, "alt", replace(META, live=True), frames=[timed(0)])
    retimed = []
    with lock_file(data_dir / META_LOCK):
        thread = threading.Thread(
            target=lambda: retimed.append(retime_live(data_dir, 60.0))
        )
        thread.start()
        thread.join(0.5)
        assert thread.is_alive()  # waiting for the lock
        # A start from another phone meanwhile, as new_scene() does it.
        alt_dir = data_dir / SCENES_DIR / "alt"
        write_scene_meta(alt_dir, META)
        make_scene(data_dir, "neu", replace(META, live=True))
    thread.join()

    assert retimed == ["neu"]
    assert read_scene_meta(alt_dir / SCENE_FILE).interval_s == 10.0
    neu = read_scene_meta(data_dir / SCENES_DIR / "neu" / SCENE_FILE)
    assert neu.interval_s == 60.0


# --- Pause and ending (L10, L11) ----------------------------------------------


def toml_text(data_dir, slug):
    """A scene's scene.toml as text."""
    return (data_dir / SCENES_DIR / slug / SCENE_FILE).read_text()


def file_state(data_dir, slug):
    """Inode and mtime of a scene.toml: an atomic write changes both."""
    stat = (data_dir / SCENES_DIR / slug / SCENE_FILE).stat()
    return stat.st_ino, stat.st_mtime_ns


def test_l10_pause_live_writes_paused_only_while_paused(data_dir):
    make_scene(data_dir, "live", LIVE, frames=[timed(0)])
    make_scene(data_dir, "other", frames=[timed(0)])

    assert pause_live(data_dir, True) == "live"
    assert "paused = true" in toml_text(data_dir, "live")
    assert read_scene_meta(data_dir / SCENES_DIR / "live" / SCENE_FILE).paused
    assert [path.name for path, _ in live_scenes(data_dir)] == ["live"]

    assert pause_live(data_dir, False) == "live"
    assert "paused" not in toml_text(data_dir, "live")
    assert "paused" not in toml_text(data_dir, "other")


@pytest.mark.parametrize("paused", [True, False])
def test_l10_pause_live_without_a_live_scene_writes_nothing(data_dir, paused):
    make_scene(data_dir, "a", frames=[timed(0)])
    before = file_state(data_dir, "a")

    assert pause_live(data_dir, paused) is None
    assert file_state(data_dir, "a") == before


@pytest.mark.parametrize("paused", [True, False])
def test_l10_asking_for_the_state_the_scene_has_writes_nothing(
    data_dir, paused
):
    make_scene(data_dir, "live", replace(LIVE, paused=paused))
    before = file_state(data_dir, "live")

    assert pause_live(data_dir, paused) == "live"
    assert file_state(data_dir, "live") == before


def test_l10_pause_live_pauses_the_scene_live_when_it_gets_the_lock(
    data_dir,
):
    make_scene(data_dir, "alt", LIVE, frames=[timed(0)])
    paused = []
    with lock_file(data_dir / META_LOCK):
        thread = threading.Thread(
            target=lambda: paused.append(pause_live(data_dir, True))
        )
        thread.start()
        thread.join(0.5)
        assert thread.is_alive()  # waiting for the lock
        write_scene_meta(data_dir / SCENES_DIR / "alt", META)
        make_scene(data_dir, "neu", LIVE)
    thread.join()

    assert paused == ["neu"]
    assert "paused" not in toml_text(data_dir, "alt")
    assert "paused = true" in toml_text(data_dir, "neu")


def test_l10_new_scene_ends_the_pause_with_the_live_scene_it_stops(data_dir):
    make_scene(data_dir, "alt", replace(LIVE, paused=True), frames=[timed(0)])

    scene_id = new_scene(data_dir, "Neu", 10.0, description="Am Teich")

    alt = read_scene_meta(data_dir / SCENES_DIR / "alt" / SCENE_FILE)
    assert (alt.live, alt.paused) == (False, False)
    assert "paused" not in toml_text(data_dir, "alt")
    neu = read_scene_meta(data_dir / SCENES_DIR / scene_id / SCENE_FILE)
    assert neu == SceneMeta("Neu", True, 10.0, description="Am Teich")


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"title": "Neuer Titel", "description": "Zeile 1\nZeile 2"},
        {"description": None, "hidden": True},
        {"hidden": False},
    ],
)
def test_l11_ending_applies_the_fields_sent_and_ends_live_and_pause(
    data_dir, changes
):
    old = replace(LIVE, description="Alt", hidden=True, paused=True)
    make_scene(data_dir, "live", old, frames=[timed(0)])

    assert stop_live(data_dir, **changes) == "live"

    ended = read_scene_meta(data_dir / SCENES_DIR / "live" / SCENE_FILE)
    assert ended == replace(old, live=False, paused=False, order=1, **changes)
    assert "paused" not in toml_text(data_dir, "live")


def test_l11_ending_stops_every_live_scene_and_its_pause(data_dir):
    for slug in ("a", "b"):
        make_scene(data_dir, slug, replace(LIVE, paused=True), [timed(0)])
    os.utime(data_dir / SCENES_DIR / "b" / FRAMES_FILE, (5, 5))
    os.utime(data_dir / SCENES_DIR / "a" / FRAMES_FILE, (9, 9))

    assert stop_live(data_dir, title="Beendet") == "a"

    a, b = (
        read_scene_meta(data_dir / SCENES_DIR / slug / SCENE_FILE)
        for slug in ("a", "b")
    )
    assert (a.title, a.live, a.paused) == ("Beendet", False, False)
    assert (b.title, b.live, b.paused) == ("Live", False, False)


HOUR = timedelta(hours=1)


def end_by_stop(data_dir):
    """Beenden in the web interface; no new live scene."""
    stop_live(data_dir)
    return []


def end_by_new_scene(data_dir):
    """A new live scene, from the service menu or the web."""
    return [new_scene(data_dir, "Neu")]


@pytest.mark.parametrize("end", [end_by_stop, end_by_new_scene])
@pytest.mark.parametrize(
    ("orders", "before"),
    [
        ({}, ["live", "a", "b", "c"]),
        ({"live": 4, "a": 3, "b": 1, "c": 2}, ["live", "b", "c", "a"]),
        ({"c": 1}, ["live", "c", "a", "b"]),
    ],
    ids=["no order", "order on all", "order on some"],
)
def test_l11_the_ended_scene_becomes_the_first_the_others_keep_their_order(
    data_dir, orders, before, end
):
    # a, b, c started an hour apart; b is hidden.
    make_scene(
        data_dir,
        "live",
        replace(LIVE, order=orders.get("live")),
        frames=[timed(0, START + 3 * HOUR)],
    )
    for number, slug in enumerate("abc"):
        make_scene(
            data_dir,
            slug,
            replace(META, order=orders.get(slug), hidden=slug == "b"),
            frames=[timed(0, START + number * HOUR)],
        )
    assert ids(Catalog(data_dir, include_hidden=True)) == before

    new = end(data_dir)

    # L1: a new live scene comes first, the ended one right after it.
    assert ids(Catalog(data_dir, include_hidden=True)) == [*new, *before]
    assert ids(Catalog(data_dir)) == [*new, *(i for i in before if i != "b")]
    assert [
        read_scene_meta(data_dir / SCENES_DIR / slug / SCENE_FILE).order
        for slug in before
    ] == [1, 2, 3, 4]


def test_l11_a_later_recording_goes_before_the_ended_scene(data_dir):
    make_scene(data_dir, "live", LIVE, frames=[timed(0)])
    make_scene(data_dir, "a", replace(META, order=1), frames=[timed(0)])
    stop_live(data_dir)

    new = new_scene(data_dir, "Neu")

    assert ids(Catalog(data_dir, include_hidden=True)) == [new, "live", "a"]


@pytest.mark.parametrize("end", [end_by_stop, end_by_new_scene])
def test_l11_new_scene_and_stop_take_the_meta_lock_once(
    data_dir, monkeypatch, end
):
    make_scene(data_dir, "live", LIVE, frames=[timed(0)])
    make_scene(data_dir, "a", frames=[timed(0)])
    locks = []

    def counted(real_lock):
        def lock(path, wait=True):
            locks.append(path)
            return real_lock(path, wait)

        return lock

    monkeypatch.setattr(edit, "lock_file", counted(edit.lock_file))
    end(data_dir)

    assert locks == [data_dir / META_LOCK]


def test_l11_the_ended_scene_moves_up_from_any_place(data_dir):
    make_scene(data_dir, "a", replace(META, order=1), frames=[timed(0)])
    make_scene(data_dir, "b", replace(META, order=2), frames=[timed(0)])
    make_scene(data_dir, "live", replace(LIVE, order=3), frames=[timed(0)])

    stop_live(data_dir)

    assert ids(Catalog(data_dir, include_hidden=True)) == ["live", "a", "b"]


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ""},
        {"title": " \n\t"},
        {"title": None},
        {"title": "\ud800"},
        {"description": 3},
        {"description": "\ud800"},
        {"hidden": 1},
        {"hidden": None},
        {"order": 5},
        {"interval_s": 60.0},
        {"live": True},
        {"paused": True},
    ],
)
def test_l11_ending_with_a_bad_field_writes_nothing(data_dir, changes):
    make_scene(data_dir, "live", replace(LIVE, paused=True), [timed(0)])
    make_scene(data_dir, "a", frames=[timed(0)])
    before = {slug: file_state(data_dir, slug) for slug in ("live", "a")}

    with pytest.raises(ValueError):
        stop_live(data_dir, **changes)

    assert {slug: file_state(data_dir, slug) for slug in before} == before


class Crash(BaseException):
    """The process dies here; BaseException, so nothing catches it."""


def ordered_scenes(data_dir, orders=(1, 2, 3)):
    """A live scene without order, then a, b, c with these orders."""
    make_scene(data_dir, "live", LIVE, frames=[timed(0, START + 3 * HOUR)])
    for number, (slug, order) in enumerate(zip("abc", orders), start=1):
        make_scene(
            data_dir,
            slug,
            replace(META, order=order),
            frames=[timed(0, START + number * HOUR)],
        )
    return catalog_order(data_dir)


def metas(data_dir):
    """Each readable scene.toml, by slug."""
    found = {}
    for path in (data_dir / SCENES_DIR).iterdir():
        try:
            found[path.name] = read_scene_meta(path / SCENE_FILE)
        except SceneError:
            pass  # a new scene cut short before its first write
    return found


def orders_by_slug(data_dir):
    """Each scene's order, by slug."""
    return {slug: meta.order for slug, meta in metas(data_dir).items()}


def live_flags(data_dir):
    """The slugs flagged live."""
    return sorted(slug for slug, meta in metas(data_dir).items() if meta.live)


def stop_with(data_dir, listed):
    """Beenden with the listing given."""
    stop_live(data_dir, listed)
    return []


def new_with(data_dir, listed):
    """A new live scene with the listing given."""
    return [new_scene(data_dir, "Neu", listed=listed)]


@pytest.mark.parametrize("end", [stop_with, new_with])
@pytest.mark.parametrize("fault", ["read-only", "vanished"])
def test_l11_a_scene_that_cannot_be_placed_does_not_stop_the_ending(
    data_dir, caplog, end, fault
):
    listed = ordered_scenes(data_dir)
    b_dir = data_dir / SCENES_DIR / "b"
    if fault == "vanished":
        shutil.rmtree(b_dir)
    else:
        if os.geteuid() == 0:
            pytest.skip("root writes into a read-only folder")
        b_dir.chmod(0o555)
    try:
        with caplog.at_level(
            logging.WARNING, logger="zeitmaschine.core.scenes.edit"
        ):
            new = end(data_dir, listed)
    finally:
        if b_dir.exists():
            b_dir.chmod(0o755)

    assert live_flags(data_dir) == new
    assert any("scene b not placed" in r.message for r in caplog.records)
    placed = orders_by_slug(data_dir)
    if fault == "vanished":
        assert placed == {"live": 1, "a": 2, "c": 3, **dict.fromkeys(new)}
    else:
        assert placed == {
            "live": 1,
            "a": 2,
            "b": 2,  # kept
            "c": 4,
            **dict.fromkeys(new),
        }


# new_scene: its scene, a, b and c in some order, the ended one, the new
# one live. Orders that only grow, none (imported, older data), hand-set
# gaps that fall, and a mix of both.
@pytest.mark.parametrize(
    "orders",
    [(1, 2, 3), (None, None, None), (10, 20, 30), (1, None, None)],
    ids=["growing", "none", "falling", "mixed"],
)
@pytest.mark.parametrize(
    ("end", "crash_at"),
    [(stop_with, n) for n in range(1, 5)]
    + [(new_with, n) for n in range(1, 7)],
)
def test_l11_a_crash_at_any_write_of_an_ending_leaves_one_live_and_an_order(
    data_dir, monkeypatch, end, crash_at, orders
):
    listed = ordered_scenes(data_dir, orders)
    real_write = edit.write_scene_meta
    writes = []

    def crashing_write(scene_dir, scene_meta):
        writes.append(scene_dir.name)
        if len(writes) == crash_at:
            raise Crash
        real_write(scene_dir, scene_meta)

    monkeypatch.setattr(edit, "write_scene_meta", crashing_write)
    with pytest.raises(Crash):
        end(data_dir, listed)

    # The ending is the last write, before only the new scene goes live.
    ended = end is new_with and crash_at == 6
    assert live_flags(data_dir) == ([] if ended else ["live"])
    # Live first while recording, order 1 once ended: the same list.
    assert ids(Catalog(data_dir, include_hidden=True)) == listed
    numbers = [orders_by_slug(data_dir)[slug] for slug in "abc"]
    known = [number for number in numbers if number is not None]
    assert known == sorted(set(known))


def test_l1_a_stuck_other_live_scene_stops_new_scene_and_leaves_no_folder(
    data_dir,
):
    if os.geteuid() == 0:
        pytest.skip("root writes into a read-only folder")
    make_scene(data_dir, "rec", LIVE, frames=[timed(0, START + HOUR)])
    make_scene(data_dir, "stuck", LIVE, frames=[timed(0, START)])
    os.utime(data_dir / SCENES_DIR / "stuck" / FRAMES_FILE, (1, 1))
    stuck = data_dir / SCENES_DIR / "stuck"
    stuck.chmod(0o555)
    try:
        for _ in range(2):  # a retry leaves no neu-2 behind either
            with pytest.raises(OSError):
                new_scene(data_dir, "Neu", listed=catalog_order(data_dir))
    finally:
        stuck.chmod(0o755)

    assert sorted(p.name for p in (data_dir / SCENES_DIR).iterdir()) == [
        "rec",
        "stuck",
    ]
    assert live_scenes(data_dir)[0][0].name == "rec"  # still recording
    assert orders_by_slug(data_dir) == {"rec": None, "stuck": None}


@pytest.mark.parametrize("end", [stop_with, new_with])
def test_l11_a_reorder_after_the_listing_is_kept(data_dir, end):
    listed = ordered_scenes(data_dir)
    set_scene_order(data_dir, ["live", "c", "a", "b"])

    new = end(data_dir, listed)

    expected = [*new, "live", "c", "a", "b"]
    assert ids(Catalog(data_dir, include_hidden=True)) == expected


@pytest.mark.parametrize("end", [stop_with, new_with])
def test_l11_a_scene_made_after_the_listing_comes_after_the_listed(
    data_dir, end
):
    listed = ordered_scenes(data_dir)
    make_scene(data_dir, "x", replace(META, order=1), frames=[timed(0)])
    make_scene(data_dir, "leer", replace(META, order=1))

    new = end(data_dir, listed)

    expected = [*new, "live", "a", "b", "c", "x"]
    assert ids(Catalog(data_dir, include_hidden=True)) == expected
    assert orders_by_slug(data_dir) == {
        "live": 1,
        "a": 2,
        "b": 3,
        "c": 4,
        "x": 5,
        "leer": 1,  # not shown, so not numbered
        **dict.fromkeys(new),
    }


def test_catalog_order_is_the_catalogs_without_reading_every_frame(
    data_dir, monkeypatch
):
    # Live, a live one that lost (L1), hidden, with and without order and
    # start_wall, frameless, and scenes the catalog skips.
    make_scene(data_dir, "live", replace(LIVE, hidden=True), frames=[])
    make_scene(data_dir, "verloren", LIVE, frames=[timed(0, START)])
    os.utime(data_dir / SCENES_DIR / "verloren" / FRAMES_FILE, (1, 1))
    make_scene(data_dir, "versteckt", replace(META, hidden=True, order=2))
    add_frame(data_dir / SCENES_DIR / "versteckt", timed(0))
    make_scene(data_dir, "eins", replace(META, order=1), [timed(0)])
    make_scene(data_dir, "zwei", replace(META, order=2), [timed(0)])
    late = START + 5 * HOUR
    make_scene(data_dir, "spaet", frames=[timed(0, late)])
    make_scene(
        data_dir, "start", replace(META, start_wall=late - HOUR), [timed(0)]
    )
    # The first line has no JPEG and the next one is bad: the third counts.
    first = make_scene(data_dir, "dritte", frames=[timed(0)], jpegs=False)
    append_raw(first, b"kaputt\n")
    add_frame(first, timed(1, START - HOUR))
    make_scene(data_dir, "ohne-uhr", frames=[entry(0, 0.0)])
    # Back-filled (L9): placed after "spaet", not by its raw wall time.
    filled = make_scene(data_dir, "nachgetragen", frames=[unconfirmed(0, 0.0)])
    append_run(filled, "b1", mono_s=100.0, index=0, elapsed_s=0.0)
    append_confirmed(filled, "b1", mono_s=100.0, wall=late + HOUR)
    make_scene(data_dir, "leer")
    make_scene(data_dir, "halb", frames=[])
    append_raw(data_dir / SCENES_DIR / "halb", b"0,000000.jpg")
    (data_dir / SCENES_DIR / "kaputt").mkdir()
    (data_dir / SCENES_DIR / "kaputt" / SCENE_FILE).write_text("title =")
    make_scene(data_dir, "kopf", frames=[timed(0)])
    (data_dir / SCENES_DIR / "kopf" / FRAMES_FILE).write_text("index\n1\n")
    expected = ids(Catalog(data_dir, include_hidden=True))
    assert "live" in expected and "leer" not in expected

    def no_full_read(*_):
        raise AssertionError("a scene read in full")

    monkeypatch.setattr(Scene, "_read_lines", no_full_read)
    assert catalog_order(data_dir) == expected


# --- A scene's own tempo (Z1) ------------------------------------------------


def test_z1_a_scenes_tempo_is_kept_and_reaches_the_player(data_dir):
    scene_dir = make_scene(data_dir, "a", frames=[timed(0)])
    assert "tempo" not in (scene_dir / SCENE_FILE).read_text()

    update_scene_meta(scene_dir, tempo=6)
    [info] = Catalog(data_dir).scenes()
    assert info.tempo == 6

    update_scene_meta(scene_dir, tempo=None)
    [info] = Catalog(data_dir).scenes()
    assert info.tempo is None


@pytest.mark.parametrize("tempo", [0, 11, 2.5, True])
def test_z1_a_bad_tempo_is_refused_and_ignored(data_dir, tempo):
    scene_dir = make_scene(data_dir, "a")
    with pytest.raises(ValueError, match="tempo"):
        update_scene_meta(scene_dir, tempo=tempo)

    with (scene_dir / SCENE_FILE).open("a", encoding="utf-8") as file:
        file.write(f"tempo = {str(tempo).lower()}\n")

    assert read_scene_meta(scene_dir / SCENE_FILE).tempo is None
