"""The machine the web service runs on: probes, power actions, `/api/system`.

Probes give None when they cannot read their value (another OS, no
vcgencmd), never an error. Tests use FakeSystem, so they never run
systemctl.
"""

import asyncio
import dataclasses
import ipaddress
import logging
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from functools import cache
from importlib import metadata
from pathlib import Path
from typing import Literal, Protocol

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from zeitmaschine.core import clock
from zeitmaschine.pi.network import (
    Fallback,
    JoinOutcome,
    JoinReason,
    JoinState,
    NetworkMode,
    NetworkState,
    VisibleNetwork,
    local_name,
    password_problem,
    read_join,
    read_state,
    request_join,
    ssid_problem,
    visible_networks,
)
from zeitmaschine.pi.power import Throttled as ThrottledBits
from zeitmaschine.pi.power import read_throttled
from zeitmaschine.web.buttons import ButtonPin, ConfigTxtState, read_buttons

logger = logging.getLogger(__name__)

_THERMAL_ZONE = Path("/sys/class/thermal/thermal_zone0/temp")
_UPTIME = Path("/proc/uptime")
_REPO = Path(__file__).resolve().parents[3]
_COMMAND_TIMEOUT_S = 5.0
# As the player's system._TIMEOUT_S: systemd only queues the job.
_POWER_TIMEOUT_S = 30.0


class System(Protocol):
    """Health probes and power actions; the probes block, call off the loop."""

    def cpu_temperature_c(self) -> float | None:
        """CPU temperature in °C."""

    def throttled(self) -> int | None:
        """The bit field of `vcgencmd get_throttled`."""

    def uptime_s(self) -> float | None:
        """Seconds since boot."""

    def version(self) -> str:
        """Package version, with the git commit when known."""

    def addresses(self) -> list[str]:
        """IPv4 and IPv6 addresses, without loopback and link-local."""

    def wlan(self) -> NetworkState:
        """The WLAN mode and network (E8), without the hotspot password."""

    def wlan_join(self) -> JoinOutcome | None:
        """The last join of a new WLAN this boot, None without one."""

    def wlan_networks(self) -> list[VisibleNetwork]:
        """The WLANs of the last scan; may be empty in hotspot mode."""

    def join_wlan(self, ssid: str, password: str) -> bool:
        """Hand a new WLAN to zeitmaschine-wlan join (E8): the hotspot goes
        down a few seconds later. Whether it took the request."""

    def boot_id(self) -> str | None:
        """The id of this boot; None where there is none (macOS)."""

    def clock_confirmed(self, data_dir: Path, boot: str) -> bool:
        """Whether network time or a phone confirmed the system clock in
        boot (L9), not only the battery clock; may ask timedatectl."""

    def set_clock(self, unix_s: float) -> None:
        """Set the system clock; raises OSError."""

    def set_rtc(self, unix_s: float) -> bool:
        """Set the battery clock; False where there is none. Raises
        OSError."""

    def shutdown(self) -> None:
        """Power the machine off."""

    def reboot(self) -> None:
        """Restart the machine."""


