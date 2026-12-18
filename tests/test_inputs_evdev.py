"""gpio-keys buttons through evdev (step 4.1): E2, E4, E7, device loss.

A fake evdev module stands in for python-evdev, after its documented API:
list_devices(), InputDevice (name, phys, path, fileno, capabilities, grab,
ungrab, close, active_keys, read) and ecodes. read() raises
BlockingIOError without events and OSError once the device is gone.
"""

import errno
import logging
import os
import sys
import threading
import time
import types
from collections import deque
from dataclasses import dataclass

import pygame
import pytest

from zeitmaschine.core.config import CONFIG_FILE, Config, load_config
from zeitmaschine.core.events import Button, RawEvent
from zeitmaschine.inputs import evdev_source
from zeitmaschine.inputs.evdev_source import (
    EvdevSource,
    evdev_codes,
    find_gpio_keys,
)
from zeitmaschine.inputs.keyboard import (
    ButtonsAndKeyboard,
    KeyboardSource,
    play_source,
)

EV_SYN, EV_KEY = 0, 1
KEY_ESC, KEY_A, KEY_X, KEY_RESTART = 1, 30, 45, 408
# The README overlay: a, s, d, q, e, Esc and the reboot key.
OVERLAY_KEYS = (30, 31, 32, 16, 18, KEY_ESC, KEY_RESTART)
ECODES = {
    "EV_SYN": EV_SYN,
    "EV_KEY": EV_KEY,
    "KEY_ESC": KEY_ESC,
    "KEY_A": KEY_A,
    "KEY_S": 31,
    "KEY_D": 32,
    "KEY_Q": 16,
    "KEY_E": 18,
    "KEY_X": KEY_X,
    "KEY_SPACE": 57,
    "KEY_LEFT": 105,
    "KEY_RIGHTSHIFT": 54,
    "KEY_RESTART": KEY_RESTART,
}
DEFAULT_CODES = {
    30: Button.BACK,
    31: Button.PLAY,
    32: Button.FORWARD,
    16: Button.PREV,
    18: Button.NEXT,
}


@dataclass(frozen=True)
class FakeEvent:
    """An InputEvent; stamp is its CLOCK_REALTIME time."""

    type: int
    code: int
    value: int
    stamp: float

    def timestamp(self):
        """As python-evdev: seconds since the epoch."""
        return self.stamp


def key(code, value, stamp=None):
    """An EV_KEY event, stamped now by the wall clock unless given."""
    return FakeEvent(
        EV_KEY, code, value, time.time() if stamp is None else stamp
    )


class FakeDevice:  # pylint: disable=too-many-instance-attributes
    """An input device with scripted events; a pipe wakes select()."""

    def __init__(self, path, name, phys, keys=OVERLAY_KEYS, active=()):
        self.path, self.name, self.phys = path, name, phys
        self.keys, self.active = keys, active
        self.grabbed = self.closed = False
        self.error = self.open_error = self.grab_error = None
        self._events = deque()
        self._wake_r, self._wake_w = os.pipe()

    def fileno(self):
        """The pipe's read end, for select()."""
        return self._wake_r

    def capabilities(self):
        """Keys only, when it has any."""
        return {EV_KEY: list(self.keys)} if self.keys else {}

    def grab(self):
        """Takes it exclusively, unless grab_error is set."""
        if self.grab_error is not None:
            raise self.grab_error
        self.grabbed, self.closed = True, False

    def ungrab(self):
        """Releases it."""
        self.grabbed = False

    def close(self):
        """Closed; opening it again reuses this object."""
        self.closed = True

    def active_keys(self):
        """The keys held now."""
        return list(self.active)

    def read(self):
        """The events sent since the last read."""
        os.read(self._wake_r, 4096)
        if self.error is not None:
            raise self.error
        if not self._events:
            raise BlockingIOError(errno.EAGAIN, "no events")
        events = []
        while self._events:
            events.append(self._events.popleft())
        return iter(events)

    def send(self, *events):
        """The kernel reports events."""
        self._events.extend(events)
        os.write(self._wake_w, b"x")

    def unplug(self):
        """From now on read fails as for a vanished device."""
        self.error = OSError(errno.ENODEV, "No such device")
        os.write(self._wake_w, b"x")

    def free(self):
        """Closes the pipe."""
        os.close(self._wake_r)
        os.close(self._wake_w)


