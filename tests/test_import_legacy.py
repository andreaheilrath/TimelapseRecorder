"""Import of the old installation's projects (step 4.2): L1, L8, L9, S10."""

import errno
import itertools
import logging
import os
import subprocess
import sys
from datetime import datetime, timezone

import numpy as np
import pytest
import simplejpeg

from zeitmaschine.__main__ import main
from zeitmaschine.core.scenes.catalog import Catalog, load_scene
from zeitmaschine.core.scenes.edit import new_scene
from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    SCENES_DIR,
    VERSION_FILE,
)
from zeitmaschine.importers import import_legacy as legacy
from zeitmaschine.importers.import_frames import import_frames
from zeitmaschine.importers.import_legacy import (
    LEGACY_CROP,
    LegacyFrame,
    StampError,
    decode_stamp,
    import_legacy,
    next_time,
)

# camera_capture.py's JPEG_QUALITY; OpenCV subsamples colour 4:2:0.
OLD_JPEG_QUALITY = 80
PIXELS_FOR_TIMESTAMP = 15
MTIME = 1_780_000_000
# A clock set back between frames 2 and 3, as after a power cut.
STAMPS = {0: 100, 1: 130, 2: 160, 3: 40, 4: 70}
ELAPSED = [100.0, 130.0, 160.0, 161.0, 191.0]


class Crash(BaseException):
    """The process dies here; BaseException, so nothing catches it."""


def stamp_pixels(frame, elapsed_time):
    """camera_capture.py's save_image_with_timestamp, ported."""
    days = elapsed_time // 86400
    hours = (elapsed_time % 86400) // 3600
    minutes = (elapsed_time % 3600) // 60
    seconds = elapsed_time % 60
    stats = [days * 10 + 4, hours * 10 + 4, minutes * 4 + 2, seconds * 4 + 2]
    # The old Pi's numpy 1.x wrapped what exceeds a byte; numpy 2 raises.
    stats = [value % 256 for value in stats]
    pixel_range = PIXELS_FOR_TIMESTAMP
    frame[0:pixel_range, 0:pixel_range] = stats[0]
    frame[pixel_range : 2 * pixel_range, 0:pixel_range] = stats[1]
    frame[0:pixel_range, pixel_range : 2 * pixel_range] = stats[1]
    frame[2 * pixel_range : 3 * pixel_range, 0:pixel_range] = stats[2]
    frame[0:pixel_range, 2 * pixel_range : 3 * pixel_range] = stats[2]
    frame[3 * pixel_range : 4 * pixel_range, 0:pixel_range] = stats[3]
    frame[0:pixel_range, 3 * pixel_range : 4 * pixel_range] = stats[3]


def old_jpeg(elapsed_time, seed=0, shape=(120, 160)):
    """A noisy frame as the old recorder stored it: stamped, quality 80."""
    rng = np.random.default_rng(seed)
    frame = rng.integers(0, 256, (*shape, 3), dtype=np.uint8)
    stamp_pixels(frame, elapsed_time)
    return simplejpeg.encode_jpeg(
        frame, quality=OLD_JPEG_QUALITY, colorsubsampling="420"
    )


def project(projects_dir, name, stamps=None):
    """projects/<name>/image_<n>.jpg for each number n and its stamp."""
    folder = projects_dir / name
    folder.mkdir(parents=True, exist_ok=True)
    for number, elapsed_time in (stamps or STAMPS).items():
        path = folder / f"image_{number}.jpg"
        path.write_bytes(old_jpeg(elapsed_time, seed=number))
        os.utime(path, (MTIME + number, MTIME + number))
    return folder


