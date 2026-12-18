"""Recording controls: start, stop and retime the live scene (step 5.5).

Pause, resume and the ending step (step 5.7d-1): L10, L11.
"""

import errno
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from web_helpers import web

from zeitmaschine.core.scenes.format import (
    FRAMES_FILE,
    SCENE_FILE,
    SCENES_DIR,
    FrameEntry,
    SceneError,
    SceneMeta,
    append_frame,
    create_frames_file,
    read_scene_meta,
    write_scene_meta,
)

NO_RECORDING = "Es läuft keine Aufnahme."
MESSAGES = {
    "title": "Der Titel muss 1 bis 80 Zeichen lang sein.",
    "description": "Die Beschreibung darf höchstens 300 Zeichen lang sein.",
    "interval_s": "Das Intervall muss zwischen 1 s und 24 h liegen.",
}
START = datetime(2026, 7, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))


def make_scene(
    data_dir, slug, *, live, interval_s=30.0, started_h=None, **meta_keys
):
    """A scene titled after its slug; meta_keys go into its SceneMeta.

    With started_h it has one frame, taken that many hours after START,
    so the scene list shows it even when it is not live.
    """
    scene_dir = data_dir / SCENES_DIR / slug
    scene_dir.mkdir(parents=True)
    write_scene_meta(
        scene_dir, SceneMeta(slug.title(), live, interval_s, **meta_keys)
    )
    create_frames_file(scene_dir)
    if started_h is not None:
        (scene_dir / "000000.jpg").write_bytes(b"jpeg")
        wall = START + timedelta(hours=started_h)
        append_frame(
            scene_dir, FrameEntry(0, "000000.jpg", 0.0, wall, True, False)
        )


def meta(data_dir, slug):
    """The scene's scene.toml as it is on disk now."""
    return read_scene_meta(data_dir / SCENES_DIR / slug / SCENE_FILE)


def scene_ids(data_dir):
    """The scene folders, sorted."""
    folder = data_dir / SCENES_DIR
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_start_records_a_new_live_scene_with_the_trimmed_title(tmp_path):
    with web(tmp_path) as client:
        response = client.post(
            "/api/recording", json={"title": "  Garten  ", "interval_s": 10}
        )
        recorder = client.get("/api/status").json()["recorder"]

    assert response.status_code == 200
    scene_id = response.json()["id"]
    assert meta(tmp_path, scene_id) == SceneMeta("Garten", True, 10.0)
    assert recorder["live_scene_id"] == scene_id
    assert recorder["live_scene_title"] == "Garten"


def test_l1_start_ends_the_running_scene(tmp_path):
    make_scene(tmp_path, "alt", live=True)

    with web(tmp_path) as client:
        response = client.post(
            "/api/recording", json={"title": "Neu", "interval_s": 60}
        )
        recorder = client.get("/api/status").json()["recorder"]

    assert not meta(tmp_path, "alt").live
    assert meta(tmp_path, response.json()["id"]).live
    assert recorder["live_scene_title"] == "Neu"


def test_stop_ends_the_live_scene(tmp_path):
    make_scene(tmp_path, "garten", live=True)

    with web(tmp_path) as client:
        response = client.post("/api/recording/stop")
        recorder = client.get("/api/status").json()["recorder"]

    assert response.json() == {"id": "garten"}
    assert not meta(tmp_path, "garten").live
    assert recorder["live_scene_id"] is None


def test_retime_changes_the_live_scenes_interval(tmp_path):
    make_scene(tmp_path, "garten", live=True, interval_s=30.0)

    with web(tmp_path) as client:
        response = client.patch("/api/recording", json={"interval_s": 300})
        recorder = client.get("/api/status").json()["recorder"]

    assert response.json() == {"id": "garten"}
    assert meta(tmp_path, "garten").interval_s == 300.0
    assert recorder["interval_s"] == 300.0


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("POST", "/api/recording/stop", None),
        ("POST", "/api/recording/stop", {"title": "Neu", "hidden": True}),
        ("POST", "/api/recording/pause", None),
        ("POST", "/api/recording/resume", None),
        ("PATCH", "/api/recording", {"interval_s": 60}),
    ],
)
def test_stop_pause_resume_and_retime_without_live_scene_are_409(
    tmp_path, method, path, body
):
    make_scene(tmp_path, "gestoppt", live=False)

    with web(tmp_path) as client:
        response = client.request(method, path, json=body)

    assert response.status_code == 409
    assert response.json() == {"detail": NO_RECORDING}
    assert meta(tmp_path, "gestoppt") == SceneMeta("Gestoppt", False, 30.0)


