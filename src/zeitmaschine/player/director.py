"""Scene sequence and modes as pure logic: buttons, keys and time in, a View
and service actions out.

Covers preview, playback, visitor and attract mode, the live scene and the
service mode (spec S1-S10, L1-L7, A1-A4, E1, E6-E8, O1-O10, Z14-Z16).
"""

import logging
import math
from collections import deque
from collections.abc import Callable, Sequence
from typing import Protocol

from zeitmaschine.core.events import Button, ButtonEvent, KeyEvent, ServiceKey
from zeitmaschine.core.params import Params
from zeitmaschine.core.player_settings import PlayerSettings, Visibility
from zeitmaschine.core.scenes.catalog import FrameTime, SceneInfo
from zeitmaschine.inputs.input_gate import InputGate
from zeitmaschine.player.service import page_status
from zeitmaschine.player.service_menu import (
    BACK,
    CANCEL,
    DIALOG_BUTTONS,
    KEY_NAMES,
    KEY_TEST_IDLE,
    KEY_TEST_SHOWN,
    MENU,
    WLAN_INDEX,
    WLAN_TITLE,
    YES,
    Entry,
    ServiceAction,
    legend,
    same_entry,
    wlan_menu,
)
from zeitmaschine.player.transport import Direction, Rewind, Transport
from zeitmaschine.player.view import (
    NOW_LABEL,
    Edge,
    Overlay,
    PreviewCard,
    ServiceDialog,
    ServicePage,
    ServiceView,
    Symbol,
    TimePart,
    View,
    clock_text,
    day_text,
    duration_text,
    live_text,
    position_text,
)

logger = logging.getLogger(__name__)

# Fade of the preview card into playback (S7).
PREVIEW_FADE = 0.5
# How dark the first frame is under a fully shown preview card (S6).
PREVIEW_DIM = 0.6
# Fade of the overlay after OVERLAY_NACHLAUF (O2).
OVERLAY_FADE = 0.3
# O9: the edge glow flashes this long when a ride hits a bound, then
# stays at EDGE_HOLD while the ride pushes on, and fades out this long.
BUMP_FLASH = 0.3
EDGE_HOLD = 0.5
# The service mode closes after this long without a press (E6): long
# enough to read the status and the WLAN view at ease; |◀ and ▶| close it
# at once anyway.
SERVICE_TIMEOUT = 120.0
# While zm update runs the service mode waits for its outcome, but no
# longer than this after the last press: a hung update must not keep the
# menu in front of visitors (the unit gives up after 45 min).
UPDATE_SERVICE_TIMEOUT = 1200.0
# O8: the red dot of the live picture is lit for LIVE_DOT_ON of every
# LIVE_DOT_PERIOD, like a camera's recording light.
LIVE_DOT_PERIOD = 1.2
LIVE_DOT_ON = 0.8

# The transport is stepped this far past the predicted end of a scene, so
# rounding cannot leave it a hair short of the last frame.
_END_NUDGE = 1e-6

_DIRECTIONS = {
    Button.BACK: Direction.BACKWARD,
    Button.FORWARD: Direction.FORWARD,
}
_SCENE_STEPS = {Button.PREV: -1, Button.NEXT: 1}
_MENU_STEPS = {ServiceKey.UP: -1, ServiceKey.DOWN: 1}
# What each button does in the service mode, as a keyboard's key does.
_SERVICE_KEYS = {
    Button.BACK: ServiceKey.UP,
    Button.FORWARD: ServiceKey.DOWN,
    Button.PLAY: ServiceKey.ENTER,
    Button.PREV: ServiceKey.CLOSE,
    Button.NEXT: ServiceKey.CLOSE,
}