def tree(folder):
    """Every file below folder with its bytes and mtime."""
    return {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def scene_files(data_dir, scene_id="buehne"):
    """The bytes of each file in a scene folder."""
    folder = data_dir / SCENES_DIR / scene_id
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def fail_links(monkeypatch):
    """os.link fails across file systems for frames."""
    real_link = os.link

    def link(source, target):
        if str(target).endswith(".jpg"):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        real_link(source, target)

    monkeypatch.setattr(legacy.os, "link", link)


@pytest.mark.parametrize(
    "elapsed_time",
    [0, 1, 59, 60, 3599, 3600, 86399, 86400, 3 * 86400 + 14 * 3600 + 7]
    + [25 * 86400 + 23 * 3600 + 59 * 60 + 59]
    # From day 26 on, the days square wrapped at 256.
    + [26 * 86400, 27 * 86400 + 3600, 51 * 86400 + 7, 127 * 86400 + 86399],
)
def test_the_decoded_stamp_round_trips_within_jpeg_tolerance(elapsed_time):
    for seed in range(5):
        assert decode_stamp(old_jpeg(elapsed_time, seed)) == elapsed_time


def unstamped(seed=0, shape=(120, 160)):
    """Noise, as an unstamped frame."""
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (*shape, 3), dtype=np.uint8)


def one_square(seed=0):
    """The stamp before 2024-02-27: one 20 px square, h/m/s in B/G/R."""
    frame = unstamped(seed)
    frame[0:20, 0:20] = (3 * 4, 25 * 4, 40 * 4)
    return frame


def disagreeing(seed=0):
    """A stamp whose hours square along the top differs from the left."""
    frame = unstamped(seed)
    stamp_pixels(frame, 3 * 3600)
    frame[0:PIXELS_FOR_TIMESTAMP, 15:30] = 5 * 10 + 4
    return frame


@pytest.mark.parametrize(
    "frame",
    [
        unstamped(),
        np.full((120, 160, 3), 128, np.uint8),
        np.full((120, 160, 3), 255, np.uint8),
        np.zeros((120, 160, 3), np.uint8),
        one_square(),
        disagreeing(),
    ],
    ids=["noise", "gray", "white", "black", "one-square", "disagreeing"],
)
def test_a_frame_without_the_four_square_stamp_has_no_readable_stamp(frame):
    data = simplejpeg.encode_jpeg(
        frame, quality=OLD_JPEG_QUALITY, colorsubsampling="420"
    )

    with pytest.raises(StampError):
        decode_stamp(data)


def test_frames_without_a_readable_stamp_are_skipped_and_counted(
    tmp_path, caplog
):
    folder = project(tmp_path / "projects", "Bühne", {0: 100, 3: 190})
    for number in (1, 2):
        (folder / f"image_{number}.jpg").write_bytes(
            simplejpeg.encode_jpeg(unstamped(number), quality=80)
        )
    caplog.set_level(logging.WARNING)

    result = import_legacy(tmp_path, folder.parent)[0]

    assert (result.imported, result.skipped) == (2, 2)
    scene = load_scene(tmp_path / SCENES_DIR / "buehne")
    assert [(f.index, f.elapsed_s) for f in scene.frames] == [
        (0, 100.0),
        (3, 190.0),
    ]
    assert "image_1.jpg skipped: no time stamp" in caplog.text
    assert "2 frames without a readable time stamp skipped" in caplog.text


def test_l9_each_project_becomes_a_scene_that_is_not_live(tmp_path):
    projects = tmp_path / "projects"
    project(projects, "Bühne")
    project(projects, "Halle", {7: 0})
    data_dir = tmp_path / "data"

    import_legacy(data_dir, projects)

    assert (data_dir / VERSION_FILE).exists()
    catalog = Catalog(data_dir)
    infos = sorted(catalog.scenes(), key=lambda info: info.id)
    assert [(i.id, i.title, i.is_live) for i in infos] == [
        ("buehne", "Bühne", False),
        ("halle", "Halle", False),
    ]
    scene = catalog.scene("buehne")
    assert (scene.meta.crop, scene.meta.interval_s) == (LEGACY_CROP, 30.0)
    assert [(f.index, f.file) for f in scene.frames] == [
        (n, f"{n:06d}.jpg") for n in STAMPS
    ]
    assert [f.elapsed_s for f in scene.frames] == ELAPSED
    assert [(f.wall, f.wall_confirmed) for f in scene.frames] == [
        (datetime.fromtimestamp(MTIME + n, timezone.utc), False) for n in STAMPS
    ]


