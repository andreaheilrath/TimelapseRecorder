"""What the service mode shows besides the menu, prepared off the render loop.

The camera picture for aiming, the WLAN view with its QR codes, the title
of a new live scene, the status lines with zm update's progress, and
their German texts (E6, E8).
The player's background thread makes these; the renderer only draws them.
"""

import json
import logging
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import segno

from zeitmaschine.core.scenes.format import (
    PREVIEW_FILE,
    PREVIEW_REQUEST_FILE,
    SCENE_FILE,
    SCENES_DIR,
    STATUS_REWRITE_S,
    UPDATE_STATUS_FILE,
    SceneError,
    read_scene_meta,
)
from zeitmaschine.pi.network import (
    JoinOutcome,
    JoinReason,
    JoinState,
    NetworkMode,
    NetworkState,
)
from zeitmaschine.pi.power import Throttled
from zeitmaschine.player.frames import Decoder, Frame
from zeitmaschine.player.view import ServicePage, ago_text

logger = logging.getLogger(__name__)

# Shown for a value that cannot be read.
UNKNOWN = "—"

OPENING_TEXT = "Servicemodus – weiter halten"
# Under the ring, large, the headline in amber: at a festival the ring
# goes off, and is not forgotten when it says so from the first moment of
# every hold.
OPENING_HINT_HEAD = "Für den Festivalbetrieb"
OPENING_HINT = "den Ring ausschalten:\nWeboberfläche → System → Player"
KEY_TEST_TITLE = "Tastentest"
KEY_TEST_EMPTY = "Eine Taste drücken"

# A preview older than this is marked stale, as on the web camera page.
PREVIEW_STALE_S = 5.0
# Scanners want four light modules around a QR code.
QR_QUIET_ZONE = 4

# How the power line starts when it tells of under-voltage (power_line):
# then it is the status's first line, drawn in amber, never dropped for
# room and shown on every page of the service mode (E6, E8).
POWER_STATUS = "Strom:"
# The power line without under-voltage: throttled now, most likely from
# heat. A plain status line, dropped for room like the others.
THROTTLED_STATUS = "Jetzt gedrosselt"

# The camera's status lines, by how they start: over the camera picture
# the only ones besides the power line (E6). "Recorder" covers
# "Recorder-Status fehlt" too.
CAMERA_STATUS = ("Recorder", "Letzter Fehler:", "Letzte Aufnahme:")
# The status lines the menu screen keeps longest: the camera's and the
# last action, often the hotspot just switched. It scrolls rather than
# drop them (E6).
KEPT_STATUS = (*CAMERA_STATUS, "Letzte Aktion:")
# The status lines dropped first where the menu screen is short of room,
# by how they start: the WLAN line the WLAN view shows in full, the free
# space the recorder warns of itself when it runs low, the version for an
# update, then the warnings; KEPT_STATUS after them.
STATUS_DROPS = ("WLAN:", "Frei:", "Version", THROTTLED_STATUS, "Uhrzeit:")

# [0-9], not \d: other scripts' digits are no running number.
_LIVE_NUMBER = re.compile(r"Live ([0-9]+)")


@dataclass(frozen=True)
class QrCode:
    """A QR code with its caption; modules is True where it is dark, quiet
    zone included."""

    caption: str
    payload: str
    modules: np.ndarray


@dataclass(frozen=True)
class WlanPage:
    """The WLAN view (E8): text lines, a smaller note under them (empty
    for none) and the QR codes below."""

    lines: tuple[str, ...]
    codes: tuple[QrCode, ...]
    note: str = ""


@dataclass(frozen=True)
class AimPicture:
    """The Kamera ausrichten view (E6): the newest preview, if any, and a
    line on its age or why there is none; stale marks an old picture."""

    frame: Frame | None
    text: str
    stale: bool


def network_line(state: NetworkState) -> str:
    """The WLAN entry of the status line (E6); the WLAN view says why a
    hotspot came up by itself."""
    automatic = " (automatisch)" if state.fallback else ""
    name = f" „{state.ssid}“" if state.ssid else ""
    address = state.address or UNKNOWN
    return f"WLAN: {state.mode.value}{automatic}{name}, {address}"


def page_status(
    page: ServicePage | None, lines: Sequence[str]
) -> tuple[str, ...]:
    """The status lines a page of the service mode shows (E6, E8): the
    menu and the key test all, the camera picture the camera's, the WLAN
    view none of its own; the power line of an under-voltage each."""
    if page is None or page is ServicePage.KEY_TEST:
        return tuple(lines)
    shown = CAMERA_STATUS if page is ServicePage.AIM else ()
    return tuple(
        line
        for index, line in enumerate(lines)
        if (index == 0 and line.startswith(POWER_STATUS))
        or line.startswith(shown)
    )


