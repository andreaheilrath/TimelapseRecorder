"""The player: one pass of the loop per display refresh.

The render loop only reads memory: input, director, loader bookkeeping,
drawing. Everything that touches the disk or the network (catalog refresh,
heartbeat, status lines, the camera preview) runs in a background thread;
the service actions, which may block for seconds, in one of their own.
"""

import dataclasses
import json
import logging
import os
import queue
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol

import pygame

from zeitmaschine.core.config import Config, DisplaySettings
from zeitmaschine.core.events import Button, KeyEvent, RawEvent
from zeitmaschine.core.player_settings import (
    PlayerSettings,
    default_settings,
    read_settings,
)
from zeitmaschine.core.scenes.catalog import FrameTime, Scene, SceneInfo
from zeitmaschine.core.scenes.edit import live_scenes, new_scene
from zeitmaschine.core.scenes.format import (
    DEFAULT_INTERVAL_S,
    HEARTBEAT_FILE,
    STATUS_FILE,
    UPDATE_SHOWN_FILE,
    Crop,
    capture_interval,
)
from zeitmaschine.inputs.input_gate import InputGate
from zeitmaschine.pi.network import (
    JoinOutcome,
    NetworkMode,
    NetworkState,
    local_name,
)
from zeitmaschine.pi.power import Throttled
from zeitmaschine.pi.system import Actions
from zeitmaschine.player.director import Director
from zeitmaschine.player.frames import Frame, FrameLoader, jpeg_decoder
from zeitmaschine.player.renderer import DisplayConfig, Renderer
from zeitmaschine.player.service import (
    UNKNOWN,
    Aim,
    AimPicture,
    UpdateStatus,
    WlanPage,
    boot_id,
    clock_line,
    gigabytes,
    join_line,
    live_title,
    network_line,
    power_line,
    read_update_status,
    recorder_lines,
    scene_titles,
    status_clock_confirmed,
    update_line,
    uptime_s,
    wlan_page,
)
from zeitmaschine.player.service_menu import ACTION_LABELS, ServiceAction
from zeitmaschine.player.timing import LostFrames, Refresh, Timing
from zeitmaschine.player.view import View

logger = logging.getLogger(__name__)

WINDOW_SIZE = (540, 960)
HEARTBEAT_S = 5.0
CATALOG_REFRESH_S = 2.0
# How often the firmware's under-voltage and throttling bits are read,
# service mode or not, so the log tells of a weak power supply.
POWER_READ_S = 10.0
# Used when the driver does not report the display's refresh rate.
DEFAULT_HZ = 60.0

_UPKEEP_TICK_S = 1.0
_DISPLAY_RETRY_S = 2.0
_JOIN_TIMEOUT_S = 5.0


class InputSource(Protocol):
    """Key edges from a device; see the inputs package.

    The player clears desktop_requested when it refuses the request.
    """

    desktop_requested: bool
    quit_requested: bool

    def initially_down(self) -> Iterable[Button]:
        """Buttons already held at start (E4)."""

    def poll(self, now: float) -> list[RawEvent | KeyEvent]:
        """The raw events since the last call; a keyboard's service keys
        as KeyEvents, which pass the input gate by."""

    def close(self) -> None:
        """Release the device; the player calls it once it closes."""


class SceneCatalog(Protocol):
    """The director's catalog plus what the app needs (catalog.Catalog).

    recorder_status and live_age_s are as the last refresh found them.
    """

    recorder_status: dict[str, Any] | None
    live_age_s: float | None

    def scenes(self) -> Sequence[SceneInfo]:
        """The current scenes, from memory."""

    def frame_time(self, scene_id: str, index: int) -> FrameTime | None:
        """Time info of one frame, from memory."""

    def scene(self, scene_id: str) -> Scene | None:
        """The loaded scene, for frame paths, crop and generation."""

    def refresh(self) -> None:
        """Reread the disk; called from the background thread only."""