class LinuxSystem:
    """The Raspberry Pi; on another OS the probes give None and the power
    actions only log."""

    def cpu_temperature_c(self) -> float | None:
        """From the kernel's first thermal zone, in millidegrees."""
        try:
            millidegrees = _THERMAL_ZONE.read_text(encoding="ascii")
            return int(millidegrees) / 1000
        except (OSError, ValueError):
            return None

    def throttled(self) -> int | None:
        """From the Pi firmware, as the player reads it; None where
        vcgencmd is missing or its answer unreadable."""
        return read_throttled()

    def uptime_s(self) -> float | None:
        """The first number in /proc/uptime."""
        try:
            return float(_UPTIME.read_text(encoding="ascii").split()[0])
        except (OSError, ValueError, IndexError):
            return None

    def version(self) -> str:
        """Read once, it does not change while the service runs."""
        return _version()

    def addresses(self) -> list[str]:
        """From `hostname -I` (Debian's, which leaves out loopback and
        IPv6 link-local); none where it is missing, as on macOS."""
        # The standard library cannot list interface addresses portably,
        # and asking the resolver for the host name gives 127.0.1.1 on
        # Raspberry Pi OS.
        output = _run(["hostname", "-I"])
        # IPv4 link-local (169.254.x.x) appears on a cable without DHCP;
        # a phone on the WLAN cannot open it.
        return [
            address
            for address in (output or "").split()
            if not ipaddress.ip_address(address).is_link_local
        ]

    def wlan(self) -> NetworkState:
        """From nmcli, as the player reads it; UNKNOWN where it fails."""
        return read_state(password=False)

    def wlan_join(self) -> JoinOutcome | None:
        """From the file zeitmaschine-wlan join writes."""
        return read_join()

    def wlan_networks(self) -> list[VisibleNetwork]:
        """From nmcli, without a new scan."""
        return visible_networks()

    def join_wlan(self, ssid: str, password: str) -> bool:
        """By the request file and zeitmaschine-wlan-join.service; off
        Linux only logged."""
        if not sys.platform.startswith("linux"):
            logger.info("would join the WLAN %r (not on Linux)", ssid)
            return True
        logger.warning("joining the WLAN %r", ssid)
        return request_join(ssid, password, _start_unit)

    def boot_id(self) -> str | None:
        """From /proc."""
        return clock.boot_id()

    def clock_confirmed(self, data_dir: Path, boot: str) -> bool:
        """By the marker, else timedatectl, as the recorder asks."""
        return clock.clock_confirmed(
            data_dir, boot, failed=_marker_failed, by_battery=False
        )

    def set_clock(self, unix_s: float) -> None:
        """clock_settime; the unit grants CAP_SYS_TIME."""
        clock.set_system_clock(unix_s)

    def set_rtc(self, unix_s: float) -> bool:
        """Through /dev/rtc0, which zm's udev rule gives to the user."""
        return clock.set_rtc(unix_s)

    def shutdown(self) -> None:
        """systemctl poweroff; the polkit rule of step 5.8 allows it."""
        _power("poweroff")

    def reboot(self) -> None:
        """systemctl reboot."""
        _power("reboot")