def test_l8_a_clock_set_back_marks_a_gap_and_time_never_runs_back(tmp_path):
    projects = project(tmp_path / "projects", "Bühne").parent

    import_legacy(tmp_path, projects)

    scene = load_scene(tmp_path / SCENES_DIR / "buehne")
    assert [f.gap_before for f in scene.frames] == [False] * 3 + [True, False]


@pytest.mark.parametrize(
    ("last", "number", "stamp", "expected"),
    [
        (None, 0, 120, (120.0, False)),
        (LegacyFrame(5, 1000, 1000.0), 6, 1030, (1030.0, False)),
        (LegacyFrame(5, 1000, 1000.0), 7, 1060, (1060.0, True)),  # missing
        (LegacyFrame(5, 1000, 1000.0), 6, 1100, (1100.0, True)),  # late
        (LegacyFrame(5, 1000, 1000.0), 6, 400, (1001.0, True)),  # set back
        (LegacyFrame(6, 400, 1001.0), 7, 430, (1031.0, False)),  # after it
        (LegacyFrame(7, 430, 1031.0), 8, 5000, (5000.0, True)),  # caught up
    ],
)
def test_l8_time_follows_the_stamp_and_never_runs_back(
    last, number, stamp, expected
):
    assert next_time(last, number, stamp, interval_s=30.0) == expected


def test_l1_the_import_leaves_the_live_flags_of_other_scenes_alone(tmp_path):
    live = new_scene(tmp_path, "Live")
    before = scene_files(tmp_path, live)

    import_legacy(tmp_path, project(tmp_path / "projects", "Bühne").parent)

    assert scene_files(tmp_path, live) == before
    assert [s.id for s in Catalog(tmp_path).scenes() if s.is_live] == [live]


@pytest.mark.parametrize("link_fails", [False, True])
def test_the_sources_stay_unchanged(tmp_path, monkeypatch, link_fails):
    projects = project(tmp_path / "projects", "Bühne").parent
    (projects / "Bühne" / "image_9.jpg").write_bytes(b"broken")
    if link_fails:
        fail_links(monkeypatch)
    before = tree(projects)

    import_legacy(tmp_path / "data", projects)
    import_legacy(tmp_path / "data", projects)

    assert tree(projects) == before


def test_a_frame_that_cannot_be_linked_is_copied(tmp_path, monkeypatch):
    projects = project(tmp_path / "projects", "Bühne").parent
    fail_links(monkeypatch)

    result = import_legacy(tmp_path, projects)[0]

    assert (result.imported, result.copied) == (5, 5)
    for number in STAMPS:
        copy = tmp_path / SCENES_DIR / "buehne" / f"{number:06d}.jpg"
        original = projects / "Bühne" / f"image_{number}.jpg"
        assert copy.read_bytes() == original.read_bytes()
        assert not os.path.samefile(copy, original)
    assert import_legacy(tmp_path, projects)[0].imported == 0


def test_a_second_run_changes_nothing(tmp_path):
    projects = project(tmp_path / "projects", "Bühne").parent
    import_legacy(tmp_path, projects)
    before = scene_files(tmp_path)

    result = import_legacy(tmp_path, projects)[0]

    assert (result.imported, result.new_scene) == (0, False)
    assert scene_files(tmp_path) == before


def test_a_run_after_new_source_frames_appends_exactly_those(tmp_path):
    projects = project(tmp_path / "projects", "Bühne", {0: 100, 1: 130})
    import_legacy(tmp_path, projects.parent)
    before = (tmp_path / SCENES_DIR / "buehne" / FRAMES_FILE).read_bytes()
    project(projects.parent, "Bühne", {2: 160, 3: 40, 4: 70})

    result = import_legacy(tmp_path, projects.parent)[0]

    assert result.imported == 3
    frames_csv = (tmp_path / SCENES_DIR / "buehne" / FRAMES_FILE).read_bytes()
    assert frames_csv.startswith(before)
    scene = load_scene(tmp_path / SCENES_DIR / "buehne")
    assert [f.index for f in scene.frames] == list(STAMPS)
    assert [f.elapsed_s for f in scene.frames] == ELAPSED


