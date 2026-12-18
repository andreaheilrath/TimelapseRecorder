"""The service mode's content off the render loop (step 5.2, 5.3): E6, E8."""

import json
import logging
import os
from datetime import date, datetime

import numpy as np
import pytest

from zeitmaschine.core.scenes.format import (
    PREVIEW_FILE,
    PREVIEW_REQUEST_FILE,
    SCENES_DIR,
    SceneMeta,
    write_scene_meta,
)
from zeitmaschine.pi.network import (
    Fallback,
    JoinOutcome,
    JoinReason,
    JoinState,
    NetworkMode,
    NetworkState,
)
from zeitmaschine.pi.power import Throttled
from zeitmaschine.player.service import (
    POWER_STATUS,
    QR_QUIET_ZONE,
    STATUS_DROPS,
    THROTTLED_STATUS,
    Aim,
    UpdateStatus,
    aim_text,
    clock_line,
    join_line,
    live_title,
    network_line,
    page_status,
    power_line,
    qr_code,
    read_update_status,
    scene_titles,
    status_clock_confirmed,
    update_line,
    web_url,
    wifi_payload,
    wlan_page,
)
from zeitmaschine.player.view import ServicePage

HOTSPOT = NetworkState(
    NetworkMode.HOTSPOT, "Zeitmaschine", "10.42.0.1", "geheim"
)
CLIENT = NetworkState(NetworkMode.CLIENT, "Atelier", "192.168.1.20")
AUTOMATIC = NetworkState(
    NetworkMode.HOTSPOT,
    "Zeitmaschine",
    "10.42.0.1",
    "geheim",
    Fallback.NO_NETWORK,
)


# --- WLAN (E8) -------------------------------------------------------------


@pytest.mark.parametrize(
    ("ssid", "password", "payload"),
    [
        pytest.param("Zeit", "abc", "WIFI:T:WPA;S:Zeit;P:abc;;", id="plain"),
        pytest.param("a;b", "c;d", r"WIFI:T:WPA;S:a\;b;P:c\;d;;", id="semi"),
        pytest.param("a,b", "c,d", r"WIFI:T:WPA;S:a\,b;P:c\,d;;", id="comma"),
        pytest.param("a:b", "c:d", r"WIFI:T:WPA;S:a\:b;P:c\:d;;", id="colon"),
        pytest.param("a\\b", "c\\", r"WIFI:T:WPA;S:a\\b;P:c\\;;", id="bslash"),
        pytest.param('a"b', '"', r"WIFI:T:WPA;S:a\"b;P:\";;", id="quote"),
        pytest.param("Zeit äö", "ß", "WIFI:T:WPA;S:Zeit äö;P:ß;;", id="utf8"),
    ],
)
def test_e8_wifi_payload_escapes_the_special_characters(
    ssid, password, payload
):
    assert wifi_payload(ssid, password) == payload


def test_e8_the_web_interface_url_is_the_address_on_port_80():
    assert web_url("10.42.0.1") == "http://10.42.0.1/"


