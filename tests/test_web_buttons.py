"""The buttons' pins from config.txt for the guide page (step 5.7c)."""

import logging

import pytest

from zeitmaschine.web.buttons import button_pins, read_buttons

BLOCK = """\
[all]
dtoverlay=gpio-key,gpio=2,keycode=30,label=a
dtoverlay=gpio-key,gpio=3,keycode=31,label=s
dtoverlay=gpio-key,gpio=4,keycode=32,label=d
dtoverlay=gpio-key,gpio=17,keycode=16,label=q
dtoverlay=gpio-key,gpio={next_gpio},keycode=18,label=e
"""

DEFAULT_GPIOS = [2, 3, 4, 17, 18]
ALL_FOUND = [True] * 5
NONE_FOUND = [False] * 5


def _pins(config_txt):
    """(gpios, in_config) in machine order."""
    pins = button_pins(config_txt)
    return [pin.gpio for pin in pins], [pin.in_config for pin in pins]


@pytest.mark.parametrize(
    "config_txt, gpios, found",
    [
        pytest.param(
            BLOCK.format(next_gpio=18), DEFAULT_GPIOS, ALL_FOUND, id="active"
        ),
        pytest.param(
            BLOCK.format(next_gpio=27),
            [2, 3, 4, 17, 27],
            ALL_FOUND,
            id="next-27",
        ),
        pytest.param("", DEFAULT_GPIOS, NONE_FOUND, id="empty"),
        pytest.param(
            "\n".join(
                "#" + line for line in BLOCK.format(next_gpio=27).splitlines()
            ),
            DEFAULT_GPIOS,
            NONE_FOUND,
            id="all-commented",
        ),
        pytest.param(
            # zm disables a stray line by commenting it out; the block counts.
            "#zm: dtoverlay=gpio-key,gpio=22,keycode=30\n"
            "  # dtoverlay=gpio-key,gpio=23,keycode=31\n"
            + BLOCK.format(next_gpio=18),
            DEFAULT_GPIOS,
            ALL_FOUND,
            id="commented-before-block",
        ),
        pytest.param(
            # Four of five lines: the missing one falls back by itself.
            "\n".join(BLOCK.format(next_gpio=27).splitlines()[:-1]),
            DEFAULT_GPIOS,
            [True, True, True, True, False],
            id="partial",
        ),
        pytest.param(
            "dtoverlay=gpio-key,gpio=17,keycode=16\n"
            "dtoverlay=gpio-key,keycode=18,gpio=27,label=e,gpio_pull=up\n"
            "dtoverlay = gpio-key , gpio = 5 , keycode = 30 # comment\n",
            [5, 3, 4, 17, 27],
            [True, False, False, True, True],
            id="extra-parameters-and-spaces",
        ),
        pytest.param(
            "dtoverlay=vc4-kms-v3d\n"
            "dtoverlay=gpio-shutdown,gpio_pin=3\n"
            "dtparam=gpio=5,keycode=30\n"
            "dtoverlay=gpio-keys,gpio=5,keycode=30\n"
            "dtoverlay=gpio-key,gpio=6,keycode=116,label=power\n"
            "dtoverlay=gpio-key,keycode=31\n"
            "dtoverlay=gpio-key,gpio=x,keycode=32\n",
            DEFAULT_GPIOS,
            NONE_FOUND,
            id="other-overlays-unknown-keycodes-incomplete",
        ),
        pytest.param(
            "dtoverlay=gpio-key,gpio=0x1b,keycode=0x12\n",
            [2, 3, 4, 17, 27],
            [False, False, False, False, True],
            id="hex",
        ),
        pytest.param(
            "dtoverlay=gpio-key,gpio=2_7,keycode=18\n",
            DEFAULT_GPIOS,
            NONE_FOUND,
            id="underscore-in-number",
        ),
        pytest.param(
            # Arabic-Indic digits 2 and 7: int() would read 27.
            "dtoverlay=gpio-key,gpio=\u0662\u0667,keycode=18\n",
            DEFAULT_GPIOS,
            NONE_FOUND,
            id="non-ascii-digits",
        ),
        pytest.param(
            "dtoverlay=gpio-key,gpio=22,keycode=30\n"
            "dtoverlay=gpio-key,gpio=23,keycode=30\n",
            [22, 3, 4, 17, 18],
            [True, False, False, False, False],
            id="same-key-twice-first-counts",
        ),
    ],
)
def test_5_7c_button_pins_from_config_txt(config_txt, gpios, found):
    assert _pins(config_txt) == (gpios, found)


def test_5_7c_buttons_carry_symbol_name_and_keycode():
    pins = button_pins(BLOCK.format(next_gpio=18))

    assert [(p.button, p.symbol, p.name, p.keycode) for p in pins] == [
        ("back", "◀◀", "Zurück", 30),
        ("play", "▶/❚❚", "Play/Pause", 31),
        ("forward", "▶▶", "Vor", 32),
        ("prev", "|◀", "Vorherige", 16),
        ("next", "▶|", "Nächste", 18),
    ]


def test_5_7c_missing_config_txt_gives_the_defaults(tmp_path):
    pins, state = read_buttons(tmp_path / "config.txt")

    assert [(p.gpio, p.in_config) for p in pins] == [
        (gpio, False) for gpio in DEFAULT_GPIOS
    ]
    assert state == "missing"


def test_5_7c_unreadable_config_txt_gives_the_defaults(tmp_path, caplog):
    # A directory stands in for a file that cannot be read; unlike chmod
    # 000 it stays unreadable when the tests run as root.
    with caplog.at_level(logging.WARNING, logger="zeitmaschine.web.buttons"):
        pins, state = read_buttons(tmp_path)

    assert [p.in_config for p in pins] == NONE_FOUND
    assert state == "unreadable"
    assert "cannot read button pins" in caplog.text


def test_5_7c_config_txt_is_read_from_the_given_path(tmp_path):
    path = tmp_path / "config.txt"
    path.write_text(BLOCK.format(next_gpio=27), encoding="utf-8")

    pins, state = read_buttons(path)

    assert [(p.gpio, p.in_config) for p in pins][-1] == (27, True)
    assert state == "read"
