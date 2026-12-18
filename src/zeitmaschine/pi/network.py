"""The WLAN on the Pi (E8): what NetworkManager does, and the switches.

zm install sets up the hotspot profile, its password file and the units
that switch (deploy/zeitmaschine-wlan). The player, not root, only reads
with nmcli and starts those units; the password never reaches a command
line it runs, nor a log.
"""

import contextlib
import enum
import logging
import os
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# The hotspot profile's UUID, as zm writes it (HOTSPOT_UUID in zm).
HOTSPOT_UUID = "9c5aa21e-ac8e-4bfb-9294-cdab87a7563e"
# Readable by root and the installation's group only.
PASSWORD_FILE = Path("/etc/zeitmaschine/wlan-password")
# There while the hotspot runs because zeitmaschine-wlan boot started it,
# for this boot only, with the reason; a switch by hand removes it.
FALLBACK_FILE = Path("/run/zeitmaschine/wlan-auto")
DEVICE = "wlan0"
HOTSPOT_UNIT = "zeitmaschine-wlan@hotspot.service"
CLIENT_UNIT = "zeitmaschine-wlan@client.service"
PASSWORD_UNIT = "zeitmaschine-wlan@new-password.service"
# zeitmaschine-wlan join (E8): the web service's request, in its own
# RuntimeDirectory, which the unit takes and deletes; the outcome, which
# the unit writes for everyone: state, reason and network name in lines.
JOIN_REQUEST = Path("/run/zeitmaschine-web/wlan-join")
JOIN_RESULT = Path("/run/zeitmaschine/wlan-join")
JOIN_UNIT = "zeitmaschine-wlan-join.service"
# systemd starts the unit and it takes the request within a second, also
# on a Pi 3; one still there after this was not taken and goes.
JOIN_CLAIM_S = 10.0
# A join takes some two minutes at most (TimeoutStartSec=150 in its
# unit). One that says it joins for longer was cut off, by a kill.
JOIN_STALE_S = 180.0
# WPA's limits: the SSID's bytes, a passphrase's printable ASCII
# characters; an open network has none.
SSID_BYTES = 32
PSK_CHARS = (8, 63)
# nmcli answers within a fraction of a second, also on a Pi 3; one that
# hangs must not hold the player's background thread, nor its heartbeat.
NMCLI_TIMEOUT_S = 2.0
# The player asks every 2 s. Each read starts nmcli twice, CPU the playback
# needs, while the WLAN rarely changes by itself; a switch reads at once.
CACHE_S = 10.0
# After a switch NetworkManager still joins a network and gets an address
# for some seconds: meanwhile the view follows at every ask.
SETTLING_S = 30.0
# A read that fails (nmcli timed out on a busy Pi) keeps the last known
# state this long, so the hotspot entry does not turn round for a moment.
KEEP_KNOWN_S = 3 * CACHE_S


class NetworkMode(enum.Enum):
    """The WLAN mode (E8), named as the service screen shows it."""

    HOTSPOT = "Hotspot"
    CLIENT = "Client"
    UNKNOWN = "unbekannt"


class Fallback(enum.Enum):
    """Why the hotspot came up by itself at boot, in client mode
    (zeitmaschine-wlan boot), worded as the screens show it."""

    NO_NETWORK = "kein bekanntes WLAN gefunden"
    NOT_CONNECTED = "WLAN nicht erreichbar"


# The reasons as zeitmaschine-wlan writes them into FALLBACK_FILE.
_FALLBACKS = {
    "no-network": Fallback.NO_NETWORK,
    "not-connected": Fallback.NOT_CONNECTED,
}


class JoinState(enum.Enum):
    """How the join of a new WLAN from the web interface went (E8)."""

    JOINING = "joining"
    CONNECTED = "connected"
    FAILED = "failed"


class JoinReason(enum.Enum):
    """Why a join failed, worded as the screens show it."""

    WRONG_PASSWORD = "Passwort falsch"
    NOT_FOUND = "WLAN nicht gefunden"
    TIMEOUT = "keine Verbindung in 45 s"
    INVALID = "ungültiger Name oder ungültiges Passwort"
    FAILED = "Verbindung fehlgeschlagen"


