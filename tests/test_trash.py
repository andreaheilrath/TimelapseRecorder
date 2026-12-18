"""The scene trash: delete, restore and purge without disturbing the rest."""

import os
import random
from dataclasses import replace

import pytest
from test_scenes import META, add_frame, make_scene, timed

from zeitmaschine.core.scenes import trash
from zeitmaschine.core.scenes.catalog import Catalog
from zeitmaschine.core.scenes.edit import (
    catalog_order,
    live_scenes,
    new_scene,
    set_scene_order,
    stop_live,
)
from zeitmaschine.core.scenes.format import (
    SCENE_FILE,
    SCENES_DIR,
    TRASH_DIR,
    SceneError,
    read_scene_meta,
    write_scene_meta,
)
from zeitmaschine.core.scenes.trash import (
    LiveScene,
    NotFound,
    describe,
    empty_trash,
    purge_scene,
    restore_scene,
    trash_scene,
    trashed,
)
from zeitmaschine.player.service import scene_titles
from zeitmaschine.recorder import recorder
from zeitmaschine.recorder.camera import FakeCamera
from zeitmaschine.recorder.recorder import Recorder


@pytest.fixture(name="data_dir")
def fixture_data_dir(tmp_path):
    """Scenes a (order 1), b (2, hidden), c (3) and the live scene."""
    for number, slug in enumerate("abc", start=1):
        make_scene(
            tmp_path,
            slug,
            replace(META, title=slug.upper(), order=number, hidden=slug == "b"),
            frames=[timed(0), timed(1)],
        )
    make_scene(
        tmp_path, "live", replace(META, title="Live", live=True), [timed(0)]
    )
    return tmp_path


def trash_dir(data_dir):
    """Where trashed scenes go."""
    return data_dir / SCENES_DIR / TRASH_DIR


def ids(data_dir):
    """The scene ids a fresh web catalog lists."""
    catalog = Catalog(data_dir, include_hidden=True)
    return [info.id for info in catalog.scenes()]


def test_a_trashed_scene_leaves_catalog_order_and_player(data_dir):
    catalog = Catalog(data_dir)
    assert trash_scene(data_dir, "a") == "a"
    catalog.refresh()
    assert [info.id for info in catalog.scenes()] == ["live", "c"]
    assert ids(data_dir) == ["live", "b", "c"]
    assert catalog_order(data_dir) == ["live", "b", "c"]
    assert "A" not in scene_titles(data_dir)
    assert (trash_dir(data_dir) / "a" / SCENE_FILE).is_file()


def test_the_live_scene_cannot_be_trashed(data_dir):
    with pytest.raises(LiveScene):
        trash_scene(data_dir, "live")
    assert (data_dir / SCENES_DIR / "live").is_dir()
    assert [path.name for path, _ in live_scenes(data_dir)] == ["live"]


def test_every_scene_flagged_live_is_refused_not_only_the_recording_one(
    data_dir,
):
    scene_dir = data_dir / SCENES_DIR / "c"
    write_scene_meta(scene_dir, replace(META, title="C", live=True))
    with pytest.raises(LiveScene):
        trash_scene(data_dir, "c")


def test_a_scene_ended_is_no_longer_live_and_can_be_trashed(data_dir):
    stop_live(data_dir)
    assert trash_scene(data_dir, "live") == "live"
    assert not live_scenes(data_dir)


@pytest.mark.parametrize("bad", ["", ".", "..", ".papierkorb", "a/../b", "x"])
def test_unknown_or_unsafe_ids_are_not_found(data_dir, bad):
    with pytest.raises(NotFound):
        trash_scene(data_dir, bad)
    with pytest.raises(NotFound):
        restore_scene(data_dir, bad)
    with pytest.raises(NotFound):
        purge_scene(data_dir, bad)


def test_an_unreadable_scene_is_not_trashed(data_dir):
    (data_dir / SCENES_DIR / "a" / SCENE_FILE).write_text("kaputt = [")
    with pytest.raises(SceneError):
        trash_scene(data_dir, "a")
    assert (data_dir / SCENES_DIR / "a").is_dir()


