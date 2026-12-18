"""Camera page: preview request and picture (step 5.7, decision 13)."""

import errno
import json
import os
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from web_helpers import web

from zeitmaschine.core.scenes.format import (
    PREVIEW_FILE,
    PREVIEW_REQUEST_FILE,
    STATUS_FILE,
)

NOW = 1_800_000_000.0
JPEG = b"\xff\xd8 a preview \xff\xd9"


def write(path, content, age_s):
    """A file written age_s before NOW."""
    path.write_bytes(content)
    os.utime(path, (NOW - age_s, NOW - age_s))


def write_status(data_dir, status, age_s=1.0):
    """recorder-status.json as the recorder writes it."""
    write(data_dir / STATUS_FILE, json.dumps(status).encode(), age_s)


def request_preview(data_dir):
    """The answer to one preview request."""
    with web(data_dir, clock=lambda: NOW) as client:
        response = client.post("/api/camera/preview")
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("before", [None, 1000.0], ids=["absent", "old"])
def test_preview_request_touches_the_request_file(tmp_path, before):
    request_file = tmp_path / PREVIEW_REQUEST_FILE
    if before is not None:
        request_file.touch()
        os.utime(request_file, (before, before))

    request_preview(tmp_path)

    # The recorder compares the mtime with the system clock, not NOW.
    assert abs(request_file.stat().st_mtime - time.time()) < 5


def test_preview_request_writes_nothing_but_the_request_file(tmp_path):
    write_status(tmp_path, {"state": "recording", "preview_active": True})
    write(tmp_path / PREVIEW_FILE, JPEG, 1.0)

    def files():
        return {
            str(path.relative_to(tmp_path)): (
                path.read_bytes(),
                path.stat().st_mtime_ns,
            )
            for path in tmp_path.rglob("*")
            if path.is_file()
        }

    with web(tmp_path, clock=lambda: NOW) as client:
        before = files()
        client.post("/api/camera/preview")
        client.get("/api/camera/preview.jpg")
        after = files()

    changed = {
        name
        for name in before.keys() | after.keys()
        if before.get(name) != after.get(name)
    }
    assert changed == {PREVIEW_REQUEST_FILE}


@pytest.mark.parametrize(
    "age_s, expected",
    [
        (2.0, {"available": True, "age_s": 2.0}),
        (7.0, {"available": True, "age_s": 7.0}),
        (None, {"available": False, "age_s": None}),
    ],
    ids=["fresh", "stale", "absent"],
)
def test_preview_reports_the_pictures_age_from_the_machine_clock(
    tmp_path, age_s, expected
):
    if age_s is not None:
        write(tmp_path / PREVIEW_FILE, JPEG, age_s)

    preview = request_preview(tmp_path)

    assert {key: preview[key] for key in expected} == expected


@pytest.mark.parametrize(
    "status, status_age_s, expected",
    [
        (
            {"state": "recording", "preview_active": True, "preview_index": 3},
            1.0,
            ("recording", True, True, 3),
        ),
        (
            {"state": "camera_error", "preview_active": False},
            1.0,
            ("camera_error", True, False, None),
        ),
        # The recorder died without saying so: its last words are stale.
        (
            {"state": "recording", "preview_active": True, "preview_index": 3},
            181.0,
            ("recording", False, True, 3),
        ),
        (None, None, (None, False, False, None)),
    ],
    ids=["previewing", "camera_error", "recorder_hangs", "no_status"],
)
def test_preview_tells_whether_the_recorder_makes_pictures(
    tmp_path, status, status_age_s, expected
):
    if status is not None:
        write_status(tmp_path, status, status_age_s)

    preview = request_preview(tmp_path)

    keys = ("recorder_state", "reporting", "preview_active", "preview_index")
    assert tuple(preview[key] for key in keys) == expected


def test_preview_picture_is_served_uncached(tmp_path):
    write(tmp_path / PREVIEW_FILE, JPEG, 1.0)

    with web(tmp_path) as client:
        response = client.get("/api/camera/preview.jpg")

    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"


def test_preview_picture_before_the_first_is_404(tmp_path):
    with web(tmp_path) as client:
        response = client.get("/api/camera/preview.jpg")

    assert response.status_code == 404


def test_decision_13_the_web_service_never_opens_the_camera(
    tmp_path, monkeypatch
):
    opened = []
    monkeypatch.setattr(cv2, "VideoCapture", lambda *a: opened.append(a))
    write(tmp_path / PREVIEW_FILE, JPEG, 1.0)

    with web(tmp_path) as client:
        client.post("/api/camera/preview")
        client.get("/api/camera/preview.jpg")

    assert not opened


def test_failed_preview_request_is_a_german_500(tmp_path, monkeypatch):
    def full(*_, **__):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "touch", full)

    with web(tmp_path) as client:
        response = client.post("/api/camera/preview")

    assert response.status_code == 500
    assert "kein Platz mehr" in response.json()["detail"]


def test_preview_request_without_the_data_folder_says_so(tmp_path):
    with web(tmp_path) as client:
        # Gone after start, as when the SD card is no longer mounted.
        for path in tmp_path.iterdir():
            path.unlink()
        tmp_path.rmdir()
        response = client.post("/api/camera/preview")

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Vorschau nicht möglich: der Datenordner fehlt."
        " Ist die SD-Karte eingebunden?"
    )


def test_preview_picture_is_turned_as_the_player_turns_frames(tmp_path):
    ok, encoded = cv2.imencode(".jpg", np.zeros((90, 160, 3), np.uint8))
    assert ok
    write(tmp_path / PREVIEW_FILE, encoded.tobytes(), 1.0)

    with web(tmp_path) as client:
        plain = client.get("/api/camera/preview.jpg?turn=0")
        turned = client.get("/api/camera/preview.jpg?turn=270")

    assert plain.content == encoded.tobytes()
    assert turned.status_code == 200
    assert turned.headers["cache-control"] == "no-store"
    assert cv2.imdecode(
        np.frombuffer(turned.content, np.uint8), cv2.IMREAD_COLOR
    ).shape[:2] == (160, 90)


def test_an_unreadable_preview_picture_turned_is_404(tmp_path):
    write(tmp_path / PREVIEW_FILE, JPEG, 1.0)

    with web(tmp_path) as client:
        response = client.get("/api/camera/preview.jpg?turn=90")

    assert response.status_code == 404
    assert response.json() == {"detail": "Das Kamerabild ist nicht lesbar."}
