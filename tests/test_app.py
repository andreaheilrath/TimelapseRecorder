# One module for the player loop; its rules share the fakes.
# pylint: disable=too-many-lines
"""The player loop on the offscreen driver (step 2.4): E6, E7, O1, P1, P2."""

import dataclasses
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import date

import numpy as np
import pygame
import pytest
import simplejpeg

from zeitmaschine.core.config import Config
from zeitmaschine.core.events import Button, KeyEvent, RawEvent, ServiceKey
from zeitmaschine.core.params import Params
from zeitmaschine.core.player_settings import (
    PLAYER_FILE,
    OverlaySettings,
    PlayerSettings,
    Visibility,
    write_settings,
)
from zeitmaschine.core.scenes.catalog import Catalog
from zeitmaschine.core.scenes.edit import live_scenes
from zeitmaschine.core.scenes.format import (
    DEFAULT_INTERVAL_S,
    FRAMES_FILE,
    HEARTBEAT_FILE,
    MAX_INTERVAL_S,
    PREVIEW_REQUEST_FILE,
    SCENES_DIR,
    STATUS_FILE,
    UPDATE_SHOWN_FILE,
    UPDATE_STATUS_FILE,
    FrameEntry,
    SceneMeta,
    append_frame,
    create_frames_file,
    write_data_version,
    write_scene_meta,
)
from zeitmaschine.pi import system
from zeitmaschine.pi.network import (
    JoinOutcome,
    JoinReason,
    JoinState,
    NetworkMode,
    NetworkState,
)
from zeitmaschine.pi.system import Actions
from zeitmaschine.player import app
from zeitmaschine.player.app import Player
from zeitmaschine.player.bench import (
    _AtMax,
    _p1_line,
    _p1_passed,
    _Rewinding,
    bench,
)
from zeitmaschine.player.frames import Frame
from zeitmaschine.player.renderer import DisplayConfig
from zeitmaschine.player.timing import LostFrames, Refresh
from zeitmaschine.player.view import View

# 1x shows every frame here: the rules are the same at any tempo
# (test_tempo.py has the others).
P = Params(tempo=1, spul_start=3.0)
HZ = 60
HALTEN_FRAMES = round(P.service_halten * HZ)
DISPLAY = DisplayConfig(size=(90, 160))
TIMEOUT = 5.0


def wait_until(predicate):
    """Poll until predicate() is true; fail after TIMEOUT."""
    deadline = time.monotonic() + TIMEOUT
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.001)


class FakeClock:
    """Time that only moves when the player sleeps; one refresh is 1/60 s."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        """The player's pacing; advances the clock.

        Also yields a moment of real time, as vsync would, so the loader's
        workers get to decode.
        """
        self.now += seconds
        time.sleep(0.001)


class ScriptedSource:
    """Input by script: at poll n, the (button, pressed) edges and the
    keyboard's service keys of script[n]."""

    def __init__(self, script=None):
        self.script = script or {}
        self.polls = 0
        self.desktop_requested = False
        self.quit_requested = False
        self.closed = False

    def initially_down(self):
        """Nothing is held at start."""
        return set()

    def poll(self, now):
        """The scripted edges of this poll."""
        edges = self.script.get(self.polls, [])
        self.polls += 1
        return [
            (
                KeyEvent(edge, now)
                if isinstance(edge, ServiceKey)
                else RawEvent(edge[0], edge[1], False, now)
            )
            for edge in edges
        ]

    def close(self):
        """Remembers that the player closed it."""
        self.closed = True


def hold(button, at, frames):
    """Script edges: button pressed at poll at, released frames later."""
    return {at: [(button, True)], at + frames: [(button, False)]}


def open_service_script(at=0):
    """Both scene buttons held until the service mode opens (E6)."""
    end = at + HALTEN_FRAMES + 1
    return {
        at: [(Button.PREV, True), (Button.NEXT, True)],
        end: [(Button.PREV, False), (Button.NEXT, False)],
    }


# Menu entries by number (E6); those of the WLAN submenu as (WLAN, number
# in it), the new password only while the hotspot runs (E8).
AIM, WLAN, KEY_TEST, NEW_LIVE, UPDATE, REBOOT, SHUTDOWN, DESKTOP = range(8)
HOTSPOT, PASSWORD = (WLAN, 1), (WLAN, 2)
HOTSPOT_STATE = NetworkState(NetworkMode.HOTSPOT, "Zeitmaschine", "10.42.0.1")


def select(entry):
    """The presses from the first menu entry to entry, into the WLAN
    submenu for one of its entries."""
    if isinstance(entry, int):
        return [Button.FORWARD] * entry
    main, sub = entry
    return [*select(main), Button.PLAY, *[Button.FORWARD] * sub]


def press_script(presses):
    """Open the service mode, then press the buttons one after another."""
    script = open_service_script()
    poll = HALTEN_FRAMES + 10
    for button in presses:
        script |= hold(button, poll, 1)
        poll += 2
    return script


def confirm_script(entry):
    """Open the service mode, then select menu entry number entry and
    confirm it with Ja (E6)."""
    presses = select(entry)
    return press_script([*presses, Button.PLAY, Button.FORWARD, Button.PLAY])


def write_scene(data_dir, slug, frames):
    """A scene of small JPEGs, written with the format writers."""
    scene_dir = data_dir / SCENES_DIR / slug
    scene_dir.mkdir(parents=True)
    write_scene_meta(
        scene_dir, SceneMeta(title=slug, live=False, interval_s=10.0)
    )
    write_frames(scene_dir, frames)


