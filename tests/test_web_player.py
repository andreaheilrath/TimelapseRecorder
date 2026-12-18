"""Player settings set from the phone: title card, overlay and service
ring (S6, O10, E6)."""

import json

import pytest
from web_helpers import web

from zeitmaschine.core.config import Config, DisplaySettings
from zeitmaschine.core.player_settings import PLAYER_FILE

OVERLAY = {
    "title": "never",
    "symbol": "on_press",
    "progress_bar": "on_press",
    "day": "on_press",
    "hours": "on_press",
    "minutes": "on_press",
}
DEFAULTS = {
    "preview_s": 3.0,
    "overlay": OVERLAY,
    "service_ring": True,
    "rotation": 0,
    "frame_rotation": 0,
}


def test_without_stored_settings_the_defaults_are_answered(tmp_path):
    with web(tmp_path) as client:
        response = client.get("/api/player")

    assert response.status_code == 200
    assert response.json() == DEFAULTS


def test_settings_are_stored_for_the_player(tmp_path):
    wanted = {
        "preview_s": 0.0,
        "overlay": OVERLAY | {"title": "always", "progress_bar": "never"},
        "service_ring": False,
        "rotation": 270,
        "frame_rotation": 90,
    }

    with web(tmp_path) as client:
        stored = client.put("/api/player", json=wanted).json()
        answered = client.get("/api/player").json()

    assert stored == answered == wanted
    file = json.loads((tmp_path / PLAYER_FILE).read_text(encoding="utf-8"))
    assert file == wanted


def test_o10_minutes_never_show_more_than_hours(tmp_path):
    overlay = OVERLAY | {"hours": "never", "minutes": "always"}

    with web(tmp_path) as client:
        stored = client.put(
            "/api/player", json=DEFAULTS | {"overlay": overlay}
        ).json()

    assert (stored["overlay"]["hours"], stored["overlay"]["minutes"]) == (
        "never",
        "never",
    )


def test_an_unknown_visibility_is_refused(tmp_path):
    overlay = OVERLAY | {"title": "sometimes"}

    with web(tmp_path) as client:
        response = client.put(
            "/api/player", json=DEFAULTS | {"overlay": overlay}
        )

    assert response.status_code == 422
    assert not (tmp_path / PLAYER_FILE).exists()


def test_s6_a_title_card_beyond_ten_seconds_is_refused_in_german(tmp_path):
    with web(tmp_path) as client:
        response = client.put("/api/player", json=DEFAULTS | {"preview_s": 11})

    assert response.status_code == 422
    (error,) = response.json()["detail"]
    assert error["loc"] == ["body", "preview_s"]
    assert error["msg"] == (
        "Die Titelkarte dauert 0 bis 10 Sekunden oder bis zum Tastendruck."
    )


def test_s6_a_title_card_held_until_a_press_is_stored_as_null(tmp_path):
    with web(tmp_path) as client:
        stored = client.put(
            "/api/player", json=DEFAULTS | {"preview_s": None}
        ).json()
        answered = client.get("/api/player").json()

    assert stored["preview_s"] is answered["preview_s"] is None
    file = json.loads((tmp_path / PLAYER_FILE).read_text(encoding="utf-8"))
    assert file["preview_s"] is None


def test_e6_the_service_ring_turned_off_is_stored_and_reset(tmp_path):
    with web(tmp_path) as client:
        stored = client.put(
            "/api/player", json=DEFAULTS | {"service_ring": False}
        ).json()
        answered = client.get("/api/player").json()
        reset = client.delete("/api/player").json()

    assert stored["service_ring"] is answered["service_ring"] is False
    assert reset["service_ring"] is True


def test_reset_goes_back_to_the_defaults(tmp_path):
    with web(tmp_path) as client:
        client.put("/api/player", json=DEFAULTS | {"preview_s": 1.0})
        response = client.delete("/api/player")
        answered = client.get("/api/player").json()

    assert response.json() == answered == DEFAULTS
    # Only how screen and camera are turned stays, as it was.
    file = json.loads((tmp_path / PLAYER_FILE).read_text(encoding="utf-8"))
    assert file == {"rotation": 0, "frame_rotation": 0}


def test_a_broken_file_answers_the_defaults(tmp_path):
    (tmp_path / PLAYER_FILE).write_text("{", encoding="utf-8")

    with web(tmp_path) as client:
        response = client.get("/api/player")

    assert response.json() == DEFAULTS


def test_rotations_default_to_config_toml(tmp_path):
    display = DisplaySettings(rotation=90, frame_rotation=180)

    with web(tmp_path, config=Config(tmp_path, display=display)) as client:
        answered = client.get("/api/player").json()

    assert (answered["rotation"], answered["frame_rotation"]) == (90, 180)


@pytest.mark.parametrize("value", [45, "90", None])
def test_a_bad_rotation_is_refused_in_german(tmp_path, value):
    with web(tmp_path) as client:
        response = client.put(
            "/api/player", json=DEFAULTS | {"frame_rotation": value}
        )

    assert response.status_code == 422
    (error,) = response.json()["detail"]
    assert error["loc"] == ["body", "frame_rotation"]
    assert error["msg"] == "Gedreht wird um 0, 90, 180 oder 270 Grad."
    assert not (tmp_path / PLAYER_FILE).exists()


def test_reset_keeps_how_screen_and_camera_are_turned(tmp_path):
    turned = {"rotation": 180, "frame_rotation": 270}

    with web(tmp_path) as client:
        client.put(
            "/api/player", json=DEFAULTS | turned | {"service_ring": False}
        )
        reset = client.delete("/api/player").json()
        answered = client.get("/api/player").json()

    assert reset == answered == DEFAULTS | turned