@pytest.mark.parametrize(
    ("state", "lines", "note", "codes"),
    [
        pytest.param(
            HOTSPOT,
            (
                "Modus: Hotspot",
                "Netzname: Zeitmaschine",
                "Passwort: geheim",
                "Adresse: http://zeitmaschine.local/",
            ),
            "oder http://10.42.0.1/",
            (
                ("WLAN verbinden", "WIFI:T:WPA;S:Zeitmaschine;P:geheim;;"),
                ("Webinterface öffnen", "http://10.42.0.1/"),
            ),
            id="hotspot",
        ),
        pytest.param(
            AUTOMATIC,
            (
                "Modus: Hotspot (automatisch, kein bekanntes WLAN gefunden)",
                "Netzname: Zeitmaschine",
                "Passwort: geheim",
                "Adresse: http://zeitmaschine.local/",
            ),
            "oder http://10.42.0.1/",
            (
                ("WLAN verbinden", "WIFI:T:WPA;S:Zeitmaschine;P:geheim;;"),
                ("Webinterface öffnen", "http://10.42.0.1/"),
            ),
            id="hotspot-automatic",
        ),
        pytest.param(
            CLIENT,
            (
                "Modus: Client",
                "Netzname: Atelier",
                "Adresse: http://zeitmaschine.local/",
            ),
            "oder http://192.168.1.20/",
            (("Webinterface öffnen", "http://zeitmaschine.local/"),),
            id="client",
        ),
        pytest.param(
            NetworkState(NetworkMode.CLIENT),
            (
                "Modus: Client",
                "Netzname: —",
                "Adresse: http://zeitmaschine.local/",
            ),
            "",
            (),
            id="client-joining",
        ),
        pytest.param(
            NetworkState(),
            (
                "Modus: unbekannt",
                "Netzname: —",
                "Adresse: http://zeitmaschine.local/",
            ),
            "",
            (),
            id="unknown",
        ),
        pytest.param(
            NetworkState(address="192.168.1.20"),
            (
                "Modus: unbekannt",
                "Netzname: —",
                "Adresse: http://zeitmaschine.local/",
            ),
            "oder http://192.168.1.20/",
            (("Webinterface öffnen", "http://zeitmaschine.local/"),),
            id="unknown-with-address",
        ),
    ],
)
def test_e8_wlan_view_shows_the_web_qr_code_and_in_hotspot_the_join_code(
    state, lines, note, codes
):
    page = wlan_page(state, "zeitmaschine.local")

    assert page.lines == lines
    assert page.note == note
    assert tuple((code.caption, code.payload) for code in page.codes) == codes


@pytest.mark.parametrize(
    ("state", "address", "codes"),
    [
        pytest.param(HOTSPOT, "Adresse: http://10.42.0.1/", 2, id="hotspot"),
        pytest.param(CLIENT, "Adresse: http://192.168.1.20/", 1, id="client"),
        pytest.param(NetworkState(), "Adresse: —", 0, id="unknown"),
    ],
)
def test_e8_without_a_name_the_wlan_view_shows_the_ip_address(
    state, address, codes
):
    page = wlan_page(state, None)

    assert page.lines[-1] == address
    assert page.note == ""
    assert len(page.codes) == codes
    if codes:
        assert page.codes[-1].payload == address.removeprefix("Adresse: ")


def test_e8_a_qr_code_has_dark_modules_inside_a_light_quiet_zone():
    modules = qr_code("x", "http://10.42.0.1/").modules

    inner = modules[QR_QUIET_ZONE:-QR_QUIET_ZONE, QR_QUIET_ZONE:-QR_QUIET_ZONE]
    assert inner.any() and not inner.all()
    assert modules.sum() == inner.sum()


@pytest.mark.parametrize(
    ("state", "line"),
    [
        pytest.param(
            HOTSPOT, "WLAN: Hotspot „Zeitmaschine“, 10.42.0.1", id="hotspot"
        ),
        pytest.param(
            AUTOMATIC,
            "WLAN: Hotspot (automatisch) „Zeitmaschine“, 10.42.0.1",
            id="hotspot-automatic",
        ),
        pytest.param(
            CLIENT, "WLAN: Client „Atelier“, 192.168.1.20", id="client"
        ),
        pytest.param(NetworkState(), "WLAN: unbekannt, —", id="unknown"),
    ],
)
def test_e6_status_line_shows_wlan_mode_and_address(state, line):
    assert network_line(state) == line


# --- Clock and new live scene (E6, L9) -------------------------------------


