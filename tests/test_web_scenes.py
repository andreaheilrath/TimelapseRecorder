"""Scenes from the phone: list, rename, describe, reorder, hide (step 5.6)."""

import asyncio
import errno
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
import simplejpeg
from web_helpers import read_events, web

from zeitmaschine.core.scenes.format import (
    SCENE_FILE,
    SCENES_DIR,
    FrameEntry,
    SceneMeta,
    append_frame,
    create_frames_file,
    read_scene_meta,
    write_scene_meta,
)
from zeitmaschine.web.thumbs import Thumbs, make_thumb

START = datetime(2026, 7, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
ORDER_OUTDATED = (
    "Die Reihenfolge passt nicht mehr zur Sammlung. Bitte neu laden."
)
WIDTH, HEIGHT = 1280, 720


def jpeg(seed=0):
    """A frame-sized JPEG; seed makes each one different."""
    rng = np.random.default_rng(seed)
    image = rng.integers(0, 256, (HEIGHT // 8, WIDTH // 8, 3), dtype=np.uint8)
    return simplejpeg.encode_jpeg(image.repeat(8, 0).repeat(8, 1))


def make_scene(data_dir, slug, scene_meta=None, frames=1, times="wall"):
    """A demo-like scene with JPEG frames 10 s apart.

    times: "wall" (confirmed wall times), "elapsed" (unconfirmed ones) or
    "none".
    """
    scene_meta = scene_meta or SceneMeta(
        slug.title(), live=False, interval_s=10.0
    )
    scene_dir = data_dir / SCENES_DIR / slug
    scene_dir.mkdir(parents=True)
    write_scene_meta(scene_dir, scene_meta)
    create_frames_file(scene_dir)
    for index in range(frames):
        name = f"{index:06d}.jpg"
        (scene_dir / name).write_bytes(jpeg(index))
        elapsed = wall = None
        if times != "none":
            elapsed = index * 10.0
            wall = START + timedelta(seconds=elapsed)
        entry = FrameEntry(index, name, elapsed, wall, times == "wall", False)
        append_frame(scene_dir, entry)
    return scene_dir


def meta(data_dir, slug):
    """The scene's scene.toml as it is on disk now."""
    return read_scene_meta(data_dir / SCENES_DIR / slug / SCENE_FILE)


def listed(client):
    """(id, live, hidden) of each scene in list order."""
    return [
        (s["id"], s["live"], s["hidden"])
        for s in client.get("/api/scenes").json()
    ]


def files_and_mtimes(folder):
    """Every path below folder with its mtime and size, folders too."""
    found = {}
    for root, dirs, files in os.walk(folder):
        for name in [*dirs, *files]:
            stat = os.stat(os.path.join(root, name))
            found[os.path.join(root, name)] = (stat.st_mtime_ns, stat.st_size)
    return found


# --- List ---------------------------------------------------------------------


def test_list_summarises_each_scene(tmp_path):
    make_scene(
        tmp_path,
        "garten",
        SceneMeta(
            "Garten",
            live=False,
            interval_s=10.0,
            description="Im Juli",
            order=2,
            start_wall=START,
        ),
        frames=3,
    )

    with web(tmp_path) as client:
        [summary] = client.get("/api/scenes").json()

    assert summary == {
        "id": "garten",
        "title": "Garten",
        "description": "Im Juli",
        "order": 2,
        "live": False,
        "live_fresh": False,
        "hidden": False,
        "tempo": None,
        "frame_count": 3,
        "real_duration_s": 20.0,
        "first_wall": "2026-07-01T12:00:00+02:00",
        "first_wall_confirmed": True,
        "last_wall": "2026-07-01T12:00:20+02:00",
        "last_wall_confirmed": True,
        "thumb_index": 2,
    }


@pytest.mark.parametrize(
    ("times", "walls"),
    [
        ("elapsed", ("2026-07-01T12:00:00+02:00", False)),
        ("none", (None, False)),
    ],
)
def test_wall_times_are_unconfirmed_or_null_without_a_confirmed_clock(
    tmp_path, times, walls
):
    make_scene(tmp_path, "garten", frames=2, times=times)

    with web(tmp_path) as client:
        [summary] = client.get("/api/scenes").json()

    assert (summary["first_wall"], summary["first_wall_confirmed"]) == walls


def test_a_live_scene_without_frames_has_no_thumbnail(tmp_path):
    make_scene(tmp_path, "live", SceneMeta("Live", True, 10.0), frames=0)

    with web(tmp_path) as client:
        [summary] = client.get("/api/scenes").json()

    assert (summary["frame_count"], summary["thumb_index"]) == (0, None)


def test_s11_hidden_scene_listed_for_the_web(tmp_path):
    make_scene(tmp_path, "shown")
    make_scene(
        tmp_path, "versteckt", SceneMeta("Versteckt", False, 10.0, hidden=True)
    )

    with web(tmp_path) as client:
        assert listed(client) == [
            ("shown", False, False),
            ("versteckt", False, True),
        ]


def test_l1_live_scene_listed_first_whatever_its_order(tmp_path):
    make_scene(tmp_path, "erste", SceneMeta("Erste", False, 10.0, order=1))
    make_scene(tmp_path, "live", SceneMeta("Live", True, 10.0, order=2))

    with web(tmp_path) as client:
        assert [s[0] for s in listed(client)] == ["live", "erste"]


# --- Changes ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "changed"),
    [
        ({"title": "  Neuer Titel  "}, {"title": "Neuer Titel"}),
        ({"description": "Zwei\nZeilen"}, {"description": "Zwei\nZeilen"}),
        ({"description": "  "}, {"description": None}),
        ({"description": None}, {"description": None}),
        ({"hidden": True}, {"hidden": True}),
        ({"tempo": 6}, {"tempo": 6}),
        ({"tempo": None}, {"tempo": None}),
        ({}, {}),
    ],
)
def test_patch_changes_only_the_fields_sent(tmp_path, body, changed):
    before = SceneMeta("Garten", False, 10.0, description="Alt", order=3)
    make_scene(tmp_path, "garten", before)

    with web(tmp_path) as client:
        response = client.patch("/api/scenes/garten", json=body)
        [summary] = client.get("/api/scenes").json()

    assert response.status_code == 204
    assert meta(tmp_path, "garten") == replace(before, **changed)
    assert {key: summary[key] for key in changed} == changed


def test_s11_showing_a_hidden_scene_again(tmp_path):
    make_scene(
        tmp_path, "garten", SceneMeta("Garten", False, 10.0, hidden=True)
    )

    with web(tmp_path) as client:
        client.patch("/api/scenes/garten", json={"hidden": False})

        assert listed(client) == [("garten", False, False)]


@pytest.mark.parametrize(
    ("field", "value", "msg"),
    [
        ("title", "", "Der Titel muss 1 bis 80 Zeichen lang sein."),
        ("title", "   ", "Der Titel muss 1 bis 80 Zeichen lang sein."),
        ("title", "x" * 81, "Der Titel muss 1 bis 80 Zeichen lang sein."),
        ("title", None, "Der Titel muss 1 bis 80 Zeichen lang sein."),
        (
            "description",
            "x" * 301,
            "Die Beschreibung darf höchstens 300 Zeichen lang sein.",
        ),
    ],
)
def test_invalid_change_is_refused_at_its_field_in_german(
    tmp_path, field, value, msg
):
    make_scene(tmp_path, "garten")
    before = meta(tmp_path, "garten")

    with web(tmp_path) as client:
        response = client.patch("/api/scenes/garten", json={field: value})

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert (error["loc"], error["msg"]) == (["body", field], msg)
    assert meta(tmp_path, "garten") == before


@pytest.mark.parametrize(
    "scene_id",
    [
        "fehlt",
        # "..": never a path built from the id.
        "%2E%2E",
        # A folder the catalog skips: not live and without frames (S10).
        "leer",
    ],
)
def test_patch_of_a_scene_the_list_does_not_hold_is_404(tmp_path, scene_id):
    make_scene(tmp_path, "leer", frames=0)

    with web(tmp_path) as client:
        response = client.patch(f"/api/scenes/{scene_id}", json={"title": "X"})

    assert response.status_code == 404
    assert meta(tmp_path, "leer").title == "Leer"


def test_an_edit_reaches_open_phones_through_the_event_stream(tmp_path):
    make_scene(tmp_path, "garten")

    with web(tmp_path) as client, client.stream("GET", "/api/events") as stream:
        events = read_events(stream)
        for _ in range(2):  # the snapshot
            next(events)
        client.patch("/api/scenes/garten", json={"title": "Neu"})

        name, scenes = next(events)

    assert (name, scenes[0]["title"]) == ("scenes", "Neu")


# --- Order --------------------------------------------------------------------


def test_l1_reordering_numbers_every_scene_and_keeps_the_live_one_first(
    tmp_path,
):
    make_scene(tmp_path, "live", SceneMeta("Live", True, 10.0))
    make_scene(tmp_path, "a")
    make_scene(tmp_path, "b", SceneMeta("B", False, 10.0, hidden=True))

    with web(tmp_path) as client:
        response = client.put(
            "/api/scenes/order", json={"ids": ["b", "a", "live"]}
        )
        order = listed(client)

    assert response.status_code == 204
    assert [meta(tmp_path, slug).order for slug in ("b", "a", "live")] == [
        1,
        2,
        3,
    ]
    assert [slug for slug, _, _ in order] == ["live", "b", "a"]


@pytest.mark.parametrize(
    "ids",
    [["a"], ["a", "b", "c"], ["a", "a", "b"], ["a", "x"]],
    ids=["missing", "unknown", "twice", "replaced"],
)
def test_order_that_does_not_match_the_list_is_refused(tmp_path, ids):
    make_scene(tmp_path, "a")
    make_scene(tmp_path, "b")

    with web(tmp_path) as client:
        response = client.put("/api/scenes/order", json={"ids": ids})

    assert response.status_code == 409
    assert response.json() == {"detail": ORDER_OUTDATED}
    assert [meta(tmp_path, slug).order for slug in ("a", "b")] == [None, None]


def test_order_is_checked_against_scenes_added_since_the_last_poll(
    tmp_path,
):
    make_scene(tmp_path, "a")

    with web(tmp_path) as client:
        make_scene(tmp_path, "neu")
        response = client.put("/api/scenes/order", json={"ids": ["a"]})

    assert response.status_code == 409
    assert [meta(tmp_path, slug).order for slug in ("a", "neu")] == [None, None]


@pytest.mark.parametrize(
    "writer, method, path, body",
    [
        ("update_scene_meta", "PATCH", "/api/scenes/a", {"title": "Neu"}),
        ("set_scene_order", "PUT", "/api/scenes/order", {"ids": ["a"]}),
    ],
)
def test_a_failed_write_is_explained_in_german(
    tmp_path, monkeypatch, writer, method, path, body
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    def fail(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(f"zeitmaschine.web.scenes.{writer}", fail)
    make_scene(tmp_path, "a")

    with web(tmp_path) as client:
        response = client.request(method, path, json=body)

    assert response.status_code == 500
    assert response.json() == {
        "detail": "Speichern fehlgeschlagen: kein Platz mehr auf der SD-Karte."
    }


# --- Thumbnails ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("w", "size"), [(160, (160, 90)), (320, (320, 180)), (640, (640, 360))]
)
def test_thumb_is_decoded_at_reduced_scale(tmp_path, w, size):
    make_scene(tmp_path, "garten")

    with web(tmp_path) as client:
        response = client.get(f"/api/scenes/garten/frames/0/thumb?w={w}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    height, width, _, _ = simplejpeg.decode_jpeg_header(response.content)
    assert (width, height) == size


def test_thumb_is_named_by_the_frames_index_not_its_position(tmp_path):
    scene_dir = make_scene(tmp_path, "garten", frames=3)
    # Its line is dropped on loading, so frame 2 is at position 1.
    (scene_dir / "000001.jpg").unlink()

    with web(tmp_path) as client:
        [summary] = client.get("/api/scenes").json()
        shown = client.get("/api/scenes/garten/frames/2/thumb?w=640")
        gone = client.get("/api/scenes/garten/frames/1/thumb?w=640")

    assert summary["thumb_index"] == 2
    assert shown.content == make_thumb(jpeg(2), 640)
    assert gone.status_code == 404


def test_thumb_is_cached_by_the_phone_for_good(tmp_path):
    make_scene(tmp_path, "garten")

    with web(tmp_path) as client:
        response = client.get("/api/scenes/garten/frames/0/thumb?w=160")

    assert (
        response.headers["cache-control"]
        == "public, max-age=31536000, immutable"
    )


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/api/scenes/fehlt/frames/0/thumb?w=160", 404),
        ("/api/scenes/%2E%2E/frames/0/thumb?w=160", 404),
        ("/api/scenes/leer/frames/0/thumb?w=160", 404),
        ("/api/scenes/garten/frames/2/thumb?w=160", 404),
        ("/api/scenes/garten/frames/-1/thumb?w=160", 404),
        ("/api/scenes/garten/frames/0/thumb?w=200", 422),
        ("/api/scenes/garten/frames/0/thumb", 422),
    ],
)
def test_thumb_of_an_unknown_scene_or_frame_or_width_is_refused(
    tmp_path, path, status
):
    make_scene(tmp_path, "garten", frames=2)
    make_scene(tmp_path, "leer", frames=0)

    with web(tmp_path) as client:
        assert client.get(path).status_code == status


def test_thumb_of_a_broken_frame_is_404(tmp_path):
    scene_dir = make_scene(tmp_path, "garten")
    (scene_dir / "000000.jpg").write_bytes(b"kein JPEG")

    with web(tmp_path) as client:
        response = client.get("/api/scenes/garten/frames/0/thumb?w=160")

    assert response.status_code == 404


def test_thumb_never_writes_to_the_data_dir(tmp_path):
    make_scene(tmp_path, "garten", frames=2)
    with web(tmp_path) as client:
        before = files_and_mtimes(tmp_path)
        for index in (0, 1, 0):
            for w in (160, 320, 640):
                client.get(f"/api/scenes/garten/frames/{index}/thumb?w={w}")

        assert files_and_mtimes(tmp_path) == before


def test_thumb_cache_stays_within_its_bytes_dropping_the_oldest(
    tmp_path, monkeypatch
):
    paths = []
    for seed in range(4):
        paths.append(tmp_path / f"{seed}.jpg")
        paths[-1].write_bytes(jpeg(seed))
    sizes = [len(make_thumb(path.read_bytes(), 320)) for path in paths]
    # Room for the last three thumbnails, not for all four.
    thumbs = Thumbs(max_bytes=sum(sizes[1:]))

    async def fetch_all():
        for path in paths:
            await thumbs.get(path, 320)

    asyncio.run(fetch_all())

    assert thumbs.cached_bytes == sum(sizes[1:])
    monkeypatch.setattr(
        "zeitmaschine.web.thumbs.make_thumb", lambda *_: b"neu dekodiert"
    )
    # The oldest is gone; the newer ones still come from memory.
    assert asyncio.run(thumbs.get(paths[1], 320)) == make_thumb(jpeg(1), 320)
    assert asyncio.run(thumbs.get(paths[0], 320)) == b"neu dekodiert"


def test_thumb_of_a_replaced_frame_file_shows_the_new_file(tmp_path):
    # As when a scene deleted by hand comes back under its slug.
    path = tmp_path / "000000.jpg"
    path.write_bytes(jpeg(0))
    thumbs = Thumbs()
    asyncio.run(thumbs.get(path, 320))
    # Written beside it first, so the new file cannot reuse the inode.
    (tmp_path / "neu.jpg").write_bytes(jpeg(1))
    os.replace(tmp_path / "neu.jpg", path)

    assert asyncio.run(thumbs.get(path, 320)) == make_thumb(jpeg(1), 320)


def test_thumb_cache_of_the_app_stays_under_32_mb(tmp_path):
    with web(tmp_path) as client:
        assert client.app.state.thumbs.max_bytes < 32_000_000


@pytest.mark.parametrize(
    ("turn", "size"),
    # 1280 x 720 at 1/8 is 160 x 90; turned, 160 wide needs 1/4.
    [(0, (160, 90)), (90, (180, 320)), (180, (160, 90)), (270, (180, 320))],
)
def test_thumb_is_turned_as_the_player_turns_frames(tmp_path, turn, size):
    make_scene(tmp_path, "garten")

    with web(tmp_path) as client:
        response = client.get(
            f"/api/scenes/garten/frames/0/thumb?w=160&turn={turn}"
        )

    assert response.status_code == 200
    height, width, _, _ = simplejpeg.decode_jpeg_header(response.content)
    assert (width, height) == size


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_turned_thumb_puts_the_top_left_corner_where_the_player_does(turn):
    pixels = np.full((180, 320, 3), 40, np.uint8)
    pixels[:40, :40] = (250, 20, 20)
    encoded = simplejpeg.encode_jpeg(pixels, quality=95)

    thumb = simplejpeg.decode_jpeg(make_thumb(encoded, 320, turn))

    red = thumb[..., 0] > 150
    rows, columns = np.nonzero(red)
    top = rows.mean() < thumb.shape[0] / 2
    left = columns.mean() < thumb.shape[1] / 2
    # Clockwise: top left goes top right, bottom right, bottom left.
    assert (top, left) == {
        90: (True, False),
        180: (False, False),
        270: (False, True),
    }[turn]


def test_turned_thumbs_are_cached_apart(tmp_path):
    path = tmp_path / "000000.jpg"
    path.write_bytes(jpeg(0))
    thumbs = Thumbs()

    plain = asyncio.run(thumbs.get(path, 320))
    turned = asyncio.run(thumbs.get(path, 320, 90))

    assert plain == make_thumb(jpeg(0), 320)
    assert turned == make_thumb(jpeg(0), 320, 90)


def test_a_thumb_turned_by_another_angle_is_refused(tmp_path):
    make_scene(tmp_path, "garten")

    with web(tmp_path) as client:
        response = client.get("/api/scenes/garten/frames/0/thumb?w=160&turn=45")

    assert response.status_code == 422
