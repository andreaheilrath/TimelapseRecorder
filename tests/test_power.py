"""The Pi firmware's under-voltage and throttling flags (E6, System page)."""

import subprocess

import pytest

from zeitmaschine.pi import power
from zeitmaschine.pi.power import Throttled, parse_throttled, read_throttled

FLAGS = [
    "under_voltage",
    "freq_capped",
    "throttled",
    "soft_temp_limit",
]


@pytest.mark.parametrize(
    "bit, name",
    list(enumerate(FLAGS))
    + [(16 + n, f"{flag}_occurred") for n, flag in enumerate(FLAGS)],
)
def test_each_bit_sets_its_own_flag(bit, name):
    flags = Throttled.of(1 << bit)

    assert {key for key, on in vars(flags).items() if on} == {name}


def test_the_test_pi_reads_under_voltage_and_throttled_now_and_since_boot():
    assert Throttled.of(0x50005) == Throttled(
        under_voltage=True,
        throttled=True,
        under_voltage_occurred=True,
        throttled_occurred=True,
    )


def test_unknown_bits_are_ignored():
    assert Throttled.of(0xFFF0_FFF0) == Throttled()


@pytest.mark.parametrize(
    "text, bits",
    [
        ("throttled=0x50005\n", 0x50005),
        ("throttled=0x0", 0),
        ("throttled=0xE0000", 0xE0000),
        ("  throttled = 0x50000  ", 0x50000),
    ],
)
def test_vcgencmd_answers_parse(text, bits):
    assert parse_throttled(text) == bits


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "throttled=",
        "throttled=50005",
        "throttled=0xZZ",
        "throttled=-0x5",
        "temp=48.3'C",
        'error=1 error_msg="Command not registered"',
        "VCHI initialization failed",
    ],
)
def test_garbage_is_none(text):
    assert parse_throttled(text) is None


def test_read_throttled_asks_vcgencmd(monkeypatch):
    asked = []

    def run(command, **_):
        asked.append(command)
        return subprocess.CompletedProcess(command, 0, "throttled=0x50005\n")

    monkeypatch.setattr(power.subprocess, "run", run)

    assert read_throttled() == 0x50005
    assert asked == [["vcgencmd", "get_throttled"]]


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("vcgencmd"),
        subprocess.CalledProcessError(255, "vcgencmd"),
        subprocess.TimeoutExpired("vcgencmd", 5),
    ],
    ids=["missing", "failing", "hanging"],
)
def test_read_throttled_is_none_off_a_pi(monkeypatch, error):
    def run(*_, **__):
        raise error

    monkeypatch.setattr(power.subprocess, "run", run)

    assert read_throttled() is None