@pytest.mark.parametrize(
    ("status", "status_age_s", "confirmed"),
    [
        pytest.param({"clock_confirmed": True}, 10.0, True, id="confirmed"),
        pytest.param({"clock_confirmed": False}, 10.0, False, id="not"),
        pytest.param({"clock_confirmed": "yes"}, 10.0, False, id="garbage"),
        pytest.param(
            {"last_capture_wall_confirmed": True},
            10.0,
            False,
            id="a-capture-alone-does-not-count",
        ),
        pytest.param(None, None, False, id="no-status"),
        pytest.param({"clock_confirmed": True}, 181.0, False, id="stale"),
    ],
)
def test_l9_the_clock_counts_as_confirmed_only_by_a_fresh_recorder(
    status, status_age_s, confirmed
):
    assert status_clock_confirmed(status, status_age_s) is confirmed


def test_e6_the_time_line_says_the_clock_is_unconfirmed():
    # The status shows it only then (app._read_status).
    line = clock_line(datetime(2026, 12, 4, 9, 5))

    assert line == "Uhrzeit: 04.12.2026 09:05, unbestätigt"


@pytest.mark.parametrize(
    ("page", "shown"),
    [
        pytest.param(None, slice(None), id="menu"),
        pytest.param(ServicePage.KEY_TEST, slice(None), id="key-test"),
        pytest.param(ServicePage.AIM, [0, 4, 5, 6], id="aim"),
        pytest.param(ServicePage.WLAN, [0], id="wlan"),
    ],
)
def test_e6_e8_each_page_shows_its_status_lines(page, shown):
    lines = (
        "Strom: Unterspannung jetzt!",
        "Version 0.5.0",
        "Frei: 12,0 GB",
        "WLAN: Hotspot „Zeitmaschine“, 10.42.0.1",
        "Recorder: nimmt auf",
        "Letzte Aufnahme: vor 3 Sekunden",
        "Letzter Fehler: camera: unplugged",
        "Letzte Aktion: Hotspot einschalten erledigt",
    )
    expected = (
        lines[shown]
        if isinstance(shown, slice)
        else tuple(lines[i] for i in shown)
    )

    assert page_status(page, lines) == expected


@pytest.mark.parametrize(
    "page", [ServicePage.AIM, ServicePage.WLAN], ids=["aim", "wlan"]
)
def test_e6_e8_other_pages_leave_out_heat_throttling(page):
    lines = ("Jetzt gedrosselt", "Recorder-Status fehlt")

    shown = page_status(page, lines)

    assert "Jetzt gedrosselt" not in shown
    assert shown == (() if page is ServicePage.WLAN else lines[1:])
    assert not page_status(page, ())


BOOT = "6f1c2d3e-4a5b-4c6d-8e7f-9a0b1c2d3e4f"


def written(fields, age_s=10.0, this_boot=True):
    """An update status as read_update_status would give it."""
    return UpdateStatus(fields, 1000.0, age_s, this_boot)


