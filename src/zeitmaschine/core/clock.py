"""Whether the system clock is confirmed in this boot (L9).

Once network time, the phone or the battery clock (a DS3231, which the
Pi may have or not) confirmed the clock, it stays good until the next
reboot, even when NTPSynchronized drops hours after the last sync without
network. A marker file with the boot id holds the confirmation for that
long (docs/data-format.md).

The kernel itself sets the system clock from the battery clock at boot
and the battery clock from network time; only the phone's time is written
to it here.
"""

import errno
import fcntl
import json
import os
import struct
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from zeitmaschine.core.scenes.format import write_atomic

BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
CLOCK_MARKER_FILE = "clock-confirmed.json"
MARKER_SOURCES = ("ntp", "phone", "rtc")
TIMEDATECTL_TIMEOUT_S = 2.0
# 2026-01-01 UTC: before this code existed, so a clock earlier is wrong. A
# DS3231 that lost its battery starts again in 2000.
CLOCK_FLOOR_S = 1_767_225_600
RTC_EPOCH_PATH = Path("/sys/class/rtc/rtc0/since_epoch")
RTC_DEVICE = Path("/dev/rtc0")
# The battery clock counts whole seconds, and the kernel sets the system
# clock to the middle of one.
RTC_TOLERANCE_S = 2.0
# linux/rtc.h: _IOW('p', 0x0a, struct rtc_time), nine ints.
_RTC_SET_TIME = 0x4024700A
_RTC_TIME = struct.Struct("9i")


def boot_id(path: Path = BOOT_ID_PATH) -> str | None:
    """The id of this boot; None where there is none (macOS)."""
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class ClockMarker:
    """clock-confirmed.json: who confirmed the clock in which boot, when."""

    boot_id: str
    source: str
    wall: datetime


def read_marker(data_dir: Path) -> ClockMarker | None:
    """The marker; None if missing, unreadable or not a marker."""
    try:
        content = json.loads(
            (data_dir / CLOCK_MARKER_FILE).read_text(encoding="utf-8")
        )
        marker = ClockMarker(
            content["boot_id"],
            content["source"],
            datetime.fromisoformat(content["wall"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not (
        isinstance(marker.boot_id, str)
        and marker.boot_id
        and marker.source in MARKER_SOURCES
        and marker.wall.utcoffset() is not None
    ):
        return None
    return marker


def write_marker(
    data_dir: Path, boot: str, source: str, wall: datetime
) -> None:
    """Replace the marker atomically; raises OSError, or ValueError for
    what read_marker would refuse."""
    if not boot or source not in MARKER_SOURCES or wall.utcoffset() is None:
        raise ValueError(f"bad marker: {boot!r}, {source!r}, {wall!r}")
    content = {"boot_id": boot, "source": source, "wall": wall.isoformat()}
    write_atomic(
        data_dir / CLOCK_MARKER_FILE, json.dumps(content, indent=2) + "\n"
    )


def clock_confirmed(  # pylint: disable=too-many-arguments
    data_dir: Path,
    boot: str | None,
    *,
    failed: Callable[[OSError], object],
    platform: str = sys.platform,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    wall_now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    read_battery: Callable[[], float | None] | None = None,
    by_battery: bool = True,
) -> bool:
    """Whether the system clock is confirmed in this boot (L9).

    A marker of this boot confirms it without asking systemd. Else on
    Linux systemd's exact NTPSynchronized=yes counts; a missing
    timedatectl, a hang or any other output does not. Without it the
    battery clock counts, if its time is plausible and the system clock
    agrees with it. A yes with a known boot id writes the marker; if that
    fails, the clock is confirmed all the same and failed gets the error.
    macOS has no timedatectl, but a battery clock and network time of its
    own: its clock counts as confirmed.

    Without by_battery, only network time and the phone count: the phone
    may still correct a clock that the battery clock confirmed.
    """
    if boot is not None:
        marker = read_marker(data_dir)
        if (
            marker is not None
            and marker.boot_id == boot
            and (by_battery or marker.source != "rtc")
        ):
            return True
    if platform == "darwin":
        return True
    if _network_time(run):
        source = "ntp"
    elif by_battery and _battery_agrees(
        (read_battery or read_rtc)(), wall_now()
    ):
        source = "rtc"
    else:
        return False
    if boot is not None:
        try:
            write_marker(data_dir, boot, source, wall_now())
        except OSError as error:
            failed(error)
    return True


def _network_time(
    run: Callable[..., subprocess.CompletedProcess[str]],
) -> bool:
    """Whether systemd says that network time holds the clock now."""
    try:
        result = run(
            ["timedatectl", "show", "-p", "NTPSynchronized"],
            capture_output=True,
            text=True,
            timeout=TIMEDATECTL_TIMEOUT_S,
            check=False,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return (
        result.returncode == 0
        and result.stdout.strip() == "NTPSynchronized=yes"
    )


def _battery_agrees(rtc_s: float | None, wall: datetime) -> bool:
    return (
        rtc_s is not None
        and rtc_s >= CLOCK_FLOOR_S
        and abs(wall.timestamp() - rtc_s) <= RTC_TOLERANCE_S
    )


def read_rtc(path: Path = RTC_EPOCH_PATH) -> float | None:
    """The battery clock's time, UTC in whole seconds; None where there
    is none or it has no valid time."""
    try:
        return float(int(path.read_text(encoding="ascii")))
    except (OSError, ValueError):
        return None


def set_rtc(unix_s: float, device: Path = RTC_DEVICE) -> bool:
    """Set the battery clock to unix_s, in UTC as the kernel reads it.

    False where there is none. Raises OSError, EACCES without zm's udev
    rule and EPERM without CAP_SYS_TIME.
    """
    try:
        handle = os.open(device, os.O_RDONLY | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    try:
        fcntl.ioctl(handle, _RTC_SET_TIME, _rtc_time(unix_s))
    finally:
        os.close(handle)
    return True


def _rtc_time(unix_s: float) -> bytes:
    """struct rtc_time: months from 0, years from 1900; the kernel ignores
    the last three (weekday, day of the year, summer time)."""
    utc = datetime.fromtimestamp(unix_s, UTC)
    return _RTC_TIME.pack(
        utc.second,
        utc.minute,
        utc.hour,
        utc.day,
        utc.month - 1,
        utc.year - 1900,
        0,
        0,
        0,
    )


def set_system_clock(unix_s: float) -> None:
    """Set the system clock to unix_s; raises OSError, EPERM without
    CAP_SYS_TIME."""
    # Not every platform has clock_settime, and a time beyond the
    # platform's time_t raises OverflowError: both are a refusal like
    # the kernel's.
    settime = getattr(time, "clock_settime", None)
    realtime = getattr(time, "CLOCK_REALTIME", None)
    if settime is None or realtime is None:
        raise OSError(errno.ENOTSUP, "no clock_settime on this platform")
    try:
        settime(realtime, unix_s)
    except OverflowError as error:
        raise OSError(errno.EINVAL, str(error)) from error
