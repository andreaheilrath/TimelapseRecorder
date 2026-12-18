"""The trash from the phone: delete, list, restore, purge, empty."""

import errno
import os

import simplejpeg
from test_web_scenes import listed, make_scene, meta
from web_helpers import web

from zeitmaschine.core.scenes import trash
from zeitmaschine.core.scenes.format import (
    SCENE_FILE,
    SCENES_DIR,
    TRASH_DIR,
    SceneMeta,
)
from zeitmaschine.web.trash import LIVE_SCENE, NOT_IN_TRASH


def scenes_of(client):
    """(id, title, frame_count, hidden) of each scene in the trash."""
    return [
        (s["id"], s["title"], s["frame_count"], s["hidden"])
        for s in client.get("/api/trash").json()["scenes"]
    ]


def setup_scenes(data_dir):
    """Live scene, a (order 1, 3 frames), b (order 2, hidden)."""
    make_scene(data_dir, "live", SceneMeta("Live", True, 10.0))
    make_scene(data_dir, "a", SceneMeta("A", False, 10.0, order=1), frames=3)
    make_scene(data_dir, "b", SceneMeta("B", False, 10.0, order=2, hidden=True))


def test_delete_moves_a_scene_into_the_trash(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        response = client.delete("/api/scenes/a")
        assert response.status_code == 200
        assert response.json() == {"id": "a"}
        assert [s[0] for s in listed(client)] == ["live", "b"]
        assert scenes_of(client) == [("a", "A", 3, False)]
    assert (tmp_path / SCENES_DIR / TRASH_DIR / "a" / SCENE_FILE).is_file()


def test_the_live_scene_cannot_be_deleted(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        response = client.delete("/api/scenes/live")
        assert response.status_code == 409
        assert response.json() == {"detail": LIVE_SCENE}
        assert [s[0] for s in listed(client)] == ["live", "a", "b"]


def test_an_unknown_scene_cannot_be_deleted(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        for path in ("x", "..", ".papierkorb", "%2E%2E"):
            assert client.delete(f"/api/scenes/{path}").status_code in (
                404,
                405,
            )
    assert sorted(os.listdir(tmp_path / SCENES_DIR)) == ["a", "b", "live"]


def test_the_scenes_event_drops_a_deleted_scene_at_once(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        client.delete("/api/scenes/b")
        latest = client.app.state.hub.latest("scenes")
    assert [scene.id for scene in latest] == ["live", "a"]


def test_restore_puts_it_back_with_its_place_and_hidden_flag(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        response = client.post("/api/trash/a/restore")
        assert response.status_code == 200
        assert response.json() == {"id": "a"}
        client.delete("/api/scenes/b")
        assert client.post("/api/trash/b/restore").json() == {"id": "b"}
        assert listed(client) == [
            ("live", True, False),
            ("a", False, False),
            ("b", False, True),
        ]
        assert scenes_of(client) == []
    assert meta(tmp_path, "b").hidden


def test_restore_under_a_taken_id_answers_the_new_one(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        make_scene(tmp_path, "a", SceneMeta("Neues A", False, 10.0))
        assert client.post("/api/trash/a/restore").json() == {"id": "a-2"}


def test_restore_and_purge_of_what_is_not_in_the_trash_are_404(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        for response in (
            client.post("/api/trash/a/restore"),
            client.delete("/api/trash/a"),
            client.delete("/api/trash/.weg-x"),
        ):
            assert response.status_code == 404
            assert response.json() == {"detail": NOT_IN_TRASH}
        # No route: the slash ends the id.
        assert client.post("/api/trash/..%2Fa/restore").status_code == 404
    assert (tmp_path / SCENES_DIR / "a").is_dir()


def test_purge_removes_the_scene_for_good(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        client.delete("/api/scenes/b")
        assert client.delete("/api/trash/a").status_code == 204
        assert scenes_of(client) == [("b", "B", 1, True)]
    assert os.listdir(tmp_path / SCENES_DIR / TRASH_DIR) == ["b"]


def test_empty_removes_the_scenes_confirmed(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        empty = {"method": "DELETE", "url": "/api/trash"}
        assert client.request(**empty, json={"ids": ["a"]}).json() == {
            "ids": []
        }
        client.delete("/api/scenes/a")
        client.delete("/api/scenes/b")
        response = client.request(**empty, json={"ids": ["a", "x"]})
        assert response.json() == {"ids": ["a"]}
        assert scenes_of(client) == [("b", "B", 1, True)]
        assert client.request(**empty).status_code == 422  # no ids
        client.request(**empty, json={"ids": ["b"]})
        assert client.get("/api/trash").json() == {
            "scenes": [],
            "size_bytes": 0,
        }
        assert [s[0] for s in listed(client)] == ["live"]


def test_the_service_start_finishes_a_purge_cut_short(tmp_path):
    leftover = tmp_path / SCENES_DIR / TRASH_DIR / ".weg-cut-short"
    leftover.mkdir(parents=True)
    (leftover / "000000.jpg").write_bytes(b"jpeg")
    with web(tmp_path):
        pass
    assert not leftover.exists()


def test_an_unreadable_scene_is_not_restored(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        folder = tmp_path / SCENES_DIR / TRASH_DIR / "a"
        (folder / SCENE_FILE).write_text("kaputt = [")
        response = client.post("/api/trash/a/restore")
        assert response.status_code == 500
        assert response.json() == {
            "detail": "Wiederherstellen fehlgeschlagen: eine Szenendatei ist"
            " nicht lesbar."
        }
        [scene] = client.get("/api/trash").json()["scenes"]
    assert (scene["id"], scene["readable"]) == ("a", False)


def test_the_trash_lists_sizes_newest_first_and_their_total(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        os.utime(tmp_path / SCENES_DIR / TRASH_DIR / "a", (1e9, 1e9))
        client.delete("/api/scenes/b")
        body = client.get("/api/trash").json()
    assert [s["id"] for s in body["scenes"]] == ["b", "a"]
    sizes = [s["size_bytes"] for s in body["scenes"]]
    assert all(size > 0 for size in sizes)
    assert body["size_bytes"] == sum(sizes)
    a = body["scenes"][1]
    assert a["deleted_at"].startswith("2001-09-09T01:46:40")
    assert (a["readable"], a["thumb_index"]) == (True, 2)
    assert a["first_wall"] == "2026-07-01T12:00:00+02:00"


def test_the_trash_list_reads_a_scene_again_only_when_it_changed(
    tmp_path, monkeypatch
):
    setup_scenes(tmp_path)
    described = []
    real = trash.describe
    monkeypatch.setattr(
        trash, "describe", lambda f: described.append(f.name) or real(f)
    )
    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        client.get("/api/trash")
        client.get("/api/trash")
        assert described == ["a"]
        folder = tmp_path / SCENES_DIR / TRASH_DIR / "a"
        (folder / SCENE_FILE).write_text(
            'title = "Umbenannt"\nlive = false\ninterval_s = 10.0\n'
        )
        assert scenes_of(client) == [("a", "Umbenannt", 3, False)]
    assert described == ["a", "a"]


def test_a_trashed_scene_shows_its_newest_frame(tmp_path):
    setup_scenes(tmp_path)
    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        response = client.get("/api/trash/a/frames/2/thumb?w=160&turn=90")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "no-cache"
        height, width = simplejpeg.decode_jpeg_header(response.content)[:2]
        assert 160 <= width < height  # turned upright
        for other in (
            "/api/trash/a/frames/1/thumb?w=160",
            "/api/trash/b/frames/0/thumb?w=160",
        ):
            assert client.get(other).status_code == 404


def test_a_failed_purge_says_why_in_german(tmp_path, monkeypatch):
    setup_scenes(tmp_path)

    def refuse(_path):
        raise OSError(errno.EROFS, "Read-only file system")

    with web(tmp_path) as client:
        client.delete("/api/scenes/a")
        monkeypatch.setattr(trash.shutil, "rmtree", refuse)
        response = client.delete("/api/trash/a")
    assert response.status_code == 500
    assert response.json() == {
        "detail": "Löschen fehlgeschlagen: die SD-Karte ist nur lesbar"
        " eingebunden."
    }