# The reasons as zeitmaschine-wlan join writes them into JOIN_RESULT.
_JOIN_REASONS = {
    "wrong-password": JoinReason.WRONG_PASSWORD,
    "not-found": JoinReason.NOT_FOUND,
    "timeout": JoinReason.TIMEOUT,
    "invalid": JoinReason.INVALID,
    "failed": JoinReason.FAILED,
}


@dataclass(frozen=True)
class JoinOutcome:
    """The last join of this boot: the network, how it went, why it
    failed (None unless it did), and when it was written (time.time())."""

    ssid: str
    state: JoinState
    reason: JoinReason | None
    at: float


@dataclass(frozen=True)
class NetworkState:
    """What the WLAN does now (E8); None where it is not known.

    ssid is the hotspot's name or the network joined, address the Pi's
    IPv4 address in it, password the hotspot's, set in hotspot mode only.
    fallback is set while a hotspot runs that came up by itself at boot.
    """

    mode: NetworkMode = NetworkMode.UNKNOWN
    ssid: str | None = None
    address: str | None = None
    password: str | None = None
    fallback: Fallback | None = None


def read_state(password: bool = True) -> NetworkState:
    """What the WLAN does now; never raises, UNKNOWN when nmcli fails.

    Hotspot mode is the hotspot profile active on wlan0, client mode any
    other or none. The password and the fallback are read in hotspot mode
    only; the password not at all with password=False.
    """
    device = _nmcli(
        "-t", "-f", "GENERAL.CON-UUID,IP4.ADDRESS", "device", "show", DEVICE
    )
    if device is None:
        return NetworkState()
    fields = dict(
        line.split(":", 1) for line in device.splitlines() if ":" in line
    )
    if "GENERAL.CON-UUID" not in fields:
        logger.debug("nmcli device show said: %r", device)
        return NetworkState()
    uuid = fields["GENERAL.CON-UUID"]
    address = fields.get("IP4.ADDRESS[1]", "").split("/")[0] or None
    if uuid in ("", "--"):
        return NetworkState(NetworkMode.CLIENT, address=address)
    ssid = _nmcli(
        "-e",
        "no",
        "-g",
        "802-11-wireless.ssid",
        "connection",
        "show",
        "uuid",
        uuid,
    )
    if ssid is None:
        return NetworkState()
    ssid = ssid.rstrip("\n") or None
    if uuid != HOTSPOT_UUID:
        return NetworkState(NetworkMode.CLIENT, ssid, address)
    return NetworkState(
        NetworkMode.HOTSPOT,
        ssid,
        address,
        _read_password() if password else None,
        _read_fallback(),
    )


class Wlan:
    """The player's WLAN actions (E8), over a cached read_state().

    start_unit starts a systemd unit and says whether that worked. All
    methods run in the player's background threads; none raises.
    """

    def __init__(self, start_unit: Callable[[str], bool]) -> None:
        self._start_unit = start_unit
        self._state: NetworkState | None = None
        self._read_at = 0.0
        self._known_at = 0.0
        self._settling_until = 0.0

    def state(self) -> NetworkState:
        """The WLAN now, read at most every CACHE_S, or at every call for
        SETTLING_S after a switch."""
        now = time.monotonic()
        # A local copy: a switch in another thread may clear self._state.
        state = self._state
        cache_s = 0.0 if now < self._settling_until else CACHE_S
        if state is None or now - self._read_at >= cache_s:
            fresh = read_state()
            if fresh.mode is not NetworkMode.UNKNOWN:
                self._known_at = now
            elif (
                state is not None
                and state.mode is not NetworkMode.UNKNOWN
                and now - self._known_at < KEEP_KNOWN_S
            ):
                # Asked again after CACHE_S, like a good read.
                self._read_at = now
                return state
            if fresh != state:
                # Fields by name: the state's repr holds the password.
                logger.info(
                    "WLAN: %s, %s, %s%s",
                    fresh.mode.value,
                    fresh.ssid,
                    fresh.address,
                    (
                        f", automatisch: {fresh.fallback.value}"
                        if fresh.fallback
                        else ""
                    ),
                )
            self._state, self._read_at, state = fresh, now, fresh
        return state

    def set_hotspot(self, on: bool) -> bool:
        """Hotspot on, or off into client mode; whether it worked.

        Either way whatever the WLAN does now: zeitmaschine-wlan leaves a
        mode that is on already as it is.
        """
        unit = HOTSPOT_UNIT if on else CLIENT_UNIT
        return self._switched(self._start_unit(unit))

    def new_password(self) -> bool:
        """A new hotspot password; phones joined with the old one drop."""
        return self._switched(self._start_unit(PASSWORD_UNIT))

    def _switched(self, worked: bool) -> bool:
        self._settling_until = time.monotonic() + SETTLING_S
        self._state = None  # show the outcome at the next read
        return worked


