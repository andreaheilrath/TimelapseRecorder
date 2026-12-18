"""Import still images as a scene (step 3.4): S10, L1, L8, L9."""

import errno
import logging
import os

import numpy as np
import pytest
import simplejpeg

from zeitmaschine.__main__ import main
from zeitmaschine.core.scenes.catalog import Catalog, load_scene
from zeitmaschine.core.scenes.edit import new_scene
from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    SCENE_FILE,
    SCENES_DIR,
    VERSION_FILE,
    read_scene_meta,
)
from zeitmaschine.importers import import_frames as importer
from zeitmaschine.importers.import_frames import import_frames


class Crash(BaseException):
    """The process dies here; BaseException, so nothing catches it."""


def jpeg(value):
    """A tiny JPEG, its pixels all value, so each still has its own bytes."""
    return simplejpeg.encode_jpeg(np.full((8, 8, 3), value, np.uint8))


def stills(folder, names):
    """JPEG files with these names in folder, made if missing."""
    folder.mkdir(exist_ok=True)
    for value, name in enumerate(names):
        (folder / name).write_bytes(jpeg(value * 20))
    return folder


def frames(data_dir, scene_id="test"):
    """(elapsed_s, gap_before) of each frame the scene loads."""
    scene = load_scene(data_dir / SCENES_DIR / scene_id)
    return [(f.elapsed_s, f.gap_before) for f in scene.frames]


def snapshot(scene_dir):
    """The bytes of scene.toml and frames.csv."""
    return [(scene_dir / n).read_bytes() for n in (SCENE_FILE, FRAMES_FILE)]


def fail_links(monkeypatch, code):
    """os.link fails with code for frames; frames.csv still gets its link."""
    real_link = os.link

    def link(source, target):
        if str(target).endswith(".jpg"):
            raise OSError(code, os.strerror(code))
        real_link(source, target)

    monkeypatch.setattr(importer.os, "link", link)


def test_l9_import_creates_a_scene_that_is_not_live_without_wall_times(
    tmp_path,
):
    source = stills(tmp_path / "src", ["a.jpg", "b.JPG", "c.jpeg"])
    data_dir = tmp_path / "data"

    result = import_frames(data_dir, source, "Test", interval_s=10)

    assert (result.scene_id, result.linked, result.copied) == ("test", 3, 0)
    assert (data_dir / VERSION_FILE).exists()
    catalog = Catalog(data_dir)
    [info] = catalog.scenes()
    assert (info.id, info.title, info.frame_count) == ("test", "Test", 3)
    assert not info.is_live
    scene = catalog.scene("test")
    assert scene.meta.interval_s == 10
    assert [(f.elapsed_s, f.wall, f.wall_confirmed) for f in scene.frames] == [
        (0.0, None, False),
        (10.0, None, False),
        (20.0, None, False),
    ]


def test_l1_import_leaves_the_live_flags_of_other_scenes_alone(tmp_path):
    new_scene(tmp_path, "Alt")
    live = new_scene(tmp_path, "Live")  # Alt is no longer live
    metas = (tmp_path / SCENES_DIR).glob(f"*/{SCENE_FILE}")
    before = {path: path.read_bytes() for path in metas}

    import_frames(tmp_path, stills(tmp_path / "src", ["a.jpg"]), "Test")

    assert {path: path.read_bytes() for path in before} == before
    assert [s.id for s in Catalog(tmp_path).scenes() if s.is_live] == [live]


def test_import_lists_the_scene_with_its_frame_count(tmp_path, capsys):
    source = stills(tmp_path / "src", ["a.jpg", "b.jpg"])
    data = ["--data-dir", str(tmp_path / "data")]

    assert (
        main(["scene", "import-frames", str(source), "--title", "Test"] + data)
        == 0
    )
    assert main(["scene", "list", *data]) == 0

    assert "test\tTest\t-\t2\t30.0" in capsys.readouterr().out


def test_a_second_run_on_an_unchanged_folder_changes_nothing(tmp_path, capsys):
    source = stills(tmp_path / "src", ["a.jpg", "b.jpg"])
    args = ["scene", "import-frames", str(source), "--title", "Test"]
    args += ["--data-dir", str(tmp_path)]
    main(args)
    scene_dir = tmp_path / SCENES_DIR / "test"
    before = snapshot(scene_dir)
    capsys.readouterr()

    assert main(args) == 0

    assert snapshot(scene_dir) == before
    assert capsys.readouterr().out == "test: nothing new to import\n"


@pytest.mark.parametrize(
    ("added", "new_frames", "warning"),
    [
        (["d.jpg", "e.jpg"], [(30.0, False), (40.0, False)], None),
        (["a0.jpg"], [], "1 files sort before the last imported one"),
        (["a0.jpg", "d.jpg"], [(30.0, False)], "1 files sort before"),
    ],
)
def test_l8_a_rerun_imports_only_files_after_the_last_imported_one(
    tmp_path, caplog, added, new_frames, warning
):
    source = stills(tmp_path / "src", ["a.jpg", "b.jpg", "c.jpg"])
    import_frames(tmp_path, source, "Test", interval_s=10)
    for value, name in enumerate(added, start=10):
        (source / name).write_bytes(jpeg(value * 20))

    with caplog.at_level(logging.WARNING):
        result = import_frames(tmp_path, source, "Test")

    assert result.imported == len(new_frames)
    assert frames(tmp_path) == [(0.0, False), (10.0, False), (20.0, False)] + (
        new_frames
    )
    if warning is None:
        assert not caplog.records
    else:
        assert warning in caplog.text