def test_restore_puts_a_scene_back_where_it_was_with_its_hidden_flag(
    data_dir,
):
    trash_scene(data_dir, "b")
    assert restore_scene(data_dir, "b") == "b"
    assert ids(data_dir) == ["live", "a", "b", "c"]
    assert read_scene_meta(data_dir / SCENES_DIR / "b" / SCENE_FILE).hidden
    assert not list(trashed(data_dir))


def test_restore_after_a_reorder_moves_the_later_scenes_down(data_dir):
    trash_scene(data_dir, "b")
    # The list without b, numbered 1, 2, 3 anew: c takes b's number.
    set_scene_order(data_dir, ["live", "a", "c"])
    restore_scene(data_dir, "b")
    assert ids(data_dir) == ["live", "a", "b", "c"]


def test_restore_after_a_new_recording_follows_its_old_neighbour(data_dir):
    trash_scene(data_dir, "b")
    new_scene(data_dir, "Neu")  # live ends: order 1, a 2, c 3
    restore_scene(data_dir, "b")
    assert ids(data_dir) == ["neu", "live", "a", "b", "c"]


def test_the_first_scene_comes_back_right_after_the_live_one(data_dir):
    trash_scene(data_dir, "a")
    set_scene_order(data_dir, ["live", "c", "b"])
    restore_scene(data_dir, "a")
    assert ids(data_dir) == ["live", "a", "c", "b"]


def test_without_its_neighbour_a_scene_follows_the_next_one_above(data_dir):
    trash_scene(data_dir, "b")  # after a, then the live scene
    trash_scene(data_dir, "a")
    purge_scene(data_dir, "a")
    set_scene_order(data_dir, ["live", "c"])
    restore_scene(data_dir, "b")
    assert ids(data_dir) == ["live", "b", "c"]


def test_with_none_above_it_listed_a_scene_comes_back_first(data_dir):
    trash_scene(data_dir, "a")  # after the live scene
    stop_live(data_dir)
    trash_scene(data_dir, "live")
    purge_scene(data_dir, "live")
    restore_scene(data_dir, "a")
    assert ids(data_dir) == ["a", "b", "c"]


@pytest.mark.parametrize("first", ["older", "newer"])
def test_neighbours_deleted_in_a_row_come_back_in_order(data_dir, first):
    trash_scene(data_dir, "a")
    trash_scene(data_dir, "b")
    for slug in ("a", "b") if first == "older" else ("b", "a"):
        restore_scene(data_dir, slug)
    assert ids(data_dir) == ["live", "a", "b", "c"]


@pytest.mark.parametrize("first", ["older", "newer"])
def test_neighbours_deleted_upwards_come_back_in_order(data_dir, first):
    trash_scene(data_dir, "b")
    trash_scene(data_dir, "a")
    for slug in ("b", "a") if first == "older" else ("a", "b"):
        restore_scene(data_dir, slug)
    assert ids(data_dir) == ["live", "a", "b", "c"]


@pytest.mark.parametrize("order", ["abc", "cba", "bac", "acb"])
def test_all_deleted_come_back_in_order_however_restored(data_dir, order):
    stop_live(data_dir)
    trash_scene(data_dir, "live")
    for slug in "abc":
        trash_scene(data_dir, slug)
    for slug in order:
        restore_scene(data_dir, slug)
    assert ids(data_dir) == ["a", "b", "c"]


def test_without_a_place_file_a_scene_comes_back_at_its_old_order(data_dir):
    trash_scene(data_dir, "b")
    (trash_dir(data_dir) / "b" / trash.PLACE_FILE).unlink()
    set_scene_order(data_dir, ["live", "c", "a"])  # c takes 2
    restore_scene(data_dir, "b")
    assert ids(data_dir) == ["live", "b", "c", "a"]


def test_the_place_file_goes_with_the_restore(data_dir):
    trash_scene(data_dir, "b")
    assert (trash_dir(data_dir) / "b" / trash.PLACE_FILE).is_file()
    restore_scene(data_dir, "b")
    assert not (data_dir / SCENES_DIR / "b" / trash.PLACE_FILE).exists()


def test_restore_under_a_taken_id_picks_the_next_free_one(data_dir):
    trash_scene(data_dir, "a")
    make_scene(data_dir, "a", replace(META, title="Neues A"), [timed(0)])
    assert restore_scene(data_dir, "a") == "a-2"
    assert (
        read_scene_meta(data_dir / SCENES_DIR / "a-2" / SCENE_FILE).title == "A"
    )