@dataclass(frozen=True)
class VisibleNetwork:
    """A WLAN from NetworkManager's last scan; signal in percent."""

    ssid: str
    signal: int | None
    secure: bool


def visible_networks() -> list[VisibleNetwork]:
    """The networks of NetworkManager's last scan, strongest first, each
    name once; empty where nmcli fails. No new scan: one needs root, and
    while the hotspot runs the radio hardly scans, so the list may be
    empty or old (docs/operations.md)."""
    listing = _nmcli(
        "-t",
        "-e",
        "no",
        "-f",
        "SIGNAL,SECURITY,SSID",
        "device",
        "wifi",
        "list",
        "--rescan",
        "no",
    )
    best: dict[str, VisibleNetwork] = {}
    for line in (listing or "").splitlines():
        # The SSID last: unescaped, it may hold colons itself.
        fields = line.split(":", 2)
        if len(fields) != 3 or not fields[2]:
            continue  # hidden networks have no name
        signal = int(fields[0]) if fields[0].isdigit() else None
        found = VisibleNetwork(fields[2], signal, fields[1] not in ("", "--"))
        known = best.get(found.ssid)
        if known is None or (found.signal or 0) > (known.signal or 0):
            best[found.ssid] = found
    return sorted(best.values(), key=lambda net: -(net.signal or 0))


def ssid_problem(ssid: str) -> str | None:
    """Why zeitmaschine-wlan join cannot join a network of this name, in
    German; None if it can. The helper checks the same again."""
    if 1 <= len(ssid.encode("utf-8")) <= SSID_BYTES and not any(
        ord(char) < 32 or ord(char) == 127 for char in ssid
    ):
        return None
    return (
        f"Der WLAN-Name muss 1 bis {SSID_BYTES} Bytes lang sein, ohne"
        " Steuerzeichen."
    )


def password_problem(password: str) -> str | None:
    """Why this cannot be a WPA password, in German; None if it can. Empty
    is an open network."""
    low, high = PSK_CHARS
    if not password or (
        low <= len(password) <= high
        and all(" " <= char <= "~" for char in password)
    ):
        return None
    return (
        f"Das Passwort muss {low} bis {high} Zeichen lang sein, ohne"
        " Umlaute; leer für ein offenes WLAN."
    )