def wait_for_display(sleep: Callable[[float], None] = time.sleep) -> None:
    """Return once SDL can open the display.

    KMSDRM is not available while no screen is connected. Waiting here
    instead of failing keeps systemd from restarting the player every few
    seconds; a screen plugged in later is found at the next try.
    """
    waiting = False
    while True:
        try:
            pygame.display.init()
        except pygame.error as error:
            # The failed init leaves SDL's handler, which turns SIGTERM
            # into an event nobody reads here.
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            if not waiting:
                logger.warning("no display, waiting for one: %s", error)
                waiting = True
            sleep(_DISPLAY_RETRY_S)
            continue
        if waiting:
            logger.info("display found")
        return


def display_config(settings: DisplaySettings, windowed: bool) -> DisplayConfig:
    """A 540x960 window, or the display as configured.

    Without a configured size the display's own size is used.
    """
    size, fullscreen = settings.size, settings.fullscreen
    if windowed:
        size, fullscreen = WINDOW_SIZE, False
    elif size is None:
        pygame.display.init()
        size = pygame.display.get_desktop_sizes()[0]
    return DisplayConfig(
        size=size,
        fullscreen=fullscreen,
        rotation=settings.rotation,
        frame_rotation=settings.frame_rotation,
    )


class Player:  # pylint: disable=too-many-instance-attributes
    """Window, loader, director and the background thread, until close().

    clock and sleep are injected for tests; step() runs one refresh.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-statements
        self,
        config: Config,
        catalog: SceneCatalog,
        display: DisplayConfig,
        source: InputSource,
        actions: Actions,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._data_dir = config.data_dir
        self._catalog = catalog
        self._source = source
        self._actions = actions
        self._clock = clock
        self._sleep = sleep
        # display's rotations are the defaults; player.json may turn both.
        self._default_settings = default_settings(
            config.display.progress_bar,
            config.params.vorschau_dauer,
            rotation=display.rotation,
            frame_rotation=display.frame_rotation,
        )
        self._settings_error: str | None = None
        # Swapped whole by the background thread, read by the render loop.
        self._settings = self._read_settings()
        self._display = _turned(display, self._settings)
        self._renderer = Renderer(self._display)
        pygame.mouse.set_visible(False)  # O1, in every mode
        hz = pygame.display.get_desktop_refresh_rates()[0] or DEFAULT_HZ
        self._period = 1.0 / hz
        self._due = clock()
        # The decode size ignores the crop on purpose: its insets only cut
        # a stamp border, so the cut frame still about covers the screen.
        # _turn sets its size anew.
        self._decode = jpeg_decoder(*frame_oriented_size(self._display))
        self._loader = FrameLoader(
            self._frame_path,
            self._decode,
            config.workers,
            config.cache_mb * 2**20,
            display_hz=hz,
        )
        self._gate = InputGate(config.params, source.initially_down())
        self._director = Director(
            catalog, config.params, self._gate, settings=self._settings
        )
        self._version = _version()
        # zm update checks that the player it started runs the new commit.
        self._commit = running_commit()
        self._started = time.time()
        # Counts the openings of the service mode; render loop writes. The
        # status lines and an action's outcome carry the session they
        # were made for, so one that comes in after the mode closed never
        # shows in a later session.
        self._session = 0
        # Swapped whole by the background thread, read by the render loop.
        self._status_lines: tuple[int, tuple[str, ...]] = (0, ())
        # The status's power line (None for none) and whether its
        # under-voltage was logged; background thread only.
        self._power: tuple[str | None, bool] = (None, False)
        self._aim_picture: AimPicture | None = None
        self._wlan_page: WlanPage | None = None
        # Aim requests the background thread runs; _wake hurries it.
        self._jobs: queue.SimpleQueue[ServiceAction] = queue.SimpleQueue()
        self._wake = threading.Event()
        # Set to have the background thread read status and network now.
        self._refresh_now = threading.Event()
        # Whether the service mode is open or opening; render loop writes.
        self._service_open = False
        # The service actions with their session, one at a time in order;
        # None ends the thread.
        self._action_jobs: queue.SimpleQueue[
            tuple[ServiceAction, int] | None
        ] = queue.SimpleQueue()
        # Those queued or running: confirmed again meanwhile, an action is
        # not queued twice, so a hanging nmcli cannot pile up hotspot
        # toggles whose count decides the mode it ends in.
        self._actions_pending: set[ServiceAction] = set()
        # The session and outcome of the last one, swapped whole; for an
        # update it started also when, as zm update's own state from then
        # on says more. The render loop writes it too, for an action it
        # refuses while the update runs.
        self._last_action: tuple[int, str, float | None] | None = None
        # zm update's status as the background thread last read it, and
        # whether the update unit runs (read while the service mode is
        # open, set at once when it starts here).
        self._boot = boot_id()
        self._update: UpdateStatus | None = None
        self._update_running = False
        # The outcome the service mode last opened for, kept across a
        # restart, which every update makes; set: open it now.
        self._update_shown = self._read_update_shown()
        # An outcome's key to open the service mode for, set by the
        # upkeep thread; the render loop clears it once it opened.
        self._update_to_open: str | None = None
        # Background thread only.
        self._aim = Aim(config.data_dir, self._decode)
        self._network: NetworkState | None = None
        # The last join of a new WLAN from the web interface (E8).
        self._join: JoinOutcome | None = None
        self._end: Callable[[], None] | None = None
        self.lost_frames = LostFrames(config.params.grund_fps, self._period)
        # Passes of step(); the heartbeat only beats while they go on.
        self._steps = 0
        self._timing = Timing(self._loader, self.lost_frames, clock())
        self._stop = threading.Event()
        self._upkeep_thread = threading.Thread(
            target=self._upkeep, name="player-upkeep", daemon=True
        )
        self._upkeep_thread.start()
        # A daemon, never joined: an action may hang in nmcli, and closing
        # must not wait for it.
        threading.Thread(
            target=self._run_actions, name="player-actions", daemon=True
        ).start()
        logger.info("player %s started, %.0f Hz", self._version, hz)

    @property
    def done(self) -> bool:
        """A quit, desktop or shutdown request ended the loop."""
        return self._end is not None

    def run(self) -> None:
        """Play until a request ends it, close, then act on the request."""
        try:
            while self._end is None:
                self.step()
        finally:
            self.close()
        self._end()

    def step(self) -> Refresh:
        """One refresh: input, director, frame, draw, present."""
        t = self._clock()
        for raw in self._source.poll(t):
            if isinstance(raw, KeyEvent):
                self._director.handle_key(raw)  # only the service mode
                continue
            for event in self._gate.feed(raw):
                self._director.handle(event)
        for event in self._gate.tick(t):
            self._director.handle(event)
        self._director.set_settings(self._settings)
        self._turn(self._settings)
        session, lines = self._status_lines
        self._director.set_status_lines(
            lines if session == self._session else ()
        )
        network = self._network
        self._director.set_hotspot_on(
            network is not None and network.mode is NetworkMode.HOTSPOT
        )
        self._director.set_update_running(self._update_running)
        key = self._update_to_open
        if key is not None:
            # Before the first view() the director cannot open yet; then
            # the next step does.
            self._open_for_update(key)
        view = self._director.view(t)
        self._note_service(view)
        requests = self._director.take_actions()
        info = next(
            (s for s in self._catalog.scenes() if s.id == view.scene_id), None
        )
        frame, crop = self._frame(view, info)
        self._renderer.draw(
            view, frame, crop, aim=self._aim_picture, wlan=self._wlan_page
        )
        self._renderer.present()
        self._pace(t)
        self._timing.presented(self._clock())
        if self._end is None:
            self._end = self._ending(requests)
        end = None if info is None else info.frame_count - 1
        refresh = Refresh(t, view, frame, end)
        self.lost_frames.add(refresh)
        self._steps += 1
        return refresh

    def close(self) -> None:
        """Stop the background thread, loader and source, close the window.

        Closing again does nothing.
        """
        if self._stop.is_set():
            return
        self._stop.set()
        self._wake.set()
        self._action_jobs.put(None)
        self._upkeep_thread.join(_JOIN_TIMEOUT_S)
        # Before the desktop action, which needs the buttons free (E7).
        self._source.close()
        self._loader.close()
        self._renderer.close()

    def _note_service(self, view: View) -> None:
        """Track whether the service mode is open, for the background
        thread; each opening starts a new session."""
        service_open = view.service is not None or view.service_holding
        if service_open == self._service_open:
            return
        self._service_open = service_open
        if service_open:
            self._session += 1
            self._refresh_now.set()
            self._wake.set()

    def _frame(
        self, view: View, info: SceneInfo | None
    ) -> tuple[Frame | None, Crop | None]:
        """Ask the loader for the view's frame and those after it."""
        scene_id = view.scene_id
        if info is None:
            return None, None
        direction = -1 if view.speed < 0 else 1
        self._loader.want(
            scene_id,
            view.frame,
            direction,
            abs(view.speed),
            info.frame_count,
            view.rewind,
            view.step,
        )
        scene = self._catalog.scene(scene_id)
        crop = scene.meta.crop if scene is not None else None
        return self._loader.get(scene_id, view.frame), crop

    def _frame_path(self, scene_id: str, index: int) -> Path:
        """Runs in the loader's workers."""
        scene = self._catalog.scene(scene_id)
        if scene is None:
            raise LookupError(f"scene {scene_id} is gone")
        return scene.frame_path(index)

    def _pace(self, started: float) -> None:
        # Without vsync (the offscreen driver) present returns at once;
        # sleep to the next refresh on a fixed schedule instead of
        # spinning, so oversleeping is made up next time. With vsync a
        # pass takes a whole refresh and this never sleeps.
        now = self._clock()
        self._due = max(self._due + self._period, now)
        if now - started < self._period / 2:
            self._sleep(self._due - now)

    def _ending(
        self, requests: list[ServiceAction]
    ) -> Callable[[], None] | None:
        if self._source.quit_requested:
            return lambda: logger.info("window closed")
        if self._source.desktop_requested:
            if not self._refused_while_updating(ServiceAction.DESKTOP):
                return self._actions.switch_to_desktop  # E7: Esc
            # Taken back, or the Esc would switch once the update is over.
            self._source.desktop_requested = False
        for request in requests:
            if self._refused_while_updating(request):
                continue
            if request is ServiceAction.DESKTOP:
                return self._actions.switch_to_desktop  # E7
            if request is ServiceAction.SHUTDOWN:
                return self._actions.shutdown  # E6
            if request is ServiceAction.REBOOT:
                return self._actions.reboot  # E6
            if request in (ServiceAction.AIM_START, ServiceAction.AIM_STOP):
                self._jobs.put(request)
                self._wake.set()
            else:
                # They may block for seconds: not in the background
                # thread, whose heartbeat and preview request would lapse.
                if request not in self._actions_pending:
                    self._actions_pending.add(request)
                    self._action_jobs.put((request, self._session))
        return None

    def _refused_while_updating(self, request: ServiceAction) -> bool:
        """While zm update runs, no reboot, shutdown or desktop cuts it
        off, and no second update starts; the status line says so."""
        if not self._update_running or request not in (
            ServiceAction.REBOOT,
            ServiceAction.SHUTDOWN,
            ServiceAction.DESKTOP,
            ServiceAction.UPDATE,
        ):
            return False
        if request is ServiceAction.UPDATE:
            # From any time on: the progress of the one that runs shows.
            self._last_action = (self._session, "Update läuft", 0.0)
        else:
            what = ACTION_LABELS[request]
            self._last_action = (
                self._session,
                f"Update läuft, „{what}“ erst danach",
                None,
            )
        logger.info("%s refused while the update runs", request.name)
        self._refresh_now.set()
        self._wake.set()
        return True

    # Background thread

    def _upkeep(self) -> None:
        """Service actions, camera preview, catalog refresh, status lines
        and heartbeat, until close()."""
        generations: dict[str, tuple[Scene, int]] = {}
        next_refresh = next_heartbeat = next_power = 0.0
        beat_steps: int | None = None
        beats = 0
        while True:
            # Before the work: a wake during it brings the next pass at once.
            self._wake.clear()
            now = time.monotonic()
            # Nothing that goes wrong here may stop the thread: without it
            # the show would no longer see new frames or report its health.
            try:
                self._run_jobs()
                self._aim_picture = self._aim.update()
                self._check_update()
                if self._refresh_now.is_set():
                    self._refresh_now.clear()
                    next_refresh = next_power = now
                if now >= next_power:
                    next_power = now + POWER_READ_S
                    self._read_power()
                if now >= next_refresh:
                    next_refresh = now + CATALOG_REFRESH_S
                    self._refresh_catalog(generations)
                    self._settings = self._read_settings()
                    # Only shown in the service mode, so only read there.
                    if self._service_open:
                        self._refresh_service()
                # A player that fails on its first frame, or a frozen
                # screen, must not look healthy: the first beat comes
                # after the first frame, each next one only if the render
                # loop went on since.
                if now >= next_heartbeat and self._steps:
                    next_heartbeat = now + HEARTBEAT_S
                    steps = self._steps
                    if steps == beat_steps:
                        logger.warning("render loop stalled, no heartbeat")
                    else:
                        write_heartbeat(
                            self._data_dir / HEARTBEAT_FILE,
                            self._version,
                            self._commit,
                            self._started,
                            beats + 1,
                        )
                        beats += 1
                        beat_steps = steps
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("background upkeep failed")
            self._wake.wait(_UPKEEP_TICK_S)
            if self._stop.is_set():
                return

    def _read_power(self) -> None:
        """The power line from the firmware's bits; a warning in the log
        when under-voltage first shows, which the firmware then keeps set
        until the next boot: once, not at every read. Heat alone is no
        warning (power_line)."""
        bits = self._actions.throttled()
        flags = None if bits is None else Throttled.of(bits)
        line = power_line(flags)
        logged = self._power[1]
        if flags is not None and flags.under_voltage_occurred and not logged:
            logger.warning("power: %s (get_throttled=%#x)", line, bits)
            logged = True
        self._power = (line, logged)

    def _run_jobs(self) -> None:
        """Start or stop the camera preview as asked."""
        while True:
            try:
                request = self._jobs.get_nowait()
            except queue.Empty:
                return
            if request is ServiceAction.AIM_START:
                self._aim.start()
            else:
                self._aim.stop()

    def _check_update(self) -> None:
        """Read zm update's status; ask to open the service mode for an
        outcome of an update it started, once (UpdateStatus)."""
        update = read_update_status(self._data_dir, self._boot, uptime_s())
        self._update = update
        if update is None or not update.outcome_to_open():
            return
        if update.key in (self._update_shown, self._update_to_open):
            return
        logger.info("opening the service mode for the update's outcome")
        self._update_to_open = update.key

    def _open_for_update(self, key: str) -> None:
        """Open the service mode for the outcome KEY; only once it is open
        does it count as shown, here and across a restart."""
        if not self._director.open_service():
            return
        self._update_shown = key
        self._update_to_open = None
        try:
            (self._data_dir / UPDATE_SHOWN_FILE).write_text(
                key + "\n", encoding="utf-8"
            )
        except OSError as error:
            logger.warning("update outcome shown: %s", error)

    def _read_update_shown(self) -> str | None:
        try:
            path = self._data_dir / UPDATE_SHOWN_FILE
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return None

    def _refresh_service(self) -> None:
        session = self._session
        self._update_running = self._actions.update_running()
        network = self._actions.network_state()
        self._join = self._actions.join_outcome()
        if network != self._network:
            self._network = network
            self._wlan_page = wlan_page(network, local_name())
        self._status_lines = (session, self._read_status(network, session))

    # Action thread

    def _run_actions(self) -> None:
        """Run the service actions handed over, in order, until None."""
        while (job := self._action_jobs.get()) is not None:
            request, session = job
            if request is ServiceAction.UPDATE:
                self._last_action = (session, *self._start_update())
            else:
                outcome = self._service_action(request)
                self._last_action = (session, outcome, None)
            self._actions_pending.discard(request)
            self._refresh_now.set()  # show the outcome now
            self._wake.set()

    def _service_action(self, request: ServiceAction) -> str:
        """Run an action that may block; says in German how it went.

        A failure is logged and shown; playback goes on either way.
        """
        what = ACTION_LABELS[request]
        if request is ServiceAction.NEW_LIVE_SCENE:
            try:
                return f"Neue Live-Szene „{self._new_live_scene()}“ gestartet"
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("service action %s failed", request.name)
                return f"{what} fehlgeschlagen"
        try:
            if request in (ServiceAction.HOTSPOT_ON, ServiceAction.HOTSPOT_OFF):
                worked = self._actions.set_hotspot(
                    request is ServiceAction.HOTSPOT_ON
                )
            else:
                worked = self._actions.new_wlan_password()
        except Exception as error:  # pylint: disable=broad-exception-caught
            # Only the type: the text of a failed nmcli call may hold the
            # WLAN password, and neither log nor screen may show it.
            logger.error(
                "service action %s failed: %s",
                request.name,
                type(error).__name__,
            )
            worked = False
        return f"{what} erledigt" if worked else f"{what} fehlgeschlagen"

    def _start_update(self) -> tuple[str, float | None]:
        """Queue zm update; what to show until it tells its own state,
        and since when it does (None if it did not start)."""
        since = time.time()
        try:
            worked = self._actions.start_update()
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("service action UPDATE failed")
            worked = False
        if not worked:
            return "Update fehlgeschlagen", None
        logger.info("update to origin's main started from the service mode")
        self._update_running = True
        return "Update gestartet", since

    def _new_live_scene(self) -> str:
        """Start a new live scene as `scene new` does (E6); its title.

        It captures at the interval of the live scene it replaces, else at
        the default.
        """
        confirmed = status_clock_confirmed(
            self._catalog.recorder_status, self._status_age_s()
        )
        title = live_title(
            confirmed, date.today(), scene_titles(self._data_dir)
        )
        live = live_scenes(self._data_dir)
        interval_s = (
            capture_interval(live[0][1].interval_s)
            if live
            else DEFAULT_INTERVAL_S
        )
        scene_id = new_scene(self._data_dir, title, interval_s)
        logger.info(
            "new live scene %s (%s) from the service mode", scene_id, title
        )
        return title

    def _turn(self, settings: PlayerSettings) -> None:
        """Turn screen and frames as settings say, if they changed; render
        loop only."""
        display = _turned(self._display, settings)
        if display == self._display:
            return
        size = frame_oriented_size(display)
        self._renderer.turn(display.rotation, display.frame_rotation)
        if size != frame_oriented_size(self._display):
            # Frames decoded for the other orientation may be too small;
            # the one on screen stays until its successor is decoded.
            self._decode.size = size
            self._loader.redecode()
        self._display = display

    def _read_settings(self) -> PlayerSettings:
        """player.json, which the web service writes (S6, O10); a bad
        one means the defaults."""
        try:
            settings = read_settings(self._data_dir, self._default_settings)
        except (OSError, ValueError) as error:
            # Reread every few seconds: logged once, not on every read.
            if str(error) != self._settings_error:
                logger.warning("player settings: %s", error)
            self._settings_error = str(error)
            return self._default_settings
        self._settings_error = None
        return settings

    def _refresh_catalog(
        self, generations: dict[str, tuple[Scene, int]]
    ) -> None:
        self._catalog.refresh()
        for info in self._catalog.scenes():
            scene = self._catalog.scene(info.id)
            if scene is None:
                continue
            current = (scene, scene.generation)
            # A reread frame list may hold other frames at the same index.
            if generations.get(info.id, current) != current:
                self._loader.forget(info.id)
            generations[info.id] = current

    def _read_status(
        self, network: NetworkState, session: int
    ) -> tuple[str, ...]:
        """System status for the service screen (E6), in German; with
        the outcome of an action of this service session."""
        try:
            free_text = gigabytes(shutil.disk_usage(self._data_dir).free)
        except OSError:
            free_text = UNKNOWN
        status = self._catalog.recorder_status
        status_age_s = self._status_age_s()
        power = self._power[0]
        confirmed = status_clock_confirmed(status, status_age_s)
        lines = (
            *((power,) if power else ()),
            f"Version {self._version}",
            f"Frei: {free_text}",
            *(() if confirmed else (clock_line(datetime.now()),)),
            network_line(network),
            *recorder_lines(status, status_age_s, self._catalog.live_age_s),
        )
        action = self._action_line(session)
        if action:
            lines += (f"Letzte Aktion: {action}",)
        return lines

    def _action_line(self, session: int) -> str:
        """The outcome of this session's last action; zm update's state
        instead once the update this session started wrote one, or when
        the session has none (after the restart an update makes). Without
        one, the web interface's join of a new WLAN, if it is newer."""
        last, update, join = self._last_action, self._update, self._join
        line = update_line(update, uptime_s())
        if join is not None and (
            not line or update is None or join.at > update.mtime
        ):
            line = join_line(join) or line
        if last is None or last[0] != session:
            return line
        _, outcome, since = last
        # A whole second earlier, for file systems that keep only those.
        if (
            since is not None
            and update is not None
            and update.mtime >= since - 1
        ):
            return line or outcome
        return outcome

    def _status_age_s(self) -> float | None:
        try:
            # mtime and time.time() are one clock, which need not be confirmed.
            return time.time() - (self._data_dir / STATUS_FILE).stat().st_mtime
        except OSError:
            return None