def test_a_last_line_that_lost_its_newline_is_imported_once(tmp_path):
    source = stills(tmp_path / "src", ["a.jpg", "b.jpg"])
    import_frames(tmp_path, source, "Test", interval_s=10)
    frames_csv = tmp_path / SCENES_DIR / "test" / FRAMES_FILE
    frames_csv.write_bytes(frames_csv.read_bytes().rstrip(b"\n"))
    (source / "c.jpg").write_bytes(jpeg(40))

    import_frames(tmp_path, source, "Test")

    scene = load_scene(tmp_path / SCENES_DIR / "test")
    assert [(f.index, f.elapsed_s) for f in scene.frames] == [
        (0, 0.0),
        (1, 10.0),
        (2, 20.0),
    ]


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        # A JPEG name with bad content is a missing frame: a gap (L8).
        ("b.jpg", b"not a jpeg", [(0.0, False), (20.0, True)]),
        ("b.jpg", b"", [(0.0, False), (20.0, True)]),
        # Another name is no frame of the series at all.
        ("b.txt", jpeg(99), [(0.0, False), (10.0, False)]),
    ],
)
def test_s10_a_file_that_is_no_readable_jpeg_is_skipped_with_a_warning(
    tmp_path, caplog, name, content, expected
):
    source = stills(tmp_path / "src", ["a.jpg", "c.jpg"])
    (source / name).write_bytes(content)

    with caplog.at_level(logging.WARNING):
        import_frames(tmp_path, source, "Test", interval_s=10)

    assert frames(tmp_path) == expected
    assert f"{name} skipped" in caplog.text


@pytest.mark.parametrize("code", [errno.EXDEV, errno.EPERM, errno.ENOTSUP])
def test_a_still_that_cannot_be_linked_is_copied(tmp_path, monkeypatch, code):
    source = stills(tmp_path / "src", ["a.jpg", "b.jpg"])
    fail_links(monkeypatch, code)

    result = import_frames(tmp_path, source, "Test")

    assert (result.linked, result.copied) == (0, 2)
    scene = load_scene(tmp_path / SCENES_DIR / "test")
    for frame, name in zip(scene.frames, ["a.jpg", "b.jpg"]):
        copy, original = scene.path / frame.file, source / name
        assert copy.read_bytes() == original.read_bytes()
        assert not os.path.samefile(copy, original)
    assert import_frames(tmp_path, source, "Test").imported == 0


@pytest.mark.parametrize("link_fails", [False, True])
def test_the_sources_stay_unchanged(tmp_path, monkeypatch, link_fails):
    source = stills(tmp_path / "src", ["a.jpg", "b.jpg", "bad.jpg"])
    (source / "bad.jpg").write_bytes(b"broken")
    if link_fails:
        fail_links(monkeypatch, errno.EXDEV)

    def state():
        return {
            path.name: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in source.iterdir()
        }

    before = state()
    import_frames(tmp_path, source, "Test")
    import_frames(tmp_path, source, "Test")

    assert state() == before


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        (lambda data, src: new_scene(data, "Test"), "scene test is live"),
        (
            lambda data, src: import_frames(data, src, "Test", 10),
            "scene test has an interval of 10 s, not 20 s",
        ),
    ],
)
def test_an_import_into_a_live_scene_or_at_another_interval_is_refused(
    tmp_path, capsys, setup, message
):
    source = stills(tmp_path / "src", ["a.jpg"])
    setup(tmp_path, source)
    scene_dir = tmp_path / SCENES_DIR / "test"
    before = snapshot(scene_dir)
    capsys.readouterr()

    code = main(
        ["scene", "import-frames", str(source), "--title", "Test"]
        + ["--interval", "20", "--data-dir", str(tmp_path)]
    )

    assert code == 1
    err = capsys.readouterr().err
    assert message in err
    assert err.count("\n") == 1
    assert snapshot(scene_dir) == before


@pytest.mark.parametrize("interval", ["0.5", "86401", "nan"])
def test_import_rejects_an_interval_outside_one_second_to_one_day(
    tmp_path, interval
):
    source = stills(tmp_path / "src", ["a.jpg"])
    with pytest.raises(SystemExit) as exit_info:
        main(
            ["scene", "import-frames", str(source), "--title", "Test"]
            + ["--interval", interval, "--data-dir", str(tmp_path)]
        )
    assert exit_info.value.code == 2
    assert not (tmp_path / SCENES_DIR).exists()


@pytest.mark.parametrize(
    ("function", "call", "after"),
    [
        ("write_scene_meta", 1, False),
        ("create_frames_file", 1, False),
        ("place", 2, True),  # an orphan JPEG without its line
        ("append_frame", 2, False),
        ("append_frame", 2, True),
    ],
)
def test_p7_a_crash_at_any_point_leaves_a_scene_that_loads_and_resumes(
    tmp_path, monkeypatch, function, call, after
):
    source = stills(tmp_path / "src", ["a.jpg", "b.jpg", "c.jpg"])
    real = getattr(importer, function)
    calls = []

    def crashing(*args):
        calls.append(args)
        if len(calls) == call and not after:
            raise Crash
        result = real(*args)
        if len(calls) == call:
            raise Crash
        return result

    monkeypatch.setattr(importer, function, crashing)
    with pytest.raises(Crash):
        import_frames(tmp_path, source, "Test", interval_s=10)
    monkeypatch.undo()

    Catalog(tmp_path)  # loads without raising
    import_frames(tmp_path, source, "Test", interval_s=10)

    assert frames(tmp_path) == [(0.0, False), (10.0, False), (20.0, False)]
    assert read_scene_meta(
        tmp_path / SCENES_DIR / "test" / SCENE_FILE
    ).live is (False)