@pytest.mark.parametrize(
    "fields, line",
    [
        pytest.param(
            {"state": "running", "step": "fetch"},
            "Update: lädt den neuesten Stand …",
            id="fetch",
        ),
        pytest.param(
            {"state": "running", "step": "install", "commit": "bbbbbbb"},
            "Update: installiert bbbbbbb …",
            id="install",
        ),
        pytest.param(
            {"state": "running", "step": "check", "commit": "bbbbbbb"},
            "Update: prüft bbbbbbb …",
            id="check",
        ),
        pytest.param(
            {"state": "running", "step": "newer"},
            "Update: läuft …",
            id="step-of-a-newer-zm",
        ),
        pytest.param(
            {"state": "current", "commit": "aaaaaaa"},
            "Update: schon auf dem neuesten Stand (aaaaaaa)",
            id="current",
        ),
        pytest.param(
            {"state": "done", "commit": "bbbbbbb", "install": "no"},
            "Update: jetzt auf bbbbbbb",
            id="done",
        ),
        pytest.param(
            {"state": "done", "commit": "bbbbbbb", "install": "yes"},
            "Update: jetzt auf bbbbbbb, ./zm install nötig",
            id="done-install-needed",
        ),
        pytest.param(
            {"state": "refused", "code": "dirty", "reason": "local changes"},
            "Update abgelehnt: lokale Änderungen auf dem Pi",
            id="dirty",
        ),
        pytest.param(
            {"state": "refused", "code": "fetch", "reason": "could not …"},
            "Update fehlgeschlagen: kein Internet (Hotspot?)",
            id="no-internet",
        ),
        pytest.param(
            {"state": "refused", "code": "lost", "reason": "commit c …"},
            "Update abgelehnt: Commit nur auf dem Pi",
            id="lost",
        ),
        pytest.param(
            {"state": "refused", "code": "newer", "reason": "x" * 80},
            f"Update abgelehnt: {'x' * 49}…",
            id="code-of-a-newer-zm",
        ),
        pytest.param(
            {
                "state": "failed",
                "code": "player",
                "reason": "no heartbeat",
                "commit": "aaaaaaa",
                "back": "yes",
            },
            "Update fehlgeschlagen (neuer Player lief nicht), zurück auf"
            " aaaaaaa",
            id="rolled-back",
        ),
        pytest.param(
            {"state": "failed", "code": "pip", "back": "unchanged"},
            "Update fehlgeschlagen (pip-Installation), nichts geändert",
            id="nothing-changed",
        ),
        pytest.param(
            {
                "state": "failed",
                "code": "start",
                "commit": "aaaaaaa",
                "back": "no",
                "failed": "a service did not start",
            },
            "Update fehlgeschlagen (Dienste starteten nicht), Zurückgehen"
            " auch: ./zm logs",
            id="going-back-failed",
        ),
        pytest.param({"state": "newer"}, "", id="state-of-a-newer-zm"),
    ],
)
def test_the_status_line_says_how_zm_update_goes(fields, line):
    assert update_line(written(fields)) == line


@pytest.mark.parametrize(
    "update",
    [
        pytest.param(None, id="no-update-yet"),
        pytest.param(written({"state": "done"}, 3601.0), id="an-hour-ago"),
        pytest.param(written({"state": "done"}, None), id="age-unknown"),
    ],
)
def test_no_update_line_without_a_recent_update(update):
    assert update_line(update) == ""


@pytest.mark.parametrize(
    "state, uptime, line",
    [
        pytest.param(
            "running",
            60.0,
            "Update abgebrochen, der Pi startete neu",
            id="cut-off",
        ),
        pytest.param("running", 3700.0, "", id="cut-off-an-hour-into-boot"),
        pytest.param("done", 60.0, "", id="done-before-the-reboot"),
    ],
)
def test_an_update_status_from_an_earlier_boot(state, uptime, line):
    """No clock survives a power cut: only a cut-off update is told."""
    update = written({"state": state, "commit": "b"}, None, this_boot=False)

    assert update_line(update, uptime) == line


def write_status(directory, fields, mtime=1000.0):
    """update-status.json with FIELDS, last written at MTIME."""
    path = directory / "update-status.json"
    path.write_text(json.dumps(fields))
    os.utime(path, (mtime, mtime))