def test_restore_brings_back_the_old_id_when_it_is_free(data_dir):
    trash_scene(data_dir, "a")
    make_scene(data_dir, "a", replace(META, title="Neues A"), [timed(0)])
    assert trash_scene(data_dir, "a") == "a-2"
    assert restore_scene(data_dir, "a-2") == "a"
    assert (
        read_scene_meta(data_dir / SCENES_DIR / "a" / SCENE_FILE).title
        == "Neues A"
    )


def test_a_restore_that_fails_keeps_the_place(data_dir, monkeypatch):
    trash_scene(data_dir, "b")

    def refuse(source, target):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(trash.os, "rename", refuse)
    with pytest.raises(OSError):
        restore_scene(data_dir, "b")
    assert (trash_dir(data_dir) / "b" / trash.PLACE_FILE).is_file()


def test_trashing_an_id_the_trash_holds_keeps_both(data_dir):
    trash_scene(data_dir, "a")
    make_scene(data_dir, "a", replace(META, title="Neues A"), [timed(0)])
    assert trash_scene(data_dir, "a") == "a-2"
    assert [path.name for path in trashed(data_dir)] == ["a", "a-2"]


def test_an_unreadable_scene_stays_in_the_trash(data_dir):
    trash_scene(data_dir, "a")
    (trash_dir(data_dir) / "a" / SCENE_FILE).write_text("kaputt = [")
    with pytest.raises(SceneError):
        restore_scene(data_dir, "a")
    assert [path.name for path in trashed(data_dir)] == ["a"]


def test_two_restores_in_a_row_leave_every_number_once(data_dir):
    make_scene(data_dir, "d", replace(META, title="D", order=4), [timed(0)])
    trash_scene(data_dir, "a")
    trash_scene(data_dir, "c")
    restore_scene(data_dir, "a")
    restore_scene(data_dir, "c")
    assert ids(data_dir) == ["live", "a", "b", "c", "d"]
    orders = [
        read_scene_meta(data_dir / SCENES_DIR / slug / SCENE_FILE).order
        for slug in "abcd"
    ]
    assert len(set(orders)) == 4


def test_a_scene_flagged_live_in_the_trash_comes_back_not_live(data_dir):
    trash_scene(data_dir, "a")
    folder = trash_dir(data_dir) / "a"
    write_scene_meta(folder, replace(META, title="A", live=True, paused=True))
    restore_scene(data_dir, "a")
    meta = read_scene_meta(data_dir / SCENES_DIR / "a" / SCENE_FILE)
    assert not meta.live and not meta.paused
    assert [path.name for path, _ in live_scenes(data_dir)] == ["live"]


def test_purge_removes_the_folder_and_nothing_else(data_dir):
    trash_scene(data_dir, "a")
    trash_scene(data_dir, "c")
    purge_scene(data_dir, "a")
    assert [path.name for path in trashed(data_dir)] == ["c"]
    assert sorted(os.listdir(trash_dir(data_dir))) == ["c"]
    assert ids(data_dir) == ["live", "b"]


def test_purge_finishes_one_cut_short(data_dir):
    trash_scene(data_dir, "a")
    trash_scene(data_dir, "c")
    leftover = trash_dir(data_dir) / ".weg-cut-short"
    (data_dir / SCENES_DIR / TRASH_DIR / "a").rename(leftover)
    assert [path.name for path in trashed(data_dir)] == ["c"]
    purge_scene(data_dir, "c")
    assert os.listdir(trash_dir(data_dir)) == []


def test_purge_refuses_a_scene_that_is_not_in_the_trash(data_dir):
    with pytest.raises(NotFound):
        purge_scene(data_dir, "a")
    assert (data_dir / SCENES_DIR / "a").is_dir()


def test_empty_trash_removes_the_scenes_confirmed_and_no_other(data_dir):
    assert not empty_trash(data_dir, {"a"})  # no trash folder yet
    trash_scene(data_dir, "a")
    trash_scene(data_dir, "b")
    trash_scene(data_dir, "c")  # deleted after the list was shown
    assert empty_trash(data_dir, {"a", "b", "gone"}) == ["a", "b"]
    assert os.listdir(trash_dir(data_dir)) == ["c"]
    assert ids(data_dir) == ["live"]