def read_join(
    path: Path = JOIN_RESULT, now: float | None = None
) -> JoinOutcome | None:
    """The last join's outcome this boot; None without one. One joining
    for longer than JOIN_STALE_S was cut off: failed."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        at = path.stat().st_mtime
    except FileNotFoundError:
        return None
    except OSError as error:
        logger.debug("cannot read %s: %s", path, error)
        return None
    lines = text.split("\n")
    if len(lines) < 3:
        return None
    try:
        state = JoinState(lines[0])
    except ValueError:
        return None
    reason = _JOIN_REASONS.get(lines[1])
    now = time.time() if now is None else now
    if state is JoinState.JOINING and now - at > JOIN_STALE_S:
        state, reason = JoinState.FAILED, JoinReason.FAILED
    if state is JoinState.FAILED and reason is None:
        reason = JoinReason.FAILED
    if state is not JoinState.FAILED:
        reason = None
    return JoinOutcome(lines[2], state, reason, at)


# One request at a time: a second one while the first waits to be taken
# would replace it unseen.
_join_lock = threading.Lock()


def request_join(  # pylint: disable=too-many-arguments
    ssid: str,
    password: str,
    start_unit: Callable[[str], bool],
    *,
    request: Path = JOIN_REQUEST,
    claim_s: float = JOIN_CLAIM_S,
    poll_s: float = 0.1,
) -> bool:
    """Hand ssid and password to zeitmaschine-wlan join; whether its unit
    took them. The password goes into a file only this user may read,
    which the unit deletes; never onto a command line nor into a log.

    The caller checks ssid_problem() and password_problem() first.
    start_unit starts a unit and says whether systemd took it; it must not
    wait for the unit's end: the hotspot goes down a few seconds after the
    request was taken.
    """
    # Not with: a second request must not wait for the first.
    # pylint: disable-next=consider-using-with
    if not _join_lock.acquire(blocking=False):
        return False
    try:
        request.unlink(missing_ok=True)
        # Never through a link someone put there; created unreadable to
        # others, as the folder is.
        descriptor = os.open(
            request,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(f"{ssid}\n{password}\n")
        if not start_unit(JOIN_UNIT):
            request.unlink(missing_ok=True)
            return False
        deadline = time.monotonic() + claim_s
        while request.exists():
            if time.monotonic() >= deadline:
                logger.error("%s did not take the request", JOIN_UNIT)
                request.unlink(missing_ok=True)
                return False
            time.sleep(poll_s)
        return True
    except OSError as error:
        logger.error("join request %s: %s", request, error)
        with contextlib.suppress(OSError):
            request.unlink(missing_ok=True)
        return False
    finally:
        _join_lock.release()


def _nmcli(*args: str) -> str | None:
    """nmcli's output, None if it failed."""
    command = ["nmcli", *args]
    try:
        result = subprocess.run(
            command,
            timeout=NMCLI_TIMEOUT_S,
            capture_output=True,
            # An SSID may be any bytes.
            text=True,
            errors="replace",
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.debug("%s failed: %s", " ".join(command), error)
        return None
    if result.returncode != 0:
        logger.debug(
            "%s failed with exit code %d: %s",
            " ".join(command),
            result.returncode,
            result.stderr.strip(),
        )
        return None
    return result.stdout


def _read_password() -> str | None:
    try:
        return PASSWORD_FILE.read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeDecodeError) as error:
        logger.debug("cannot read the hotspot password: %s", error)
        return None


def _read_fallback() -> Fallback | None:
    try:
        reason = FALLBACK_FILE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        logger.debug("cannot read %s: %s", FALLBACK_FILE, error)
        return None
    return _FALLBACKS.get(reason)


def network_address() -> str | None:
    """The first non-loopback IPv4 address, None without one.

    Connecting a UDP socket only picks the route and source address;
    nothing is sent.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1, never reached
            address = probe.getsockname()[0]
    except OSError:
        return None
    if address.startswith("127.") or address == "0.0.0.0":
        return None
    return address


def local_name(host_name: str | None = None) -> str | None:
    """The name a phone opens the Pi by, in hotspot and client mode alike:
    the host name's first label and .local, in lower case.

    avahi-daemon publishes that name over mDNS on every interface, wlan0
    in hotspot mode too; the hotspot's DNS (deploy/zeitmaschine-wlan)
    also answers it for phones that ask by unicast DNS. host_name is
    socket.gethostname() unless given; None for an empty one or
    localhost, which no phone could open.
    """
    if host_name is None:
        host_name = socket.gethostname()
    label = host_name.split(".", 1)[0].strip().lower()
    if not label or label == "localhost":
        return None
    return f"{label}.local"