@pytest.mark.parametrize(
    "fields, boot, uptime, now, age_s, this_boot",
    [
        pytest.param(
            {"boot": BOOT, "uptime": "100.00"},
            BOOT,
            160.0,
            9e9,  # the wall clock jumped: the uptime counts
            60.0,
            True,
            id="by-uptime",
        ),
        pytest.param(
            {"boot": "another boot", "uptime": "100.00"},
            BOOT,
            160.0,
            1060.0,
            None,
            False,
            id="earlier-boot",
        ),
        pytest.param({}, None, None, 1060.0, 60.0, True, id="by-mtime"),
        pytest.param({}, None, None, 900.0, None, True, id="clock-set-back"),
    ],
)
def test_reading_the_update_status_ages_it_by_this_boots_clock(
    tmp_path, fields, boot, uptime, now, age_s, this_boot
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    write_status(tmp_path, {"state": "done"} | fields)

    update = read_update_status(tmp_path, boot, uptime, now)

    assert (update.age_s, update.this_boot) == (age_s, this_boot)


@pytest.mark.parametrize(
    "fields, age_s, opens",
    [
        pytest.param({"state": "done"}, 60.0, True, id="done"),
        pytest.param({"state": "failed"}, 60.0, True, id="failed"),
        pytest.param({"state": "running"}, 60.0, False, id="running"),
        pytest.param({"state": "done"}, 901.0, False, id="too-old"),
        pytest.param({"state": "done", "by": None}, 60.0, False, id="by-hand"),
    ],
)
def test_an_outcome_of_the_service_modes_update_opens_it(fields, age_s, opens):
    update = written({"by": "service-mode"} | fields, age_s)

    assert update.outcome_to_open() is opens


@pytest.mark.parametrize(
    "text", ["", '{"state": "run', "[1, 2]"], ids=["empty", "cut", "list"]
)
def test_an_unreadable_update_status_is_none(tmp_path, text):
    (tmp_path / "update-status.json").write_text(text)

    assert read_update_status(tmp_path) is None


@pytest.mark.parametrize(
    ("confirmed", "titles", "title"),
    [
        pytest.param(True, ["Live 4"], "Live 04.12.2026", id="confirmed-date"),
        pytest.param(False, [], "Live 1", id="first-number"),
        pytest.param(
            False,
            ["Live 1", "Live 3", "Wolken", "Live 04.12.2026"],
            "Live 4",
            id="after-the-highest",
        ),
        pytest.param(
            False,
            ["Live", "Live 2b", "Lives 9", "live 7", "Live 10 neu"],
            "Live 1",
            id="only-live-and-a-number-count",
        ),
        pytest.param(False, ["Live \u0663"], "Live 1", id="only-ascii-digits"),
    ],
)
def test_e6_new_live_scene_title_is_the_date_or_a_running_number(
    confirmed, titles, title
):
    assert live_title(confirmed, date(2026, 12, 4), titles) == title


def test_e6_the_running_number_counts_hidden_scenes_not_dot_folders(
    tmp_path,
):
    for slug, title, hidden in (
        ("live-2", "Live 2", True),
        ("wolken", "Wolken", False),
        (".trash-x", "Live 9", False),
    ):
        scene_dir = tmp_path / SCENES_DIR / slug
        scene_dir.mkdir(parents=True)
        write_scene_meta(
            scene_dir, SceneMeta(title, False, 30.0, hidden=hidden)
        )
    (tmp_path / SCENES_DIR / "broken").mkdir()

    assert scene_titles(tmp_path) == ["Live 2", "Wolken"]


# --- Kamera ausrichten (E6) ------------------------------------------------


class FakeClocks:
    """The monotonic and the system clock, set by hand."""

    def __init__(self):
        self.mono = 500.0
        self.now = 1_000_000.0

    def monotonic(self):
        """The fake monotonic clock."""
        return self.mono

    def wall(self):
        """The fake system clock."""
        return self.now

    def advance(self, seconds):
        """Let time pass on both clocks."""
        self.mono += seconds
        self.now += seconds


def fake_decode(data):
    """A 2 x 2 picture filled with the file's first byte."""
    return np.full((2, 2, 3), data[0], np.uint8), 1.0


@pytest.fixture(name="wall")
def fixture_wall():
    """Hand-set clocks."""
    return FakeClocks()


@pytest.fixture(name="aim")
def fixture_aim(tmp_path, wall):
    """The aim view's background side on an empty data folder."""
    return Aim(tmp_path, fake_decode, wall.monotonic, wall.wall)


def write_preview(data_dir, level, mtime):
    """A fake preview.jpg of one byte value, stamped mtime."""
    path = data_dir / PREVIEW_FILE
    path.write_bytes(bytes([level]))
    os.utime(path, (mtime, mtime))


def test_e6_aim_touches_the_request_while_open_and_not_after_stop(
    aim, tmp_path
):
    request = tmp_path / PREVIEW_REQUEST_FILE
    assert aim.update() is None
    assert not request.exists()

    aim.start()
    aim.update()
    os.utime(request, (0, 0))
    aim.update()
    touched = request.stat().st_mtime
    aim.stop()
    os.utime(request, (0, 0))

    assert aim.update() is None
    assert touched > 0
    assert request.stat().st_mtime == 0


def test_e6_aim_shows_the_newest_preview(aim, tmp_path, wall):
    aim.start()
    write_preview(tmp_path, 10, wall.now)
    first = aim.update().frame
    write_preview(tmp_path, 20, wall.now + 1)
    wall.advance(1)

    second = aim.update().frame

    assert first.pixels[0, 0, 0] == 10
    assert second.pixels[0, 0, 0] == 20
    assert aim.update().frame is second  # decoded once per new picture


@pytest.mark.parametrize(
    ("age_s", "expected"),
    [
        pytest.param(1.0, (False, "Kamerabild vor 1 Sekunde"), id="fresh"),
        pytest.param(5.0, (False, "Kamerabild vor 5 Sekunden"), id="at-5-s"),
        pytest.param(
            7.0,
            (
                True,
                "Veraltet: Bild vor 7 Sekunden – der Recorder antwortet nicht",
            ),
            id="stale",
        ),
    ],
)
def test_e6_aim_marks_a_picture_older_than_5_s_stale(
    aim, tmp_path, wall, age_s, expected
):
    write_preview(tmp_path, 10, wall.now)
    aim.start()
    wall.advance(age_s)

    picture = aim.update()

    assert (picture.stale, picture.text) == expected


def jump(wall, seconds):
    """The system clock alone is set, as network time does."""
    wall.now += seconds


def write_at(offset_s):
    """A new preview stamped offset_s from the system clock."""
    return lambda wall, data_dir: write_preview(
        data_dir, 20, wall.now + offset_s
    )


def jump_by(seconds):
    """The system clock alone is set, as network time does."""
    return lambda wall, _: jump(wall, seconds)


# Steps: a number lets that many seconds pass on both clocks.
@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        pytest.param(
            [write_at(3600)],
            (False, "Kamerabild vor 1 Sekunde"),
            id="ahead-of-the-clock-is-new",
        ),
        pytest.param(
            [write_at(3600), 7],
            (
                True,
                "Veraltet: Bild vor 7 Sekunden – der Recorder antwortet nicht",
            ),
            id="ahead-of-the-clock-ages",
        ),
        pytest.param(
            [write_at(0), 3, write_at(-3600)],
            (False, "Kamerabild vor 1 Sekunde"),
            id="mtime-going-back-is-new",
        ),
        pytest.param(
            [write_at(0), 2, jump_by(3600), 2],
            (False, "Kamerabild vor 4 Sekunden"),
            id="clock-jumps-ahead-unchanged",
        ),
        pytest.param(
            [write_at(0), 2, jump_by(-3600), 4],
            (
                True,
                "Veraltet: Bild vor 6 Sekunden – der Recorder antwortet nicht",
            ),
            id="clock-set-back-unchanged",
        ),
    ],
)
def test_e6_aim_ages_the_picture_on_the_monotonic_clock(
    aim, tmp_path, wall, steps, expected
):
    aim.start()
    for step in steps:
        if callable(step):
            step(wall, tmp_path)
        else:
            wall.advance(step)
        aim.update()

    picture = aim.update()

    assert (picture.stale, picture.text) == expected