class FakeEvdev:
    """The evdev module: devices by path, those plugged in listed."""

    def __init__(self):
        self.devices = {}
        self.plugged = []
        self.scans = 0
        self.scan_error = None
        self.module = types.ModuleType("evdev")
        self.module.list_devices = self.list_devices
        self.module.InputDevice = self.open
        self.module.ecodes = types.SimpleNamespace(**ECODES)

    def add(self, name="gpio-keys", phys="gpio-keys/input0", **kwargs):
        """Plugs in a new device."""
        path = f"/dev/input/event{len(self.devices)}"
        self.devices[path] = FakeDevice(path, name, phys, **kwargs)
        self.plugged.append(path)
        return self.devices[path]

    def list_devices(self):
        """The plugged-in paths; raises scan_error if set."""
        self.scans += 1
        if self.scan_error is not None:
            raise self.scan_error
        return list(self.plugged)

    def open(self, path):
        """InputDevice(path)."""
        if path not in self.plugged:
            raise OSError(errno.ENOENT, "No such file or directory")
        device = self.devices[path]
        if device.open_error is not None:
            raise device.open_error
        device.closed = False
        return device


@pytest.fixture(name="evdev")
def fixture_evdev(monkeypatch):
    """A fake evdev module in sys.modules; frees its pipes afterwards."""
    fake = FakeEvdev()
    monkeypatch.setitem(sys.modules, "evdev", fake.module)
    yield fake
    for device in fake.devices.values():
        device.free()


@pytest.fixture(name="make_source")
def fixture_make_source(evdev):  # pylint: disable=unused-argument
    """Makes sources on the default keys; closes them, no reader left."""
    sources = []

    def make(keys=None):
        warned = set()
        source = EvdevSource(
            keys or DEFAULT_CODES, find_gpio_keys(warned), warned
        )
        sources.append(source)
        return source

    yield make
    for source in sources:
        source.close()
    assert not [t for t in threading.enumerate() if t.name == "gpio-keys"]