def write_heartbeat(
    path: Path, version: str, commit: str, started: float, beats: int
) -> None:
    """Write the heartbeat atomically.

    `zm update` checks that commit is the new one, started (epoch
    seconds) after its restart, and beats counts on.
    """
    data = {
        "pid": os.getpid(),
        "monotonic": time.monotonic(),
        "wall": datetime.now().astimezone().isoformat(timespec="seconds"),
        "version": version,
        "commit": commit,
        "started": started,
        "beats": beats,
    }
    tmp = path.with_name(f".{path.name}.tmp")
    # No fsync: after a power cut a stale or missing heartbeat is right.
    tmp.write_text(json.dumps(data) + "\n", encoding="utf-8")
    tmp.replace(path)


def _turned(display: DisplayConfig, settings: PlayerSettings) -> DisplayConfig:
    """display, turned as settings say."""
    return dataclasses.replace(
        display,
        rotation=settings.rotation,
        frame_rotation=settings.frame_rotation,
    )


def frame_oriented_size(display: DisplayConfig) -> tuple[int, int]:
    """The screen's size turned into a recorded frame's own orientation."""
    width, height = display.size
    if (display.rotation + display.frame_rotation) % 180:
        return height, width
    return width, height


# zm installs the package editable, so its checkout is the code running.
PACKAGE_DIR = Path(__file__).parents[1]


def running_commit() -> str:
    """The commit checked out in PACKAGE_DIR, "unknown" outside git."""
    try:
        return subprocess.run(
            ["git", "-C", str(PACKAGE_DIR), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _version() -> str:
    try:
        return metadata.version("zeitmaschine")
    except metadata.PackageNotFoundError:
        return "unbekannt"