def delete(path):
    """As by hand."""
    path.unlink()


def rewrite(path):
    """As the old recorder in copy mode does: a new file, other bytes."""
    data = old_jpeg(999, seed=99)
    path.unlink()
    path.write_bytes(data)


@pytest.mark.parametrize(
    ("change", "numbers", "new", "continued"),
    [
        (delete, [2], 3, True),
        (rewrite, [2], 3, True),
        (rewrite, [1, 2], 3, True),
        # No source left: a pruned folder titled alike numbers on.
        (delete, [0, 1, 2], 3, True),
        # No source left, the numbers jump: another stick's series.
        (delete, [0, 1, 2], 7, False),
        # Every source there, none the imported frame: another project's.
        (rewrite, [0, 1, 2], 3, False),
    ],
)
def test_a_scene_stays_the_projects_while_one_imported_source_matches(
    tmp_path, monkeypatch, change, numbers, new, continued
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    fail_links(monkeypatch)  # copied: a rewrite leaves the scene alone
    folder = project(tmp_path / "projects", "Bühne", {0: 100, 1: 130, 2: 160})
    import_legacy(tmp_path, folder.parent)
    for number in numbers:
        change(folder / f"image_{number}.jpg")
    project(folder.parent, "Bühne", {new: 190})

    result = import_legacy(tmp_path, folder.parent)[0]

    assert (result.error is None, result.imported) == (continued, continued)
    scene = load_scene(tmp_path / SCENES_DIR / "buehne")
    assert [f.index for f in scene.frames] == [0, 1, 2, new][: 3 + continued]


def test_a_last_line_that_lost_its_newline_is_imported_once(tmp_path):
    folder = project(tmp_path / "projects", "Bühne", {0: 100, 1: 130})
    import_legacy(tmp_path, folder.parent)
    frames_csv = tmp_path / SCENES_DIR / "buehne" / FRAMES_FILE
    frames_csv.write_bytes(frames_csv.read_bytes().rstrip(b"\n"))
    project(folder.parent, "Bühne", {2: 160})

    import_legacy(tmp_path, folder.parent)

    scene = load_scene(tmp_path / SCENES_DIR / "buehne")
    assert [(f.index, f.gap_before) for f in scene.frames] == [
        (0, False),
        (1, False),
        (2, False),
    ]


def test_an_unreadable_project_is_refused_and_the_others_imported(
    tmp_path, capsys
):
    projects = project(tmp_path / "projects", "Atelier", {0: 0}).parent
    project(projects, "Bühne")
    (projects / "Atelier").chmod(0)
    try:
        code = main(
            ["import-legacy", str(projects), "--data-dir", str(tmp_path)]
        )
    finally:
        (projects / "Atelier").chmod(0o755)

    assert code == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Atelier: refused: [Errno 13]")
    assert out[1].startswith("Bühne: new scene buehne, 5 frames imported")


@pytest.mark.parametrize(
    ("function", "call", "after"),
    [
        ("open_scene", 1, True),  # a scene without frames
        ("place", 4, False),
        ("place", 4, True),  # an orphan JPEG without its line
        ("append_frame", 4, False),
        ("append_frame", 4, True),
    ],
)
def test_p7_an_interrupted_run_completes_without_duplicates(
    tmp_path, monkeypatch, function, call, after
):
    projects = project(tmp_path / "projects", "Bühne").parent
    import_legacy(tmp_path / "clean", projects)
    real = getattr(legacy, function)
    calls = itertools.count(1)

    def crashing(*args):
        nth = next(calls)
        if nth == call and not after:
            raise Crash
        result = real(*args)
        if nth == call:
            raise Crash
        return result

    monkeypatch.setattr(legacy, function, crashing)
    with pytest.raises(Crash):
        import_legacy(tmp_path / "data", projects)
    monkeypatch.undo()

    Catalog(tmp_path / "data")  # loads without raising
    import_legacy(tmp_path / "data", projects)

    assert scene_files(tmp_path / "data") == scene_files(tmp_path / "clean")


def test_s10_unreadable_and_missing_frames_are_skipped_and_logged(
    tmp_path, caplog
):
    folder = project(tmp_path / "projects", "Bühne", {0: 100, 4: 220})
    (folder / "image_1.jpg").write_bytes(b"broken")
    truncated = old_jpeg(130)
    (folder / "image_2.jpg").write_bytes(truncated[: len(truncated) // 2])
    caplog.set_level(logging.WARNING)

    result = import_legacy(tmp_path, folder.parent)[0]

    assert (result.imported, result.skipped) == (2, 2)
    scene = load_scene(tmp_path / SCENES_DIR / "buehne")
    assert [(f.index, f.gap_before) for f in scene.frames] == [
        (0, False),
        (4, True),
    ]
    assert "image_1.jpg skipped" in caplog.text
    assert "image_2.jpg skipped" in caplog.text
    assert "1 image numbers missing" in caplog.text


def without_last_newline(data_dir, stills):
    """Stills imported, then a power cut took the last line's newline."""
    import_frames(data_dir, stills, "Bühne")
    frames_csv = data_dir / SCENES_DIR / "buehne" / FRAMES_FILE
    frames_csv.write_bytes(frames_csv.read_bytes().rstrip(b"\n"))


@pytest.mark.parametrize(
    "setup",
    [
        lambda data, src: new_scene(data, "Bühne"),
        lambda data, src: import_frames(data, src, "Bühne"),
        without_last_newline,
        lambda data, src: new_scene(data, "Bühne") and new_scene(data, "X"),
    ],
    ids=["live", "imported-frames", "without-last-newline", "empty"],
)
def test_a_project_whose_slug_has_another_scene_is_refused(
    tmp_path, capsys, setup
):
    projects = project(tmp_path / "projects", "Bühne").parent
    project(projects, "Halle", {0: 0})
    stills = project(tmp_path / "stills", "s", {0: 5})
    setup(tmp_path, stills)
    before = scene_files(tmp_path)
    capsys.readouterr()

    code = main(["import-legacy", str(projects), "--data-dir", str(tmp_path)])

    assert code == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Bühne: refused: scene buehne")
    assert out[1].startswith("Halle: new scene halle, 1 frames imported")
    assert scene_files(tmp_path) == before


def test_a_dry_run_on_a_fresh_data_folder_writes_nothing(tmp_path, capsys):
    folder = project(tmp_path / "projects", "Bühne")
    (folder / "image_9.jpg").write_bytes(b"broken")
    data_dir = tmp_path / "data"

    code = main(
        ["import-legacy", str(folder.parent), "--dry-run"]
        + ["--data-dir", str(data_dir)]
    )

    assert code == 0
    assert not data_dir.exists()
    assert capsys.readouterr().out == (
        "Bühne: new scene buehne, 5 frames to import (0 copied), 1 skipped\n"
    )


def test_a_dry_run_reports_a_slug_clash_as_the_real_run_has_it(
    tmp_path, capsys
):
    projects = project(tmp_path / "projects", "Buehne").parent
    project(projects, "Bühne")
    args = ["import-legacy", str(projects), "--data-dir", str(tmp_path)]

    dry_code = main([*args, "--dry-run"])
    dry_out = capsys.readouterr().out
    code = main(args)

    assert (dry_code, code) == (1, 1)
    assert dry_out == capsys.readouterr().out.replace("imported", "to import")
    assert "Bühne: refused: scene buehne is taken by Buehne" in dry_out


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_project_that_gets_no_scene_leaves_its_slug_to_the_next(
    tmp_path, dry_run
):
    projects = tmp_path / "projects"
    (projects / "Buehne").mkdir(parents=True)
    project(projects, "Bühne")

    results = import_legacy(tmp_path / "data", projects, dry_run)

    assert [(r.project, r.error, r.imported) for r in results] == [
        ("Buehne", None, 0),
        ("Bühne", None, 5),
    ]


def test_a_project_without_a_readable_frame_gets_no_new_scene(tmp_path):
    folder = tmp_path / "projects" / "Bühne"
    folder.mkdir(parents=True)
    (folder / "image_0.jpg").write_bytes(b"broken")

    for dry_run in (True, False):
        result = import_legacy(tmp_path / "data", folder.parent, dry_run)[0]
        assert (result.new_scene, result.skipped) == (False, 1)
    assert not (tmp_path / "data" / SCENES_DIR / "buehne").exists()


def with_unreadable(projects_dir, stamps, broken=(), without_stamp=()):
    """A project with broken frames and frames that carry no stamp."""
    folder = projects_dir / "Bühne"
    folder.mkdir(parents=True)
    if stamps:
        project(projects_dir, "Bühne", stamps)
    for number in broken:
        (folder / f"image_{number}.jpg").write_bytes(b"broken")
    for number in without_stamp:
        (folder / f"image_{number}.jpg").write_bytes(
            simplejpeg.encode_jpeg(unstamped(number), quality=80)
        )


@pytest.mark.parametrize(
    ("frames", "line"),
    [
        pytest.param(
            ({0: 100, 4: 220}, (1,), (2, 3)),
            "Bühne: new scene buehne, 2 frames imported (0 copied),"
            " 3 skipped (2 without a readable time stamp)",
            id="some-without-stamp",
        ),
        pytest.param(
            ({}, (0,), ()),
            "Bühne: no scene, nothing importable, 1 skipped",
            id="nothing-readable",
        ),
        pytest.param(
            ({}, (), (0, 1)),
            "Bühne: no scene, nothing importable,"
            " 2 skipped (2 without a readable time stamp)",
            id="nothing-stamped",
        ),
    ],
)
def test_the_project_line_counts_frames_without_a_stamp_and_names_no_scene(
    tmp_path, capsys, frames, line
):
    with_unreadable(tmp_path / "projects", *frames)

    main(
        ["import-legacy", str(tmp_path / "projects")]
        + ["--data-dir", str(tmp_path / "data")]
    )

    assert capsys.readouterr().out.splitlines() == [line]


def test_a_dry_run_lists_new_frames_and_leaves_the_scenes_alone(
    tmp_path, capsys
):
    projects = project(tmp_path / "projects", "Bühne", {0: 100}).parent
    import_legacy(tmp_path / "data", projects)
    project(projects, "Bühne", {1: 130, 2: 160})
    project(projects, "Halle", {0: 0})
    before = tree(tmp_path / "data")
    capsys.readouterr()

    main(
        ["import-legacy", str(projects), "--dry-run"]
        + ["--data-dir", str(tmp_path / "data")]
    )

    assert tree(tmp_path / "data") == before
    assert capsys.readouterr().out.splitlines() == [
        "Bühne: existing scene buehne, 2 frames to import (0 copied),"
        " 0 skipped",
        "Halle: new scene halle, 1 frames to import (0 copied), 0 skipped",
    ]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (
            None,
            "Kein altes Projektverzeichnis unter {home}/TimelapseRecorder/"
            "projects gefunden. Vom USB-Stick: zm import-legacy"
            " /media/xstage/<STICK>/projects\n",
        ),
        (
            "{home}/stick/projects",
            "Verzeichnis {home}/stick/projects nicht gefunden.\n",
        ),
    ],
)
def test_a_missing_projects_folder_gives_one_clear_line(
    tmp_path, monkeypatch, capsys, given, expected
):
    monkeypatch.setenv("HOME", str(tmp_path))
    args = ["import-legacy", "--data-dir", str(tmp_path / "data")]
    if given is not None:
        args.append(given.format(home=tmp_path))

    assert main(args) == 1

    assert capsys.readouterr().err == expected.format(home=tmp_path)
    assert not (tmp_path / "data").exists()


def test_a_command_prints_nothing_of_pygame(tmp_path):
    env = {
        key: value
        for key, value in os.environ.items()
        if key != "PYGAME_HIDE_SUPPORT_PROMPT"
    }
    args = ["import-legacy", str(tmp_path / "missing")]
    args += ["--data-dir", str(tmp_path / "data")]

    done = subprocess.run(
        [sys.executable, "-m", "zeitmaschine", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert (done.returncode, done.stdout) == (1, "")
