"""The buttons on the Pi: the kernel's gpio-keys devices through evdev.

A source has poll(now) for the raw events since the last call, and two
flags that stay set once raised: desktop_requested (Esc, E7; the player
clears it when it refuses the request) and quit_requested (the window was
closed). initially_down() names the
buttons already held at start, which the gate ignores until released (E4).
close() releases the device once the player has closed.

No pygame here: the watcher reads the buttons without a window.
"""

import dataclasses
import logging
import queue
import re
import select
import threading
import time
from collections.abc import Iterable, Mapping
from types import ModuleType
from typing import Any

from zeitmaschine.core.events import Button, RawEvent

logger = logging.getLogger(__name__)

# How often the reader looks for lost gpio-keys devices.
RESCAN_S = 2.0
# The reader checks for close() this often while no button is pressed.
_SELECT_S = 0.2
_JOIN_TIMEOUT_S = 5.0
# The gpio-keys driver sets phys to "gpio-keys/input0"; the name comes
# from the device tree, so either may say it.
_GPIO_KEYS = re.compile(r"gpio[-_]keys", re.IGNORECASE)
# An event older than this by the wall clock means the wall clock was
# stepped between the kernel's stamp and the read.
_MAX_AGE_S = 1.0


def evdev_codes(key_names: Mapping[Button, str]) -> dict[int, Button]:
    """The evdev key codes of the [keys] names: "a" is KEY_A, "left" KEY_LEFT.

    Raises ValueError for a name without such a key.
    """
    ecodes = _evdev().ecodes
    codes = {}
    for button, name in key_names.items():
        code = getattr(ecodes, "KEY_" + name.upper().replace(" ", ""), None)
        if code is None:
            raise ValueError(
                f"keys.{button.name.lower()}: {name!r} has no evdev key"
            )
        codes[code] = button
    return codes


