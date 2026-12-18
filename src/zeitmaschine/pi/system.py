"""What the player and the watcher ask of the Pi: desktop, player, power,
WLAN.

Plain functions over systemctl. The polkit rule `zm install` writes lets
the installation's user run exactly these (spec E6, E7), and start the
WLAN units (E8, network.py) and the update unit. A failure is logged,
never raised: the caller can only go on as before.
"""

import functools
import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from zeitmaschine.pi.network import (
    JoinOutcome,
    NetworkState,
    Wlan,
    network_address,
    read_join,
)
from zeitmaschine.pi.power import read_throttled

logger = logging.getLogger(__name__)

DESKTOP_UNIT = "zeitmaschine-desktop.service"
FESTIVAL_UNIT = "zeitmaschine-festival.service"
# zm update to origin's main, as root (deploy/zeitmaschine-update.service).
UPDATE_UNIT = "zeitmaschine-update.service"
# Starting a oneshot unit only queues the switch; it returns at once.
_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class Actions:  # pylint: disable=too-many-instance-attributes
    """What the player asks of the system (E6, E7, E8).

    switch_to_desktop, shutdown and reboot run once the player has closed
    its window. set_hotspot and new_wlan_password run in the action
    thread and may block; they return whether they worked. start_update
    only queues the update unit and returns whether systemd took it; the
    update itself tells its progress in update-status.json; update_running
    asks systemd whether the update unit runs. network_state
    is read in the player's background thread every CATALOG_REFRESH_S
    while the service mode is open or opening, and never raises: what it
    cannot read is None or NetworkMode.UNKNOWN. throttled, the firmware's
    under-voltage and throttling bits (power.py), is read there every
    POWER_READ_S; None where it cannot be read. join_outcome, read with
    network_state, is the last join of a new WLAN from the web interface
    this boot (zeitmaschine-wlan join), None without one. linux_actions()
    are the Pi's; log_only_actions(), for the Mac and tests, only log.
    """

    switch_to_desktop: Callable[[], None]
    shutdown: Callable[[], None]
    reboot: Callable[[], None]
    set_hotspot: Callable[[bool], bool]
    new_wlan_password: Callable[[], bool]
    start_update: Callable[[], bool]
    update_running: Callable[[], bool]
    network_state: Callable[[], NetworkState]
    throttled: Callable[[], int | None] = lambda: None
    join_outcome: Callable[[], JoinOutcome | None] = lambda: None


def log_only_actions() -> Actions:
    """Actions that only log, for the Mac; the network is unknown."""
    return Actions(
        switch_to_desktop=_log_only("desktop (E7)"),
        shutdown=_log_only("shutdown (E6)"),
        reboot=_log_only("reboot (E6)"),
        set_hotspot=lambda on: _log_only(
            f"hotspot {'on' if on else 'off'} (E8)"
        )(),
        new_wlan_password=_log_only("new WLAN password (E8)"),
        start_update=_log_only("update to origin's main"),
        update_running=lambda: False,
        network_state=lambda: NetworkState(address=network_address()),
    )


def _log_only(what: str) -> Callable[[], bool]:
    def act() -> bool:
        logger.info("%s requested, only logged here", what)
        return True

    return act


def start_desktop() -> bool:
    """The desktop until the next boot; systemd stops the player (E7)."""
    return _systemctl("start", DESKTOP_UNIT)


def start_festival() -> bool:
    """The player until the next boot; systemd stops the desktop (E7)."""
    return _systemctl("start", FESTIVAL_UNIT)


def power_off() -> bool:
    """Shut the Pi down (E6)."""
    return _systemctl("poweroff")


def reboot() -> bool:
    """Restart the Pi (E6)."""
    return _systemctl("reboot")


def start_update() -> bool:
    """Queue zm update to origin's main; it stops and restarts the player
    on its way, so the player does not wait for it."""
    return _systemctl("start", "--no-block", UPDATE_UNIT)


def update_running() -> bool:
    """Whether the update unit runs: a oneshot unit is activating then."""
    command = ["systemctl", "show", "-p", "ActiveState", "--value", UPDATE_UNIT]
    try:
        state = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT_S,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as error:
        logger.error("%s failed: %s", " ".join(command), error)
        return False
    return state in ("activating", "active", "deactivating", "reloading")


def linux_actions() -> Actions:
    """The player's actions on the Pi."""
    wlan = Wlan(start_unit=functools.partial(_systemctl, "start"))
    return Actions(
        switch_to_desktop=start_desktop,
        shutdown=power_off,
        reboot=reboot,
        set_hotspot=wlan.set_hotspot,
        new_wlan_password=wlan.new_password,
        start_update=start_update,
        update_running=update_running,
        network_state=wlan.state,
        throttled=read_throttled,
        join_outcome=read_join,
    )


def _systemctl(*args: str) -> bool:
    # Never wait for a password nobody is there to type.
    command = ["systemctl", "--no-ask-password", *args]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.error("%s failed: %s", " ".join(command), error)
        return False
    if result.returncode != 0:
        logger.error(
            "%s failed with exit code %d: %s",
            " ".join(command),
            result.returncode,
            result.stderr.strip(),
        )
        return False
    logger.info("%s", " ".join(command))
    return True