def wait_for(condition, timeout=2.0):
    """Waits until condition() is true."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.002)


def collect(source, count, now=float("inf")):
    """The first count events the source delivers."""
    events = []
    wait_for(lambda: len(events.extend(source.poll(now)) or events) >= count)
    return events


@pytest.mark.usefixtures("evdev")
def test_key_map_comes_from_the_config_key_names(tmp_path):
    (tmp_path / CONFIG_FILE).write_text(
        '[keys]\nplay = "space"\nprev = "left"\nnext = "right shift"\n',
        encoding="utf-8",
    )

    defaults = evdev_codes(Config(tmp_path).key_names)
    configured = evdev_codes(load_config(tmp_path).key_names)

    assert defaults == DEFAULT_CODES
    assert configured == {
        30: Button.BACK,
        57: Button.PLAY,
        32: Button.FORWARD,
        105: Button.PREV,
        54: Button.NEXT,
    }


@pytest.mark.usefixtures("evdev")
def test_key_name_without_an_evdev_key_is_refused():
    with pytest.raises(ValueError, match="keys.play: 'return' has no evdev"):
        evdev_codes({Button.PLAY: "return"})


def test_discovery_grabs_every_gpio_keys_device_with_keys(evdev):
    buttons = evdev.add(name="gpio-keys", phys="")
    by_phys = evdev.add(name="button@16", phys="gpio-keys/input0")
    # E7: one that only sends Esc is taken too, so Esc never reaches SDL.
    esc_only = evdev.add(name="gpio_keys", keys=(KEY_ESC,))
    keyboard = evdev.add(name="USB Keyboard", phys="usb-0000:01:00.0/input0")
    no_keys = evdev.add(name="gpio-keys", keys=())

    found = find_gpio_keys(set())

    assert found == [buttons, by_phys, esc_only]
    assert all(d.grabbed for d in found)
    assert not (keyboard.grabbed or no_keys.grabbed)
    assert keyboard.closed and no_keys.closed


def test_a_device_that_cannot_be_opened_or_inspected_is_skipped(evdev):
    evdev.add().open_error = UnicodeDecodeError(
        "utf-8", b"\xff", 0, 1, "invalid start byte"
    )
    uninspectable = evdev.add()
    uninspectable.capabilities = lambda: 1 / 0
    buttons = evdev.add()

    assert find_gpio_keys(set()) == [buttons]
    assert uninspectable.closed and not uninspectable.grabbed


def test_e7_a_gpio_keys_device_that_cannot_be_grabbed_is_warned_once(
    evdev, caplog
):
    busy = evdev.add()
    busy.grab_error = OSError(errno.EBUSY, "Device or resource busy")

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.inputs.evdev_source"
    ):
        warned = set()
        find_gpio_keys(warned)
        find_gpio_keys(warned)

    assert [r.message for r in caplog.records] == [
        f"cannot grab {busy.path}: {busy.grab_error}"
    ]


def test_e2_values_1_0_2_are_press_release_and_repeat(evdev, make_source):
    device = evdev.add()
    source = make_source()

    device.send(key(KEY_A, 1), key(KEY_A, 2), key(KEY_A, 0))

    events = collect(source, 3)
    assert [(e.button, e.pressed, e.repeat) for e in events] == [
        (Button.BACK, True, False),
        (Button.BACK, True, True),
        (Button.BACK, False, False),
    ]


def test_unmapped_keys_and_other_event_types_give_no_event(evdev, make_source):
    device = evdev.add()
    source = make_source()

    device.send(
        key(KEY_X, 1),
        FakeEvent(EV_SYN, 0, 0, time.time()),
        key(KEY_A, 1),
    )

    events = collect(source, 1)
    time.sleep(0.05)
    assert [e.button for e in events + source.poll(float("inf"))] == [
        Button.BACK
    ]


def test_e7_esc_from_gpio_keys_never_requests_the_desktop(evdev, make_source):
    device = evdev.add()
    source = make_source()

    device.send(
        key(KEY_ESC, 1),
        key(KEY_ESC, 0),
        key(KEY_RESTART, 1),
        key(KEY_RESTART, 0),
        key(KEY_A, 1),
    )

    events = collect(source, 1)
    time.sleep(0.05)
    assert [e.button for e in events + source.poll(float("inf"))] == [
        Button.BACK
    ]
    assert not source.desktop_requested


def test_e4_initially_down_names_the_mapped_buttons_held_at_start(
    evdev, make_source
):
    evdev.add(active=(KEY_A, KEY_ESC))
    evdev.add(active=(18, KEY_X))

    assert make_source().initially_down() == {Button.BACK, Button.NEXT}


@pytest.mark.parametrize(
    ("age", "converted"),
    [
        pytest.param(0.05, True, id="age-taken-off-monotonic"),
        pytest.param(-3600.0, False, id="wall-clock-stepped-back"),
        pytest.param(3600.0, False, id="wall-clock-stepped-ahead"),
    ],
)
def test_kernel_times_are_converted_to_the_monotonic_clock(
    evdev, make_source, age, converted
):
    device = evdev.add()
    source = make_source()
    stamp = time.time() - age

    before = time.monotonic()
    device.send(key(KEY_A, 1, stamp))
    event = collect(source, 1)[0]
    after = time.monotonic()

    if converted:
        offset = time.monotonic() - time.time()
        assert event.t == pytest.approx(stamp + offset, abs=0.005)
    else:  # the read time
        assert before <= event.t <= after


def test_events_are_never_later_than_the_refresh_that_polls_them(
    evdev, make_source
):
    device = evdev.add()
    source = make_source()

    device.send(key(KEY_A, 1))

    assert collect(source, 1, now=12.5) == [
        RawEvent(Button.BACK, True, False, 12.5)
    ]


def test_device_loss_releases_held_buttons_logs_once_and_regrabs(
    evdev, make_source, monkeypatch, caplog
):
    monkeypatch.setattr(evdev_source, "RESCAN_S", 0.01)
    device = evdev.add()
    source = make_source()
    device.send(key(KEY_A, 1), key(32, 1), key(32, 0))
    collect(source, 3)

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.inputs.evdev_source"
    ):
        device.unplug()
        evdev.plugged.clear()
        released = collect(source, 1)
        scans = evdev.scans
        wait_for(lambda: evdev.scans >= scans + 3)
    assert [(e.button, e.pressed) for e in released] == [(Button.BACK, False)]
    assert not device.grabbed
    assert [r.message for r in caplog.records] == [
        f"gpio-keys device lost ({device.error}), looking for it every 0.01 s"
    ]

    device.error = None
    evdev.plugged.append(device.path)
    wait_for(lambda: device.grabbed)
    device.send(key(KEY_A, 1))

    assert [(e.button, e.pressed) for e in collect(source, 1)] == [
        (Button.BACK, True)
    ]


def test_e7_reader_survives_any_error_releases_and_regrabs(
    evdev, make_source, monkeypatch, caplog
):
    monkeypatch.setattr(evdev_source, "RESCAN_S", 0.01)
    device = evdev.add()
    source = make_source()
    device.send(key(KEY_A, 1))
    collect(source, 1)
    odd = ValueError("odd event")

    with caplog.at_level(
        logging.INFO, logger="zeitmaschine.inputs.evdev_source"
    ):
        # The read fails, then the re-scans fail alike: one traceback.
        device.error = evdev.scan_error = odd
        device.send()
        released = collect(source, 1)
        scans = evdev.scans
        wait_for(lambda: evdev.scans >= scans + 3)
        evdev.scan_error = device.error = None
        wait_for(lambda: device.grabbed)
        # Back again, the same error is new and logged in full.
        device.error = odd
        device.send()
        wait_for(lambda: len(caplog.records) == 4)
        device.error = None
    device.send(key(32, 1))

    assert [(e.button, e.pressed) for e in released] == [(Button.BACK, False)]
    assert [
        (r.levelname, r.exc_info and r.exc_info[0]) for r in caplog.records
    ] == [
        ("ERROR", ValueError),
        ("INFO", None),
        ("ERROR", ValueError),
        ("INFO", None),
    ]
    assert [(e.button, e.pressed) for e in collect(source, 1)] == [
        (Button.FORWARD, True)
    ]


def test_e4_device_loss_also_releases_buttons_held_at_start(
    evdev, make_source, monkeypatch
):
    monkeypatch.setattr(evdev_source, "RESCAN_S", 0.01)
    device = evdev.add(active=(KEY_A,))
    source = make_source()

    device.unplug()

    assert [(e.button, e.pressed) for e in collect(source, 1)] == [
        (Button.BACK, False)
    ]


def test_close_stops_the_reader_and_ungrabs_the_devices(evdev, make_source):
    device = evdev.add()
    source = make_source()

    source.close()

    assert not device.grabbed and device.closed
    assert not [t for t in threading.enumerate() if t.name == "gpio-keys"]


@pytest.mark.parametrize(
    ("platform", "warnings"),
    [
        # No fake evdev module here: importing evdev would fail.
        pytest.param("darwin", 0, id="mac-never-imports-evdev"),
        pytest.param("linux", 1, id="linux-without-gpio-keys"),
    ],
)
def test_without_gpio_keys_play_reads_the_keyboard_alone(
    monkeypatch, caplog, tmp_path, platform, warnings
):
    monkeypatch.setattr(sys, "platform", platform)
    if platform == "linux":
        monkeypatch.setitem(sys.modules, "evdev", FakeEvdev().module)

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.inputs.keyboard"
    ):
        source = play_source(Config(tmp_path))

    assert isinstance(source, KeyboardSource)
    assert len(caplog.records) == warnings


@pytest.mark.parametrize(
    ("access", "hint"),
    [
        # Each /dev/input/event* node and whether it is readable and writable.
        pytest.param({"/dev/input/event0": False}, True, id="not-in-group"),
        pytest.param({"/dev/input/event0": True}, False, id="no-gpio-keys"),
        pytest.param({}, False, id="no-input-nodes"),
    ],
)
def test_without_gpio_keys_the_warning_names_a_missing_group_input(
    monkeypatch, caplog, tmp_path, access, hint
):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "evdev", FakeEvdev().module)
    monkeypatch.setattr(
        "zeitmaschine.inputs.keyboard.glob.glob", lambda pattern: list(access)
    )
    monkeypatch.setattr(
        "zeitmaschine.inputs.keyboard.os.access",
        lambda path, mode: access[path],
    )

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.inputs.keyboard"
    ):
        play_source(Config(tmp_path))

    assert ("group input" in caplog.records[0].message) == hint


def test_on_linux_without_python3_evdev_play_reads_the_keyboard_alone(
    monkeypatch, caplog, tmp_path
):
    monkeypatch.setattr(sys, "platform", "linux")
    # None in sys.modules makes the import raise ModuleNotFoundError.
    monkeypatch.setitem(sys.modules, "evdev", None)

    with caplog.at_level(
        logging.WARNING, logger="zeitmaschine.inputs.keyboard"
    ):
        source = play_source(Config(tmp_path))

    assert isinstance(source, KeyboardSource)
    [record] = caplog.records
    assert record.levelname == "ERROR"
    assert "python3-evdev" in record.message
    assert "--system-site-packages" in record.message


def test_e7_play_with_gpio_keys_reads_buttons_there_and_esc_on_the_keyboard(
    evdev, monkeypatch, tmp_path
):
    monkeypatch.setattr(sys, "platform", "linux")
    device = evdev.add()
    pygame.display.init()
    window = pygame.Window("test", size=(10, 10))
    pygame.event.get()
    source = play_source(Config(tmp_path))
    try:
        device.send(key(KEY_ESC, 1), key(KEY_A, 1))
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d))

        events = collect(source, 2)
        assert not source.desktop_requested
        pygame.event.post(
            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
        )
        source.poll(float("inf"))
    finally:
        source.close()
        window.destroy()
        pygame.quit()

    assert isinstance(source, ButtonsAndKeyboard)
    assert {(e.button, e.pressed) for e in events} == {
        (Button.BACK, True),
        (Button.FORWARD, True),
    }
    assert source.desktop_requested
    assert not device.grabbed
    source.desktop_requested = False  # the player refused it (update)
    assert not source.desktop_requested