def power_line(flags: Throttled | None) -> str | None:
    """The firmware's under-voltage and throttling, short (E6); None
    when neither is set now and there was no under-voltage since boot,
    or the flags are unknown.

    Under-voltage now or since boot leads (POWER_STATUS), with
    "gedrosselt" where the Pi is throttled now. Throttling now without
    under-voltage, most likely from heat, is a plain line; throttling or
    heat that only happened since boot is left out: an enclosed Pi 3B+
    reaches the soft temperature limit of 60 °C easily.
    """
    if flags is None:
        return None
    now = flags.throttled or flags.freq_capped or flags.soft_temp_limit
    if flags.under_voltage:
        throttled = ", gedrosselt" if now else ""
        return f"{POWER_STATUS} Unterspannung jetzt{throttled}!"
    if flags.under_voltage_occurred:
        throttled = ", jetzt gedrosselt" if now else ""
        return f"{POWER_STATUS} Unterspannung seit dem Start{throttled}"
    return THROTTLED_STATUS if now else None


def wifi_payload(ssid: str, password: str) -> str:
    """The de-facto standard text phones read to join a WPA network."""
    return f"WIFI:T:WPA;S:{_wifi_escape(ssid)};P:{_wifi_escape(password)};;"


def _wifi_escape(text: str) -> str:
    # segno's own helper leaves the comma alone, which some readers split on.
    return "".join(f"\\{char}" if char in '\\;,":' else char for char in text)


def web_url(host: str) -> str:
    """The web interface's URL at an address or name
    (docs/web-contract.md)."""
    return f"http://{host}/"


def qr_code(caption: str, payload: str) -> QrCode:
    """Encode payload; error level M survives a smudged screen."""
    matrix = np.array(segno.make_qr(payload, error="m").matrix, dtype=bool)
    return QrCode(caption, payload, np.pad(matrix, QR_QUIET_ZONE))


def wlan_page(state: NetworkState, name: str | None = None) -> WlanPage:
    """E8: mode, network name and the web interface's address, and a QR
    code to open it; in hotspot mode also the password and a QR code to
    join the WLAN. A hotspot that came up by itself at boot says so, and
    why, in the mode's line.

    name is the Pi's .local name (pi.network.local_name). The address
    line shows it, the same in both modes, so it is the one to remember;
    the IP address stays as the note below, for a phone that cannot
    resolve the name. In hotspot mode the QR code opens the IP address:
    it is always 10.42.0.1 and needs no name lookup, so scanning works
    right after joining even where mDNS does not. In client mode it opens
    the name, which survives a new address from the router; an older
    Android that cannot resolve it has the IP address in the note.
    A client without an address is on no network yet: no code to scan.
    An unknown mode with an address (no NetworkManager, as on the Mac, or
    nmcli not answering) is on a network all the same: the code as for a
    client.
    """
    address_url = web_url(state.address) if state.address else None
    name_url = web_url(name) if name else None
    mode = state.mode.value
    if state.fallback:
        mode += f" (automatisch, {state.fallback.value})"
    lines = [f"Modus: {mode}", f"Netzname: {state.ssid or UNKNOWN}"]
    codes = []
    web_target = None
    if state.mode is NetworkMode.HOTSPOT:
        lines.append(f"Passwort: {state.password or UNKNOWN}")
        if state.ssid and state.password:
            payload = wifi_payload(state.ssid, state.password)
            codes.append(qr_code("WLAN verbinden", payload))
        web_target = address_url
    elif address_url:
        # Without an address the Pi is on no network: no code to scan.
        web_target = name_url or address_url
    if web_target:
        codes.append(qr_code("Webinterface öffnen", web_target))
    lines.append(f"Adresse: {name_url or address_url or UNKNOWN}")
    note = f"oder {address_url}" if name_url and address_url else ""
    return WlanPage(tuple(lines), tuple(codes), note)


def live_title(confirmed: bool, today: date, titles: Iterable[str]) -> str:
    """E6: "Live" and the date if the clock is confirmed, else "Live" and
    one more than the highest number of a "Live N" scene, from 1."""
    if confirmed:
        return f"Live {today:%d.%m.%Y}"
    numbers = [
        int(match[1])
        for title in titles
        if (match := _LIVE_NUMBER.fullmatch(title))
    ]
    return f"Live {max(numbers, default=0) + 1}"


