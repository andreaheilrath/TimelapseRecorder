"""The Pi firmware's throttled flags: under-voltage and throttling.

From `vcgencmd get_throttled`, for the player's service mode and the web
interface. The kernel's sysfs file soc:firmware/get_throttled is no
source: kernel 6.6 warns in the kernel log when it is read, and 6.12, the
kernel of current Raspberry Pi OS, no longer has it.

Not a Pi, vcgencmd missing or its answer unreadable: None, never an error.
"""

import logging
import subprocess
from dataclasses import dataclass

logger = logging.getLogger(__name__)

_TIMEOUT_S = 5.0
# The flags for "now"; each one's "since boot" twin is 16 bits higher.
_UNDER_VOLTAGE = 0
_FREQ_CAPPED = 1
_THROTTLED = 2
_SOFT_TEMP_LIMIT = 3
_OCCURRED = 16


@dataclass(frozen=True)
class Throttled:  # pylint: disable=too-many-instance-attributes
    """The firmware's flags, now and since boot."""

    under_voltage: bool = False
    freq_capped: bool = False
    throttled: bool = False
    soft_temp_limit: bool = False
    under_voltage_occurred: bool = False
    freq_capped_occurred: bool = False
    throttled_occurred: bool = False
    soft_temp_limit_occurred: bool = False

    @classmethod
    def of(cls, bits: int) -> "Throttled":
        """From the bit field; the bits it does not know are ignored."""

        def bit(number: int) -> bool:
            return bool(bits >> number & 1)

        return cls(
            under_voltage=bit(_UNDER_VOLTAGE),
            freq_capped=bit(_FREQ_CAPPED),
            throttled=bit(_THROTTLED),
            soft_temp_limit=bit(_SOFT_TEMP_LIMIT),
            under_voltage_occurred=bit(_UNDER_VOLTAGE + _OCCURRED),
            freq_capped_occurred=bit(_FREQ_CAPPED + _OCCURRED),
            throttled_occurred=bit(_THROTTLED + _OCCURRED),
            soft_temp_limit_occurred=bit(_SOFT_TEMP_LIMIT + _OCCURRED),
        )


def parse_throttled(text: str | None) -> int | None:
    """The bit field of vcgencmd's answer, e.g. "throttled=0x50005";
    None for anything else."""
    if not text:
        return None
    key, sep, value = text.strip().partition("=")
    if not sep or key.strip() != "throttled":
        return None
    value = value.strip()
    if not value.lower().startswith("0x"):
        return None
    try:
        bits = int(value, 16)
    except ValueError:
        return None
    return bits if bits >= 0 else None


def read_throttled() -> int | None:
    """The bit field from `vcgencmd get_throttled`; None where it fails."""
    try:
        done = subprocess.run(
            ["vcgencmd", "get_throttled"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_throttled(done.stdout)
