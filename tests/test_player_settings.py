"""player.json: title card and overlay of the player (S6, O10), service
ring (E6) and how screen and camera picture are turned."""

import json

import pytest

from zeitmaschine.core.player_settings import (
    PLAYER_FILE,
    OverlaySettings,
    PlayerSettings,
    Visibility,
    default_settings,
    read_settings,
    reset_settings,
    settings_from_mapping,
    write_settings,
)


def test_settings_survive_writing_and_reading(tmp_path):
    settings = PlayerSettings(
        preview_s=1.5,
        overlay=OverlaySettings(
            title=Visibility.ALWAYS, progress_bar=Visibility.NEVER
        ),
    )
    write_settings(tmp_path, settings)

    assert read_settings(tmp_path, PlayerSettings()) == settings


def test_e6_the_service_ring_is_on_by_default():
    assert PlayerSettings().service_ring
    assert default_settings().service_ring


def test_e6_a_service_ring_turned_off_survives_writing_and_reading(tmp_path):
    write_settings(tmp_path, PlayerSettings(service_ring=False))

    assert not read_settings(tmp_path, PlayerSettings()).service_ring


def test_e6_a_file_from_before_the_service_ring_keeps_it_on(tmp_path):
    (tmp_path / PLAYER_FILE).write_text('{"preview_s": 2}', encoding="utf-8")

    assert read_settings(tmp_path, PlayerSettings()).service_ring


def test_s6_a_title_card_held_until_a_press_survives_too(tmp_path):
    write_settings(tmp_path, PlayerSettings(preview_s=None))

    assert read_settings(tmp_path, PlayerSettings()).preview_s is None


def test_without_the_file_the_default_holds(tmp_path):
    default = default_settings(progress_bar=False, vorschau_dauer=5.0)

    assert read_settings(tmp_path, default) is default
    assert default.overlay.progress_bar is Visibility.NEVER
    assert default.preview_s == 5.0
    assert default_settings().overlay.progress_bar is Visibility.ON_PRESS


def test_the_default_title_card_stays_within_what_the_phone_sets():
    assert default_settings(vorschau_dauer=30.0).preview_s == 10.0
    assert default_settings(vorschau_dauer=-1.0).preview_s == 0.0


def test_a_missing_key_keeps_the_default(tmp_path):
    (tmp_path / PLAYER_FILE).write_text(
        '{"overlay": {"day": "always"}}', encoding="utf-8"
    )
    default = default_settings(progress_bar=False, vorschau_dauer=4.0)

    settings = read_settings(tmp_path, default)

    assert settings.overlay.day is Visibility.ALWAYS
    assert settings.overlay.progress_bar is Visibility.NEVER
    assert settings.preview_s == 4.0


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("{", "player.json"),
        ("[]", "expected a JSON object"),
        ('{"colour": "red"}', "colour: unknown key"),
        ('{"preview_s": 11}', "preview_s: expected 0 to 10"),
        ('{"preview_s": true}', "preview_s: expected"),
        ('{"overlay": []}', "overlay: expected an object"),
        ('{"overlay": {"colour": "red"}}', "overlay.colour: unknown key"),
        ('{"overlay": {"day": "sometimes"}}', "overlay.day: expected one of"),
        ('{"service_ring": 1}', "service_ring: expected true or false"),
    ],
)
def test_a_bad_file_raises_naming_the_problem(tmp_path, text, names):
    (tmp_path / PLAYER_FILE).write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match=names):
        read_settings(tmp_path, PlayerSettings())


@pytest.mark.parametrize(
    ("hours", "minutes", "shown"),
    [
        (Visibility.NEVER, Visibility.ALWAYS, Visibility.NEVER),
        (Visibility.ON_PRESS, Visibility.ALWAYS, Visibility.ON_PRESS),
        (Visibility.ALWAYS, Visibility.ON_PRESS, Visibility.ON_PRESS),
    ],
)
def test_o10_minutes_never_show_more_than_hours(hours, minutes, shown):
    assert OverlaySettings(hours=hours, minutes=minutes).minutes is shown


def test_a_reset_without_rotations_removes_the_file(tmp_path):
    (tmp_path / PLAYER_FILE).write_text('{"preview_s": 0}', encoding="utf-8")
    reset_settings(tmp_path)
    reset_settings(tmp_path)  # gone already: no error

    assert not (tmp_path / PLAYER_FILE).exists()


def test_a_reset_keeps_how_screen_and_camera_are_turned(tmp_path):
    write_settings(
        tmp_path,
        PlayerSettings(preview_s=0.0, rotation=90, frame_rotation=180),
    )
    reset_settings(tmp_path)

    table = json.loads((tmp_path / PLAYER_FILE).read_text(encoding="utf-8"))
    assert table == {"rotation": 90, "frame_rotation": 180}
    default = PlayerSettings(rotation=270)
    assert read_settings(tmp_path, default) == PlayerSettings(
        rotation=90, frame_rotation=180
    )


def test_a_reset_drops_a_bad_rotation(tmp_path):
    (tmp_path / PLAYER_FILE).write_text(
        '{"rotation": 45, "frame_rotation": 90}', encoding="utf-8"
    )
    reset_settings(tmp_path)

    table = json.loads((tmp_path / PLAYER_FILE).read_text(encoding="utf-8"))
    assert table == {"frame_rotation": 90}


def test_a_reset_removes_an_unreadable_file(tmp_path):
    (tmp_path / PLAYER_FILE).write_text("{", encoding="utf-8")
    reset_settings(tmp_path)

    assert not (tmp_path / PLAYER_FILE).exists()


def test_rotations_default_to_config_toml_and_are_stored(tmp_path):
    default = default_settings(rotation=180, frame_rotation=90)
    assert read_settings(tmp_path, default).rotation == 180

    write_settings(tmp_path, PlayerSettings(rotation=270))

    stored = read_settings(tmp_path, default)
    assert (stored.rotation, stored.frame_rotation) == (270, 0)


@pytest.mark.parametrize("value", [45, -90, 360, True, "90", None])
def test_a_bad_rotation_is_refused(value):
    with pytest.raises(ValueError, match="frame_rotation: expected one of"):
        settings_from_mapping({"frame_rotation": value}, PlayerSettings())