@pytest.mark.parametrize("jump_s", [3600, -3600])
def test_e6_aim_waits_on_the_monotonic_clock(aim, wall, jump_s):
    aim.start()
    jump(wall, jump_s)

    assert aim.update().text == "Kein Kamerabild – warte auf den Recorder"


@pytest.mark.parametrize(
    ("age_s", "waited_s", "text"),
    [
        pytest.param(
            None, 1.0, "Kein Kamerabild – warte auf den Recorder", id="asking"
        ),
        pytest.param(
            None,
            6.0,
            "Kein Kamerabild – der Recorder antwortet nicht",
            id="no-answer",
        ),
        pytest.param(
            3600.0,
            1.0,
            "Veraltet: Bild vor 60 Minuten – warte auf den Recorder",
            id="old-picture-at-the-start",
        ),
    ],
)
def test_e6_aim_says_why_there_is_no_current_picture(age_s, waited_s, text):
    assert aim_text(age_s, waited_s) == text


def test_e6_aim_writes_nothing_but_the_request(aim, tmp_path, wall):
    write_preview(tmp_path, 10, wall.now)
    aim.start()
    for _ in range(3):
        aim.update()
        wall.advance(1)
    aim.stop()

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        PREVIEW_REQUEST_FILE,
        PREVIEW_FILE,
    ]