def write_frames(scene_dir, frames):
    """A new frames.csv with that many frames, and their JPEGs."""
    create_frames_file(scene_dir)
    for index in range(frames):
        pixels = np.full((36, 64, 3), index * 255 // frames, np.uint8)
        name = f"{index:06d}.jpg"
        (scene_dir / name).write_bytes(simplejpeg.encode_jpeg(pixels))
        append_frame(
            scene_dir, FrameEntry(index, name, index * 10.0, None, False, False)
        )


@pytest.fixture(name="data_dir")
def fixture_data_dir(tmp_path):
    """Two short scenes."""
    write_data_version(tmp_path)
    write_scene(tmp_path, "a", 90)
    write_scene(tmp_path, "b", 20)
    return tmp_path


@pytest.fixture(autouse=True)
def fixture_no_network(monkeypatch):
    """The service screen's address lookup stays off the network."""
    monkeypatch.setattr(system, "network_address", lambda: None)


@pytest.fixture(name="fast_upkeep")
def fixture_fast_upkeep(monkeypatch):
    """The background thread ticks, refreshes and beats every 10 ms."""
    for name in ("_UPKEEP_TICK_S", "CATALOG_REFRESH_S", "HEARTBEAT_S"):
        monkeypatch.setattr(app, name, 0.01)


def heartbeat_time(data_dir):
    """The monotonic time of the heartbeat, once there is one."""
    path = data_dir / HEARTBEAT_FILE
    wait_until(path.exists)
    return json.loads(path.read_text())["monotonic"]


def heartbeat_of(player, data_dir):
    """The next heartbeat after one more refresh."""
    path = data_dir / HEARTBEAT_FILE
    before = path.read_text() if path.exists() else None
    player.step()
    wait_until(lambda: path.exists() and path.read_text() != before)
    return json.loads(path.read_text())


@pytest.fixture(name="calls")
def fixture_calls():
    """Names of the actions the player called, in order."""
    return []


@pytest.fixture(name="threads")
def fixture_threads():
    """The thread each action ran in, by name."""
    return {}


@pytest.fixture(name="make_player")
def fixture_make_player(data_dir, calls, threads):
    """Makes players on a fake clock; closes them and SDL afterwards.

    Keyword arguments replace single actions.
    """
    players = []

    def recorded(name):
        def act():
            calls.append(name)
            threads[name] = threading.current_thread().name
            return True

        return act

    def make(source, **actions):
        clock = FakeClock()
        fakes = Actions(
            switch_to_desktop=recorded("desktop"),
            shutdown=recorded("shutdown"),
            reboot=recorded("reboot"),
            set_hotspot=lambda on: recorded(
                f"hotspot {'on' if on else 'off'}"
            )(),
            new_wlan_password=recorded("password"),
            start_update=recorded("update"),
            update_running=lambda: False,
            network_state=NetworkState,
        )
        player = Player(
            Config(data_dir),
            Catalog(data_dir),
            DISPLAY,
            source,
            dataclasses.replace(fakes, **actions),
            clock=clock,
            sleep=clock.sleep,
        )
        players.append(player)
        return player

    yield make
    for player in players:
        player.close()
    pygame.quit()


def test_loop_plays_scrubs_and_switches_scenes_for_300_frames(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    # The preview of scene a ends at frame 180; then Forward, then Next.
    script = hold(Button.FORWARD, 200, 30) | hold(Button.NEXT, 260, 5)
    player = make_player(ScriptedSource(script))

    refreshes = [player.step() for _ in range(300)]
    wait_until((data_dir / HEARTBEAT_FILE).exists)
    player.close()

    frames_a = [r.view.frame for r in refreshes if r.view.scene_id == "a"]
    assert max(frames_a) > 0
    assert refreshes[-1].view.scene_id == "b"
    assert any(r.frame is not None for r in refreshes)
    heartbeat = json.loads((data_dir / HEARTBEAT_FILE).read_text())
    assert heartbeat["pid"] == os.getpid()


def test_o1_mouse_cursor_is_hidden(make_player):
    make_player(ScriptedSource())

    assert not pygame.mouse.get_visible()


def test_o10_the_player_takes_up_new_settings_as_it_runs(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    player = make_player(ScriptedSource())
    for _ in range(HALTEN_FRAMES):  # past the preview card
        view = player.step().view
    assert view.preview is None and view.overlay is None

    overlay = OverlaySettings(title=Visibility.ALWAYS)
    write_settings(data_dir, PlayerSettings(overlay=overlay))

    wait_until(lambda: player.step().view.overlay is not None)
    assert player.step().view.overlay.title == "a"


def test_screen_and_frames_turn_as_player_json_says_without_a_restart(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument,protected-access
    write_settings(data_dir, PlayerSettings(frame_rotation=90))
    player = make_player(ScriptedSource())
    # Read before the window opens: the start shows it turned already.
    assert player._display.frame_rotation == 90
    assert player._decode.size == (160, 90)
    player.step()

    write_settings(data_dir, PlayerSettings(rotation=90, frame_rotation=90))

    wait_until(lambda: player.step() and player._display.rotation == 90)
    # Screen and frames both turned: the frame's own way is the screen's.
    assert player._decode.size == (90, 160)
    assert player.step().frame is not None


def test_o10_a_broken_settings_file_means_the_defaults_logged_once(
    make_player, data_dir, fast_upkeep, caplog
):  # pylint: disable=unused-argument
    (data_dir / PLAYER_FILE).write_text("{", encoding="utf-8")
    caplog.set_level(logging.WARNING, logger=app.__name__)
    player = make_player(ScriptedSource())
    beats = [heartbeat_of(player, data_dir)["beats"] for _ in range(3)]

    assert beats[-1] > beats[0]  # the background thread reread meanwhile
    warnings = [r for r in caplog.records if "player.json" in r.getMessage()]
    assert len(warnings) == 1


def has_status(lines):
    """Whether the background thread has set the status lines."""
    return any(line.startswith("Version") for line in lines)


def service_lines(player, ready=has_status):
    """The status lines of the open service mode, once ready(lines)."""
    lines = ()

    def read():
        nonlocal lines
        service = player.step().view.service
        lines = () if service is None else service.lines
        return ready(lines)

    wait_until(read)
    return lines


def test_e6_service_screen_shows_the_status_lines(make_player):
    hotspot = NetworkState(NetworkMode.HOTSPOT, "Zeitmaschine", "10.42.0.1")
    player = make_player(
        ScriptedSource(open_service_script()), network_state=lambda: hotspot
    )

    lines = service_lines(player)

    assert [line.split()[0] for line in lines] == [
        "Version",
        "Frei:",
        "Uhrzeit:",
        "WLAN:",
        "Recorder-Status",
    ]
    assert lines[-3].endswith(", unbestätigt")
    assert lines[-2] == "WLAN: Hotspot „Zeitmaschine“, 10.42.0.1"


@pytest.mark.usefixtures("fast_upkeep")
def test_e6_a_confirmed_clock_leaves_the_time_out(make_player, data_dir):
    (data_dir / STATUS_FILE).write_text(
        json.dumps({"state": "recording", "clock_confirmed": True})
    )
    player = make_player(ScriptedSource(open_service_script()))

    lines = service_lines(
        player,
        lambda lines: has_status(lines) and "Recorder: nimmt auf" in lines,
    )

    assert not any(line.startswith("Uhrzeit:") for line in lines)


def test_e6_the_power_line_comes_first_and_is_logged_once(
    make_player, monkeypatch, caplog, fast_upkeep
):  # pylint: disable=unused-argument
    monkeypatch.setattr(app, "POWER_READ_S", 0.01)
    # A weak supply: under-voltage comes and goes, since boot stays set;
    # vcgencmd fails once in between.
    reads = [0x0, 0x50005, 0x50000, None, 0x50005]
    calls = []

    def throttled():
        calls.append(None)
        return reads[min(len(calls), len(reads)) - 1]

    player = make_player(
        ScriptedSource(open_service_script()), throttled=throttled
    )

    with caplog.at_level(logging.WARNING, logger=app.__name__):
        wait_until(lambda: len(calls) > 2 * len(reads))
        lines = service_lines(
            player, lambda lines: lines[:1] and lines[0].startswith("Strom:")
        )

    assert lines[0] == "Strom: Unterspannung jetzt, gedrosselt!"
    assert lines[1].startswith("Version")
    assert has_status(lines)
    logged = [r.getMessage() for r in caplog.records if "power" in r.message]
    assert logged == [
        "power: Strom: Unterspannung jetzt, gedrosselt!"
        " (get_throttled=0x50005)"
    ]


def test_e6_no_power_line_off_a_pi(make_player):
    player = make_player(
        ScriptedSource(open_service_script()), throttled=lambda: None
    )

    lines = service_lines(player)

    assert lines[0].startswith("Version")
    assert not any(line.startswith(("Strom:", "Jetzt")) for line in lines)


def test_e6_heat_alone_is_a_plain_first_line_and_no_warning(
    make_player, caplog
):
    player = make_player(
        ScriptedSource(open_service_script()), throttled=lambda: 0x80008
    )

    with caplog.at_level(logging.WARNING, logger=app.__name__):
        lines = service_lines(
            player,
            lambda lines: has_status(lines) and lines[0] == "Jetzt gedrosselt",
        )

    assert lines[1].startswith("Version")
    assert not [r for r in caplog.records if "power" in r.message]


def key_script(keys):
    """The keyboard's service keys, one per poll from poll 5."""
    return {5 + i: [key] for i, key in enumerate(keys)}


@pytest.mark.usefixtures("fast_upkeep")
def test_e6_a_keyboard_opens_and_works_the_service_mode(make_player, calls):
    keys = [ServiceKey.OPEN, *[ServiceKey.DOWN] * WLAN, ServiceKey.ENTER]
    keys += [ServiceKey.DOWN, ServiceKey.ENTER, ServiceKey.DOWN]
    keys += [ServiceKey.ENTER]
    player = make_player(ScriptedSource(key_script(keys)))

    play_on(player, 20)
    wait_until(lambda: calls)

    assert player.step().view.service.selected == HOTSPOT[1]
    assert calls == ["hotspot on"]


def test_e6_service_keys_do_nothing_while_the_service_mode_is_closed(
    make_player,
):
    keys = [ServiceKey.DOWN, ServiceKey.ENTER, ServiceKey.CLOSE]
    player = make_player(ScriptedSource(key_script(keys)))

    refreshes = [player.step() for _ in range(20)]

    assert all(r.view.service is None for r in refreshes)
    assert refreshes[-1].view.preview is not None  # the title card holds


def _escape(source, player):
    for _ in range(10):
        player.step()
    source.desktop_requested = True


def _window_closed(source, player):
    for _ in range(10):
        player.step()
    source.quit_requested = True


def _confirm(entry):
    def script(source, _player):
        source.script = confirm_script(entry)

    return script


@pytest.mark.parametrize(
    ("request_it", "expected"),
    [
        pytest.param(_escape, ["desktop"], id="e7-escape"),
        pytest.param(_confirm(DESKTOP), ["desktop"], id="e7-desktop-entry"),
        pytest.param(_confirm(SHUTDOWN), ["shutdown"], id="e6-shutdown-entry"),
        pytest.param(_confirm(REBOOT), ["reboot"], id="e6-reboot-entry"),
        pytest.param(_window_closed, [], id="window-closed"),
    ],
)
def test_e6_e7_a_request_ends_the_loop_and_calls_its_action(
    make_player, calls, request_it, expected
):
    source = ScriptedSource()
    player = make_player(source)
    request_it(source, player)

    player.run()

    assert player.done
    assert calls == expected
    assert source.polls < 3 * HALTEN_FRAMES
    assert source.closed


def test_p1_p2_bench_reports_pass_or_fail_lines(data_dir):
    write_scene(data_dir, "c", 60)
    clock = FakeClock()
    try:
        result = bench(
            Config(data_dir, params=P),
            Catalog(data_dir),
            DISPLAY,
            p1_seconds=1.0,
            p2_seconds=0.5,
            scene_id="c",
            clock=clock,
            sleep=clock.sleep,
        )
    finally:
        pygame.quit()

    p1, p2, rewind, interval, _ = result.lines
    assert p1.startswith(("P1 PASS: ", "P1 FAIL: "))
    assert p2.startswith(("P2 PASS: ", "P2 FAIL: ", "P2 NOT MEASURED "))
    # Z16: of the 59 frames back, 14 are between starting and braking:
    # 0.16 s at SPUL_START.
    assert rewind.startswith(("P2 rewind PASS: ", "P2 rewind FAIL: "))
    assert " distinct frames/s over 0.2 s of rewind " in rewind
    assert interval.startswith("frame interval p50 16.7 ms")
    assert result.passed == all("PASS" in line for line in (p1, p2, rewind))


def test_l4_the_bench_measures_no_rewind_on_a_fresh_live_scene(data_dir):
    live_dir = data_dir / SCENES_DIR / "live"
    live_dir.mkdir()
    write_scene_meta(
        live_dir, SceneMeta(title="live", live=True, interval_s=60)
    )
    write_frames(live_dir, 20)
    clock = FakeClock()
    try:
        result = bench(
            Config(data_dir),
            Catalog(data_dir),
            DISPLAY,
            p1_seconds=0.1,
            p2_seconds=0.1,
            scene_id="live",
            clock=clock,
            sleep=clock.sleep,
        )
    finally:
        pygame.quit()

    assert [line.split()[0] for line in result.lines] == [
        "P1",
        "P2",
        "frame",
        "RAM",
    ]


def test_bench_reports_ram_cache_and_the_decoded_frames_that_fit(data_dir):
    clock = FakeClock()
    try:
        result = bench(
            Config(data_dir, cache_mb=1),
            Catalog(data_dir),
            DISPLAY,
            p1_seconds=0.1,
            p2_seconds=0.1,
            scene_id="b",
            clock=clock,
            sleep=clock.sleep,
        )
    finally:
        pygame.quit()

    # The 64x36 frames are smaller than the display: decoded whole, RGB.
    fit = 2**20 // (64 * 36 * 3)
    assert result.lines[-1].startswith("RAM ")
    assert f"cache_mb 1: {fit} decoded frames" in result.lines[-1]
    assert result.lines[-1].endswith("the scene has 20")


def test_the_bench_player_keeps_its_background_upkeep_running(data_dir, caplog):
    clock = FakeClock()
    # The upkeep's first pass runs as the player starts; close() waits for it.
    with caplog.at_level(logging.ERROR, logger="zeitmaschine.player.app"):
        try:
            bench(
                Config(data_dir),
                Catalog(data_dir),
                DISPLAY,
                p1_seconds=0.1,
                p2_seconds=0.1,
                scene_id="b",
                clock=clock,
                sleep=clock.sleep,
            )
        finally:
            pygame.quit()

    assert "background upkeep failed" not in caplog.text


def network_confirm(entry):
    """confirm_script(entry) for a network action, and the WLAN it needs:
    the new password is offered once the hotspot was read as running, so
    its presses wait for that."""
    if entry == PASSWORD:
        return confirm_later(entry), HOTSPOT_STATE
    return confirm_script(entry), NetworkState()


def play_on(player, steps=HALTEN_FRAMES + 60):
    """Step the player; it must not end."""
    for _ in range(steps):
        player.step()
    assert not player.done


@pytest.mark.parametrize(
    ("entry", "name"),
    [
        pytest.param(HOTSPOT, "hotspot on", id="e8-hotspot"),
        pytest.param(PASSWORD, "password", id="e8-new-password"),
    ],
)
@pytest.mark.usefixtures("fast_upkeep")
def test_e6_e8_a_network_action_runs_once_in_the_background_and_plays_on(
    make_player, calls, threads, entry, name
):
    script, state = network_confirm(entry)
    player = make_player(ScriptedSource(script), network_state=lambda: state)

    play_on(player, HALTEN_FRAMES + 150)
    wait_until(lambda: calls)
    play_on(player, 30)

    assert calls == [name]
    assert threads[name] == "player-actions"


def test_e6_e8_a_blocking_network_action_leaves_the_heartbeat_beating(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    started, release = threading.Event(), threading.Event()

    def blocks(_on):
        started.set()
        return release.wait(TIMEOUT)

    player = make_player(
        ScriptedSource(confirm_script(HOTSPOT)), set_hotspot=blocks
    )
    try:
        play_on(player)
        wait_until(started.is_set)
        # Each waits for a new beat: the background thread goes on.
        beats = [heartbeat_of(player, data_dir)["beats"] for _ in range(3)]
    finally:
        release.set()

    assert beats == sorted(set(beats))


@pytest.mark.parametrize(
    ("entry", "keyword", "name", "event"),
    [
        pytest.param(
            HOTSPOT, "set_hotspot", "Zum Hotspot wechseln", "HOTSPOT_ON"
        ),
        pytest.param(
            PASSWORD,
            "new_wlan_password",
            "Hotspot-WLAN-Passwort neu",
            "NEW_PASSWORD",
        ),
    ],
)
@pytest.mark.usefixtures("fast_upkeep")
def test_e8_a_failing_network_action_never_shows_or_logs_its_error_text(
    make_player, caplog, entry, keyword, name, event
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    def fails(*_):
        raise subprocess.CalledProcessError(
            4, ["nmcli", "wifi-sec.psk", "geheim-123"], "", "psk geheim-123"
        )

    script, state = network_confirm(entry)
    player = make_player(
        ScriptedSource(script),
        network_state=lambda: state,
        **{keyword: fails},
    )

    with caplog.at_level(logging.DEBUG):
        play_on(player)
        lines = service_lines(
            player, lambda lines: lines[-1:] != () and "Aktion" in lines[-1]
        )
    play_on(player, 30)

    assert lines[-1] == f"Letzte Aktion: {name} fehlgeschlagen"
    assert f"{event} failed: CalledProcessError" in caplog.text
    assert "geheim" not in caplog.text


def test_e6_the_last_action_is_gone_when_the_service_mode_opens_again(
    make_player, fast_upkeep
):  # pylint: disable=unused-argument
    source = ScriptedSource(confirm_script(HOTSPOT))
    player = make_player(source)
    service_lines(
        player,
        lambda lines: "Letzte Aktion: Zum Hotspot wechseln erledigt" in lines,
    )

    # Out of the WLAN submenu, then closed (E6).
    source.script |= hold(Button.PREV, source.polls, 1)
    source.script |= hold(Button.PREV, source.polls + 2, 1)
    wait_until(lambda: player.step().view.service is None)
    source.script |= open_service_script(source.polls + 10)

    assert not any("Aktion" in line for line in service_lines(player))


def test_e6_an_outcome_that_comes_after_the_service_mode_closed_never_shows(
    make_player, fast_upkeep
):  # pylint: disable=unused-argument
    started, release = threading.Event(), threading.Event()

    def blocks(_on):
        started.set()
        return release.wait(TIMEOUT)

    source = ScriptedSource(confirm_script(HOTSPOT))
    player = make_player(source, set_hotspot=blocks)
    play_on(player)
    wait_until(started.is_set)
    # Out of the WLAN submenu, then closed (E6).
    source.script |= hold(Button.PREV, source.polls, 1)
    source.script |= hold(Button.PREV, source.polls + 2, 1)
    wait_until(lambda: player.step().view.service is None)
    release.set()  # the outcome comes in while the mode is closed
    source.script |= open_service_script(source.polls + 10)

    service_lines(player)
    for _ in range(30):
        assert not any("Aktion" in line for line in service_lines(player))


def last_action(lines):
    """The status line with the last action, or None."""
    return next((l for l in lines if l.startswith("Letzte Aktion: ")), None)


def write_update_status(data_dir, status, age_s=0.0):
    """update-status.json as zm update writes it, age_s old."""
    path = data_dir / UPDATE_STATUS_FILE
    path.write_text(json.dumps(status) + "\n", encoding="utf-8")
    then = time.time() - age_s
    os.utime(path, (then, then))


def test_update_ja_queues_the_update_in_the_action_thread(
    make_player, calls, threads, fast_upkeep
):  # pylint: disable=unused-argument
    player = make_player(ScriptedSource(confirm_script(UPDATE)))

    lines = service_lines(player, last_action)

    assert last_action(lines) == "Letzte Aktion: Update gestartet"
    assert calls == ["update"]
    assert threads["update"] == "player-actions"
    assert not player.done


def test_an_update_systemd_refuses_says_so(make_player, fast_upkeep):
    # pylint: disable=unused-argument
    player = make_player(
        ScriptedSource(confirm_script(UPDATE)), start_update=lambda: False
    )

    lines = service_lines(player, last_action)

    assert last_action(lines) == "Letzte Aktion: Update fehlgeschlagen"


def test_the_update_tells_its_progress_once_it_runs(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    def starts():
        status = {"state": "running", "step": "install", "commit": "bbbbbbb"}
        write_update_status(data_dir, status)
        return True

    player = make_player(
        ScriptedSource(confirm_script(UPDATE)), start_update=starts
    )

    service_lines(
        player,
        lambda lines: last_action(lines)
        == "Letzte Aktion: Update: installiert bbbbbbb …",
    )


def test_an_earlier_update_outcome_never_stands_for_the_one_just_started(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    done = {"state": "done", "commit": "aaaaaaa", "install": "no"}
    write_update_status(data_dir, done, age_s=60.0)
    player = make_player(ScriptedSource(confirm_script(UPDATE)))

    service_lines(
        player,
        lambda lines: last_action(lines) == "Letzte Aktion: Update gestartet",
    )
    for _ in range(30):
        assert last_action(service_lines(player)) == (
            "Letzte Aktion: Update gestartet"
        )


def test_after_the_restart_the_service_mode_shows_the_update_outcome(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    """zm update restarts the player before it checks the new one: the
    outcome comes to the new player, in a session that started nothing."""
    done = {"state": "done", "commit": "bbbbbbb", "install": "no"}
    write_update_status(data_dir, done, age_s=20.0)
    player = make_player(ScriptedSource(open_service_script()))

    lines = service_lines(player, last_action)

    assert last_action(lines) == "Letzte Aktion: Update: jetzt auf bbbbbbb"


def test_an_update_an_hour_ago_is_no_longer_shown(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    done = {"state": "done", "commit": "bbbbbbb", "install": "no"}
    write_update_status(data_dir, done, age_s=3700.0)
    player = make_player(ScriptedSource(open_service_script()))

    assert last_action(service_lines(player)) is None


def test_e8_the_web_joins_outcome_shows_in_a_session_without_an_action(
    make_player, fast_upkeep
):  # pylint: disable=unused-argument
    failed = JoinOutcome(
        "Atelier", JoinState.FAILED, JoinReason.WRONG_PASSWORD, time.time()
    )
    player = make_player(
        ScriptedSource(open_service_script()), join_outcome=lambda: failed
    )

    lines = service_lines(player, last_action)

    assert last_action(lines) == (
        "Letzte Aktion: WLAN „Atelier“: Passwort falsch, Hotspot wieder an"
    )


def test_e8_an_older_web_join_gives_way_to_a_newer_update(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    done = {"state": "done", "commit": "bbbbbbb", "install": "no"}
    write_update_status(data_dir, done, age_s=20.0)
    joined = JoinOutcome(
        "Atelier", JoinState.CONNECTED, None, time.time() - 60.0
    )
    player = make_player(
        ScriptedSource(open_service_script()), join_outcome=lambda: joined
    )

    lines = service_lines(player, last_action)

    assert last_action(lines) == "Letzte Aktion: Update: jetzt auf bbbbbbb"


def test_another_action_of_this_session_comes_before_the_update(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    running = {"state": "running", "step": "fetch"}
    write_update_status(data_dir, running, age_s=5.0)
    player = make_player(ScriptedSource(confirm_script(HOTSPOT)))

    service_lines(
        player,
        lambda lines: last_action(lines)
        == "Letzte Aktion: Zum Hotspot wechseln erledigt",
    )


@pytest.mark.usefixtures("fast_upkeep")
def test_e7_esc_does_not_cut_off_a_running_update(make_player, calls):
    source = ScriptedSource(open_service_script())
    player = make_player(source, update_running=lambda: True)
    service_lines(player)
    source.desktop_requested = True

    lines = service_lines(player, last_action)
    play_on(player, 30)

    assert last_action(lines) == (
        "Letzte Aktion: Update läuft, „Desktop“ erst danach"
    )
    assert "desktop" not in calls
    assert not (player.done or source.desktop_requested)


def confirm_later(entry):
    """confirm_script(entry), with presses that change nothing first,
    so the service status, update included, is read before Ja."""
    presses = [Button.BACK] * 30 + select(entry)
    return press_script([*presses, Button.PLAY, Button.FORWARD, Button.PLAY])


@pytest.mark.parametrize(
    ("entry", "name", "label"),
    [
        pytest.param(REBOOT, "reboot", "Pi neu starten", id="reboot"),
        pytest.param(SHUTDOWN, "shutdown", "Herunterfahren", id="shutdown"),
        pytest.param(DESKTOP, "desktop", "Desktop", id="desktop"),
    ],
)
def test_nothing_cuts_off_a_running_update(
    make_player, calls, fast_upkeep, entry, name, label
):  # pylint: disable=unused-argument,too-many-arguments
    # pylint: disable=too-many-positional-arguments
    player = make_player(
        ScriptedSource(confirm_later(entry)), update_running=lambda: True
    )
    service_lines(player)

    lines = service_lines(player, last_action)
    play_on(player, 30)

    assert last_action(lines) == (
        f"Letzte Aktion: Update läuft, „{label}“ erst danach"
    )
    assert name not in calls
    assert not player.done


def test_a_second_update_while_one_runs_shows_the_running_ones_progress(
    make_player, data_dir, calls, fast_upkeep
):  # pylint: disable=unused-argument
    running = {"state": "running", "step": "install", "commit": "bbbbbbb"}
    write_update_status(data_dir, running, age_s=120.0)
    player = make_player(
        ScriptedSource(confirm_later(UPDATE)), update_running=lambda: True
    )
    service_lines(player)

    for _ in range(80):
        lines = service_lines(player)
    play_on(player, 30)

    assert last_action(lines) == "Letzte Aktion: Update: installiert bbbbbbb …"
    assert "update" not in calls


DONE_BY_MENU = {
    "state": "done",
    "commit": "bbbbbbb",
    "install": "no",
    "by": "service-mode",
}
FAILED_BY_MENU = {
    "state": "failed",
    "commit": "aaaaaaa",
    "code": "player",
    "back": "yes",
    "by": "service-mode",
}


def test_the_restarted_player_opens_the_service_mode_for_the_outcome(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    """The update restarted the player into playback: whoever pressed
    Update sees how it went, once."""
    write_update_status(data_dir, DONE_BY_MENU, age_s=20.0)
    player = make_player(ScriptedSource({}))

    lines = service_lines(player, last_action)

    assert last_action(lines) == "Letzte Aktion: Update: jetzt auf bbbbbbb"
    assert (data_dir / UPDATE_SHOWN_FILE).exists()


@pytest.mark.parametrize("fields", [DONE_BY_MENU, FAILED_BY_MENU])
def test_an_outcome_read_before_the_first_step_still_opens_the_service_mode(
    make_player, data_dir, fast_upkeep, fields
):  # pylint: disable=unused-argument
    """The upkeep thread starts with the player and may read the outcome
    before the director has a time to open the service mode at: it counts
    as shown only once it opened."""
    write_update_status(data_dir, fields, age_s=20.0)
    player = make_player(ScriptedSource({}))
    # pylint: disable-next=protected-access
    wait_until(lambda: player._update_to_open is not None)

    assert not (data_dir / UPDATE_SHOWN_FILE).exists()
    assert any(player.step().view.service is not None for _ in range(3))
    assert (data_dir / UPDATE_SHOWN_FILE).exists()


@pytest.mark.parametrize(
    ("fields", "age_s", "shown"),
    [
        pytest.param(DONE_BY_MENU, 20.0, True, id="shown-before-a-restart"),
        pytest.param(
            DONE_BY_MENU | {"by": None}, 20.0, False, id="update-by-hand"
        ),
        pytest.param(DONE_BY_MENU, 1000.0, False, id="older-than-15-min"),
    ],
)
def test_the_service_mode_opens_for_an_outcome_only_once(
    make_player, data_dir, fast_upkeep, fields, age_s, shown
):  # pylint: disable=unused-argument,too-many-arguments
    # pylint: disable=too-many-positional-arguments
    write_update_status(data_dir, fields, age_s=age_s)
    if shown:
        first = make_player(ScriptedSource({}))
        wait_until(lambda: first.step().view.service is not None)
        first.close()
    player = make_player(ScriptedSource({}))

    for _ in range(60):
        assert player.step().view.service is None
        time.sleep(0.01)


def test_e8_an_action_confirmed_again_while_it_runs_is_not_queued_again(
    make_player, calls, fast_upkeep
):  # pylint: disable=unused-argument
    release = threading.Event()

    def blocks(_on):
        calls.append("hotspot")
        return release.wait(TIMEOUT)

    confirm_thrice = (
        select(HOTSPOT)
        + [
            Button.PLAY,
            Button.FORWARD,
            Button.PLAY,
        ]
        * 3
    )
    player = make_player(
        ScriptedSource(press_script(confirm_thrice)), set_hotspot=blocks
    )
    play_on(player)
    release.set()

    service_lines(player, lambda lines: any("Aktion" in line for line in lines))
    play_on(player, 30)

    assert calls == ["hotspot"]


@pytest.mark.parametrize(
    ("mode", "label", "call"),
    [
        pytest.param(NetworkMode.CLIENT, "Zum Hotspot wechseln", "hotspot on"),
        pytest.param(
            NetworkMode.HOTSPOT, "Zum bekannten WLAN wechseln", "hotspot off"
        ),
        pytest.param(NetworkMode.UNKNOWN, "Zum Hotspot wechseln", "hotspot on"),
    ],
)
@pytest.mark.usefixtures("fast_upkeep")
def test_e8_the_hotspot_entry_says_and_does_what_ja_does_now(
    make_player, calls, mode, label, call
):
    source = ScriptedSource(open_service_script())
    player = make_player(source, network_state=lambda: NetworkState(mode))
    service_lines(player)  # the WLAN is read

    def press(*buttons):
        poll = source.polls + 1
        for button in buttons:
            source.script |= hold(button, poll, 1)
            poll += 2
        play_on(player, 2 * len(buttons) + 2)

    press(*select(WLAN), Button.PLAY)
    entries = player.step().view.service.entries
    press(*[Button.FORWARD] * HOTSPOT[1], Button.PLAY, Button.FORWARD)
    press(Button.PLAY)  # Ja
    play_on(player)
    wait_until(lambda: calls)

    assert entries[HOTSPOT[1]] == label
    assert calls == [call]


def test_e6_e8_status_and_network_are_read_as_the_service_mode_opens(
    make_player, monkeypatch
):
    # No periodic refresh comes in time to stand in for it.
    monkeypatch.setattr(app, "CATALOG_REFRESH_S", 3600.0)
    hotspot = NetworkState(NetworkMode.HOTSPOT, "Zeitmaschine", "10.42.0.1")
    player = make_player(
        ScriptedSource(open_service_script()), network_state=lambda: hotspot
    )

    lines = service_lines(player)

    assert "WLAN: Hotspot „Zeitmaschine“, 10.42.0.1" in lines


def test_e6_without_the_ring_the_status_is_read_during_the_hold(
    make_player, data_dir, monkeypatch
):
    # No periodic refresh comes in time to stand in for it.
    monkeypatch.setattr(app, "CATALOG_REFRESH_S", 3600.0)
    write_settings(data_dir, PlayerSettings(service_ring=False))
    reads = []
    player = make_player(
        ScriptedSource(open_service_script()),
        network_state=lambda: reads.append(1) or NetworkState(),
    )
    # Well before the menu opens.
    views = [player.step().view for _ in range(HALTEN_FRAMES // 2)]

    wait_until(lambda: reads)  # without stepping on: still in the hold

    assert all(v.service is None and v.service_opening is None for v in views)


@pytest.mark.usefixtures("fast_upkeep")
def test_e8_the_network_is_read_only_while_the_service_mode_is_open(
    make_player, data_dir
):
    reads = []
    source = ScriptedSource()
    player = make_player(
        source, network_state=lambda: reads.append(1) or NetworkState()
    )
    for _ in range(3):
        heartbeat_of(player, data_dir)  # many refresh periods pass
    closed = len(reads)

    source.script |= open_service_script(source.polls)
    service_lines(player)
    opened = len(reads)

    assert closed == 0
    assert opened >= 1


def live_scenes_on_disk(data_dir):
    """The scenes flagged live, by title, as the recorder finds them."""
    return {meta.title: meta for _, meta in live_scenes(data_dir)}


@pytest.mark.parametrize(
    ("before", "interval_s"),
    [
        pytest.param("live", 120.0, id="inherits-the-live-interval"),
        pytest.param(
            "out-of-range", MAX_INTERVAL_S, id="clamped-as-the-recorder-does"
        ),
        pytest.param("none", DEFAULT_INTERVAL_S, id="no-live-scene"),
        pytest.param("unreadable", DEFAULT_INTERVAL_S, id="unreadable-live"),
    ],
)
@pytest.mark.usefixtures("fast_upkeep")
def test_e6_a_new_live_scene_captures_at_the_interval_of_the_one_it_replaces(
    make_player, data_dir, before, interval_s
):
    old = data_dir / SCENES_DIR / "alt"
    old.mkdir()
    if before == "unreadable":
        (old / "scene.toml").write_text('title = "Alt"\nlive = true\n[')
    elif before == "out-of-range":
        write_scene_meta(old, SceneMeta("Alt", True, 10 * MAX_INTERVAL_S))
    else:
        write_scene_meta(old, SceneMeta("Alt", before == "live", 120.0))
    player = make_player(ScriptedSource(confirm_script(NEW_LIVE)))

    play_on(player)
    wait_until(lambda: list(live_scenes_on_disk(data_dir)) == ["Live 1"])

    assert live_scenes_on_disk(data_dir)["Live 1"].interval_s == interval_s


@pytest.mark.usefixtures("fast_upkeep")
def test_l9_a_new_live_scene_is_dated_by_a_confirmed_clock_without_captures(
    make_player, data_dir
):
    # A recorder without a camera: no capture, yet network time is known.
    (data_dir / STATUS_FILE).write_text(
        json.dumps({"state": "camera_error", "clock_confirmed": True})
    )
    player = make_player(ScriptedSource(confirm_script(NEW_LIVE)))

    play_on(player)
    wait_until(lambda: live_scenes_on_disk(data_dir))

    assert list(live_scenes_on_disk(data_dir)) == [
        f"Live {date.today():%d.%m.%Y}"
    ]


def test_e6_new_live_scene_starts_at_once_and_says_so(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    player = make_player(ScriptedSource(confirm_script(NEW_LIVE)))

    play_on(player)
    wait_until(lambda: live_scenes_on_disk(data_dir))

    # No recorder status: the clock counts as unconfirmed.
    assert list(live_scenes_on_disk(data_dir)) == ["Live 1"]
    wait_until(
        lambda: player.step().view.service.lines[-1]
        == "Letzte Aktion: Neue Live-Szene „Live 1“ gestartet"
    )


def test_e6_a_failing_new_live_scene_is_logged_and_shown(
    make_player, data_dir, fast_upkeep, monkeypatch, caplog
):  # pylint: disable=unused-argument
    def fails(*_):
        raise OSError("read-only file system")

    monkeypatch.setattr(app, "new_scene", fails)
    player = make_player(ScriptedSource(confirm_script(NEW_LIVE)))

    with caplog.at_level(logging.ERROR, logger="zeitmaschine.player.app"):
        play_on(player)
        wait_until(lambda: "NEW_LIVE_SCENE failed" in caplog.text)

    wait_until(
        lambda: player.step().view.service.lines[-1]
        == "Letzte Aktion: Neue Live-Szene fehlgeschlagen"
    )
    assert not player.done


def test_e6_aim_asks_for_previews_while_open_and_not_after(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    request = data_dir / PREVIEW_REQUEST_FILE
    # Play opens Kamera ausrichten; Forward closes it later.
    script = press_script([Button.PLAY])
    closing = HALTEN_FRAMES + 60
    script |= hold(Button.FORWARD, closing, 1)
    player = make_player(ScriptedSource(script))

    for _ in range(closing):
        player.step()
    wait_until(request.exists)
    os.utime(request, (0, 0))
    wait_until(lambda: request.stat().st_mtime > 0)  # touched again
    for _ in range(10):
        player.step()
    assert player.step().view.service.page is None
    time.sleep(0.1)  # the background thread took the stop
    os.utime(request, (0, 0))
    time.sleep(0.1)

    assert request.stat().st_mtime == 0


def test_heartbeat_stops_while_the_render_loop_stalls_and_resumes_with_it(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    player = make_player(ScriptedSource())
    player.step()
    first = heartbeat_time(data_dir)

    time.sleep(0.2)  # twenty heartbeat periods without a refresh
    stalled = heartbeat_time(data_dir)
    player.step()

    assert stalled == first
    wait_until(lambda: heartbeat_time(data_dir) != first)


def test_no_heartbeat_before_the_first_frame(
    make_player, data_dir, fast_upkeep
):  # pylint: disable=unused-argument
    player = make_player(ScriptedSource())

    time.sleep(0.2)  # twenty heartbeat periods before the first refresh
    assert not (data_dir / HEARTBEAT_FILE).exists()
    player.step()

    wait_until((data_dir / HEARTBEAT_FILE).exists)
    assert json.loads((data_dir / HEARTBEAT_FILE).read_text())["beats"] == 1


@pytest.fixture(name="checkout")
def fixture_checkout(tmp_path, monkeypatch):
    """A git repo with one commit as the package's checkout; its HEAD."""
    repo = tmp_path / "checkout"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run(
        [*git, "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "one"],
        check=True,
    )
    monkeypatch.setattr(app, "PACKAGE_DIR", repo)
    return subprocess.run(
        [*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_heartbeat_names_the_commit_and_start_of_the_running_player(
    make_player, data_dir, fast_upkeep, checkout
):  # pylint: disable=unused-argument
    before = time.time()
    player = make_player(ScriptedSource())
    first = heartbeat_of(player, data_dir)

    second = heartbeat_of(player, data_dir)

    assert first["commit"] == second["commit"] == checkout
    assert before <= first["started"] == second["started"] <= time.time()
    assert second["beats"] == first["beats"] + 1


def test_player_outside_git_beats_with_commit_unknown(
    make_player, data_dir, fast_upkeep, tmp_path, monkeypatch
):  # pylint: disable=unused-argument
    export = tmp_path / "export"
    export.mkdir()
    monkeypatch.setattr(app, "PACKAGE_DIR", export)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))

    player = make_player(ScriptedSource())

    assert app.running_commit() == "unknown"
    assert heartbeat_of(player, data_dir)["commit"] == "unknown"


def test_upkeep_thread_survives_an_exception(
    make_player, data_dir, fast_upkeep, monkeypatch
):  # pylint: disable=unused-argument
    write = app.write_heartbeat
    attempts = []

    def fails_once(path, *args):
        attempts.append(path)
        if len(attempts) == 1:
            raise OSError("disk full")
        write(path, *args)

    monkeypatch.setattr(app, "write_heartbeat", fails_once)
    make_player(ScriptedSource()).step()

    heartbeat_time(data_dir)
    assert len(attempts) >= 2


def test_a_reread_frame_list_makes_the_loader_forget_the_scene(
    make_player, data_dir, fast_upkeep, monkeypatch
):  # pylint: disable=unused-argument
    forgotten = []
    monkeypatch.setattr(
        app.FrameLoader,
        "forget",
        lambda _, scene_id: forgotten.append(scene_id),
    )
    make_player(ScriptedSource()).step()
    heartbeat_time(data_dir)  # the catalog was read once

    scene_dir = data_dir / SCENES_DIR / "b"
    (scene_dir / FRAMES_FILE).unlink()
    write_frames(scene_dir, 10)

    wait_until(lambda: forgotten == ["b"])


def _refreshes(rows, speed=P.grund_fps):
    """Refreshes from (time in display periods, wanted, shown or None)."""
    return [
        Refresh(
            t / HZ,
            View(scene_id="a", frame=wanted, speed=speed),
            None if shown is None else Frame("a", shown, 1, 1, None, 3),
        )
        for t, wanted, shown in rows
    ]


@pytest.mark.parametrize(
    ("refreshes", "expected"),
    [
        pytest.param(
            _refreshes([(0, 0, 0), (1, 1, 1), (2, 2, 1), (3, 3, None)]),
            {"wrong": 2},
            id="fallback-and-miss-at-1x",
        ),
        pytest.param(
            _refreshes([(0, 0, 0), (1, 1, 1), (2, 4, 4)]),
            {"skipped": 2},
            id="skipped",
        ),
        pytest.param(
            _refreshes([(0, 0, 0), (1, 1, 1), (3, 2, 2)]),
            {"judder": 1},
            id="judder",
        ),
        # A jump back: the loader holds the last frame until frame 0 is
        # decoded.
        pytest.param(
            _refreshes(
                [(0, 10, 10), (1, 11, 11), (2, 0, 11), (3, 0, 11), (4, 1, 1)]
            ),
            {"startup": 2, "longest_startup": 2},
            id="start-up-after-loop-restart",
        ),
        # STARTUP_MAX_S is 15 display periods; t 2.25 to 17 are start-up.
        # The jump is a quarter period late, so no refresh lies on the
        # boundary, where float rounding would decide.
        pytest.param(
            _refreshes(
                [(0, 10, 10), (1, 11, 11), (2.25, 0, 11)]
                + [(t, 0, 11) for t in range(3, 20)]
                + [(20, 1, 1)]
            ),
            {"startup": 16, "longest_startup": 16, "wrong": 2},
            id="start-up-past-startup-max-is-lost",
        ),
        pytest.param(
            _refreshes([(t, t // 2, None) for t in range(20)]),
            {"startup": 16, "longest_startup": 16, "wrong": 4},
            id="loader-that-never-delivers-is-lost",
        ),
        pytest.param(
            _refreshes([(0, 0, None), (1, 8, 0), (2, 16, 0)], speed=100.0),
            {},
            id="scrubbing",
        ),
    ],
)
def test_p1_lost_frames_count_only_what_is_lost_at_1x(refreshes, expected):
    lost_frames = LostFrames(P.grund_fps, 1 / HZ)

    for refresh in refreshes:
        lost_frames.add(refresh)

    counts = {
        name: getattr(lost_frames, name)
        for name in ("wrong", "skipped", "judder", "startup", "longest_startup")
    }
    assert counts == dict.fromkeys(counts, 0) | expected
    assert lost_frames.lost == sum(
        expected.get(name, 0) for name in ("wrong", "skipped", "judder")
    )


def _short_p1():
    one_x = LostFrames(P.grund_fps, 1 / HZ)
    for refresh in _refreshes([(0, 0, 0), (1, 0, 0), (2, 1, 1)]):
        one_x.add(refresh)
    return _p1_line(one_x, 20.0), _p1_passed(one_x, 20.0)


def _short_p2():
    frame_count = 100
    at_max = _AtMax(P, frame_count, 1 / HZ, 5.0)
    speed = P.spul_max(frame_count) * P.grund_fps
    refreshes = _refreshes([(t, 10 * t, 10 * t) for t in range(4)], speed)
    for previous, refresh in zip(refreshes, refreshes[1:]):
        at_max.add(refresh, previous)
    return at_max.line(at_max.why_short), at_max.passed


def _no_rewind():
    rewinding = _Rewinding(P, 100, 1 / HZ, 1.0)
    refreshes = _refreshes([(t, 99, 99) for t in range(4)])
    for previous, refresh in zip(refreshes, refreshes[1:]):
        rewinding.add(refresh, previous)
    return rewinding.line(rewinding.why_short), rewinding.passed


@pytest.mark.parametrize(
    ("measure", "prefix"),
    [
        (_short_p1, "P1 NOT MEASURED (player ended): "),
        (_short_p2, "P2 NOT MEASURED (scene too short to reach SPUL_MAX): "),
        (
            _no_rewind,
            "P2 rewind NOT MEASURED (rewind too short to reach SPUL_START): ",
        ),
    ],
    ids=["p1", "p2", "rewind"],
)
def test_p1_p2_a_stretch_shorter_than_asked_is_not_measured_and_fails(
    measure, prefix
):
    line, passed = measure()

    assert line.startswith(prefix)
    assert not passed


# What runs in a fresh interpreter: `python -m zeitmaschine play` with a
# scripted keyboard that opens the service mode, starts a new live scene
# and closes the window once the scene is on disk.
_PLAYER_RUN = """
import json, sys, time
from pathlib import Path

from zeitmaschine import __main__ as cli
from zeitmaschine.inputs import keyboard
from zeitmaschine.pi import system
from zeitmaschine.pi.system import log_only_actions
from zeitmaschine.core.events import Button, RawEvent
from zeitmaschine.core.scenes.edit import live_scenes
from zeitmaschine.core.scenes.format import write_data_version

data_dir, hold_s = Path(sys.argv[1]), float(sys.argv[2])
write_data_version(data_dir)
(data_dir / "config.toml").write_text(f"[params]\\nservice_halten = {hold_s}\\n")
# Menu entry 3 is Neue Live-Szene; Play, then Ja.
keys = [Button.FORWARD] * 3 + [Button.PLAY, Button.FORWARD, Button.PLAY]
plan = [(0.0, Button.PREV, True), (0.0, Button.NEXT, True)]
plan += [(hold_s + 0.3, Button.PREV, False), (hold_s + 0.3, Button.NEXT, False)]
for n, key in enumerate(keys):
    at = hold_s + 0.6 + 0.1 * n
    plan += [(at, key, True), (at + 0.05, key, False)]


class Source:
    desktop_requested = quit_requested = False

    def __init__(self, _config):
        self.start = None

    def initially_down(self):
        return set()

    def poll(self, now):
        self.start = now if self.start is None else self.start
        due = [step for step in plan if step[0] <= now - self.start]
        del plan[: len(due)]
        if not plan and (live_scenes(data_dir) or now - self.start > 20):
            self.quit_requested = True
        return [RawEvent(key, down, False, now) for _, key, down in due]

    def close(self):
        pass


# The command line imports these when it plays, so patch them at home.
keyboard.play_source = Source
system.linux_actions = log_only_actions
code = cli.main(["play", "--windowed", "--data-dir", str(data_dir)])
print(json.dumps({
    "code": code,
    "live": [meta.title for _, meta in live_scenes(data_dir)],
    "cv2": "cv2" in sys.modules,
}))
"""


def test_p5_player_never_loads_cv2(tmp_path):
    # OpenCV is the recorder's alone: importing it stalls the render loop
    # for tens of milliseconds. A fresh interpreter, so no other test's
    # import hides one.
    env = os.environ | {"SDL_VIDEODRIVER": "offscreen"}
    if sys.platform == "darwin":
        env["SDL_VIDEO_EXTERNAL_CONTEXT"] = "1"

    result = subprocess.run(
        [sys.executable, "-c", _PLAYER_RUN, str(tmp_path), "1.2"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=True,
    )

    outcome = json.loads(result.stdout.splitlines()[-1])
    assert outcome == {"code": 0, "live": ["Live 1"], "cv2": False}


def test_the_player_waits_until_a_display_is_there(monkeypatch, caplog):
    """No screen is not an error: it asks again and says so once."""
    missing = pygame.error("kmsdrm not available")
    tries = iter([missing, missing, None])

    def init():
        error = next(tries)
        if error is not None:
            raise error

    monkeypatch.setattr(app.pygame.display, "init", init)
    slept = []

    with caplog.at_level(logging.INFO, logger=app.logger.name):
        app.wait_for_display(slept.append)

    assert len(slept) == 2
    assert [record.getMessage() for record in caplog.records] == [
        "no display, waiting for one: kmsdrm not available",
        "display found",
    ]


def test_a_player_waiting_for_a_display_stops_on_sigterm():
    """SDL's handler turns SIGTERM into an event nobody reads while the
    player waits; systemd would kill it only after its stop timeout."""
    code = "from zeitmaschine.player.app import wait_for_display as w; w()"
    with subprocess.Popen(
        [sys.executable, "-c", code],
        env={**os.environ, "SDL_VIDEODRIVER": "no-such-driver"},
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        assert "no display" in process.stderr.readline()
        process.terminate()
        try:
            assert process.wait(5) == -signal.SIGTERM
        finally:
            process.kill()