@dataclass
class FakeSystem:  # pylint: disable=too-many-instance-attributes
    """A system for tests: fixed probe values, power actions recorded."""

    temperature_c: float | None = 48.5
    throttled_bits: int | None = 0
    uptime: float | None = 3600.0
    version_text: str = "0.1.0 (abc1234)"
    address_list: list[str] = field(
        default_factory=lambda: ["192.168.1.20", "fd00::20"]
    )
    wlan_state: NetworkState = field(default_factory=NetworkState)
    join_outcome: JoinOutcome | None = None
    networks: list[VisibleNetwork] = field(default_factory=list)
    join_works: bool = True
    # The networks joined, with their passwords, for the tests to check.
    joins: list[tuple[str, str]] = field(default_factory=list)
    boot: str | None = None
    ntp_synchronized: bool = False
    set_clock_error: OSError | None = None
    # The times the clock was to be set to, failed ones included.
    clock_sets: list[float] = field(default_factory=list)
    # Whether there is a battery clock, and the times it was to be set to.
    has_rtc: bool = False
    set_rtc_error: OSError | None = None
    rtc_sets: list[float] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)

    def cpu_temperature_c(self) -> float | None:
        """temperature_c."""
        return self.temperature_c

    def throttled(self) -> int | None:
        """throttled_bits."""
        return self.throttled_bits

    def uptime_s(self) -> float | None:
        """uptime."""
        return self.uptime

    def version(self) -> str:
        """version_text."""
        return self.version_text

    def addresses(self) -> list[str]:
        """address_list."""
        return self.address_list

    def wlan(self) -> NetworkState:
        """wlan_state."""
        return self.wlan_state

    def wlan_join(self) -> JoinOutcome | None:
        """join_outcome."""
        return self.join_outcome

    def wlan_networks(self) -> list[VisibleNetwork]:
        """networks."""
        return self.networks

    def join_wlan(self, ssid: str, password: str) -> bool:
        """Recorded in joins; join_works, joining from then on."""
        self.joins.append((ssid, password))
        if self.join_works:
            self.join_outcome = JoinOutcome(
                ssid, JoinState.JOINING, None, time.time()
            )
        return self.join_works

    def boot_id(self) -> str | None:
        """boot."""
        return self.boot

    def clock_confirmed(self, data_dir: Path, boot: str) -> bool:
        """By the rule of Linux, timedatectl answering ntp_synchronized."""

        def timedatectl(
            command: list[str], **_kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            answer = "yes" if self.ntp_synchronized else "no"
            return subprocess.CompletedProcess(
                command, 0, f"NTPSynchronized={answer}\n", ""
            )

        return clock.clock_confirmed(
            data_dir,
            boot,
            failed=_marker_failed,
            platform="linux",
            run=timedatectl,
            by_battery=False,
        )

    def set_clock(self, unix_s: float) -> None:
        """Recorded in clock_sets; raises set_clock_error if set."""
        self.clock_sets.append(unix_s)
        if self.set_clock_error is not None:
            raise self.set_clock_error

    def set_rtc(self, unix_s: float) -> bool:
        """Recorded in rtc_sets if has_rtc; raises set_rtc_error if set."""
        if not self.has_rtc:
            return False
        self.rtc_sets.append(unix_s)
        if self.set_rtc_error is not None:
            raise self.set_rtc_error
        return True

    def shutdown(self) -> None:
        """Recorded in actions."""
        self.actions.append("shutdown")

    def reboot(self) -> None:
        """Recorded in actions."""
        self.actions.append("reboot")


def _run(command: list[str]) -> str | None:
    """A command's stripped output; None if it fails or is missing."""
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_COMMAND_TIMEOUT_S,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip()


def _marker_failed(error: OSError) -> None:
    # The clock counts as confirmed anyway; the next check retries.
    logger.error("%s not written: %s", clock.CLOCK_MARKER_FILE, error)


@cache
def _version() -> str:
    # The Pi runs from a git checkout (`zm update` pulls), so the commit
    # tells which code runs; the package version alone does not change.
    try:
        version = metadata.version("zeitmaschine")
    except metadata.PackageNotFoundError:
        version = "unbekannt"
    commit = _run(["git", "-C", str(_REPO), "rev-parse", "--short", "HEAD"])
    return f"{version} ({commit})" if commit else version


def _start_unit(unit: str) -> bool:
    """systemctl start --no-block UNIT: whether systemd took the job. The
    polkit rule allows the WLAN join unit for this user."""
    command = ["systemctl", "--no-ask-password", "start", "--no-block", unit]
    try:
        subprocess.run(
            command,
            timeout=_POWER_TIMEOUT_S,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as error:
        logger.error(
            "%s: exit code %d: %s",
            " ".join(command),
            error.returncode,
            error.stderr.strip(),
        )
        return False
    except (OSError, subprocess.SubprocessError) as error:
        logger.error("%s: %s", " ".join(command), error)
        return False
    return True


def _power(action: str) -> None:
    """systemctl ACTION as the player's system._systemctl runs it, which
    the web cannot import (it loads the player's app). A refusal or a hang
    is one log line: it runs after the 202, so nobody else hears of it."""
    if not sys.platform.startswith("linux"):
        logger.info("would run systemctl %s (not on Linux)", action)
        return
    # Never wait for a password nobody is there to type.
    command = ["systemctl", "--no-ask-password", action]
    logger.warning("%s", " ".join(command))
    try:
        subprocess.run(
            command,
            timeout=_POWER_TIMEOUT_S,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as error:
        if error.returncode < 0:
            # The shutdown it asked for killed it: no failure.
            logger.info(
                "%s: ended by signal %d",
                " ".join(command),
                -error.returncode,
            )
            return
        logger.error(
            "%s: exit code %d: %s",
            " ".join(command),
            error.returncode,
            error.stderr.strip(),
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.error("%s: %s", " ".join(command), error)


_MODES: dict[NetworkMode, Literal["hotspot", "client", "unknown"]] = {
    NetworkMode.HOTSPOT: "hotspot",
    NetworkMode.CLIENT: "client",
    NetworkMode.UNKNOWN: "unknown",
}
_FALLBACKS: dict[Fallback, Literal["no_network", "not_connected"]] = {
    Fallback.NO_NETWORK: "no_network",
    Fallback.NOT_CONNECTED: "not_connected",
}


_JOIN_REASONS: dict[
    JoinReason,
    Literal["wrong_password", "not_found", "timeout", "invalid", "failed"],
] = {
    JoinReason.WRONG_PASSWORD: "wrong_password",
    JoinReason.NOT_FOUND: "not_found",
    JoinReason.TIMEOUT: "timeout",
    JoinReason.INVALID: "invalid",
    JoinReason.FAILED: "failed",
}


class WlanJoin(BaseModel):
    """The last join of a new WLAN from this page, this boot (E8)."""

    ssid: str = Field(description="The network asked for")
    state: Literal["joining", "connected", "failed"] = Field(
        description="joining while the Pi tries it, the hotspot down;"
        " failed: not joined, the hotspot is back"
    )
    reason: (
        Literal["wrong_password", "not_found", "timeout", "invalid", "failed"]
        | None
    ) = Field(description="Why it failed; null unless it did")

    @classmethod
    def of(cls, outcome: JoinOutcome | None) -> "WlanJoin | None":
        """The API's view of read_join()."""
        if outcome is None:
            return None
        return cls(
            ssid=outcome.ssid,
            state=outcome.state.value,
            reason=_JOIN_REASONS[outcome.reason] if outcome.reason else None,
        )


class WlanInfo(BaseModel):
    """The WLAN mode now (E8); the hotspot password only the service mode
    shows."""

    mode: Literal["hotspot", "client", "unknown"] = Field(
        description="unknown when NetworkManager cannot be asked"
    )
    ssid: str | None = Field(
        description="The hotspot's name or the network joined; null for" " none"
    )
    automatic: Literal["no_network", "not_connected"] | None = Field(
        description="Set while a hotspot runs that came up by itself at"
        " boot, the stored mode being client: no known network in range"
        " (no_network), or one in range but not joined within 60 s"
        " (not_connected). For this boot only; null otherwise"
    )

    join: WlanJoin | None = Field(
        description="The last join of a new WLAN this boot; null for none"
    )

    @classmethod
    def of(
        cls, state: NetworkState, join: JoinOutcome | None = None
    ) -> "WlanInfo":
        """The API's view of read_state() and read_join()."""
        return cls(
            mode=_MODES[state.mode],
            ssid=state.ssid,
            automatic=_FALLBACKS[state.fallback] if state.fallback else None,
            join=WlanJoin.of(join),
        )


class Throttled(BaseModel):
    """The Pi's `vcgencmd get_throttled` flags: now, and since boot."""

    under_voltage: bool
    freq_capped: bool
    throttled: bool
    soft_temp_limit: bool
    under_voltage_occurred: bool
    freq_capped_occurred: bool
    throttled_occurred: bool
    soft_temp_limit_occurred: bool

    @classmethod
    def of(cls, bits: int | None) -> "Throttled | None":
        """The API's view of the bit field; None for None."""
        if bits is None:
            return None
        return cls(**dataclasses.asdict(ThrottledBits.of(bits)))


class SystemInfo(BaseModel):
    """How to find the machine on the network, what runs on it, and how
    its buttons are wired."""

    version: str = Field(description="Package version and git commit")
    host_name: str
    local_name: str | None = Field(
        description="The name to open the interface by, the same in"
        " hotspot and client mode: the host name's first label and"
        " .local; null without a usable host name"
    )
    addresses: list[str] = Field(
        description="IPv4 and IPv6 addresses for a phone's browser,"
        " for when the .local name does not resolve; without loopback"
        " and link-local"
    )
    buttons: list[ButtonPin] = Field(
        description="The five arcade buttons in machine order, with the"
        " GPIO config.txt names for each"
    )
    config_txt: ConfigTxtState = Field(
        description="Whether /boot/firmware/config.txt was read, is"
        " missing, or exists but could not be read"
    )
    wlan: WlanInfo
    throttled: Throttled | None = Field(
        description="The Pi firmware's under-voltage and throttling flags,"
        " now and since boot; null where vcgencmd is missing or unreadable"
        " (not a Pi)"
    )


router = APIRouter(prefix="/api/system")


@router.get("")
async def get_system(request: Request) -> SystemInfo:
    """Version, host name, .local name, addresses, the WLAN mode, the
    buttons' pins and the firmware's under-voltage and throttling flags."""
    system: System = request.app.state.system
    boot_config: Path = request.app.state.boot_config

    def info() -> SystemInfo:
        buttons, config_txt = read_buttons(boot_config)
        host_name = socket.gethostname()
        return SystemInfo(
            version=system.version(),
            host_name=host_name,
            local_name=local_name(host_name),
            addresses=system.addresses(),
            buttons=buttons,
            config_txt=config_txt,
            wlan=WlanInfo.of(system.wlan(), system.wlan_join()),
            throttled=Throttled.of(system.throttled()),
        )

    return await asyncio.to_thread(info)


# After the response, so the phone learns the action was taken before the
# connection drops.
@router.post("/shutdown", status_code=202)
async def shutdown(request: Request, tasks: BackgroundTasks) -> None:
    """Power the machine off once the answer is sent."""
    tasks.add_task(request.app.state.system.shutdown)


@router.post("/reboot", status_code=202)
async def reboot(request: Request, tasks: BackgroundTasks) -> None:
    """Restart the machine once the answer is sent."""
    tasks.add_task(request.app.state.system.reboot)


class WlanNetwork(BaseModel):
    """A WLAN in range at the last scan."""

    ssid: str
    signal: int | None = Field(description="In percent; null if unknown")
    secure: bool = Field(description="Whether it asks for a password")


class WlanNetworks(BaseModel):
    """The WLANs of the last scan, strongest first. While the hotspot runs
    the Pi hardly scans: the list may be empty or old, and the name can
    always be typed."""

    networks: list[WlanNetwork]


@router.get("/wlan/networks")
async def list_wlan_networks(request: Request) -> WlanNetworks:
    """The WLANs NetworkManager saw last, each name once."""
    system: System = request.app.state.system
    networks = await asyncio.to_thread(system.wlan_networks)
    return WlanNetworks(
        networks=[
            WlanNetwork(ssid=net.ssid, signal=net.signal, secure=net.secure)
            for net in networks
        ]
    )


class WlanJoinRequest(BaseModel):
    """A new WLAN to join: its name and password, empty for an open one.
    The password is never sent back, logged or kept by the web service."""

    ssid: str
    password: str = Field(json_schema_extra={"format": "password"})

    @field_validator("ssid")
    @classmethod
    def _ssid(cls, ssid: str) -> str:
        return _checked(ssid, ssid_problem(ssid))

    @field_validator("password")
    @classmethod
    def _password(cls, password: str) -> str:
        return _checked(password, password_problem(password))


def _checked(value: str, problem: str | None) -> str:
    """value, or the problem as the field's 422 in German."""
    if problem is not None:
        raise PydanticCustomError("invalid", problem)
    return value


JOIN_RUNNING = "Der Wechsel in ein WLAN läuft schon."
JOIN_NOT_STARTED = "Der Wechsel ließ sich nicht starten; der Hotspot bleibt."


@router.post(
    "/wlan/join",
    status_code=202,
    responses={409: {"description": JOIN_RUNNING}, 503: {}},
)
async def join_wlan(body: WlanJoinRequest, request: Request) -> None:
    """Switch to a new WLAN (E8). The answer comes before the hotspot goes
    down; joined, the Pi stays in client mode, else the hotspot is back
    within about a minute and /api/system says why."""
    system: System = request.app.state.system
    current = await asyncio.to_thread(system.wlan_join)
    if current is not None and current.state is JoinState.JOINING:
        raise HTTPException(409, detail=JOIN_RUNNING)
    if not await asyncio.to_thread(system.join_wlan, body.ssid, body.password):
        raise HTTPException(503, detail=JOIN_NOT_STARTED)