def test_sweep_finishes_a_purge_cut_short(data_dir):
    trash_scene(data_dir, "a")
    (trash_dir(data_dir) / "a").rename(trash_dir(data_dir) / ".weg-x")
    trash.sweep(data_dir)
    assert os.listdir(trash_dir(data_dir)) == []
    trash.sweep(data_dir / "nowhere")  # no trash: nothing to do


def test_sweep_logs_a_trash_it_cannot_read(data_dir, monkeypatch, caplog):
    trash_scene(data_dir, "a")

    def refuse(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(trash.os, "scandir", refuse)
    trash.sweep(data_dir)
    assert "trash not swept" in caplog.text


def test_describe_counts_frames_and_bytes(data_dir):
    trash_scene(data_dir, "b")
    scene = describe(trash_dir(data_dir) / "b")
    assert (scene.id, scene.title, scene.readable) == ("b", "B", True)
    assert scene.hidden and scene.order == 2
    assert scene.frame_count == 2
    assert scene.first.index == 0 and scene.last.index == 1
    assert scene.size_bytes > 0


def test_describe_lists_an_unreadable_scene_by_its_id(data_dir):
    trash_scene(data_dir, "a")
    folder = trash_dir(data_dir) / "a"
    (folder / SCENE_FILE).write_text("kaputt = [")
    scene = describe(folder)
    assert (scene.id, scene.title, scene.readable) == ("a", "a", False)
    assert scene.frame_count == 0 and scene.last is None
    assert scene.size_bytes > 0


def test_the_trash_folder_is_never_a_scene_or_live(data_dir):
    trash_scene(data_dir, "a")
    folder = trash_dir(data_dir) / "a"
    write_scene_meta(folder, replace(META, title="A", live=True))
    assert [path.name for path, _ in live_scenes(data_dir)] == ["live"]
    assert ids(data_dir) == ["live", "b", "c"]


def test_trashed_lists_nothing_without_a_trash(data_dir):
    assert not list(trashed(data_dir))


def test_disk_bytes_counts_nested_files(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "x").write_bytes(b"x" * 10_000)
    assert trash.disk_bytes(tmp_path) >= 10_000


def test_the_recorder_goes_on_in_the_new_scene_after_the_old_is_trashed(
    data_dir,
):
    rec = Recorder(data_dir, FakeCamera())
    rec.tick()
    assert rec.status["live_scene"] == "live"
    new = new_scene(data_dir, "Neu")
    trash_scene(data_dir, "live")
    rec.tick()
    assert rec.status["live_scene"] == new
    assert not (data_dir / SCENES_DIR / "live").exists()


def test_a_scene_trashed_while_a_frame_is_written_is_not_recreated(
    data_dir, monkeypatch
):
    """The recorder picks the live scene without the lock; one ended and
    trashed between that pick and the write loses that frame, no more."""
    rec = Recorder(data_dir, FakeCamera())
    real_write = recorder.write_frame

    def trash_first(scene_dir, *args):
        stop_live(data_dir)
        trash_scene(data_dir, scene_dir.name)
        real_write(scene_dir, *args)

    monkeypatch.setattr(recorder, "write_frame", trash_first)
    rec.tick()
    assert rec.status["state"] == "write_error"
    monkeypatch.setattr(recorder, "write_frame", real_write)
    rec.tick()
    assert rec.status["state"] == "no_live_scene"
    assert not (data_dir / SCENES_DIR / "live").exists()
    assert (trash_dir(data_dir) / "live" / SCENE_FILE).is_file()


def test_a_new_scene_under_a_deleted_slug_is_taken_up_afresh(data_dir):
    """The slug comes free on delete; a new scene may take it before the
    recorder's next tick, and must not continue the old one's count."""
    rec = Recorder(data_dir, FakeCamera())
    for _ in range(3):
        rec._due = float("-inf")  # pylint: disable=protected-access
        rec.tick()
    stop_live(data_dir)
    trash_scene(data_dir, "live")
    assert new_scene(data_dir, "Live") == "live"
    rec.tick()
    names = sorted(
        p.name for p in (data_dir / SCENES_DIR / "live").glob("*.jpg")
    )
    assert names == ["000000.jpg"]


def test_an_old_leftover_that_cannot_go_does_not_fail_a_purge(
    data_dir, monkeypatch, caplog
):
    trash_scene(data_dir, "a")
    trash_scene(data_dir, "b")
    (trash_dir(data_dir) / "a").rename(trash_dir(data_dir) / ".weg-old")
    real_rmtree = trash.shutil.rmtree

    def refuse_old(path):
        if path.name == ".weg-old":
            raise OSError(5, "Input/output error")
        real_rmtree(path)

    monkeypatch.setattr(trash.shutil, "rmtree", refuse_old)
    purge_scene(data_dir, "b")
    assert os.listdir(trash_dir(data_dir)) == [".weg-old"]
    assert ".weg-old not removed" in caplog.text


def test_a_live_folder_unreadable_for_one_tick_is_not_taken_up_again(
    data_dir, monkeypatch
):
    rec = Recorder(data_dir, FakeCamera())
    rec.tick()
    taken = []
    real_take_up = rec._take_up  # pylint: disable=protected-access
    monkeypatch.setattr(
        rec,
        "_take_up",
        lambda scene: taken.append(scene) or real_take_up(scene),
    )
    monkeypatch.setattr(recorder, "_inode", lambda folder: None)
    rec.tick()
    monkeypatch.undo()
    rec.tick()
    assert not taken


def test_a_live_folder_unreadable_at_its_take_up_is_not_taken_up_again(
    data_dir, monkeypatch
):
    rec = Recorder(data_dir, FakeCamera())
    monkeypatch.setattr(recorder, "_inode", lambda folder: None)
    rec.tick()
    monkeypatch.undo()
    taken = []
    real_take_up = rec._take_up  # pylint: disable=protected-access
    monkeypatch.setattr(
        rec,
        "_take_up",
        lambda scene: taken.append(scene) or real_take_up(scene),
    )
    rec.tick()
    assert not taken


def add_d(data_dir):
    """A fourth scene d, below c."""
    make_scene(
        data_dir, "d", replace(META, title="D", order=4), [timed(0), timed(1)]
    )


@pytest.mark.parametrize("first", ["b", "c"])
def test_a_reorder_between_two_deletes_is_kept_whichever_comes_back_first(
    data_dir, first
):
    add_d(data_dir)
    trash_scene(data_dir, "b")
    set_scene_order(data_dir, ["live", "c", "a", "d"])
    trash_scene(data_dir, "c")  # b no longer stood right above it
    for slug in (first, "bc".replace(first, "")):
        restore_scene(data_dir, slug)
    assert ids(data_dir) == ["live", "c", "a", "b", "d"]


def test_a_new_scene_under_a_trashed_ones_slug_is_not_taken_for_it(data_dir):
    trash_scene(data_dir, "a")
    new_scene(data_dir, "A")  # slug a, live: a, live, b, c
    trash_scene(data_dir, "b")  # stood right below the trashed a
    restore_scene(data_dir, "b")
    assert ids(data_dir) == ["a", "live", "b", "c"]


def test_a_scene_follows_its_neighbour_back_under_a_new_name(data_dir):
    add_d(data_dir)
    trash_scene(data_dir, "b")
    trash_scene(data_dir, "c")
    new_scene(data_dir, "B")  # takes the slug b
    assert restore_scene(data_dir, "b") == "b-2"
    restore_scene(data_dir, "c")
    assert ids(data_dir) == ["b", "live", "a", "b-2", "c", "d"]


def scenes_named(data_dir, slugs):
    """Scenes of these slugs, ordered as given, and no live one."""
    for number, slug in enumerate(slugs, start=1):
        make_scene(
            data_dir,
            slug,
            replace(META, title=slug.upper(), order=number),
            [timed(0), timed(1)],
        )
    return data_dir


@pytest.mark.parametrize("restored", ["cdb", "bcd"])
def test_scenes_deleted_around_one_another_come_back_in_order(
    tmp_path, restored
):
    data_dir = scenes_named(tmp_path, "abcde")
    for slug in "cbd":
        trash_scene(data_dir, slug)
    for slug in restored:
        restore_scene(data_dir, slug)
    assert ids(data_dir) == list("abcde")


def test_a_scene_new_meanwhile_does_not_split_the_old_ones(tmp_path):
    data_dir = scenes_named(tmp_path, "abcd")
    trash_scene(data_dir, "a")
    trash_scene(data_dir, "b")
    add_frame(data_dir / SCENES_DIR / new_scene(data_dir, "Neu"), timed(0))
    stop_live(data_dir)  # neu now an ordinary scene at the top
    trash_scene(data_dir, "c")
    restore_scene(data_dir, "b")  # a and c are still trashed
    restore_scene(data_dir, "c")
    restore_scene(data_dir, "a")
    # a and b were at the top before neu came.
    assert ids(data_dir) == ["a", "b", "neu", "c", "d"]


def test_a_new_scene_under_a_trashed_slug_does_not_catch_a_restore(data_dir):
    add_d(data_dir)
    for slug in "cdb":
        trash_scene(data_dir, slug)
    new_scene(data_dir, "B")  # takes the slug b
    restore_scene(data_dir, "d")
    assert ids(data_dir) == ["b", "live", "a", "d"]


def test_renaming_a_place_keeps_the_time_of_the_delete(tmp_path):
    data_dir = scenes_named(tmp_path, "abcd")
    trash_scene(data_dir, "b")
    trash_scene(data_dir, "c")
    folder = trash_dir(data_dir) / "c"
    os.utime(folder, (1_000_000, 1_000_000))
    new_scene(data_dir, "B")
    assert restore_scene(data_dir, "b") == "b-2"
    assert describe(folder).deleted_at == 1_000_000


@pytest.mark.parametrize("seed", range(40))
def test_without_reorders_scenes_keep_their_order_whatever_happens(
    tmp_path, seed
):
    """Random deletes, restores and purges; then all restored."""
    rng = random.Random(seed)
    data_dir = scenes_named(tmp_path, "abcdef"[: 4 + seed % 3])
    if seed % 2:
        make_scene(
            data_dir, "live", replace(META, title="Live", live=True), [timed(0)]
        )
    first = ids(data_dir)

    def in_order():
        now = ids(data_dir)
        return now == [slug for slug in first if slug in now]

    for _ in range(16):
        inside = [path.name for path in trashed(data_dir)]
        listed = [slug for slug in ids(data_dir) if slug != "live"]
        ops = (["del"] if listed else []) + (["res", "pur"] if inside else [])
        if not ops:
            break
        op = rng.choice(ops)
        if op == "del":
            trash_scene(data_dir, rng.choice(listed))
        elif op == "res":
            restore_scene(data_dir, rng.choice(inside))
        else:
            purge_scene(data_dir, rng.choice(inside))
        assert in_order()
    for path in list(trashed(data_dir)):
        restore_scene(data_dir, path.name)
        assert in_order()


def test_a_clock_set_back_does_not_change_which_was_deleted_last(tmp_path):
    data_dir = scenes_named(tmp_path, "ab")
    trash_scene(data_dir, "b")
    add_frame(data_dir / SCENES_DIR / new_scene(data_dir, "N"), timed(0))
    stop_live(data_dir)
    trash_scene(data_dir, "a")
    # After a power cut the Pi's clock was behind: a seems deleted first.
    os.utime(trash_dir(data_dir) / "a", (1_000_000, 1_000_000))
    restore_scene(data_dir, "b")
    restore_scene(data_dir, "a")
    assert ids(data_dir) == ["n", "a", "b"]


def test_a_failed_restore_keeps_the_time_of_the_delete(data_dir, monkeypatch):
    trash_scene(data_dir, "a")
    folder = trash_dir(data_dir) / "a"
    meta = read_scene_meta(folder / SCENE_FILE)
    write_scene_meta(folder, replace(meta, live=True))
    os.utime(folder, (1_000_000, 1_000_000))

    def refuse(source, target):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(trash.os, "rename", refuse)
    with pytest.raises(OSError):
        restore_scene(data_dir, "a")
    assert describe(folder).deleted_at == 1_000_000