def find_gpio_keys(grab_warned: set[str]) -> list[Any]:
    """The gpio-keys devices with keys, grabbed; maybe none.

    Grabbed, nothing else sees their keys: neither the desktop nor SDL.
    Every such device is taken, also one that only sends Esc or the old
    reboot key, so those never reach the keyboard path (E7). A device that
    cannot be opened, inspected or grabbed is left out; a failed grab is
    warned about once per path, recorded in grab_warned.
    """
    evdev = _evdev()
    found = []
    for path in evdev.list_devices():
        # Not only OSError: a name that is not UTF-8 raises
        # UnicodeDecodeError, and one odd device must not cost the others.
        try:
            device = evdev.InputDevice(path)
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.debug("cannot open %s: %s", path, error)
            continue
        try:
            wanted = (
                _GPIO_KEYS.search(f"{device.name} {device.phys}")
                and evdev.ecodes.EV_KEY in device.capabilities()
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.debug("cannot inspect %s: %s", path, error)
            wanted = False
        if wanted:
            try:
                device.grab()
                found.append(device)
                continue
            except OSError as error:
                # Ungrabbed, its Esc reaches SDL (E7); the re-scans every
                # RESCAN_S would repeat the warning.
                if path not in grab_warned:
                    grab_warned.add(path)
                    logger.warning("cannot grab %s: %s", path, error)
        device.close()
    return found


class EvdevSource:  # pylint: disable=too-many-instance-attributes
    """Buttons from grabbed gpio-keys devices, read in a thread.

    poll() only drains what the reader queued, so the render loop never
    waits for a device. Only mapped keys pass, so Esc and the old reboot
    key from these devices do nothing; desktop_requested stays False (E7).
    When a device fails (unplugged, OSError), the reader logs it once,
    releases the buttons held then, so none stays down, and looks for the
    devices every RESCAN_S until they are back. Any other error is handled
    the same way, with its traceback: the reader never dies, since without
    it the devices go ungrabbed and their Esc reaches SDL (E7). An error
    that repeats until the devices are back is logged in full only once.
    grab_warned holds the paths whose failed grab was warned about.
    """

    def __init__(
        self,
        keys: Mapping[int, Button],
        devices: list[Any],
        grab_warned: set[str],
    ) -> None:
        self._keys = dict(keys)
        self._grab_warned = grab_warned
        self._ev_key = _evdev().ecodes.EV_KEY
        self.desktop_requested = False
        self.quit_requested = False
        self._initially_down = self._mapped(devices)
        self._events: queue.SimpleQueue[RawEvent] = queue.SimpleQueue()
        # Reader thread only. Held at start too: a loss releases those as
        # well, else the gate would ignore their next press (E4).
        self._held = set(self._initially_down)
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._read, args=(devices,), name="gpio-keys", daemon=True
        )
        self._thread.start()

    def initially_down(self) -> set[Button]:
        """The mapped buttons held when the source was made."""
        return set(self._initially_down)

    def poll(self, now: float) -> list[RawEvent]:
        """The events the reader queued, none later than now.

        An event read after the refresh began would be stamped after its
        now; it counts for this refresh.
        """
        events = []
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return events
            events.append(dataclasses.replace(event, t=min(event.t, now)))

    def close(self) -> None:
        """Stop the reader; it ungrabs and closes the devices."""
        self._stop.set()
        self._thread.join(_JOIN_TIMEOUT_S)

    def _mapped(self, devices: Iterable[Any]) -> set[Button]:
        down = set()
        for device in devices:
            try:
                codes = device.active_keys()
            except OSError:
                continue  # the reader finds it lost
            down.update(self._keys[c] for c in codes if c in self._keys)
        return down

    def _read(self, devices: list[Any]) -> None:
        failing = None  # the last error, until the devices are back
        try:
            while not self._stop.is_set():
                try:
                    if devices:
                        self._read_ready(devices)
                    elif not self._stop.wait(RESCAN_S):
                        devices = find_gpio_keys(self._grab_warned)
                        if devices:
                            logger.info("gpio-keys device back")
                            failing = None
                # pylint: disable-next=broad-exception-caught
                except Exception as error:
                    devices = self._lose(devices)
                    # Each re-scan may fail alike; journald gets it once.
                    if (type(error), str(error)) == failing:
                        logger.debug("gpio-keys still failing: %s", error)
                    elif isinstance(error, OSError):
                        logger.warning(
                            "gpio-keys device lost (%s), looking for it"
                            " every %g s",
                            error,
                            RESCAN_S,
                        )
                    else:
                        logger.exception(
                            "gpio-keys reader failed, looking for the"
                            " devices every %g s",
                            RESCAN_S,
                        )
                    failing = (type(error), str(error))
        finally:
            _release(devices)

    def _read_ready(self, devices: list[Any]) -> None:
        try:
            ready, _, _ = select.select(devices, [], [], _SELECT_S)
            for device in ready:
                for event in device.read():
                    self._handle(event)
        except BlockingIOError:
            pass  # woken without an event

    def _lose(self, devices: list[Any]) -> list[Any]:
        """Release the held buttons, so none stays down, and the devices."""
        t = time.monotonic()
        for button in self._held:
            self._events.put(RawEvent(button, False, False, t))
        self._held.clear()
        _release(devices)
        return []

    def _handle(self, event: Any) -> None:
        if event.type != self._ev_key or event.code not in self._keys:
            return
        button = self._keys[event.code]
        # value 1 press, 0 release, 2 the kernel's key repeat (E2).
        if event.value == 1:
            self._held.add(button)
        elif event.value == 0:
            self._held.discard(button)
        t = _monotonic(event.timestamp(), time.time(), time.monotonic())
        self._events.put(
            RawEvent(button, event.value != 0, event.value == 2, t)
        )


def _monotonic(stamp: float, wall: float, mono: float) -> float:
    """A kernel stamp (CLOCK_REALTIME) on the monotonic clock.

    wall and mono are both clocks read now. python-evdev cannot switch the
    device to CLOCK_MONOTONIC, so the event's age by the wall clock is
    taken off mono. The Pi has no RTC and NTP steps its wall clock; an age
    outside 0.._MAX_AGE_S means a step fell between stamp and read, and
    the read time is used.
    """
    age = wall - stamp
    return mono - age if 0.0 <= age <= _MAX_AGE_S else mono


def _release(devices: Iterable[Any]) -> None:
    for device in devices:
        try:
            device.ungrab()
        except OSError:
            pass  # gone already; closing frees the grab anyway
        device.close()


def _evdev() -> ModuleType:
    # Linux only, from Debian's python3-evdev: never imported on the Mac.
    import evdev  # pylint: disable=import-outside-toplevel,import-error

    return evdev
