"""Spec section 10: parameter defaults, overrides and validation."""

import pytest

from zeitmaschine.core.params import Params

SPEC_DEFAULTS = [
    ("grund_fps", 30),
    ("tempo", 3),
    ("spul_start", 2.0),
    ("spul_max_szene_s", 8.0),
    ("rampe", 1.5),
    ("min_fahrt", 0.4),
    ("ausrollen", 0.15),
    ("ende_halten", 2.0),
    ("ruecklauf", 3.0),
    ("anfahren", 0.5),
    ("vorschau_dauer", 3.0),
    ("overlay_nachlauf", 2.0),
    ("inaktiv_timeout", 60.0),
    ("klemm_timeout", 20.0),
    ("service_halten", 5.0),
    ("live_frisch_intervalle", 3.0),
]


@pytest.mark.parametrize(("name", "expected"), SPEC_DEFAULTS)
def test_defaults_match_spec_table(name, expected):
    assert getattr(Params(), name) == expected


def test_overrides_apply_and_keep_other_defaults():
    params = Params.from_mapping({"rampe": 2.5, "grund_fps": 25})

    assert params.rampe == 2.5
    assert params.grund_fps == 25
    assert params.min_fahrt == Params().min_fahrt


def test_int_override_for_float_field_becomes_float():
    params = Params.from_mapping({"ende_halten": 4})

    assert params.ende_halten == 4.0
    assert isinstance(params.ende_halten, float)


@pytest.mark.parametrize(
    ("mapping", "key"),
    [
        ({"spul_tempo": 3.0}, "spul_tempo"),
        ({"GRUND_FPS": 30}, "GRUND_FPS"),
        ({"grund_fps": 29.97}, "grund_fps"),
        ({"grund_fps": 0}, "grund_fps"),
        ({"grund_fps": True}, "grund_fps"),
        ({"rampe": True}, "rampe"),
        ({"rampe": "1.5"}, "rampe"),
        ({"rampe": None}, "rampe"),
        ({"rampe": 0}, "rampe"),
        ({"min_fahrt": -0.4}, "min_fahrt"),
        ({"klemm_timeout": float("nan")}, "klemm_timeout"),
        ({"klemm_timeout": float("inf")}, "klemm_timeout"),
    ],
)
def test_invalid_override_raises_value_error_naming_key(mapping, key):
    with pytest.raises(ValueError, match=key):
        Params.from_mapping(mapping)


@pytest.mark.parametrize(
    ("frame_count", "expected"),
    [
        # 100 frames take 1.1 s at 1x: 8 s would mean slower than spul_start.
        (100, 2.0),
        # 14400 frames take 160 s at 1x: 20x plays them in 8 s.
        (14400, 20.0),
    ],
)
def test_spul_max_plays_whole_scene_in_8_s_at_least_spul_start(
    frame_count, expected
):
    assert Params().spul_max(frame_count) == pytest.approx(expected)