def test_e6_aim_logs_an_unreadable_preview_once_and_goes_on(
    tmp_path, wall, caplog
):
    def broken(_):
        raise ValueError("not a JPEG")

    aim = Aim(tmp_path, broken, wall.monotonic, wall.wall)
    write_preview(tmp_path, 10, wall.now)
    aim.start()

    with caplog.at_level(logging.WARNING, logger="zeitmaschine.player.service"):
        pictures = [aim.update() for _ in range(3)]

    assert [p.frame for p in pictures] == [None] * 3
    assert caplog.text.count("not a JPEG") == 1


@pytest.mark.parametrize(
    "bits, line",
    [
        (0x50005, "Strom: Unterspannung jetzt, gedrosselt!"),
        (0x10001, "Strom: Unterspannung jetzt!"),
        (0x50000, "Strom: Unterspannung seit dem Start"),
        (0x50004, "Strom: Unterspannung seit dem Start, jetzt gedrosselt"),
    ],
)
def test_e6_power_line_says_under_voltage_and_throttling_short(bits, line):
    assert power_line(Throttled.of(bits)) == line
    assert line.startswith(POWER_STATUS)


@pytest.mark.parametrize(
    "bits",
    # Throttled, capped, soft temperature limit now; each as heat alone.
    [0x40004, 0x20002, 0x80008, 0xA000A, 0x4],
)
def test_e6_throttling_now_without_under_voltage_is_a_plain_line(bits):
    line = power_line(Throttled.of(bits))

    assert line == THROTTLED_STATUS == "Jetzt gedrosselt"
    assert not line.startswith(POWER_STATUS)
    assert THROTTLED_STATUS in STATUS_DROPS


@pytest.mark.parametrize(
    "flags",
    [
        None,
        Throttled.of(0),
        # An enclosed Pi 3B+ past 60 °C at some point; heat since boot.
        Throttled.of(0x80000),
        Throttled.of(0xE0000),
    ],
)
def test_e6_no_power_line_when_nothing_is_set_or_known(flags):
    assert power_line(flags) is None


@pytest.mark.parametrize(
    "join, line",
    [
        (None, ""),
        (
            JoinOutcome("Atelier", JoinState.JOINING, None, 0.0),
            "Wechsel ins WLAN „Atelier“ läuft …",
        ),
        (
            JoinOutcome("Atelier", JoinState.CONNECTED, None, 0.0),
            "WLAN „Atelier“ verbunden",
        ),
        (
            JoinOutcome(
                "Atelier", JoinState.FAILED, JoinReason.WRONG_PASSWORD, 0.0
            ),
            "WLAN „Atelier“: Passwort falsch, Hotspot wieder an",
        ),
        (
            JoinOutcome("", JoinState.FAILED, JoinReason.INVALID, 0.0),
            "WLAN: ungültiger Name oder ungültiges Passwort, Hotspot wieder an",
        ),
    ],
)
def test_e8_the_last_action_line_tells_how_the_web_join_went(join, line):
    assert join_line(join) == line