class Catalog(Protocol):
    """The scenes as step 2.1 provides them.

    The director calls both methods from the render loop, every frame, so
    they return data held in memory and do no file I/O. Refreshing it from
    disk is the app's job.
    """

    def scenes(self) -> Sequence[SceneInfo]:
        """The current scenes in display order, live scene first (L1).

        From memory, without file I/O.
        """

    def frame_time(self, scene_id: str, index: int) -> FrameTime | None:
        """Time info of one frame, None if there is none.

        From memory, without file I/O.
        """


def _live_dot_lit(now: float) -> bool:
    """O8: whether the blinking live dot is lit at now."""
    return now % LIVE_DOT_PERIOD < LIVE_DOT_ON


def _fade_out(elapsed: float, duration: float) -> float:
    """1 until elapsed reaches 0, then linearly down to 0 over duration."""
    return min(1.0, max(0.0, 1.0 - elapsed / duration))


class Director:  # pylint: disable=too-many-instance-attributes
    """Scene sequence, modes and what the display shows.

    Every call takes the current time and first advances to it. A time
    earlier than the last one, or not finite, counts as no time passing.
    """

    def __init__(
        self,
        catalog: Catalog,
        params: Params,
        gate: InputGate,
        *,
        settings: PlayerSettings | None = None,
    ) -> None:
        self._catalog = catalog
        self._params = params
        self._gate = gate
        if settings is None:
            settings = PlayerSettings(preview_s=params.vorschau_dauer)
        self._settings = settings
        self._t: float | None = None
        self._playable: list[SceneInfo] = []
        self._index = 0
        self._scene: SceneInfo | None = None
        # None while the preview card is held; then playback runs.
        self._transport: Transport | None = None
        self._preview_until: float | None = None
        self._fade_from: float | None = None
        # Start of the hold at the end of the scene (Z14).
        self._end_since: float | None = None
        # O7: the newest frame of a fresh live scene was reached at 1x and
        # playback has not left 1x since, so it is catching up with JETZT.
        self._at_now = False
        # No press yet: attract mode from the start (A1).
        self._last_press_t: float | None = None
        self._attract = True
        # Buttons down as the director has seen them, with press times.
        self._down: dict[Button, float] = {}
        # Buttons the current event's advance let go of (S3, E6).
        self._let_go_now: set[Button] = set()
        # Directions handed to the transport and not released, in press
        # order; the last one drives the ride, as in the transport.
        self._held_dirs: list[Direction] = []
        self._ride_dir = Direction.FORWARD
        # Last press or release, or end of a ride; None: no overlay.
        self._last_activity: float | None = None
        self._service_hold_from: float | None = None
        # Set while the service mode is open.
        self._service_last_press: float | None = None
        # In the WLAN submenu: _menu_index is then an index into it.
        self._submenu = False
        self._menu_index = 0
        # Index into DIALOG_BUTTONS while a dialog is open.
        self._dialog_choice: int | None = None
        # The entry whose dialog is open: Ja does what it asked, even if
        # the WLAN changed meanwhile.
        self._dialog_entry: Entry | None = None
        self._hotspot_on = False
        # While zm update runs, the service mode stays open for its
        # outcome (E6's 30 s count from its end).
        self._update_running = False
        self._page: ServicePage | None = None
        self._key_names: deque[str] = deque(maxlen=KEY_TEST_SHOWN)
        # Requested and not yet taken; the app takes them every step.
        self._actions: list[ServiceAction] = []
        self._status_lines: tuple[str, ...] = ()

    @property
    def attract(self) -> bool:
        """Attract mode (True) or visitor mode (False)."""
        return self._attract

    def take_actions(self) -> list[ServiceAction]:
        """The service actions requested since the last call, in order."""
        actions, self._actions = self._actions, []
        return actions

    def set_status_lines(self, lines: Sequence[str]) -> None:
        """System status for the service screen, as the app reads it."""
        self._status_lines = tuple(lines)

    def set_hotspot_on(self, on: bool) -> None:
        """Whether the hotspot runs, as the app last read it (E8): the
        WLAN submenu then offers to turn it off, else on. An open submenu
        follows at once and keeps its choice where it can."""
        if self._submenu and on != self._hotspot_on:
            entry = self._entries()[self._menu_index]
            self._hotspot_on = on
            self._menu_index = same_entry(
                self._entries(), entry, self._menu_index
            )
        self._hotspot_on = on

    def set_update_running(self, running: bool) -> None:
        """Whether zm update runs, as the app last read it: meanwhile the
        open service mode closes only UPDATE_SERVICE_TIMEOUT after the last
        press."""
        if self._update_running and not running and self._t is not None:
            if self._service_last_press is not None:
                self._service_last_press = max(
                    self._service_last_press, self._t
                )
        self._update_running = running

    def open_service(self) -> bool:
        """Open the service mode as holding |◀ and ▶| does (E6), for the
        outcome of an update it started before the player restarted.

        Returns whether it is open now; False before the first view(),
        when there is no time to open it at yet: ask again later.
        """
        if self._t is None:
            return False
        if self._service_last_press is None:
            self._open_service(self._t)
        return True

    def set_settings(self, settings: PlayerSettings) -> None:
        """Title card and overlay (S6, O10), as the app last read them.

        A title card held now keeps the duration it started with.
        """
        self._settings = settings

    def update(self, t: float) -> None:
        """Advance to time t."""
        self._advance(t)

    def handle(self, event: ButtonEvent) -> None:
        """A clean button event from the input gate."""
        self._let_go_now.clear()
        t = self._advance(event.t)
        if t is None:
            return
        if event.button in self._let_go_now:
            # A timer came due before this press and let go of its key:
            # the key acts again only after it is released.
            self._visit(t)
        elif event.pressed:
            self._press(event.button, t)
        else:
            self._release(event.button, t)
        self._check_end(t)

    def handle_key(self, event: KeyEvent) -> None:
        """A keyboard's service key (E6): F1 opens the service mode, the
        others act only while it is open; none reaches playback."""
        self._let_go_now.clear()
        t = self._advance(event.t)
        if t is None:
            return
        key = event.key
        if self._service_last_press is None:
            if key is ServiceKey.OPEN:
                self._visit(t)
                self._open_service(t)
        elif self._page is ServicePage.KEY_TEST and key is not ServiceKey.CLOSE:
            pass  # the key test is for the buttons; Backspace leaves it
        else:
            self._visit(t)
            self._service_last_press = t
            if key is not ServiceKey.OPEN:
                self._service_key(key, t)
        self._check_end(t)

    def view(self, t: float) -> View:
        """What the display shows at time t."""
        now = self._advance(t)
        service = None
        if self._service_last_press is not None:
            service = self._service_view()
        holding = self._opening_progress(now)
        opening = holding if self._settings.service_ring else None
        scene, transport = self._scene, self._transport
        if now is None or scene is None:
            return View(
                empty=True,
                service=service,
                service_opening=opening,
                service_holding=holding is not None,
            )
        card_alpha = self._card_alpha(now)
        visible = service is None
        preview = None
        if visible and card_alpha > 0.0:
            preview = self._preview_card(card_alpha, now)
        overlay = None
        if visible and preview is None:
            overlay = self._overlay(now)
        paused = transport is not None and not transport.playing  # O4
        live = (
            visible
            and transport is not None
            and self._shows_now(transport.frame)
        )
        return View(
            scene_id=scene.id,
            frame=0 if transport is None else transport.frame,
            speed=0.0 if transport is None else transport.speed,
            tempo=1 if transport is None else transport.tempo,
            step=1 if transport is None else transport.step,
            dim=PREVIEW_DIM * card_alpha if preview is not None else 0.0,
            preview=preview,
            overlay=overlay,
            paused=visible and paused,
            live_dot=live and _live_dot_lit(now),
            edge=self._edge(now) if visible else None,
            rewind=self._rewind(),
            service=service,
            service_opening=opening,
            service_holding=holding is not None,
        )

    # Time

    def _advance(self, t: float) -> float | None:
        """Move to time t, firing every timer due on the way.

        Returns the time an event at t applies at, None before the first
        finite time.
        """
        if not math.isfinite(t):
            return self._t
        if self._t is None:
            self._t = t
            self._sync(t)
        while True:
            due, action = min(
                self._timers(), key=lambda timer: timer[0], default=(t, None)
            )
            if action is None or due > t:
                break
            self._run(max(due, self._t))
            action(self._t)
            self._check_end(self._t)
        self._run(max(t, self._t))
        self._sync(self._t)
        self._check_end(self._t)
        return self._t

    def _timers(self) -> list[tuple[float, Callable[[float], None]]]:
        params = self._params
        timers = []
        if self._preview_until is not None:
            timers.append((self._preview_until, self._end_preview))
        if not self._attract:
            timeout_t = self._last_press_t + params.inaktiv_timeout
            timers.append((timeout_t, self._enter_attract))
        transport = self._transport
        if transport is not None and transport.rewind is not None:
            # Z16: stop at its end, so the timer of the scene's end is
            # then counted from the first frame.
            timers.append((transport.rewind_end, transport.update))
        elif (
            transport is not None
            and transport.playing
            and not transport.riding
            and not transport.at_end
        ):
            end_t = self._t + transport.time_to_end()
            timers.append((end_t, self._reach_end))
        if self._end_since is not None:
            timers.append(
                (self._end_since + params.ende_halten, self._end_scene)
            )
        if self._service_hold_from is not None:
            open_t = self._service_hold_from + params.service_halten
            timers.append((open_t, self._open_service))
        if self._service_last_press is not None:
            timeout = (
                UPDATE_SERVICE_TIMEOUT
                if self._update_running
                else SERVICE_TIMEOUT
            )
            close_t = self._service_last_press + timeout
            timers.append((close_t, self._close_service))
        if self._page is ServicePage.KEY_TEST:
            idle_t = self._service_last_press + KEY_TEST_IDLE
            timers.append((idle_t, self._close_page))
        return timers

    def _run(self, t: float) -> None:
        transport = self._transport
        if transport is not None:
            was_riding = transport.riding
            transport.update(t)
            if was_riding and not transport.riding:
                self._last_activity = t  # O2: the end of a ride is activity
        self._t = t
        self._track_now()

    def _track_now(self) -> None:
        """O7: once at the newest frame, JETZT stays while 1x catches up.

        Runs before the catalog's new frame count is taken, so the end is
        seen even when new frames arrive within the same refresh.
        """
        transport, scene = self._transport, self._scene
        if (
            transport is None
            or not transport.playing
            or transport.riding
            or transport.rewind is not None
            or not (scene.is_live and scene.live_fresh)
        ):
            self._at_now = False
        elif transport.at_end:
            self._at_now = True

    def _check_end(self, now: float) -> None:
        """Start or drop the hold at the end of the scene (Z14, Z15, L4)."""
        transport = self._transport
        holding = (
            transport is not None
            and transport.at_end
            and transport.playing
            and not transport.riding
            and transport.rewind is None
            and not self._stays_at_now()
        )
        if holding:
            if self._end_since is None:
                self._end_since = now
        elif not self._attract:
            # A2: in attract mode new frames of a live scene do not restart
            # the hold, or frames faster than ENDE_HALTEN would keep it there.
            self._end_since = None

    def _stays_at_now(self) -> bool:
        """L4: in visitor mode a fresh live scene waits for new frames."""
        scene = self._scene
        return scene.is_live and scene.live_fresh and not self._attract

    # Timer actions

    def _end_preview(self, now: float) -> None:
        self._start_playback(now)
        self._fade_from = now  # S7

    def _enter_attract(self, now: float) -> None:
        logger.info("attract mode")
        self._let_go(list(Button), now)
        self._attract = True
        held = self._scene is not None and self._transport is None
        if held and self._preview_until is None:
            # S6: a card held until a press moves on, as attract mode does.
            self._preview_until = now + self._params.vorschau_dauer
        if self._transport is not None and not self._transport.playing:
            self._transport.toggle_play(now)  # A3: a pause is lifted

    def _reach_end(self, now: float) -> None:
        self._transport.update(now + _END_NUDGE)

    def _end_scene(self, now: float) -> None:
        """Z14: the hold at the end is over."""
        if self._attract:
            self._show_preview((self._index + 1) % len(self._playable), now)
        else:
            # Z16: only the picture; an overlay from before ends here. In a
            # scene of one frame nothing rewinds and the hold starts anew.
            self._end_since = None
            self._transport.start_rewind(now)
            if self._transport.rewind is not None:
                self._last_activity = None

    def _open_service(self, now: float) -> None:
        logger.info("service mode opened")
        self._let_go(list(Button), now)
        self._service_hold_from = None
        self._service_last_press = now
        self._submenu = False
        self._menu_index = 0

    def _close_service(self, now: float, closing: Button | None = None) -> None:
        logger.info("service mode closed")
        self._close_page(now)
        self._dialog_choice = None  # E6: an open dialog counts as cancelled
        self._submenu = False
        # The closing scene key stays down, so the other one pressed with it
        # changes no scene (S5).
        self._let_go([b for b in Button if b is not closing], now)
        self._service_last_press = None
        # An overlay from before the service mode is stale; letting go of
        # the closing key does not bring it back (O2).
        self._last_activity = None

    def _let_go(self, buttons: list[Button], now: float) -> None:
        """S3, E6: no key acts across a change of scene or mode.

        The buttons down now count as let go: a ride they hold ends, and
        they act again only after they are released, a press arriving with
        the change included.
        """
        for event in self._gate.suppress_until_release(buttons, now):
            self._let_go_now.add(event.button)
            self._release(event.button, now)

    def _close_page(self, _now: float) -> None:
        if self._page is ServicePage.AIM:
            self._actions.append(ServiceAction.AIM_STOP)
        self._page = None

    # Scenes

    def _sync(self, now: float) -> None:
        """Follow the catalog: new, vanished and growing scenes."""
        scenes = self._catalog.scenes()
        # S10, L7: scenes without frames are skipped.
        self._playable = [s for s in scenes if s.frame_count >= 1]
        if not self._playable:
            if self._scene is not None:
                logger.warning("no playable scene left")
            self._scene = None
            self._transport = None
            self._held_dirs.clear()
            self._preview_until = None
            self._end_since = None
            return
        ids = [s.id for s in self._playable]
        if self._scene is None:
            self._show_preview(0, now)  # A1, L1
        elif self._scene.id not in ids:
            logger.info("scene %s is gone", self._scene.id)
            index = self._index if self._index < len(ids) else 0
            self._show_preview(index, now)
        else:
            self._index = ids.index(self._scene.id)
            scene = self._playable[self._index]
            if self._transport is not None:
                self._transport.set_frame_count(scene.frame_count)  # L2
                self._transport.set_tempo(scene.tempo)
            self._scene = scene

    def _show_preview(self, index: int, now: float) -> None:
        """Change to a scene and hold its preview card (S1-S4); without
        a title card it plays at once, one held until a press waits for a
        time button, in attract mode the default duration (S6)."""
        self._index = index
        self._scene = self._playable[index]
        logger.debug("preview of scene %s", self._scene.id)
        self._transport = None
        self._held_dirs.clear()
        duration = self._settings.preview_s
        if duration is None and self._attract:
            duration = self._params.vorschau_dauer
        self._preview_until = None if duration is None else now + duration
        self._fade_from = None
        self._end_since = None
        self._last_activity = None
        self._let_go([Button.BACK, Button.FORWARD], now)
        if duration is not None and duration <= 0.0:
            self._start_playback(now)

    def _start_playback(self, now: float) -> None:
        """A new visit of the scene: frame 0, Play, 1x (S2)."""
        self._transport = Transport(
            self._scene.frame_count, self._params, self._scene.tempo
        )
        self._transport.update(now)
        self._held_dirs.clear()
        self._preview_until = None
        self._fade_from = None
        self._end_since = None

    # Buttons

    def _visit(self, t: float) -> None:
        """A4: every press counts for visitor mode."""
        self._last_press_t = t
        if self._attract:
            logger.info("visitor mode")
            self._attract = False

    def _press(self, button: Button, t: float) -> None:
        self._visit(t)
        self._down[button] = t
        if self._service_last_press is not None:
            self._service_press(button, t)
        elif button in _SCENE_STEPS:
            self._scene_press(button, t)
        elif self._scene is not None:
            self._time_press(button, t)

    def _service_press(self, button: Button, t: float) -> None:
        """E6: in the service mode no button reaches playback."""
        self._service_last_press = t
        if self._page is ServicePage.KEY_TEST:
            self._key_names.append(KEY_NAMES[button])
        elif button in _SCENE_STEPS and self._other_scene_key_down(button):
            pass  # S5: both scene keys together do what the first one did
        else:
            self._service_key(_SERVICE_KEYS[button], t, closing=button)

    def _service_key(
        self, key: ServiceKey, t: float, closing: Button | None = None
    ) -> None:
        """A button's or a keyboard's step in the service mode; closing is
        the scene key that closes it, None for Backspace. In the WLAN
        submenu that key goes back to the main menu instead."""
        if self._page is not None:
            self._close_page(t)
        elif self._dialog_choice is not None:
            self._dialog_key(key)
        elif key is ServiceKey.CLOSE and self._submenu:
            self._leave_submenu()
        elif key is ServiceKey.CLOSE:
            self._close_service(t, closing=closing)
        elif key is ServiceKey.ENTER:
            self._open_entry(self._entries()[self._menu_index])
        else:
            # The ends stop the selection: pressing on is a safe way to the
            # first or last entry.
            index = self._menu_index + _MENU_STEPS[key]
            self._menu_index = min(max(index, 0), len(self._entries()) - 1)

    def _entries(self) -> tuple[Entry, ...]:
        """The menu shown: the main menu or the WLAN submenu."""
        return wlan_menu(self._hotspot_on) if self._submenu else MENU

    def _leave_submenu(self) -> None:
        """Back to the main menu, on the entry the submenu came from."""
        self._submenu = False
        self._menu_index = WLAN_INDEX

    def _dialog_key(self, key: ServiceKey) -> None:
        if key is ServiceKey.ENTER:
            if self._dialog_choice == YES:
                self._actions.append(self._dialog_entry.action)
            self._dialog_choice = None
        elif key is ServiceKey.CLOSE:
            self._dialog_choice = None
        else:
            # Abbrechen is on the left, Ja on the right; like the menu, the
            # choice stops at the ends.
            self._dialog_choice = CANCEL if key is ServiceKey.UP else YES

    def _open_entry(self, entry: Entry) -> None:
        if entry.action is not None:
            self._dialog_choice = CANCEL
            self._dialog_entry = entry
            return
        if entry.submenu:
            self._submenu = True
            self._menu_index = 0
            return
        if entry is BACK:
            self._leave_submenu()
            return
        self._page = entry.page
        if entry.page is ServicePage.AIM:
            self._actions.append(ServiceAction.AIM_START)
        self._key_names.clear()

    def _other_scene_key_down(self, button: Button) -> bool:
        other = Button.NEXT if button is Button.PREV else Button.PREV
        return other in self._down

    def _scene_press(self, button: Button, t: float) -> None:
        if self._other_scene_key_down(button):
            self._service_hold_from = t  # S5: no change; E6 hold starts
            return
        if self._playable:
            step = _SCENE_STEPS[button]
            self._show_preview((self._index + step) % len(self._playable), t)
            if self._transport is not None:
                # O2: without a title card the press shows the overlay.
                self._last_activity = t

    def _time_press(self, button: Button, t: float) -> None:
        self._last_activity = t  # O2
        card_shown = self._card_alpha(t) > 0.0
        self._fade_from = None  # E1: a press cuts the fade of the card
        if self._transport is None:
            self._start_playback(t)  # S8, S9: the preview ends at once
        if button is Button.PLAY:
            # S8: while the card shows, also fading, Play does not pause.
            if not card_shown:
                self._transport.toggle_play(t)
            return
        direction = _DIRECTIONS[button]
        if direction in self._held_dirs:
            self._held_dirs.remove(direction)
        self._held_dirs.append(direction)
        self._ride_dir = direction
        self._transport.press(direction, t)

    def _release(self, button: Button, t: float) -> None:
        self._down.pop(button, None)
        if button in _SCENE_STEPS:
            self._service_hold_from = None
        service_open = self._service_last_press is not None
        if not service_open and self._overlay_alpha(t) > 0.0:
            self._last_activity = t  # O2
        direction = _DIRECTIONS.get(button)
        if direction in self._held_dirs:
            self._held_dirs.remove(direction)
            if self._held_dirs:
                self._ride_dir = self._held_dirs[-1]  # Z11
            self._transport.release(direction, t)

    # View parts

    def _card_alpha(self, now: float) -> float:
        """1 while the preview card is held, then its fade (S7)."""
        if self._transport is None:
            return 1.0
        if self._fade_from is None:
            return 0.0
        return _fade_out(now - self._fade_from, PREVIEW_FADE)

    def _preview_card(self, alpha: float, now: float) -> PreviewCard:
        scene = self._scene
        duration = self._duration_text(scene)
        return PreviewCard(
            alpha=alpha,
            position_text=position_text(self._index + 1, len(self._playable)),
            title=scene.title,
            description=scene.description,
            duration_text=duration,
            # O8: next to "live" in the duration line (L5).
            live_dot=(
                duration is not None
                and scene.is_live
                and scene.live_fresh
                and _live_dot_lit(now)
            ),
        )

    def _duration_text(self, scene: SceneInfo) -> str | None:
        """S6, L5."""
        if scene.real_duration_s is None:
            return None
        if scene.is_live and scene.live_fresh:
            return live_text(scene.real_duration_s)
        runtime_s = scene.frame_count / self._params.play_fps(scene.tempo)
        return duration_text(scene.real_duration_s, runtime_s)

    def _overlay_alpha(self, now: float) -> float:
        transport = self._transport
        if self._last_activity is None or transport is None:
            return 0.0
        if transport.riding:
            return 1.0
        idle = now - self._last_activity - self._params.overlay_nachlauf
        return _fade_out(idle, OVERLAY_FADE)

    def _rewind(self) -> Rewind | None:
        """Z16: the rewind in progress, or the one the hold ends with."""
        transport = self._transport
        if transport is None:
            return None
        holding = self._end_since is not None and not self._attract
        if holding and not transport.at_start:
            return Rewind.of(transport.position, self._params)
        return transport.rewind

    def _overlay(self, now: float) -> Overlay | None:
        """O2-O4, O10: each element at its setting's alpha; None while
        none shows."""
        transport = self._transport
        if transport is None:
            return None
        settings = self._settings.overlay
        pressed = self._overlay_alpha(now)

        def alpha(visibility: Visibility) -> float:
            return {
                Visibility.ALWAYS: 1.0,
                Visibility.ON_PRESS: pressed,
                Visibility.NEVER: 0.0,
            }[visibility]

        if transport.riding:
            symbol = (
                Symbol.FORWARD
                if self._ride_dir is Direction.FORWARD
                else Symbol.BACK
            )
        else:
            symbol = Symbol.PLAY if transport.playing else Symbol.PAUSE
        symbol_alpha = alpha(settings.symbol)
        if symbol is Symbol.PAUSE and settings.symbol is Visibility.ON_PRESS:
            symbol_alpha = 1.0  # O4
        progress = None
        if settings.progress_bar is not Visibility.NEVER:
            last = self._scene.frame_count - 1
            progress = transport.position / last if last > 0 else 0.0
        title_alpha = alpha(settings.title)
        overlay = Overlay(
            alpha=pressed,
            symbol=symbol,
            progress=progress,
            symbol_alpha=symbol_alpha,
            progress_alpha=alpha(settings.progress_bar),
            time_parts=self._time_parts(transport.frame, alpha),
            title=self._scene.title if title_alpha > 0.0 else None,
            title_alpha=title_alpha,
            band=Visibility.ON_PRESS in settings.values(),
        )
        shown = (
            overlay.band and pressed > 0.0,
            overlay.symbol_alpha > 0.0,
            progress is not None and overlay.progress_alpha > 0.0,
            bool(overlay.time_parts),
            overlay.title is not None,
        )
        return overlay if any(shown) else None

    def _edge(self, now: float) -> Edge | None:
        """O9: a flash at each hit, held while pushing, then a fade."""
        transport = self._transport
        if transport is None:
            return None
        side, hold = transport.pushing, EDGE_HOLD
        if side is None:
            if transport.push_end is None:
                return None
            side, end = transport.push_end
            hold *= _fade_out(now - end, BUMP_FLASH)
        flash = 0.0
        if transport.last_bump_t is not None:
            flash = _fade_out(now - transport.last_bump_t, BUMP_FLASH)
        strength = max(hold, flash)
        return Edge(side, strength) if strength > 0.0 else None

    def _shows_now(self, frame: int) -> bool:
        """O7, O8: frame is the live picture of a fresh live scene."""
        scene = self._scene
        # Catching up at 1x with new frames does not flash clock times.
        return (
            scene.is_live
            and scene.live_fresh
            and (frame == scene.frame_count - 1 or self._at_now)
        )

    def _time_parts(
        self, frame: int, alpha: Callable[[Visibility], float]
    ) -> tuple[TimePart, ...]:
        """O6, O7, O10, L9: the parts of the time label that show."""
        settings = self._settings.overlay
        day, hours = alpha(settings.day), alpha(settings.hours)
        if self._shows_now(frame):
            now = max(day, hours)  # minutes never show more than hours
            return (TimePart(NOW_LABEL, now),) if now > 0.0 else ()
        scene = self._scene
        frame_time = self._catalog.frame_time(scene.id, frame)
        if frame_time is None:
            return ()
        wall = frame_time.wall if frame_time.wall_confirmed else None
        parts = []
        if day > 0.0:
            parts.append(TimePart(day_text(frame_time.day), day))
        # Hours since the start would look just like a time of day, so
        # without a confirmed one the clock part stays away (O6, L9).
        if hours > 0.0 and wall is not None:
            minutes = alpha(settings.minutes) > 0.0
            parts.append(TimePart(clock_text(wall, minutes), hours))
        return tuple(parts)

    def _opening_progress(self, now: float | None) -> float | None:
        """E6: how far the hold that opens the service mode has come,
        shown from its first moment."""
        if self._service_hold_from is None:
            return None
        held = now - self._service_hold_from
        return min(1.0, held / self._params.service_halten)

    def _service_view(self) -> ServiceView:
        dialog = None
        if self._dialog_choice is not None:
            dialog = ServiceDialog(
                question=self._dialog_entry.question,
                buttons=DIALOG_BUTTONS,
                selected=self._dialog_choice,
            )
        return ServiceView(
            lines=page_status(self._page, self._status_lines),
            entries=tuple(e.label for e in self._entries()),
            selected=self._menu_index,
            title=WLAN_TITLE if self._submenu else "",
            dialog=dialog,
            page=self._page,
            keys=tuple(self._key_names),
            legend=legend(self._page, dialog is not None, self._submenu),
        )