@pytest.mark.parametrize(
    "writer, error, method, path, body, reason",
    [
        (
            "new_scene",
            OSError(errno.ENOSPC, "No space left on device"),
            "POST",
            "/api/recording",
            {"title": "Neu", "interval_s": 30},
            "kein Platz mehr auf der SD-Karte.",
        ),
        (
            "stop_live",
            OSError(errno.EROFS, "Read-only file system"),
            "POST",
            "/api/recording/stop",
            None,
            "die SD-Karte ist nur lesbar eingebunden.",
        ),
        (
            "stop_live",
            OSError(errno.ENOENT, "No such file or directory"),
            "POST",
            "/api/recording/stop",
            None,
            "die Szene ist nicht mehr da.",
        ),
        (
            "new_scene",
            OSError(errno.EACCES, "Permission denied"),
            "POST",
            "/api/recording",
            {"title": "Neu", "interval_s": 30},
            "keine Schreibrechte.",
        ),
        (
            "new_scene",
            OSError(errno.EPERM, "Operation not permitted"),
            "POST",
            "/api/recording",
            {"title": "Neu", "interval_s": 30},
            "keine Schreibrechte.",
        ),
        (
            "pause_live",
            OSError(errno.ENOSPC, "No space left on device"),
            "POST",
            "/api/recording/pause",
            None,
            "kein Platz mehr auf der SD-Karte.",
        ),
        (
            "retime_live",
            SceneError("scene.toml: bad"),
            "PATCH",
            "/api/recording",
            {"interval_s": 60},
            "eine Szenendatei ist nicht lesbar.",
        ),
        (
            "retime_live",
            OSError(errno.EIO, "Input/output error"),
            "PATCH",
            "/api/recording",
            {"interval_s": 60},
            "Ein-/Ausgabefehler. Ist die SD-Karte in Ordnung?",
        ),
    ],
)
def test_a_failed_write_is_explained_in_german(
    tmp_path, monkeypatch, writer, error, method, path, body, reason
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(f"zeitmaschine.web.recording.{writer}", fail)
    make_scene(tmp_path, "garten", live=True)

    with web(tmp_path) as client:
        response = client.request(method, path, json=body)

    assert response.status_code == 500
    assert response.json() == {"detail": f"Speichern fehlgeschlagen: {reason}"}


def start_body(title='"a"', interval="30"):
    """A raw start request body, so it can hold what JSON cannot."""
    return f'{{"title": {title}, "interval_s": {interval}}}'


@pytest.mark.parametrize(
    "method, body, field",
    [
        ("POST", start_body(title='""'), "title"),
        ("POST", start_body(title='" \\n "'), "title"),
        ("POST", start_body(title=json.dumps("x" * 81)), "title"),
        ("POST", start_body(interval="0"), "interval_s"),
        ("POST", start_body(interval="0.5"), "interval_s"),
        ("POST", start_body(interval="86401"), "interval_s"),
        ("POST", start_body(interval="NaN"), "interval_s"),
        ("POST", start_body(interval="1e400"), "interval_s"),
        ("POST", start_body(interval="1" + "0" * 400), "interval_s"),
        ("POST", start_body(interval='"zehn"'), "interval_s"),
        ("PATCH", '{"interval_s": 0}', "interval_s"),
        ("PATCH", '{"interval_s": 86401}', "interval_s"),
    ],
)
def test_invalid_input_is_refused_at_its_field_in_german(
    tmp_path, method, body, field
):
    make_scene(tmp_path, "garten", live=True)

    with web(tmp_path) as client:
        response = client.request(
            method,
            "/api/recording",
            content=body,
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert (error["loc"], error["msg"]) == (["body", field], MESSAGES[field])
    assert scene_ids(tmp_path) == ["garten"]
    assert meta(tmp_path, "garten") == SceneMeta("Garten", True, 30.0)


# --- Pause, resume and the ending step (L10, L11) -----------------------------


def toml_state(data_dir, slug):
    """Inode and mtime of a scene.toml: an atomic write changes both."""
    stat = (data_dir / SCENES_DIR / slug / SCENE_FILE).stat()
    return stat.st_ino, stat.st_mtime_ns


@pytest.mark.parametrize(
    "path, paused_before, paused_after",
    [
        ("/api/recording/pause", False, True),
        ("/api/recording/pause", True, True),
        ("/api/recording/resume", True, False),
        ("/api/recording/resume", False, False),
    ],
)
def test_l10_pause_and_resume_set_the_live_scenes_pause(
    tmp_path, path, paused_before, paused_after
):
    make_scene(tmp_path, "garten", live=True, paused=paused_before)
    before = toml_state(tmp_path, "garten")

    with web(tmp_path) as client:
        response = client.post(path)
        recorder = client.get("/api/status").json()["recorder"]

    assert response.status_code == 200
    assert response.json() == {"id": "garten"}
    assert meta(tmp_path, "garten") == SceneMeta(
        "Garten", True, 30.0, paused=paused_after
    )
    # Asking for the state the scene has is a no-op: nothing is written.
    assert (toml_state(tmp_path, "garten") == before) is (
        paused_before == paused_after
    )
    assert recorder["paused"] is paused_after


def test_l10_the_interval_can_be_changed_while_paused(tmp_path):
    make_scene(tmp_path, "garten", live=True, paused=True)

    with web(tmp_path) as client:
        response = client.patch("/api/recording", json={"interval_s": 300})

    assert response.json() == {"id": "garten"}
    assert meta(tmp_path, "garten") == SceneMeta(
        "Garten", True, 300.0, paused=True
    )


def make_collection(data_dir):
    """A paused live scene and a, b (hidden), c; c has order 1."""
    make_scene(
        data_dir,
        "garten",
        live=True,
        started_h=3,
        description="Alt",
        paused=True,
    )
    make_scene(data_dir, "a", live=False, started_h=0)
    make_scene(data_dir, "b", live=False, started_h=1, hidden=True)
    make_scene(data_dir, "c", live=False, started_h=2, order=1)


@pytest.mark.parametrize(
    "body, changed",
    [
        (None, {}),
        ({}, {}),
        (
            {"title": "  Neu  ", "description": "  Am Teich ", "hidden": True},
            {"title": "Neu", "description": "Am Teich", "hidden": True},
        ),
        ({"description": "  "}, {"description": None}),
        ({"description": None, "hidden": False}, {"description": None}),
    ],
)
def test_l11_stop_applies_the_fields_and_puts_the_scene_first(
    tmp_path, body, changed
):
    make_collection(tmp_path)

    with web(tmp_path) as client:
        before = [s["id"] for s in client.get("/api/scenes").json()]
        response = client.post("/api/recording/stop", json=body)
        after = [s["id"] for s in client.get("/api/scenes").json()]
        recorder = client.get("/api/status").json()["recorder"]

    assert before == ["garten", "c", "a", "b"]
    assert response.json() == {"id": "garten"}
    expected = SceneMeta("Garten", False, 30.0, description="Alt", order=1)
    assert meta(tmp_path, "garten") == replace(expected, **changed)
    assert after == ["garten", "c", "a", "b"]
    assert [meta(tmp_path, slug).order for slug in after] == [1, 2, 3, 4]
    assert (recorder["live_scene_id"], recorder["paused"]) == (None, False)


@pytest.mark.parametrize(
    "body, field",
    [
        ({"title": ""}, "title"),
        ({"title": "   "}, "title"),
        ({"title": "x" * 81}, "title"),
        ({"title": None}, "title"),
        ({"description": "x" * 301}, "description"),
        ({"title": "Neu", "description": "x" * 301}, "description"),
    ],
)
def test_l11_stop_with_an_invalid_field_is_refused_and_changes_nothing(
    tmp_path, body, field
):
    make_collection(tmp_path)
    before = {slug: toml_state(tmp_path, slug) for slug in "abc"}
    before["garten"] = toml_state(tmp_path, "garten")

    with web(tmp_path) as client:
        response = client.post("/api/recording/stop", json=body)

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert (error["loc"], error["msg"]) == (["body", field], MESSAGES[field])
    assert {slug: toml_state(tmp_path, slug) for slug in before} == before


@pytest.mark.parametrize(
    "body",
    [{"hidden": None}, {"hidden": "ja"}, ["Neu"], "Neu"],
    ids=["hidden null", "hidden text", "list", "string"],
)
def test_l11_stop_with_a_malformed_body_is_422(tmp_path, body):
    make_scene(tmp_path, "garten", live=True)

    with web(tmp_path) as client:
        response = client.post("/api/recording/stop", json=body)

    assert response.status_code == 422
    assert meta(tmp_path, "garten").live


@pytest.mark.parametrize(
    "scene, status, detail",
    [
        ("garten", 200, None),
        ("teich", 409, "Diese Aufnahme läuft nicht mehr."),
        (None, 200, None),
    ],
    ids=["match", "mismatch", "absent"],
)
def test_stop_ends_only_the_scene_it_names(tmp_path, scene, status, detail):
    make_collection(tmp_path)
    before = {slug: toml_state(tmp_path, slug) for slug in "abc"}
    before["garten"] = toml_state(tmp_path, "garten")
    body = {"title": "Neu"} | ({} if scene is None else {"scene": scene})

    with web(tmp_path) as client:
        response = client.post("/api/recording/stop", json=body)

    assert response.status_code == status
    if detail is None:
        assert response.json() == {"id": "garten"}
        assert meta(tmp_path, "garten").title == "Neu"
        assert not meta(tmp_path, "garten").live
    else:
        assert response.json() == {"detail": detail}
        state = {slug: toml_state(tmp_path, slug) for slug in before}
        assert state == before


def make_two_live(data_dir):
    """L1: alt and neu both flagged live; neu, frames newer, records."""
    make_scene(data_dir, "alt", live=True, started_h=1)
    make_scene(data_dir, "neu", live=True, started_h=2, paused=True)
    for mtime, slug in [(1_000_000, "alt"), (2_000_000, "neu")]:
        os.utime(data_dir / SCENES_DIR / slug / FRAMES_FILE, (mtime, mtime))


def test_l1_stop_naming_the_flagged_scene_that_does_not_record_is_409(
    tmp_path,
):
    make_two_live(tmp_path)
    before = {slug: toml_state(tmp_path, slug) for slug in ("alt", "neu")}

    with web(tmp_path) as client:
        response = client.post(
            "/api/recording/stop", json={"scene": "alt", "title": "Neu"}
        )

    assert response.status_code == 409
    assert response.json() == {"detail": "Diese Aufnahme läuft nicht mehr."}
    state = {slug: toml_state(tmp_path, slug) for slug in before}
    assert state == before


def test_l1_stop_naming_the_recording_scene_ends_both(tmp_path):
    make_two_live(tmp_path)

    with web(tmp_path) as client:
        response = client.post(
            "/api/recording/stop", json={"scene": "neu", "title": "Ende"}
        )

    assert response.status_code == 200
    assert response.json() == {"id": "neu"}
    assert meta(tmp_path, "neu").title == "Ende"
    assert meta(tmp_path, "alt").title == "Alt"
    for slug in ("alt", "neu"):
        assert not meta(tmp_path, slug).live
        assert not meta(tmp_path, slug).paused


@pytest.mark.parametrize(
    "description, stored",
    [("  Am Teich  ", "Am Teich"), ("", None), (None, None)],
)
def test_start_stores_the_trimmed_description(tmp_path, description, stored):
    with web(tmp_path) as client:
        response = client.post(
            "/api/recording",
            json={
                "title": "Garten",
                "interval_s": 10,
                "description": description,
            },
        )

    assert meta(tmp_path, response.json()["id"]) == SceneMeta(
        "Garten", True, 10.0, description=stored
    )


def test_start_refuses_a_description_over_300_characters(tmp_path):
    with web(tmp_path) as client:
        response = client.post(
            "/api/recording",
            json={
                "title": "Garten",
                "interval_s": 10,
                "description": "x" * 301,
            },
        )

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert (error["loc"], error["msg"]) == (
        ["body", "description"],
        MESSAGES["description"],
    )
    assert scene_ids(tmp_path) == []


def test_l10_l11_start_while_paused_gives_an_unpaused_scene_and_places_the_old(
    tmp_path,
):
    make_collection(tmp_path)

    with web(tmp_path) as client:
        response = client.post(
            "/api/recording", json={"title": "Neu", "interval_s": 120}
        )
        listed = [s["id"] for s in client.get("/api/scenes").json()]
        recorder = client.get("/api/status").json()["recorder"]

    new = response.json()["id"]
    assert meta(tmp_path, new) == SceneMeta("Neu", True, 120.0)
    assert meta(tmp_path, "garten") == SceneMeta(
        "Garten", False, 30.0, description="Alt", order=1
    )
    assert listed == [new, "garten", "c", "a", "b"]
    assert (recorder["live_scene_id"], recorder["paused"]) == (new, False)