def scene_titles(data_dir: Path) -> list[str]:
    """The titles of all scenes on disk, hidden ones included; not of
    dot folders, which are no scenes (new_scene skips them too)."""
    titles = []
    for path in sorted((data_dir / SCENES_DIR).glob(f"*/{SCENE_FILE}")):
        if path.parent.name.startswith("."):
            continue
        try:
            titles.append(read_scene_meta(path).title)
        except SceneError:
            continue
    return titles


def aim_text(age_s: float | None, waited_s: float) -> str:
    """The line under the camera picture (E6).

    age_s is the picture's age, None without one; waited_s how long the
    view has asked for pictures. Only after PREVIEW_STALE_S of asking is
    the recorder said not to answer, so an old picture from an earlier
    request does not raise a false alarm at the start.
    """
    stale = age_s is None or age_s > PREVIEW_STALE_S
    if not stale:
        return f"Kamerabild {ago_text(age_s)}"
    reason = (
        "der Recorder antwortet nicht"
        if waited_s > PREVIEW_STALE_S
        else "warte auf den Recorder"
    )
    if age_s is None:
        return f"Kein Kamerabild – {reason}"
    return f"Veraltet: Bild {ago_text(age_s)} – {reason}"


class Aim:  # pylint: disable=too-many-instance-attributes
    """The player's side of the camera preview (E6 Kamera ausrichten).

    Between start() and stop(), update() asks the recorder for pictures by
    touching the request file and decodes preview.jpg when it changed.
    Other requesters (the web camera page) touch the same file. All of it
    runs in the background thread.

    Ages and waits are taken on the monotonic clock: the system clock the
    recorder stamps files with may jump (network time, no battery clock).
    Only the first picture after start() is aged by it, as nothing else
    tells how old it is. Both clocks are injected for tests.
    """

    def __init__(
        self,
        data_dir: Path,
        decode: Decoder,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._data_dir = data_dir
        self._decode = decode
        self._clock = clock
        self._wall_clock = wall_clock
        # When the view opened; None while it is closed.
        self._since: float | None = None
        self._mtime: float | None = None
        self._frame: Frame | None = None
        # When the picture shown was new, on the monotonic clock.
        self._new_at = 0.0
        # The last problem logged, so a repeat each second is not.
        self._error = ""

    def start(self) -> None:
        """The view opened."""
        self._since = self._clock()
        self._mtime, self._frame = None, None

    def stop(self) -> None:
        """The view closed; the request then lapses within 10 s."""
        self._since = None
        self._mtime, self._frame = None, None

    def update(self) -> AimPicture | None:
        """Keep the request fresh and load a new picture; None when
        closed."""
        if self._since is None:
            return None
        now = self._clock()
        try:
            # The recorder serves a request younger than 10 s; the
            # background thread comes by about once a second.
            (self._data_dir / PREVIEW_REQUEST_FILE).touch()
            preview = self._data_dir / PREVIEW_FILE
            mtime = preview.stat().st_mtime
            if mtime != self._mtime:
                pixels, scale = self._decode(preview.read_bytes())
                height, width = pixels.shape[:2]
                # Any change of the mtime, back or ahead, is a new picture.
                self._new_at = now
                if self._frame is None:
                    self._new_at -= max(0.0, self._wall_clock() - mtime)
                self._frame = Frame(
                    "preview", 0, width, height, pixels, pixels.nbytes, scale
                )
                self._mtime = mtime
            self._error = ""
        except FileNotFoundError:
            pass  # no picture yet
        except (OSError, ValueError) as error:
            if str(error) != self._error:
                logger.warning("camera preview: %s", error)
            self._error = str(error)
        age = None if self._frame is None else now - self._new_at
        stale = age is not None and age > PREVIEW_STALE_S
        return AimPicture(self._frame, aim_text(age, now - self._since), stale)


# A few missed rewrites, so a slow tick is not taken for a dead recorder.
_STATUS_STALE_S = 3 * STATUS_REWRITE_S

_RECORDER_STATES = {
    "recording": "nimmt auf",
    "paused": "pausiert",
    "no_live_scene": "keine Live-Szene",
    "disk_low": "pausiert, Speicher knapp",
    "disk_error": "pausiert, freier Speicher unbekannt",
    "camera_error": "Kamerafehler",
    "write_error": "Schreibfehler",
    "error": "Fehler",
    "stopped": "beendet",
}


def recorder_lines(
    status: dict[str, Any] | None,
    status_age_s: float | None,
    age_s: float | None,
) -> tuple[str, ...]:
    """The recorder's status for the service screen (E6), in German.

    status is recorder-status.json, None if it is missing or unreadable,
    status_age_s the age of that file; age_s is how long ago the live
    scene's newest frame arrived.
    """
    if status is None:
        return ("Recorder-Status fehlt",)
    state, error = status.get("state"), status.get("last_error")
    # A state of a newer recorder is shown as it is.
    state_text = (
        _RECORDER_STATES.get(state, state) if isinstance(state, str) else None
    ) or UNKNOWN
    # A recorder that hangs or died leaves its last state in the file;
    # only a clean exit says so itself.
    if (
        state != "stopped"
        and status_age_s is not None
        and status_age_s > _STATUS_STALE_S
    ):
        state_text = f"meldet sich nicht (zuletzt: {state_text})"
    lines = [
        f"Recorder: {state_text}",
        f"Letzte Aufnahme: {UNKNOWN if age_s is None else ago_text(age_s)}",
    ]
    if isinstance(error, str) and error:
        lines.append(f"Letzter Fehler: {error}")
    return tuple(lines)


def status_clock_confirmed(
    status: dict[str, Any] | None, status_age_s: float | None
) -> bool:
    """Whether the recorder's status file vouches for the clock now (L9).

    The player has no check of its own: the recorder asks timedatectl,
    with or without captures, and writes the answer as clock_confirmed.
    Only a fresh status counts, so after a reboot without a running
    recorder the old file does not vouch for a clock that may be wrong.
    """
    return (
        status is not None
        and status.get("clock_confirmed") is True
        and status_age_s is not None
        and status_age_s <= _STATUS_STALE_S
    )


# How long the service screen shows zm update's last state. An update
# takes minutes, on a Pi 3 more; an older state is history.
UPDATE_SHOWN_S = 3600.0
# An outcome of an update the service mode started, this young, opens the
# service mode once, so whoever pressed Update sees how it went: the
# player restarts on the way and comes back in playback.
UPDATE_OPEN_S = 900.0
# The kernel's, read by zm for update-status.json too.
BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")
UPTIME_FILE = Path("/proc/uptime")

_UPDATE_STEPS = {
    "fetch": "lädt den neuesten Stand …",
    "install": "installiert {commit} …",
    "restart": "startet neu mit {commit} …",
    "check": "prüft {commit} …",
}
_UPDATE_OUTCOMES = ("current", "done", "refused", "failed")
# zm update's codes (zm, refuse_update and fail_update), in short German;
# the reason zm gives is English and long, shown only for a code a newer
# zm brings.
_UPDATE_REFUSED = {
    "dirty": "lokale Änderungen auf dem Pi",
    "desktop": "Player läuft nicht",
    "install": "erst ./zm install",
    "lost": "Commit nur auf dem Pi",
    "lock": "main ohne requirements.lock",
    "git": "git-Fehler",
}
_UPDATE_FAILED = {
    "pip": "pip-Installation",
    "stop": "Dienste hielten nicht an",
    "checkout": "git checkout",
    "venv": "Umgebung nicht umgeschaltet",
    "migrate": "Datenmigration",
    "start": "Dienste starteten nicht",
    "player": "neuer Player lief nicht",
    "web": "Webinterface antwortete nicht",
    "interrupted": "abgebrochen",
}
_REASON_CHARS = 50


@dataclass(frozen=True)
class UpdateStatus:
    """update-status.json as the player reads it.

    fields is the JSON object zm update wrote (zm, report_update); mtime
    names this version of it; age_s is how long ago it was written, None
    where that cannot be told; this_boot is False for a file from a boot
    before this one. The Pi has no clock that survives a power cut, so
    within a boot the age comes from the uptime zm wrote, across boots
    there is none.
    """

    fields: dict[str, Any]
    mtime: float
    age_s: float | None
    this_boot: bool

    @property
    def key(self) -> str:
        """Tells one written status from the next."""
        return f"{self.fields.get('boot')}:{self.mtime!r}"

    def outcome_to_open(self) -> bool:
        """Whether this is how an update the service mode started came
        out, young enough to open the service mode for (UPDATE_OPEN_S)."""
        return (
            self.this_boot
            and self.fields.get("by") == "service-mode"
            and self.fields.get("state") in _UPDATE_OUTCOMES
            and self.age_s is not None
            and self.age_s <= UPDATE_OPEN_S
        )


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return None


def boot_id() -> str | None:
    """This boot's id, None where there is none (the Mac)."""
    return _read_text(BOOT_ID_FILE) or None


def uptime_s() -> float | None:
    """Seconds since this boot, None where unknown."""
    return _seconds((_read_text(UPTIME_FILE) or "").partition(" ")[0])


def _seconds(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_update_status(
    data_dir: Path,
    boot: str | None = None,
    uptime: float | None = None,
    now: float | None = None,
) -> UpdateStatus | None:
    """update-status.json, which zm update rewrites at each step; None if
    it is missing or unreadable. boot and uptime are this boot's id and
    seconds since it (boot_id(), uptime_s()); now is time.time()."""
    path = data_dir / UPDATE_STATUS_FILE
    try:
        mtime = path.stat().st_mtime
        fields = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(fields, dict):
        return None
    written_in = fields.get("boot") or None
    if boot is not None and written_in is not None and written_in != boot:
        return UpdateStatus(fields, mtime, None, this_boot=False)
    written_at = _seconds(fields.get("uptime"))
    if boot is not None and uptime is not None and written_at is not None:
        age_s = uptime - written_at
    else:
        age_s = (time.time() if now is None else now) - mtime
    # A clock set back after the file was written tells nothing.
    return UpdateStatus(fields, mtime, age_s if age_s >= 0 else None, True)


def update_line(
    update: UpdateStatus | None, uptime: float | None = None
) -> str:
    """zm update's state for the "Letzte Aktion" line, in German; empty if
    there is none or it is older than UPDATE_SHOWN_S.

    One from an earlier boot shows only if it was still running: it was
    cut off, by a power cut or a reboot, and only while this boot is
    younger than UPDATE_SHOWN_S (uptime, seconds since it).
    """
    if update is None:
        return ""
    fields = update.fields
    if not update.this_boot:
        cut_off = fields.get("state") == "running"
        young = uptime is None or uptime <= UPDATE_SHOWN_S
        return (
            "Update abgebrochen, der Pi startete neu"
            if cut_off and young
            else ""
        )
    if update.age_s is None or update.age_s > UPDATE_SHOWN_S:
        return ""
    if fields.get("state") in ("refused", "failed"):
        return _update_failure(fields)
    return _update_progress(fields)


def _update_progress(fields: dict[str, Any]) -> str:
    state = fields.get("state")
    commit = str(fields.get("commit") or UNKNOWN)
    if state == "running":
        step = _UPDATE_STEPS.get(str(fields.get("step")), "läuft …")
        return f"Update: {step.format(commit=commit)}"
    if state == "current":
        return f"Update: schon auf dem neuesten Stand ({commit})"
    if state == "done":
        install = (
            ", ./zm install nötig" if fields.get("install") == "yes" else ""
        )
        return f"Update: jetzt auf {commit}{install}"
    return ""


def _short_reason(fields: dict[str, Any]) -> str:
    reason = str(fields.get("reason") or UNKNOWN)
    if len(reason) <= _REASON_CHARS:
        return reason
    return reason[: _REASON_CHARS - 1].rstrip() + "…"


def _update_failure(fields: dict[str, Any]) -> str:
    code = fields.get("code")
    if fields.get("state") == "refused":
        if code == "fetch":
            return "Update fehlgeschlagen: kein Internet (Hotspot?)"
        what = _UPDATE_REFUSED.get(str(code)) or _short_reason(fields)
        return f"Update abgelehnt: {what}"
    what = _UPDATE_FAILED.get(str(code)) or _short_reason(fields)
    commit = str(fields.get("commit") or UNKNOWN)
    back = fields.get("back")
    if back == "yes":
        return f"Update fehlgeschlagen ({what}), zurück auf {commit}"
    if back == "unchanged":
        return f"Update fehlgeschlagen ({what}), nichts geändert"
    return f"Update fehlgeschlagen ({what}), Zurückgehen auch: ./zm logs"


def clock_line(now: datetime) -> str:
    """The time entry of the status line (E6), shown only while the clock
    is unconfirmed: then the time may be wrong."""
    return f"Uhrzeit: {now:%d.%m.%Y %H:%M}, unbestätigt"


def gigabytes(size: int) -> str:
    """A byte count in German, as "1,5 GB"."""
    return f"{size / 1e9:.1f} GB".replace(".", ",")


def join_line(join: JoinOutcome | None) -> str:
    """The last join of a new WLAN from the web interface (E8) for the
    "Letzte Aktion" line, in German; empty without one. Its file is gone
    at every boot; no age counts, as NTP may set the clock after a join
    (a Pi 3 has no clock of its own)."""
    if join is None:
        return ""
    name = f"WLAN „{join.ssid}“" if join.ssid else "WLAN"
    if join.state is JoinState.JOINING:
        return f"Wechsel ins {name} läuft …"
    if join.state is JoinState.CONNECTED:
        return f"{name} verbunden"
    reason = (join.reason or JoinReason.FAILED).value
    return f"{name}: {reason}, Hotspot wieder an"
