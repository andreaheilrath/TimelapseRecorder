# One module per source module, as for the recorder; its rules share the
# fakes.
# pylint: disable=too-many-lines
"""Spec sections 5, 5a, 6, 7 (E1, E6-E8), 8 and Z14-Z16: the director."""

import dataclasses
from datetime import datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from zeitmaschine.core.events import (
    Button,
    ButtonEvent,
    KeyEvent,
    RawEvent,
    ServiceKey,
)
from zeitmaschine.core.params import Params
from zeitmaschine.core.player_settings import (
    OverlaySettings,
    PlayerSettings,
    Visibility,
)
from zeitmaschine.core.scenes.catalog import FrameTime, SceneInfo
from zeitmaschine.inputs.input_gate import InputGate
from zeitmaschine.player.director import (
    BUMP_FLASH,
    EDGE_HOLD,
    LIVE_DOT_ON,
    OVERLAY_FADE,
    PREVIEW_DIM,
    PREVIEW_FADE,
    SERVICE_TIMEOUT,
    UPDATE_SERVICE_TIMEOUT,
    Director,
)
from zeitmaschine.player.service_menu import (
    HOTSPOT_OFF,
    HOTSPOT_ON,
    KEY_TEST_IDLE,
    ServiceAction,
)
from zeitmaschine.player.transport import Direction
from zeitmaschine.player.view import (
    Edge,
    LegendItem,
    PreviewCard,
    ServiceDialog,
    ServicePage,
    Symbol,
    duration_text,
    live_text,
    position_text,
)

# 1x shows every frame here: the rules are the same at any tempo
# (test_tempo.py has the others).
P = Params(tempo=1, spul_start=3.0)
FPS = P.grund_fps
V = P.vorschau_dauer
ENDE = P.ende_halten
RUECKLAUF = P.ruecklauf
EASE = P.anfahren
# Z17: what the soft start costs 1x in time, and the soft stop as much.
SOFT = EASE / 2
NACHLAUF = P.overlay_nachlauf
TIMEOUT = P.inaktiv_timeout
HALTEN = P.service_halten
DAY = 86400.0
BACK = Button.BACK
PLAY = Button.PLAY
FORWARD = Button.FORWARD
PREV = Button.PREV
NEXT = Button.NEXT
F1 = ServiceKey.OPEN
UP = ServiceKey.UP
DOWN = ServiceKey.DOWN
ENTER = ServiceKey.ENTER
BACKSPACE = ServiceKey.CLOSE
# Long enough that no test reaches its end by accident.
LONG = 100_000
# Long enough that its rewind takes all of RUECKLAUF and speeds up (Z16).
LONG_REWIND = 900
# When at_the_end() reaches the last frame.
T_END = 1.0 + (LONG_REWIND - 1) / FPS + 2 * SOFT
# Short enough that attract mode soon moves on.
SHORT = 2 * FPS
# The service menu of E6, in its order.
MENU = (
    "Kamera ausrichten",
    "WLAN & Weboberfläche",
    "Tastentest",
    "Neue Live-Szene",
    "Update",
    "Pi neu starten",
    "Herunterfahren",
    "Desktop",
)
WLAN = "WLAN & Weboberfläche"
ADDRESS = "Adresse & QR-Codes"
# The WLAN submenu (E8), with the hotspot off and on.
WLAN_MENU = {
    False: (ADDRESS, "Zum Hotspot wechseln", "Zurück"),
    True: (
        ADDRESS,
        "Zum bekannten WLAN wechseln",
        "Hotspot-WLAN-Passwort neu",
        "Zurück",
    ),
}
# The entries that ask first: their question and what Ja requests.
ACTION_ENTRIES = {
    "Zum Hotspot wechseln": (
        HOTSPOT_ON.question,
        ServiceAction.HOTSPOT_ON,
    ),
    "Zum bekannten WLAN wechseln": (
        HOTSPOT_OFF.question,
        ServiceAction.HOTSPOT_OFF,
    ),
    "Hotspot-WLAN-Passwort neu": (
        "Wirklich neues Hotspot-WLAN-Passwort?",
        ServiceAction.NEW_PASSWORD,
    ),
    "Neue Live-Szene": (
        "Wirklich neue Live-Szene starten?",
        ServiceAction.NEW_LIVE_SCENE,
    ),
    "Update": (
        "Wirklich auf den neuesten Stand updaten? Die Aufnahme pausiert"
        " kurz.",
        ServiceAction.UPDATE,
    ),
    "Pi neu starten": ("Wirklich neu starten?", ServiceAction.REBOOT),
    "Herunterfahren": ("Wirklich herunterfahren?", ServiceAction.SHUTDOWN),
    "Desktop": ("Wirklich zum Desktop wechseln?", ServiceAction.DESKTOP),
}


def scene(  # pylint: disable=too-many-arguments
    scene_id,
    frames=LONG,
    *,
    title=None,
    description=None,
    live=False,
    fresh=False,
    real=None,
):
    """A scene as the catalog would report it."""
    return SceneInfo(
        id=scene_id,
        title=title or scene_id.upper(),
        description=description,
        frame_count=frames,
        is_live=live,
        live_fresh=fresh,
        real_duration_s=real,
    )


class FakeCatalog:
    """In-memory catalog; tests change scene_list and times directly."""

    def __init__(self, scenes=(), times=None):
        self.scene_list = list(scenes)
        self.times = times or {}

    def scenes(self):
        """The current scene list."""
        return self.scene_list

    def frame_time(self, scene_id, index):
        """Time info of a frame, if the test set one."""
        return self.times.get((scene_id, index))


def run(frames):
    """Seconds 1x takes from the first to the last of frames (Z17)."""
    return (frames - 1) / FPS + 2 * SOFT


def make(*scenes, times=None, overlay=OverlaySettings(), preview_s=V):
    """A director over the scenes, started at t=0."""
    catalog = FakeCatalog(scenes, times)
    chosen = PlayerSettings(preview_s=preview_s, overlay=overlay)
    director = Director(catalog, P, InputGate(P), settings=chosen)
    director.update(0.0)
    return director, catalog


def press(director, button, t):
    """A clean press."""
    director.handle(ButtonEvent(button, True, t))


def release(director, button, t):
    """A clean release."""
    director.handle(ButtonEvent(button, False, t))


# How long tap() holds a button.
TAP = 0.05


def tap(director, button, t):
    """A short press and release."""
    press(director, button, t)
    release(director, button, t + TAP)


def grow(catalog, scene_id, frames):
    """Give a scene in the catalog a new frame count."""
    catalog.scene_list = [
        dataclasses.replace(s, frame_count=frames) if s.id == scene_id else s
        for s in catalog.scene_list
    ]


def open_service(director, t):
    """Hold both scene buttons until the service mode opens; returns when."""
    press(director, PREV, t)
    press(director, NEXT, t)
    release(director, PREV, t + HALTEN)
    release(director, NEXT, t + HALTEN)
    assert director.view(t + HALTEN).service is not None
    return t + HALTEN


def gated(*scenes):
    """A director behind a real input gate, and how to feed it raw edges."""
    gate = InputGate(P)
    director = Director(FakeCatalog(scenes), P, gate)
    director.update(0.0)

    def feed(button, pressed, t):
        events = gate.feed(RawEvent(button, pressed, False, t))
        for event in events:
            director.handle(event)
        return events

    return director, feed


def tap_keys(feed, t, *buttons):
    """Tap raw keys 0.1 s apart after t; returns the last press time."""
    for button in buttons:
        t += 0.1
        feed(button, True, t)
        feed(button, False, t + 0.05)
    return t


def hold_open(feed, t):
    """Hold both scene keys at t; the service mode opens at the time returned.

    The keys are let go 0.2 s after it opens.
    """
    feed(PREV, True, t)
    feed(NEXT, True, t)
    opened = t + HALTEN
    feed(PREV, False, opened + 0.2)
    feed(NEXT, False, opened + 0.2)
    return opened


def taps(director, t, *buttons):
    """Tap the buttons 0.1 s apart after t; returns the last press time."""
    for button in buttons:
        t += 0.1
        tap(director, button, t)
    return t


def keys(director, t, *service_keys):
    """Press keyboard keys 0.1 s apart after t; returns the last time."""
    for key in service_keys:
        t += 0.1
        director.handle_key(KeyEvent(key, t))
    return t


def hotspot_for(entry):
    """Whether entry shows only while the hotspot runs."""
    return entry in WLAN_MENU[True] and entry not in WLAN_MENU[False]


def position(entry):
    """The index of entry in its menu: the main menu or the WLAN submenu,
    with the hotspot as hotspot_for(entry) has it."""
    if entry in MENU:
        return MENU.index(entry)
    return WLAN_MENU[hotspot_for(entry)].index(entry)


def select(entry):
    """The presses that move from the first menu entry to entry, into the
    WLAN submenu for one of its entries."""
    if entry in MENU:
        return [FORWARD] * MENU.index(entry)
    return [*select(WLAN), PLAY, *[FORWARD] * position(entry)]


def select_keys(entry):
    """The keyboard's keys that do what select(entry) does."""
    return [{FORWARD: DOWN, PLAY: ENTER}[b] for b in select(entry)]


def make_for(entry):
    """A director over one scene, with the hotspot as entry needs it."""
    director, _ = make(scene("a"))
    director.set_hotspot_on(hotspot_for(entry))
    return director


# Section 5: scenes and preview


@pytest.mark.parametrize(
    ("buttons", "expected"),
    [
        pytest.param([NEXT], "b", id="next"),
        pytest.param([PREV], "c", id="prev-wraps-to-last"),
        pytest.param([NEXT, NEXT, NEXT], "a", id="next-wraps-to-first"),
    ],
)
def test_s1_scene_buttons_change_scene_at_once_in_a_ring(buttons, expected):
    director, _ = make(scene("a"), scene("b"), scene("c"))
    t = 10.0
    for button in buttons:
        tap(director, button, t)
        t += 0.1
    view = director.view(t)

    assert view.scene_id == expected
    assert view.preview.alpha == 1.0


def test_s6_the_title_card_shows_as_long_as_set():
    director, _ = make(scene("a"), preview_s=1.5)

    assert director.view(1.4).preview is not None
    view = director.view(1.5 + PREVIEW_FADE + 0.01)
    assert view.preview is None
    assert view.frame > 0


def test_s6_without_a_title_card_a_scene_plays_at_once():
    director, _ = make(scene("a"), scene("b"), preview_s=0.0)

    start = director.view(0.5)
    assert (start.preview, start.overlay, start.dim) == (None, None, 0.0)
    assert start.frame > 0
    tap(director, NEXT, 10.0)
    view = director.view(10.5)
    assert (view.scene_id, view.preview) == ("b", None)
    assert view.frame > 0


def test_s6_o2_without_a_title_card_a_scene_press_shows_the_overlay():
    director, _ = make(
        scene("a"),
        scene("b"),
        overlay=OverlaySettings(title=Visibility.ON_PRESS),
        preview_s=0.0,
    )
    tap(director, NEXT, 10.0)

    overlay = director.view(10.1).overlay
    assert (overlay.title, overlay.title_alpha) == ("B", 1.0)


def visitor_on_card(preview_s):
    """A director whose visitor flipped to scene b's card at t=1."""
    director, _ = make(scene("a"), scene("b"), preview_s=preview_s)
    tap(director, NEXT, 1.0)
    return director


def test_s6_a_card_held_until_a_press_stays_for_a_visitor():
    director = visitor_on_card(None)
    view = director.view(1.0 + TIMEOUT - 1.0)

    assert (view.scene_id, view.preview.alpha) == ("b", 1.0)


@pytest.mark.parametrize("button", [PLAY, FORWARD, BACK])
def test_s6_s8_s9_a_time_button_ends_a_card_held_until_a_press(button):
    director = visitor_on_card(None)
    tap(director, button, 30.0)

    view = director.view(30.0 + PREVIEW_FADE + 0.01)
    assert view.preview is None


def test_s6_a2_attract_mode_shows_a_card_held_until_a_press_for_v():
    director, _ = make(scene("a"), preview_s=None)

    assert director.view(V - 0.01).preview is not None
    assert director.view(V + PREVIEW_FADE + 0.01).preview is None


def test_s6_a1_a_card_held_until_a_press_moves_on_once_nobody_is_there():
    director = visitor_on_card(None)
    attract = 1.0 + TAP + TIMEOUT  # A1: the last release counts

    assert director.view(attract - 0.01).preview is not None
    view = director.view(attract + V + PREVIEW_FADE + 0.01)
    assert (view.scene_id, view.preview) == ("b", None)


def test_s6_a2_attract_mode_loops_without_title_cards_too():
    director, _ = make(
        scene("a", 30), scene("b", 30), scene("c", 30), preview_s=0.0
    )
    cycle = run(30) + ENDE

    views = [director.view(k * cycle + 0.1) for k in range(4)]

    assert [v.scene_id for v in views] == ["a", "b", "c", "a"]
    assert all(v.preview is None for v in views)


def test_s2_every_scene_starts_at_frame_0_with_play():
    director, _ = make(scene("a"), scene("b"))
    tap(director, PLAY, 5.0)
    tap(director, NEXT, 6.0)

    view = director.view(6.0 + V + 1.0 + SOFT)

    assert (view.scene_id, view.frame, view.paused) == ("b", FPS, False)


def test_s3_scene_change_aborts_the_ride_and_ignores_the_held_key():
    gate = InputGate(P)
    director = Director(FakeCatalog([scene("a"), scene("b")]), P, gate)

    def feed(button, pressed, t):
        events = gate.feed(RawEvent(button, pressed, False, t))
        for event in events:
            director.handle(event)
        return events

    director.update(0.0)
    feed(FORWARD, True, 5.0)
    feed(NEXT, True, 6.0)
    feed(NEXT, False, 6.1)
    # Held through the preview, let go during playback.
    let_go = feed(FORWARD, False, 6.0 + V + 0.5)

    view = director.view(6.0 + V + 1.0 + SOFT)

    assert not let_go
    assert (view.scene_id, view.frame, view.speed) == ("b", FPS, FPS)


def test_s4_rapid_next_presses_restart_the_preview_time():
    director, _ = make(scene("a"), scene("b"), scene("c"), scene("d"))
    for t in (10.0, 11.0, 12.0):
        tap(director, NEXT, t)

    held = director.view(12.0 + V - 0.01)
    playing = director.view(12.0 + V + 1.0 + SOFT)

    assert (held.scene_id, held.frame, held.preview.alpha) == ("d", 0, 1.0)
    assert (playing.scene_id, playing.frame) == ("d", FPS)


def test_s5_scene_press_while_the_other_is_held_does_not_change_scene():
    director, _ = make(scene("a"), scene("b"), scene("c"))
    press(director, PREV, 10.0)
    press(director, NEXT, 10.5)
    release(director, NEXT, 10.6)
    release(director, PREV, 10.7)

    assert director.view(11.0).scene_id == "c"


@pytest.mark.parametrize(
    ("real", "duration"),
    [
        pytest.param(7 * DAY, "7 Tage in 45 Sekunden", id="with-timestamps"),
        pytest.param(None, None, id="without-timestamps"),
    ],
)
def test_s6_preview_card_shows_position_title_description_duration(
    real, duration
):
    director, _ = make(
        scene("a", 45 * FPS, title="Wiese", description="Gras", real=real),
        scene("b"),
    )
    view = director.view(1.0)

    assert view.preview == PreviewCard(
        alpha=1.0,
        position_text="ZEITMASCHINE — 01 / 02",
        title="Wiese",
        description="Gras",
        duration_text=duration,
    )
    assert (view.frame, view.dim) == (0, PREVIEW_DIM)


@pytest.mark.parametrize(
    ("t", "alpha", "running"),
    [
        pytest.param(V - 0.01, 1.0, False, id="held"),
        # Z17: playback starts up meanwhile.
        pytest.param(V + PREVIEW_FADE / 2, 0.5, True, id="fading"),
        pytest.param(V + PREVIEW_FADE, None, True, id="gone"),
    ],
)
def test_s7_preview_fades_into_running_playback(t, alpha, running):
    director, _ = make(scene("a"))
    view = director.view(t)

    if alpha is None:
        assert (view.preview, view.dim) == (None, 0.0)
    else:
        assert view.preview.alpha == pytest.approx(alpha)
        assert view.dim == pytest.approx(PREVIEW_DIM * alpha)
    assert (view.frame > 0) is running


def test_s8_play_ends_the_preview_and_starts_playback():
    director, _ = make(scene("a"))
    tap(director, PLAY, 1.0)

    assert director.view(1.0).preview is None
    view = director.view(2.0 + SOFT)
    assert (view.frame, view.paused) == (FPS, False)


def test_s9_forward_ends_the_preview_and_rides_from_the_start():
    director, _ = make(scene("a"))
    press(director, FORWARD, 1.0)
    view = director.view(1.0)

    assert view.preview is None
    assert view.speed == P.spul_start * FPS
    assert view.overlay.symbol is Symbol.FORWARD


def test_s9_back_ends_the_preview_and_bumps_at_the_start():
    director, _ = make(scene("a"))
    press(director, BACK, 1.0)
    view = director.view(1.0)

    assert view.preview is None
    assert (view.frame, view.edge) == (0, Edge(Direction.BACKWARD, 1.0))


def test_s10_empty_catalog_shows_the_title_and_takes_every_button():
    director, _ = make()
    for i, button in enumerate(Button):
        tap(director, button, 1.0 + i)
    view = director.view(10.0)

    assert view.empty
    assert (view.scene_id, view.preview, view.overlay) == (None, None, None)


def test_s10_recovers_when_scenes_appear():
    director, catalog = make()
    director.update(5.0)
    catalog.scene_list = [scene("a")]

    assert director.view(5.0).preview.alpha == 1.0
    view = director.view(5.0 + V + 1.0 + SOFT)
    assert (view.scene_id, view.frame, view.empty) == ("a", FPS, False)


def test_s10_scenes_without_frames_are_skipped_and_not_counted():
    director, _ = make(scene("a", 0), scene("b"), scene("c"))
    view = director.view(1.0)

    assert view.scene_id == "b"
    assert view.preview.position_text == "ZEITMASCHINE — 01 / 02"


def test_s10_vanished_scene_goes_to_the_scene_now_at_its_place():
    director, catalog = make(scene("a"), scene("b"), scene("c"))
    tap(director, NEXT, 10.0)
    catalog.scene_list = [scene("a"), scene("c")]

    view = director.view(11.0)

    assert (view.scene_id, view.preview.alpha) == ("c", 1.0)


# Section 5a: live scene


def test_l1_l7_start_with_the_live_scene_unless_it_has_no_frame():
    live = scene("live", live=True, fresh=True)

    started, _ = make(live, scene("b"))
    empty_live, _ = make(dataclasses.replace(live, frame_count=0), scene("b"))

    assert started.view(0.0).scene_id == "live"
    assert empty_live.view(0.0).scene_id == "b"


def test_l2_new_frames_keep_the_position_and_shrink_the_progress():
    director, catalog = make(scene("live", 301, live=True, fresh=True))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 3.0 + SOFT)  # paused at frame 60
    grow(catalog, "live", 601)

    view = director.view(3.5 + SOFT)

    assert view.frame == 2 * FPS
    assert view.overlay.progress == pytest.approx(60 / 600)


def test_l3_forward_to_the_stop_reaches_jetzt():
    director, _ = make(scene("live", 300, live=True, fresh=True))
    press(director, FORWARD, 1.0)

    view = director.view(9.0)

    assert (view.frame, view.overlay.time_label) == (299, "JETZT")


@pytest.mark.parametrize(
    ("fresh", "to_the_end", "lit"),
    [
        pytest.param(True, True, [True, False], id="live-picture-blinks"),
        pytest.param(True, False, [False, False], id="older-frame"),
        pytest.param(False, True, [False, False], id="live-scene-not-fresh"),
    ],
)
def test_o8_red_dot_blinks_on_the_live_picture_only(fresh, to_the_end, lit):
    director, _ = make(scene("live", 300, live=True, fresh=fresh))
    if to_the_end:
        press(director, FORWARD, 1.0)

    # 9.0 s and 9.3 s are 0.6 s and 0.9 s into a blink period: one before
    # LIVE_DOT_ON, one after.
    assert 0.6 < LIVE_DOT_ON < 0.9
    views = [director.view(9.0), director.view(9.3)]

    assert [view.live_dot for view in views] == lit


@pytest.mark.parametrize(
    ("fresh", "lit"),
    [
        pytest.param(True, [True, False], id="fresh-live-scene-blinks"),
        pytest.param(False, [False, False], id="live-scene-not-fresh"),
    ],
)
def test_o8_red_dot_blinks_on_the_live_scene_card(fresh, lit):
    live = scene("live", 300, live=True, fresh=fresh, real=3600.0)
    director, _ = make(live)

    # 0.6 s and 0.9 s into a blink period: one before LIVE_DOT_ON, one after.
    cards = [director.view(0.6).preview, director.view(0.9).preview]

    assert [card.live_dot for card in cards] == lit


def test_l4_visitor_mode_stays_at_the_newest_frame_of_a_fresh_live_scene():
    director, catalog = make(scene("live", 30, live=True, fresh=True))
    tap(director, PLAY, 1.0)
    end = 1.0 + run(30)

    stays = director.view(end + ENDE + 0.5)
    grow(catalog, "live", 31)
    director.update(end + ENDE + 0.5)
    moved_on = director.view(end + ENDE + 0.5 + EASE)

    assert (stays.scene_id, stays.frame, stays.preview) == ("live", 29, None)
    assert moved_on.frame == 30


def test_l4_attract_mode_leaves_a_fresh_live_scene_after_ende_halten():
    director, _ = make(scene("live", 30, live=True, fresh=True), scene("b"))
    end = V + run(30)

    assert director.view(end + ENDE - 0.01).scene_id == "live"
    assert director.view(end + ENDE + 0.01).scene_id == "b"


@pytest.mark.parametrize(
    ("fresh", "duration"),
    [
        pytest.param(True, "seit 3 Tagen · live", id="fresh"),
        pytest.param(False, "3 Tage in 10 Sekunden", id="l6-stale"),
    ],
)
def test_l5_preview_of_a_fresh_live_scene_says_since_when(fresh, duration):
    director, _ = make(
        scene("live", 10 * FPS, live=True, fresh=fresh, real=3 * DAY)
    )

    assert director.view(0.0).preview.duration_text == duration


def test_l6_stale_live_scene_rewinds_at_its_end_in_visitor_mode():
    director, _ = make(scene("live", 30, live=True, fresh=False))
    tap(director, PLAY, 1.0)
    end = 1.0 + run(30)

    view = director.view(end + ENDE + 0.1)

    assert (view.scene_id, view.preview) == ("live", None)
    assert view.rewind is not None and 0 < view.frame < 29


# Z14-Z16: end of a scene


@pytest.mark.parametrize(
    ("visitor", "scene_id", "has_preview", "frame"),
    [
        # Z16: 0.01 s into the rewind, not yet a frame back.
        pytest.param(True, "a", False, 28, id="visitor-same-scene-rewinds"),
        pytest.param(False, "b", True, 0, id="attract-next-preview"),
    ],
)
def test_z14_after_ende_halten_at_the_end(
    visitor, scene_id, has_preview, frame
):
    director, _ = make(scene("a", 30), scene("b", 30))
    start = V
    if visitor:
        start = 1.0
        tap(director, PLAY, start)
    end = start + run(30)

    held = director.view(end + ENDE - 0.01)
    after = director.view(end + ENDE + 0.01)

    assert (held.scene_id, held.frame) == ("a", 29)
    assert after.scene_id == scene_id
    assert (after.preview is not None, after.frame) == (has_preview, frame)


def test_z14_ride_ending_at_the_end_with_play_holds_then_rewinds():
    director, _ = make(scene("a", 300))
    press(director, FORWARD, 1.0)
    release(director, FORWARD, 10.0)

    held = director.view(10.0 + ENDE - 0.01)
    rewinding = director.view(10.0 + ENDE + 0.5)

    assert (held.frame, held.speed) == (299, FPS)
    assert rewinding.speed < 0 < rewinding.frame < 299


def at_the_end(*more, frames=LONG_REWIND):
    """A visitor's director whose scene a just reached its end at 1x.

    Returns it with the time the hold at the end is over (Z14).
    """
    director, _ = make(scene("a", frames), *more)
    tap(director, PLAY, 1.0)  # S8: ends the preview, visitor mode
    return director, 1.0 + run(frames) + ENDE


def test_z16_rewind_runs_to_the_first_frame_and_plays_on_without_a_cut():
    director, rewind_t = at_the_end()
    times = [rewind_t + RUECKLAUF * n / 50 for n in range(51)]

    views = [director.view(t) for t in times]
    later = director.view(rewind_t + RUECKLAUF + 1.0 + SOFT)

    frames = [view.frame for view in views]
    assert (frames[0], frames[-1]) == (LONG_REWIND - 1, 0)
    assert sorted(frames, reverse=True) == frames
    # It starts and brakes softly; in between every look is further back.
    assert len(set(frames[5:-5])) == len(frames[5:-5])
    assert all(view.preview is None for view in [*views, later])
    assert (later.frame, later.speed) == (FPS, FPS)


def test_z16_the_scene_ends_again_after_the_rewind():
    director, rewind_t = at_the_end(frames=91)
    # 1.5 s back: SPUL_START between starting and braking.
    again = rewind_t + 1.5 + run(91) + ENDE

    assert director.view(again - 0.01).frame == 90
    assert 0 < director.view(again + 0.5).frame < 90


@pytest.mark.parametrize(
    "tapped",
    [
        pytest.param(False, id="played-to-the-end"),
        # The overlay of the ride is still up as the rewind starts.
        pytest.param(True, id="tapped-to-the-end"),
    ],
)
def test_z16_rewind_shows_only_the_picture(tapped):
    director, rewind_t = at_the_end()
    if tapped:
        tap(director, FORWARD, T_END - 0.2)
        rewind_t = T_END - 0.2 + P.min_fahrt + P.ausrollen + ENDE
        director.update(rewind_t - ENDE)  # the ride is over: the hold starts
    held = director.view(rewind_t - 0.01)

    views = [director.view(rewind_t + RUECKLAUF * n / 50) for n in range(1, 60)]

    assert (held.frame, held.overlay is not None) == (LONG_REWIND - 1, tapped)
    assert views[0].frame < LONG_REWIND - 1
    assert all(view.overlay is None for view in views)
    assert not any(view.paused or view.live_dot for view in views)


@pytest.mark.parametrize(
    ("button", "symbol", "paused", "moves"),
    [
        pytest.param(PLAY, Symbol.PAUSE, True, 0, id="play-pause-pauses"),
        pytest.param(BACK, Symbol.BACK, False, -1, id="back-rides-on"),
        pytest.param(FORWARD, Symbol.FORWARD, False, 1, id="forward-rides"),
    ],
)
def test_z16_a_press_ends_the_rewind_where_it_is(button, symbol, paused, moves):
    director, rewind_t = at_the_end()
    t = rewind_t + 1.0
    before = director.view(t)

    press(director, button, t)
    view = director.view(t)
    later = director.view(t + 0.2)

    assert (view.frame, view.rewind) == (before.frame, None)
    assert (view.overlay.symbol, view.overlay.alpha) == (symbol, 1.0)  # O2
    assert (view.paused, later.paused) == (paused, paused)
    assert (later.frame > view.frame) - (later.frame < view.frame) == moves


@pytest.mark.parametrize("button", [BACK, FORWARD])
def test_z16_z7_a_ride_out_of_the_rewind_ends_in_play(button):
    director, rewind_t = at_the_end()
    tap(director, button, rewind_t + 1.0)
    settled = rewind_t + 1.0 + P.min_fahrt + P.ausrollen

    view = director.view(settled)
    later = director.view(settled + 1.0)

    assert (view.speed, view.paused) == (FPS, False)
    assert later.frame - view.frame == FPS


@pytest.mark.parametrize("button", [PREV, NEXT])
def test_z16_s1_a_scene_button_changes_the_scene_during_the_rewind(button):
    director, rewind_t = at_the_end(scene("b"))

    press(director, button, rewind_t + 1.0)
    view = director.view(rewind_t + 1.0)

    assert (view.scene_id, view.preview.alpha) == ("b", 1.0)


def test_z16_a3_attract_mode_lets_the_rewind_finish_then_moves_on():
    # The last press was at 1.0; the scene is as long as it takes for
    # INAKTIV_TIMEOUT to run out in the middle of the rewind.
    frames = round((TIMEOUT - ENDE - RUECKLAUF / 2) * FPS) + 1
    director, rewind_t = at_the_end(scene("b"), frames=frames)
    attract_t = 1.0 + TIMEOUT
    played = rewind_t + RUECKLAUF + run(frames)

    during = director.view(attract_t + 0.1)
    rewound = director.view(rewind_t + RUECKLAUF)
    held = director.view(played + ENDE - 0.01)
    moved_on = director.view(played + ENDE + 0.01)

    assert rewind_t < attract_t < rewind_t + RUECKLAUF
    assert director.attract
    assert (during.scene_id, during.preview) == ("a", None)
    assert during.speed < 0 < during.frame
    assert (rewound.frame, rewound.speed) == (0, FPS)
    assert (held.scene_id, held.frame) == ("a", frames - 1)
    assert (moved_on.scene_id, moved_on.preview.alpha) == ("b", 1.0)


def test_z16_a_scene_of_one_frame_stays_as_it_is():
    director, _ = make(scene("a", 1))
    tap(director, PLAY, 1.0)

    views = [director.view(1.0 + n * ENDE / 4) for n in range(1, 20)]

    assert all((view.frame, view.speed) == (0, FPS) for view in views)
    assert all(view.preview is None for view in views)


@pytest.mark.parametrize(
    ("arrive", "told"),
    [
        pytest.param(lambda director: None, True, id="visitor-holding"),
        pytest.param(
            lambda director: tap(director, PLAY, T_END + 0.5),
            False,
            id="z15-paused",
        ),
        pytest.param(
            lambda director: press(director, FORWARD, T_END + 0.5),
            False,
            id="z12-riding-against-the-end",
        ),
    ],
)
def test_z16_the_view_tells_the_rewind_while_the_hold_leads_to_it(arrive, told):
    director, _ = at_the_end()
    arrive(director)

    view = director.view(T_END + 1.0)

    assert (view.frame, view.rewind is not None) == (LONG_REWIND - 1, told)
    if told:
        assert view.rewind.at(0.0) == (LONG_REWIND - 1, 0.0)
        assert view.rewind.duration == RUECKLAUF


def test_z16_attract_mode_tells_no_rewind_at_the_end():
    director, _ = make(scene("a", 30), scene("b", 30))

    view = director.view(V + run(30) + ENDE / 2)

    assert (view.frame, view.rewind) == (29, None)


def after_the_preview():
    """Attract mode; the preview is over at the time returned."""
    director, _ = make(scene("a"))
    return director, V


def after_play_ended_the_preview():
    """S8; playback starts at the time returned."""
    director, _ = make(scene("a"))
    tap(director, PLAY, 1.0)
    return director, 1.0


def after_the_rewind():
    """Z16; the rewind is over at the time returned."""
    director, rewind_t = at_the_end()
    return director, rewind_t + RUECKLAUF


@pytest.mark.parametrize(
    "arrive",
    [after_the_preview, after_play_ended_the_preview, after_the_rewind],
)
def test_z17_1x_starts_softly_from_the_first_frame(arrive):
    director, start = arrive()

    starting = director.view(start + SOFT)
    up = director.view(start + EASE)
    later = director.view(start + EASE + 1.0)

    assert 0 < starting.frame < up.frame == int(FPS * SOFT)
    assert later.frame - up.frame == FPS


@pytest.mark.parametrize(
    "visitor",
    [pytest.param(True, id="visitor"), pytest.param(False, id="attract")],
)
def test_z17_1x_stops_softly_on_the_last_frame_then_holds(visitor):
    director, _ = make(scene("a", 300), scene("b"))
    start = V
    if visitor:
        start = 1.0
        tap(director, PLAY, start)
    end = start + run(300)

    # Without braking, the last frame would be reached here.
    braking = director.view(end - SOFT)
    arrived = director.view(end)
    held = director.view(end + ENDE - 0.01)
    after = director.view(end + ENDE + 0.01)

    assert 299 - FPS * SOFT < braking.frame < 299
    assert (arrived.frame, held.frame, held.preview) == (299, 299, None)
    assert (after.preview is None, after.rewind is None) == (
        visitor,
        not visitor,
    )


def test_z17_l2_a_frame_arriving_while_1x_brakes_is_reached_without_a_jump():
    director, catalog = make(scene("live", 300, live=True, fresh=True))
    tap(director, PLAY, 1.0)
    braking_t = 1.0 + run(300) - SOFT
    director.update(braking_t)
    grow(catalog, "live", 301)

    frames = [director.view(braking_t + k / 60).frame for k in range(61)]

    assert frames == sorted(frames)
    assert max(b - a for a, b in zip(frames, frames[1:])) == 1
    assert frames[-1] == 300


def test_z15_paused_at_the_end_nothing_happens():
    director, _ = make(scene("a", 30), scene("b", 30))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 3.0)  # paused on the last frame

    view = director.view(3.0 + TIMEOUT - 0.01)

    assert (view.scene_id, view.frame, view.paused) == ("a", 29, True)


# Section 6: automatic sequence


def test_a1_without_input_the_first_scene_starts_with_its_preview():
    director, _ = make(scene("a"), scene("b"))
    view = director.view(0.0)

    assert director.attract
    assert (view.scene_id, view.preview.alpha) == ("a", 1.0)


def test_a2_attract_mode_plays_all_scenes_in_a_loop():
    director, _ = make(scene("a", 30), scene("b", 30), scene("c", 30))
    cycle = V + run(30) + ENDE

    seen = [director.view(k * cycle + 0.1).scene_id for k in range(4)]

    assert seen == ["a", "b", "c", "a"]


def test_a2_z14_attract_mode_leaves_a_live_scene_growing_faster_than_ende():
    director, catalog = make(
        scene("live", 30, live=True, fresh=True), scene("b")
    )
    end = V + run(30)
    director.update(end)
    for k in range(1, 4):  # a new frame every ENDE / 4
        grow(catalog, "live", 30 + k)
        director.update(end + k * ENDE / 4)

    assert director.view(end + ENDE - 0.01).scene_id == "live"
    assert director.view(end + ENDE + 0.01).scene_id == "b"


@pytest.mark.parametrize(
    ("t", "attract"),
    [(1.0 + TIMEOUT - 0.01, False), (1.0 + TIMEOUT, True)],
)
def test_a3_attract_mode_after_inaktiv_timeout_without_a_press(t, attract):
    director, _ = make(scene("a"))
    tap(director, PLAY, 1.0)
    director.update(t)

    assert director.attract is attract


def test_a3_attract_mode_lifts_a_pause_and_continues_the_scene():
    director, _ = make(scene("a"), scene("b"))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 2.0 + SOFT)  # paused at frame 30

    view = director.view(2.0 + SOFT + TIMEOUT + 1.0)

    assert (view.scene_id, view.frame, view.paused) == ("a", 2 * FPS, False)


def test_a3_paused_at_the_end_moves_on_after_inaktiv_timeout():
    director, _ = make(scene("a", 30), scene("b", 30))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 3.0)  # paused on the last frame

    view = director.view(3.0 + TIMEOUT + ENDE + 0.01)

    assert (view.scene_id, view.preview.alpha) == ("b", 1.0)


@pytest.mark.parametrize("button", list(Button))
def test_a4_every_press_starts_visitor_mode(button):
    director, _ = make(scene("a"), scene("b"))
    press(director, button, 1.0)

    assert not director.attract


def test_a4_a_release_does_not_extend_visitor_mode():
    director, _ = make(scene("a"))
    press(director, PLAY, 1.0)
    release(director, PLAY, 30.0)
    director.update(1.0 + TIMEOUT)

    assert director.attract


# Section 7: E1, E6


@pytest.mark.parametrize(
    ("button", "t", "paused", "symbol"),
    [
        pytest.param(FORWARD, V + 0.1, False, Symbol.FORWARD, id="forward"),
        pytest.param(PLAY, V + 0.1, False, Symbol.PLAY, id="s8-play-starts"),
        pytest.param(
            PLAY, V + PREVIEW_FADE, True, Symbol.PAUSE, id="play-after-fade"
        ),
    ],
)
def test_s8_e1_a_press_cuts_the_preview_fade_and_acts(
    button, t, paused, symbol
):
    director, _ = make(scene("a"))
    press(director, button, t)
    view = director.view(t)

    assert view.preview is None
    assert (view.paused, view.overlay.symbol) == (paused, symbol)


def test_e6_service_mode_opens_after_both_scene_buttons_held():
    director, _ = make(scene("a"), scene("b"))
    press(director, PREV, 10.0)
    press(director, NEXT, 10.5)

    assert director.view(10.5 + HALTEN - 0.01).service is None
    assert director.view(10.5 + HALTEN).service is not None


@pytest.mark.parametrize(
    ("held", "progress"),
    [
        pytest.param(0.0, 0.0, id="at-once"),
        pytest.param(0.3, 0.3 / HALTEN, id="a-short-hold"),
        pytest.param(HALTEN / 2, 0.5, id="halfway"),
        pytest.param(HALTEN, None, id="open"),
    ],
)
def test_e6_opening_progress_shows_from_the_first_moment_of_the_hold(
    held, progress
):
    director, _ = make(scene("a"), scene("b"))
    press(director, PREV, 10.0)
    press(director, NEXT, 10.0)

    view = director.view(10.0 + held)

    assert view.service_opening == (
        None if progress is None else pytest.approx(progress)
    )
    assert view.service_holding is (progress is not None)


def test_e6_without_the_ring_the_hold_shows_nothing_until_the_menu():
    director, _ = make(scene("a"), scene("b"))
    director.set_settings(PlayerSettings(preview_s=V, service_ring=False))
    press(director, PREV, 10.0)
    press(director, NEXT, 10.0)

    for held in (0.0, HALTEN / 2, HALTEN - 0.01):
        view = director.view(10.0 + held)
        assert (view.service, view.service_opening) == (None, None)
        assert view.service_holding  # the app reads the status meanwhile
    view = director.view(10.0 + HALTEN)
    assert view.service is not None
    assert view.service_opening is None


def test_e6_letting_go_before_service_halten_leaves_no_trace():
    director, _ = make(scene("a"), scene("b"))
    press(director, PREV, 10.0)
    press(director, NEXT, 10.0)
    let_go = 10.0 + HALTEN - 0.1
    release(director, NEXT, let_go)

    for t in (let_go, let_go + HALTEN):
        view = director.view(t)
        assert (view.service, view.service_opening) == (None, None)
        assert not view.service_holding
    assert not director.take_actions()


def test_e6_service_screen_shows_the_status_lines():
    director, _ = make(scene("a"))
    director.set_status_lines(["Version 1.0", "Frei: 12 GB"])
    t = open_service(director, 10.0)

    view = director.view(t)

    assert view.service.lines == ("Version 1.0", "Frei: 12 GB")
    assert (view.preview, view.overlay, view.paused) == (None, None, False)


def test_e6_the_menu_opens_with_the_first_entry_selected():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), FORWARD, FORWARD, PREV)
    t = open_service(director, t + 1.0)

    service = director.view(t).service

    assert service.entries == MENU
    assert (service.selected, service.dialog, service.page) == (0, None, None)


@pytest.mark.parametrize(
    ("presses", "selected"),
    [
        pytest.param([FORWARD], 1, id="forward"),
        pytest.param([FORWARD, FORWARD, BACK], 1, id="back"),
        pytest.param([BACK], 0, id="stops-at-the-first"),
        pytest.param([FORWARD] * (len(MENU) + 2), len(MENU) - 1, id="last"),
    ],
)
def test_e6_back_and_forward_select_and_stop_at_the_ends(presses, selected):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *presses)

    assert director.view(t).service.selected == selected


@pytest.mark.parametrize("button", [PREV, NEXT])
def test_e6_prev_or_next_closes_the_service_mode_from_the_menu(button):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), FORWARD, button)

    assert director.view(t).service is None


@pytest.mark.parametrize("entry", ACTION_ENTRIES)
def test_e6_an_action_asks_first_with_abbrechen_preselected(entry):
    question, _ = ACTION_ENTRIES[entry]
    director = make_for(entry)
    t = taps(director, open_service(director, 10.0), *select(entry), PLAY)

    dialog = director.view(t).service.dialog

    assert dialog == ServiceDialog(question, ("Abbrechen", "Ja"), 0)
    assert not director.take_actions()


@pytest.mark.parametrize("entry", ACTION_ENTRIES)
def test_e6_e7_e8_ja_requests_the_action_of_the_entry(entry):
    _, action = ACTION_ENTRIES[entry]
    director = make_for(entry)
    start = open_service(director, 10.0)
    t = taps(director, start, *select(entry), PLAY, FORWARD, PLAY)

    service = director.view(t).service

    assert director.take_actions() == [action]
    assert (service.dialog, service.selected) == (None, position(entry))


@pytest.mark.parametrize("hotspot_on", [False, True])
def test_e8_wlan_opens_a_submenu_that_offers_what_the_hotspot_allows(
    hotspot_on,
):
    director, _ = make(scene("a"))
    director.set_hotspot_on(hotspot_on)
    t = taps(director, open_service(director, 10.0), *select(WLAN), PLAY)

    service = director.view(t).service

    assert service.entries == WLAN_MENU[hotspot_on]
    assert (service.title, service.selected) == (WLAN, 0)
    assert (service.dialog, service.page) == (None, None)


def test_e6_the_main_menu_has_no_title_and_no_wlan_actions():
    director, _ = make(scene("a"))
    director.set_hotspot_on(True)

    service = director.view(open_service(director, 10.0)).service

    assert (service.entries, service.title) == (MENU, "")


@pytest.mark.parametrize(
    "leave",
    [
        pytest.param([PREV], id="prev"),
        pytest.param([NEXT], id="next"),
        pytest.param([FORWARD, FORWARD, PLAY], id="zurueck"),
    ],
)
def test_e8_the_submenu_goes_back_to_the_main_menu_on_its_entry(leave):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select(WLAN), PLAY)
    t = taps(director, t, *leave)

    service = director.view(t).service

    assert (service.entries, service.title) == (MENU, "")
    assert (service.selected, service.dialog) == (MENU.index(WLAN), None)


def test_e8_backspace_goes_back_from_the_submenu_and_then_closes():
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = keys(director, start, *select_keys("Zum Hotspot wechseln"))
    t = keys(director, t, BACKSPACE)
    back = director.view(t).service

    t = keys(director, t, BACKSPACE)

    assert (back.entries, back.selected) == (MENU, MENU.index(WLAN))
    assert director.view(t).service is None


@pytest.mark.parametrize("button", list(Button))
def test_e8_any_key_closes_the_address_view_back_to_the_submenu(button):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select(ADDRESS), PLAY)
    t = taps(director, t, button)

    service = director.view(t).service

    assert (service.page, service.entries) == (None, WLAN_MENU[False])
    assert service.selected == position(ADDRESS)


@pytest.mark.parametrize(
    ("chosen", "turned_on", "now"),
    [
        pytest.param("Zurück", True, "Zurück", id="on-keeps-zurueck"),
        pytest.param(
            "Zum Hotspot wechseln",
            True,
            "Zum bekannten WLAN wechseln",
            id="on-keeps-the-hotspot-entry",
        ),
        pytest.param("Zurück", False, "Zurück", id="off-keeps-zurueck"),
        pytest.param(
            "Hotspot-WLAN-Passwort neu",
            False,
            "Zum Hotspot wechseln",
            id="off-a-gone-entry-falls-back-on-the-one-before",
        ),
        pytest.param(
            "Zum bekannten WLAN wechseln",
            False,
            "Zum Hotspot wechseln",
            id="off-keeps-the-hotspot-entry",
        ),
    ],
)
def test_e8_the_open_submenu_follows_the_hotspot_and_keeps_its_choice(
    chosen, turned_on, now
):
    director = make_for(chosen)
    t = taps(director, open_service(director, 10.0), *select(chosen))

    director.set_hotspot_on(turned_on)
    service = director.view(t).service

    assert service.entries == WLAN_MENU[turned_on]
    assert service.entries[service.selected] == now


def test_e8_ja_does_what_a_dialog_asked_though_its_entry_went_away():
    director = make_for("Hotspot-WLAN-Passwort neu")
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Hotspot-WLAN-Passwort neu"), PLAY)
    director.set_hotspot_on(False)

    question = director.view(t).service.dialog.question
    t = taps(director, t, FORWARD, PLAY)
    service = director.view(t).service

    assert question == "Wirklich neues Hotspot-WLAN-Passwort?"
    assert director.take_actions() == [ServiceAction.NEW_PASSWORD]
    assert service.entries[service.selected] == "Zum Hotspot wechseln"


def test_e8_the_address_view_goes_back_to_the_submenu_as_it_is_now():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select(ADDRESS), PLAY)
    director.set_hotspot_on(True)
    t = taps(director, t, BACK)

    service = director.view(t).service

    assert (service.page, service.entries) == (None, WLAN_MENU[True])
    assert service.selected == 0


def test_e8_the_hotspot_changing_leaves_the_main_menu_as_it_is():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select("Desktop"))

    director.set_hotspot_on(True)
    service = director.view(t).service

    assert (service.entries, service.selected) == (MENU, MENU.index("Desktop"))


def test_e8_the_service_mode_opens_again_in_the_main_menu():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select("Zurück"))
    t = open_service(director, t + SERVICE_TIMEOUT + 1.0)

    service = director.view(t).service

    assert (service.entries, service.selected, service.title) == (MENU, 0, "")


def test_e8_ja_does_what_the_dialog_asked_though_the_wlan_changed_since():
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Zum Hotspot wechseln"), PLAY)
    director.set_hotspot_on(True)  # e.g. switched by zm wlan meanwhile

    question = director.view(t).service.dialog.question
    taps(director, t, FORWARD, PLAY)

    assert question == HOTSPOT_ON.question
    assert director.take_actions() == [ServiceAction.HOTSPOT_ON]


@pytest.mark.parametrize(
    "presses",
    [
        pytest.param([PLAY], id="play-on-abbrechen"),
        pytest.param([FORWARD, BACK, PLAY], id="back-to-abbrechen"),
        pytest.param([FORWARD, PREV], id="prev"),
        pytest.param([FORWARD, NEXT], id="next"),
    ],
)
def test_e6_a_cancelled_dialog_requests_nothing_and_returns_to_the_menu(
    presses,
):
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Herunterfahren"), PLAY, *presses)

    service = director.view(t).service

    assert not director.take_actions()
    assert (service.dialog, service.selected) == (
        None,
        MENU.index("Herunterfahren"),
    )


@pytest.mark.parametrize(
    ("presses", "actions"),
    [
        pytest.param([PLAY, PLAY], [], id="on-abbrechen"),
        pytest.param(
            [FORWARD, PLAY, PLAY], [ServiceAction.SHUTDOWN], id="on-ja"
        ),
    ],
)
def test_e6_a_double_play_at_a_dialog_requests_at_most_once(presses, actions):
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Herunterfahren"), PLAY, *presses)

    dialog = director.view(t).service.dialog

    assert director.take_actions() == actions
    # The second Play only asks again, on Abbrechen.
    assert dialog.selected == 0


@pytest.mark.parametrize(
    ("entry", "page"),
    [
        ("Kamera ausrichten", ServicePage.AIM),
        (ADDRESS, ServicePage.WLAN),
        ("Tastentest", ServicePage.KEY_TEST),
    ],
)
def test_e6_play_opens_the_view_of_the_entry(entry, page):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select(entry), PLAY)

    assert director.view(t).service.page is page


@pytest.mark.parametrize(
    ("entry", "lines"),
    [
        ("Kamera ausrichten", ("Strom: Unterspannung jetzt!", "Recorder: -")),
        (ADDRESS, ("Strom: Unterspannung jetzt!",)),
    ],
)
def test_e6_e8_a_view_shows_only_its_status_lines(entry, lines):
    director, _ = make(scene("a"))
    director.set_status_lines(
        ["Strom: Unterspannung jetzt!", "Version 1.0", "Recorder: -"]
    )
    t = taps(director, open_service(director, 10.0), *select(entry), PLAY)

    assert director.view(t).service.lines == lines


@pytest.mark.parametrize("button", list(Button))
def test_e6_any_key_closes_a_view_back_to_the_menu(button):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), PLAY)
    t = taps(director, t, button)

    service = director.view(t).service

    assert (service.page, service.selected) == (None, 0)


@pytest.mark.parametrize(
    ("closing", "idle"),
    [
        pytest.param([BACK], 0.0, id="key"),
        pytest.param([], SERVICE_TIMEOUT, id="timeout"),
    ],
)
def test_e6_aiming_starts_with_its_view_and_stops_when_it_closes(closing, idle):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), PLAY)
    assert director.take_actions() == [ServiceAction.AIM_START]
    t = taps(director, t, *closing)

    director.update(t + idle)

    assert director.take_actions() == [ServiceAction.AIM_STOP]


def test_e6_key_test_shows_the_names_of_the_last_keys_pressed():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select("Tastentest"))
    t = taps(director, t, PLAY, PLAY, PLAY, PREV, NEXT, BACK, FORWARD, PLAY)

    service = director.view(t).service

    assert service.page is ServicePage.KEY_TEST
    assert service.keys == (
        "|◀ Vorherige",
        "▶| Nächste",
        "◀◀ Zurück",
        "▶▶ Vor",
        "▶/❚❚ Play/Pause",
    )


def test_e6_key_test_starts_without_names_each_time_it_opens():
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Tastentest"), PLAY, BACK, FORWARD)
    t = taps(director, t + KEY_TEST_IDLE, PLAY)

    service = director.view(t).service

    assert (service.page, service.keys) == (ServicePage.KEY_TEST, ())


@pytest.mark.parametrize(
    ("idle", "page"),
    [
        (KEY_TEST_IDLE - 0.01, ServicePage.KEY_TEST),
        (KEY_TEST_IDLE, None),
    ],
)
def test_e6_key_test_closes_only_after_5_s_without_a_press(idle, page):
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Tastentest"), PLAY)
    t = taps(director, t + 3.0, PREV)

    service = director.view(t + idle).service

    assert (service.page, service.selected) == (
        page,
        MENU.index("Tastentest"),
    )


ALL_BUTTONS = (BACK, PLAY, FORWARD, PREV, NEXT)


@pytest.mark.parametrize(
    ("presses", "legend"),
    [
        pytest.param(
            [],
            (
                LegendItem((BACK, FORWARD), "Auswahl"),
                LegendItem((PLAY,), "Öffnen"),
                LegendItem((PREV, NEXT), "Schließen"),
            ),
            id="menu",
        ),
        pytest.param(
            [*select("Herunterfahren"), PLAY, FORWARD],
            (
                LegendItem((BACK, FORWARD), "Wählen"),
                LegendItem((PLAY,), "Bestätigen"),
                LegendItem((PREV, NEXT), "Abbrechen"),
            ),
            id="dialog",
        ),
        pytest.param(
            [*select("Kamera ausrichten"), PLAY],
            (LegendItem(ALL_BUTTONS, "Zurück"),),
            id="aim",
        ),
        pytest.param(
            [*select(ADDRESS), PLAY],
            (LegendItem(ALL_BUTTONS, "Zurück"),),
            id="wlan",
        ),
        pytest.param(
            [*select(WLAN), PLAY],
            (
                LegendItem((BACK, FORWARD), "Auswahl"),
                LegendItem((PLAY,), "Öffnen"),
                LegendItem((PREV, NEXT), "Zurück"),
            ),
            id="submenu",
        ),
        pytest.param(
            [*select("Zum Hotspot wechseln"), PLAY],
            (
                LegendItem((BACK, FORWARD), "Wählen"),
                LegendItem((PLAY,), "Bestätigen"),
                LegendItem((PREV, NEXT), "Abbrechen"),
            ),
            id="dialog-in-the-submenu",
        ),
        pytest.param(
            [*select("Tastentest"), PLAY, BACK],
            (
                LegendItem(ALL_BUTTONS, "Anzeigen"),
                LegendItem((), "5 s nichts drücken: zurück"),
            ),
            id="key-test",
        ),
    ],
)
def test_e6_the_legend_says_what_each_button_does_now(presses, legend):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *presses)

    assert director.view(t).service.legend == legend


def test_e6_the_legend_follows_a_closed_dialog_and_view_back_to_the_menu():
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    menu_legend = director.view(start).service.legend
    t = taps(director, start, *select("Herunterfahren"), PLAY, PREV)
    to_wlan = [BACK] * (MENU.index("Herunterfahren") - MENU.index(WLAN))
    t = taps(director, t, *to_wlan, PLAY, PLAY, NEXT, NEXT)

    service = director.view(t).service

    assert (service.dialog, service.page) == (None, None)
    assert service.legend == menu_legend


@pytest.mark.parametrize(
    "presses",
    [
        pytest.param([], id="menu"),
        pytest.param([*select("Herunterfahren"), PLAY, FORWARD], id="dialog"),
        pytest.param([*select(ADDRESS), PLAY], id="view"),
        pytest.param([*select("Zurück")], id="submenu"),
        pytest.param([*select("Zum Hotspot wechseln"), PLAY], id="sub-dialog"),
    ],
)
@pytest.mark.parametrize(
    ("idle", "is_open"),
    [(SERVICE_TIMEOUT - 0.01, True), (SERVICE_TIMEOUT, False)],
)
def test_e6_service_closes_after_30_s_without_a_press(presses, idle, is_open):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *presses)

    assert (director.view(t + idle).service is not None) is is_open
    assert not director.take_actions()


def test_the_service_mode_stays_open_while_the_update_runs():
    """pip takes minutes; the outcome must find the mode open. Its
    SERVICE_TIMEOUT counts from the update's end."""
    director, _ = make(scene("a"))
    t = open_service(director, 10.0)
    director.set_update_running(True)

    director.update(t + 600.0)
    still_open = director.view(t + 600.0).service is not None
    director.set_update_running(False)

    assert still_open
    assert director.view(t + 600.0 + SERVICE_TIMEOUT - 0.01).service
    assert director.view(t + 600.0 + SERVICE_TIMEOUT).service is None


def test_a_hung_update_keeps_the_service_mode_open_20_min_at_most():
    director, _ = make(scene("a"))
    t = open_service(director, 10.0)
    director.set_update_running(True)

    assert director.view(t + UPDATE_SERVICE_TIMEOUT - 0.01).service
    assert director.view(t + UPDATE_SERVICE_TIMEOUT).service is None
    assert UPDATE_SERVICE_TIMEOUT == 1200.0


def test_open_service_opens_the_menu_once_for_an_update_outcome():
    director, _ = make(scene("a"))
    director.update(10.0)

    assert director.open_service()
    opened = director.view(10.0).service
    director.update(12.0)
    assert director.open_service()  # open already: nothing changes

    assert opened is not None
    assert opened.selected == 0
    assert director.view(12.0).service is not None
    assert director.view(10.0 + SERVICE_TIMEOUT).service is None


def test_open_service_before_the_first_time_asks_to_be_asked_again():
    """Before the first update() there is no time to open it at."""
    catalog = FakeCatalog((scene("a"),), None)
    director = Director(catalog, P, InputGate(P), settings=PlayerSettings())

    assert not director.open_service()
    assert director.view(10.0).service is None
    assert director.open_service()
    assert director.view(10.0).service is not None


def test_e6_the_timeout_cancels_an_open_dialog():
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Herunterfahren"), PLAY, FORWARD)
    director.update(t + SERVICE_TIMEOUT)

    t = open_service(director, t + SERVICE_TIMEOUT + 1.0)

    assert director.view(t).service.dialog is None
    assert not director.take_actions()


@pytest.mark.parametrize(
    "presses",
    [
        pytest.param([FORWARD, FORWARD, BACK], id="menu"),
        pytest.param(
            [*select("Herunterfahren"), PLAY, FORWARD, BACK, PREV],
            id="dialog",
        ),
        pytest.param([PLAY, PLAY, FORWARD, PLAY, PLAY, BACK, NEXT], id="views"),
        pytest.param(
            [*select("Tastentest"), PLAY, BACK, FORWARD, PLAY], id="key-test"
        ),
    ],
)
def test_e6_buttons_never_reach_playback_while_service_mode_is_open(presses):
    # The twin opens and closes the service mode at the same times and is
    # pressed nothing else; ten seconds leave the key test time to close.
    director, feed = gated(scene("a"), scene("b"))
    twin, twin_feed = gated(scene("a"), scene("b"))
    for each in (feed, twin_feed):
        tap_keys(each, 0.9, PLAY)
        start = hold_open(each, 10.0) + 0.2
    scene_id = director.view(start).scene_id
    close = start + 10.0
    views = []

    def look(t):
        views.append((director.view(t), twin.view(t)))

    tap_keys(feed, start, *presses)
    look(close - 1.0)
    # Forward is still held as Prev closes the service mode.
    feed(FORWARD, True, close - 0.5)
    for each in (feed, twin_feed):
        tap_keys(each, close - 0.1, PREV)
    look(close + 1.0)
    let_go = feed(FORWARD, False, close + 2.0)
    look(close + 3.0)

    assert not let_go
    for view, expected in views:
        assert dataclasses.replace(view, service=None) == (
            dataclasses.replace(expected, service=None)
        )
    view = views[-1][0]
    assert (view.scene_id, view.speed, view.preview) == (scene_id, FPS, None)
    assert view.service is None


@pytest.mark.parametrize("first", [PREV, NEXT])
@pytest.mark.parametrize(
    "presses",
    [
        pytest.param([], id="menu"),
        pytest.param([*select("Herunterfahren"), PLAY], id="dialog"),
        pytest.param([*select(ADDRESS), PLAY], id="view"),
        pytest.param([*select("Zurück")], id="submenu"),
    ],
)
def test_s5_e6_both_scene_keys_in_service_mode_do_what_the_first_does(
    presses, first
):
    other = NEXT if first is PREV else PREV
    views = []
    for both in (True, False):
        director, feed = gated(scene("a"), scene("b"), scene("c"))
        t = tap_keys(feed, hold_open(feed, 10.0) + 0.2, *presses) + 1.0
        feed(first, True, t)
        if both:
            feed(other, True, t + 0.02)
            feed(other, False, t + 0.1)
        feed(first, False, t + 0.1)
        views.append(director.view(t + 0.5))

    assert views[0] == views[1]


def edge_service_opens(feed):
    """Hold both scene keys; returns when the service mode opens."""
    feed(PREV, True, 10.0)
    feed(NEXT, True, 10.0)
    return 10.0 + HALTEN


def edge_service_times_out(feed):
    """Open the service mode; returns when it times out."""
    return hold_open(feed, 10.0) + SERVICE_TIMEOUT


def edge_attract_scene_ends(_feed):
    """No press; returns when attract mode leaves the short first scene."""
    return V + run(SHORT) + ENDE


@pytest.mark.parametrize(
    ("edge", "button"),
    [
        pytest.param(edge_service_opens, FORWARD, id="service-opens"),
        pytest.param(edge_service_times_out, BACK, id="timeout-back"),
        pytest.param(edge_service_times_out, PREV, id="timeout-prev"),
        pytest.param(edge_attract_scene_ends, FORWARD, id="attract-scene"),
    ],
)
def test_s3_e6_a_key_pressed_as_the_mode_changes_acts_only_after_release(
    edge, button
):
    # The press comes in the first frame after the change came due; the
    # twin is not pressed.
    views = []
    for pressed in (True, False):
        director, feed = gated(scene("a", SHORT), scene("b"), scene("c"))
        due = edge(feed)
        if pressed:
            feed(button, True, due + 0.005)
            feed(button, False, due + 1.0)
        views.append(director.view(due + 2.0))

    assert views[0] == views[1]


GAPS = st.one_of(
    st.floats(0.0, 1.0), st.floats(0.0, 8.0), st.floats(20.0, 70.0)
)


@settings(deadline=None)
@given(st.lists(st.tuples(GAPS, st.sampled_from(Button)), max_size=30))
def test_e5_s3_e6_once_every_key_is_let_go_none_stays_held(toggles):
    # Without frames between key edges, every timer that comes due fires
    # in the advance of the next edge: a change of mode and a press meet.
    gate = InputGate(P)
    director = Director(FakeCatalog([scene("a", SHORT), scene("b")]), P, gate)
    director.update(0.0)
    down = set()
    t = 0.0

    def key(button, pressed):
        for event in gate.feed(RawEvent(button, pressed, False, t)):
            director.handle(event)
        for event in gate.tick(t):
            director.handle(event)

    for gap, button in toggles:
        t += gap
        key(button, button not in down)
        down ^= {button}
    t += 0.01
    for button in down:
        key(button, False)
    view = director.view(t + 1.0)

    # pylint: disable-next=protected-access
    assert (director._down, director._held_dirs) == ({}, [])
    # No ride is left; the scene may be rewinding from its end (Z16).
    assert view.speed in (0.0, FPS) or view.rewind is not None


def test_e6_a_ride_held_into_the_service_mode_ends_as_it_opens():
    director, feed = gated(scene("a"), scene("b"))
    feed(PREV, True, 10.0)
    feed(NEXT, True, 10.0)
    feed(FORWARD, True, 11.0)
    director.update(10.0 + HALTEN)
    let_go = feed(FORWARD, False, 10.0 + HALTEN + 2.0)

    view = director.view(10.0 + HALTEN + 3.0)

    assert not let_go
    assert view.service is not None
    assert view.speed == FPS


@pytest.mark.parametrize(
    "edges",
    [
        pytest.param(
            [(BACK, True, 1.0), (BACK, False, 2.0), (PREV, True, 2.2)],
            id="key-in-the-menu",
        ),
        pytest.param([(PREV, True, 1.0), (PREV, False, 2.0)], id="closing"),
    ],
)
def test_e6_a_key_let_go_in_or_after_service_mode_does_not_wake_the_overlay(
    edges,
):
    director, feed = gated(scene("a"), scene("b"))
    feed(PREV, True, 10.0)
    feed(NEXT, True, 10.0)
    # A ride into the opening leaves an overlay that fades by 3 s after it.
    feed(FORWARD, True, 14.0)
    opened = 10.0 + HALTEN
    for button in (PREV, NEXT, FORWARD):
        feed(button, False, opened + 0.5)
    for button, pressed, after in edges:
        feed(button, pressed, opened + after)

    view = director.view(opened + 3.0)

    assert (view.service, view.overlay) == (None, None)


def test_e6_presses_in_service_mode_count_for_visitor_mode():
    director, _ = make(scene("a"))
    t = open_service(director, 10.0)
    tap(director, PLAY, t + 20.0)
    director.update(t + 20.0 + TIMEOUT - 0.01)

    assert not director.attract


# E6: a USB keyboard in the service mode


@pytest.mark.parametrize(
    ("presses", "selected"),
    [
        pytest.param([DOWN, DOWN], 2, id="down"),
        pytest.param([DOWN, DOWN, UP], 1, id="up"),
        pytest.param([UP], 0, id="stops-at-the-top"),
        pytest.param([DOWN] * (len(MENU) + 2), len(MENU) - 1, id="bottom"),
    ],
)
def test_e6_arrow_keys_select_and_stop_at_the_ends(presses, selected):
    director, _ = make(scene("a"))
    t = keys(director, open_service(director, 10.0), *presses)

    assert director.view(t).service.selected == selected


@pytest.mark.parametrize(
    ("entry", "page"),
    [
        ("Kamera ausrichten", ServicePage.AIM),
        (ADDRESS, ServicePage.WLAN),
        ("Tastentest", ServicePage.KEY_TEST),
    ],
)
def test_e6_enter_opens_the_view_of_the_entry(entry, page):
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = keys(director, start, *select_keys(entry), ENTER)

    assert director.view(t).service.page is page


def test_e6_backspace_closes_the_service_mode_from_the_menu():
    director, _ = make(scene("a"))
    t = keys(director, open_service(director, 10.0), DOWN, BACKSPACE)

    assert director.view(t).service is None


@pytest.mark.parametrize("entry", ACTION_ENTRIES)
def test_e6_enter_on_ja_requests_the_action_of_the_entry(entry):
    question, action = ACTION_ENTRIES[entry]
    director = make_for(entry)
    start = open_service(director, 10.0)
    t = keys(director, start, *select_keys(entry), ENTER)
    asked = director.view(t).service.dialog
    t = keys(director, t, DOWN, ENTER)

    service = director.view(t).service

    assert asked == ServiceDialog(question, ("Abbrechen", "Ja"), 0)
    assert director.take_actions() == [action]
    assert (service.dialog, service.selected) == (None, position(entry))


@pytest.mark.parametrize(
    ("presses", "selected"),
    [
        pytest.param([DOWN], 1, id="down-is-ja"),
        pytest.param([DOWN, DOWN], 1, id="ja-stops"),
        pytest.param([DOWN, UP], 0, id="up-is-abbrechen"),
        pytest.param([UP], 0, id="abbrechen-stops"),
    ],
)
def test_e6_arrow_keys_choose_between_abbrechen_and_ja(presses, selected):
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Herunterfahren"), PLAY)
    t = keys(director, t, *presses)

    assert director.view(t).service.dialog.selected == selected


@pytest.mark.parametrize(
    "presses",
    [
        pytest.param([ENTER], id="enter-on-abbrechen"),
        pytest.param([DOWN, BACKSPACE], id="backspace-on-ja"),
        pytest.param([BACKSPACE], id="backspace"),
    ],
)
def test_e6_keys_cancel_a_dialog_back_to_the_menu(presses):
    director, _ = make(scene("a"))
    start = open_service(director, 10.0)
    t = taps(director, start, *select("Herunterfahren"), PLAY)
    t = keys(director, t, *presses)

    service = director.view(t).service

    assert not director.take_actions()
    assert (service.dialog, service.selected) == (
        None,
        MENU.index("Herunterfahren"),
    )


@pytest.mark.parametrize("entry", ["Kamera ausrichten", ADDRESS])
@pytest.mark.parametrize("key", [UP, DOWN, ENTER, BACKSPACE])
def test_e6_keys_close_a_view_back_to_the_menu(entry, key):
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select(entry), PLAY)
    t = keys(director, t, key)

    service = director.view(t).service

    assert (service.page, service.selected) == (None, position(entry))
    assert service.title == ("" if entry in MENU else WLAN)


def test_e6_backspace_on_the_aiming_view_stops_aiming():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), PLAY)
    director.take_actions()

    keys(director, t, BACKSPACE)

    assert director.take_actions() == [ServiceAction.AIM_STOP]


def test_e6_the_key_test_shows_no_keyboard_key_and_backspace_leaves_it():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select("Tastentest"))
    t = taps(director, t, PLAY, BACK)
    t = keys(director, t, UP, DOWN, ENTER, F1)
    shown = director.view(t).service
    t = keys(director, t, BACKSPACE)

    left = director.view(t).service

    assert (shown.page, shown.keys) == (ServicePage.KEY_TEST, ("◀◀ Zurück",))
    assert (left.page, left.selected) == (None, MENU.index("Tastentest"))


def test_e6_keyboard_keys_do_not_keep_the_key_test_open():
    director, _ = make(scene("a"))
    t = taps(director, open_service(director, 10.0), *select("Tastentest"))
    t = taps(director, t, PLAY)
    keys(director, t + KEY_TEST_IDLE - 1.0, UP, DOWN, ENTER)

    assert director.view(t + KEY_TEST_IDLE).service.page is None


@pytest.mark.parametrize("key", [F1, UP, DOWN])
def test_e6_keys_keep_the_service_mode_open_for_30_s(key):
    director, _ = make(scene("a"))
    t = keys(director, open_service(director, 10.0) + 20.0, key)

    assert director.view(t + SERVICE_TIMEOUT - 0.01).service is not None
    assert director.view(t + SERVICE_TIMEOUT).service is None


def test_e6_f1_opens_the_service_mode_at_the_first_entry():
    director, _ = make(scene("a"))
    t = keys(director, 5.0, F1)

    service = director.view(t).service

    assert (service.selected, service.dialog, service.page) == (0, None, None)
    assert not director.attract


@pytest.mark.parametrize(
    "at",
    [pytest.param(1.0, id="title-card"), pytest.param(V + 10.0, id="playing")],
)
def test_e6_f1_again_after_closing_opens_the_menu_anew(at):
    director, _ = make(scene("a"))
    t = keys(director, at, F1, DOWN, DOWN, BACKSPACE, F1)

    assert director.view(t).service.selected == 0


def test_e6_f1_during_the_hold_opens_at_once_and_ends_the_hold():
    director, feed = gated(scene("a"))
    feed(PREV, True, 10.0)
    feed(NEXT, True, 10.0)
    holding = director.view(11.5)
    director.handle_key(KeyEvent(F1, 11.5))
    opened = director.view(11.5)
    director.handle_key(KeyEvent(DOWN, 12.0))
    # The hold's own time passes: nothing opens anew.
    later = director.view(10.0 + HALTEN + 1.0)
    let_go = feed(PREV, False, 10.0 + HALTEN + 1.5)
    let_go += feed(NEXT, False, 10.0 + HALTEN + 1.5)

    view = director.view(10.0 + HALTEN + 2.0)

    assert holding.service_holding and holding.service is None
    assert opened.service is not None and not opened.service_holding
    assert later.service.selected == 1
    assert not let_go
    assert view.service.selected == 1


def test_e6_f1_ends_a_ride_held_as_the_service_mode_opens():
    director, feed = gated(scene("a"))
    feed(FORWARD, True, V + 5.0)
    riding = director.view(V + 5.5).speed
    director.handle_key(KeyEvent(F1, V + 6.0))
    let_go = feed(FORWARD, False, V + 7.0)
    director.handle_key(KeyEvent(BACKSPACE, V + 8.0))

    view = director.view(V + 9.0)

    assert riding > FPS
    assert not let_go
    assert (view.service, view.speed) == (None, FPS)


@pytest.mark.parametrize(
    "at",
    [
        pytest.param(1.0, id="title-card"),
        pytest.param(V + 10.0, id="playing"),
        pytest.param(V + TIMEOUT + 20.0, id="attract"),
    ],
)
def test_e6_keys_other_than_f1_do_nothing_while_the_service_mode_is_closed(at):
    director, _ = make(scene("a"), scene("b"))
    twin, _ = make(scene("a"), scene("b"))
    tap(director, PLAY, 0.5)
    tap(twin, PLAY, 0.5)
    before = director.view(at)
    t = at
    for key in (UP, DOWN, ENTER, BACKSPACE, UP, DOWN, ENTER):
        t += 0.1
        director.handle_key(KeyEvent(key, t))
        twin.update(t)  # the same steps of time

    for later in (t, t + 1.0, t + V + 1.0):
        assert director.view(later) == twin.view(later)
    assert director.attract is twin.attract
    assert before.service is None


def test_e6_backspace_closes_without_touching_playback():
    director, _ = make(scene("a"), scene("b"))
    twin, _ = make(scene("a"), scene("b"))
    for each in (director, twin):
        tap(each, PLAY, V + 1.0)  # paused
        keys(each, V + 5.0, F1)
    keys(director, V + 5.1, DOWN, ENTER, BACKSPACE, BACKSPACE)
    keys(twin, V + 5.1, DOWN, DOWN, DOWN, BACKSPACE)

    view = director.view(V + 10.0)

    assert view == twin.view(V + 10.0)
    assert (view.service, view.scene_id, view.paused) == (None, "a", True)


# Section 8: display


def test_o1_plain_playback_shows_nothing_over_the_frame():
    director, _ = make(scene("a"))
    view = director.view(V + 10.0)

    assert (view.preview, view.overlay, view.paused) == (None, None, False)


@pytest.mark.parametrize(
    ("after", "alpha"),
    [
        (NACHLAUF, 1.0),
        (NACHLAUF + OVERLAY_FADE / 2, 0.5),
        (NACHLAUF + OVERLAY_FADE, 0.0),
    ],
)
def test_o2_overlay_fades_overlay_nachlauf_after_the_last_activity(
    after, alpha
):
    director, _ = make(scene("a"))
    press(director, PLAY, 5.0)  # pauses: the faded overlay keeps its symbol
    release(director, PLAY, 6.0)

    overlay = director.view(6.0 + after).overlay

    assert overlay.alpha == pytest.approx(alpha)


def test_o2_overlay_stays_while_a_ride_runs():
    director, _ = make(scene("a"))
    press(director, FORWARD, 5.0)

    assert director.view(5.0 + 3 * NACHLAUF).overlay.alpha == 1.0


def test_o2_overlay_fades_overlay_nachlauf_after_a_tapped_ride_ends():
    director, _ = make(scene("a"))
    tap(director, FORWARD, 5.0)
    ride_end = 5.0 + P.min_fahrt + P.ausrollen
    # Frame by frame, as the app calls it.
    for frame in range(1, 3 * FPS):
        director.update(5.0 + frame / (2 * FPS))

    lingers = director.view(ride_end + NACHLAUF - 0.05).overlay
    gone = director.view(ride_end + NACHLAUF + OVERLAY_FADE + 0.05).overlay

    assert (lingers.alpha, gone) == (1.0, None)


def test_o2_scene_press_shows_the_preview_without_overlay():
    director, _ = make(scene("a"), scene("b"))
    tap(director, PLAY, 5.0)
    tap(director, NEXT, 6.0)

    assert director.view(6.1).overlay is None


@pytest.mark.parametrize(
    ("presses", "symbol"),
    [
        pytest.param([(FORWARD, True)], Symbol.FORWARD, id="forward"),
        pytest.param([(BACK, True)], Symbol.BACK, id="back"),
        pytest.param([(PLAY, True)], Symbol.PAUSE, id="paused"),
        pytest.param(
            [(PLAY, True), (PLAY, False), (PLAY, True)],
            Symbol.PLAY,
            id="playing",
        ),
        pytest.param(
            [(BACK, True), (FORWARD, True), (FORWARD, False)],
            Symbol.BACK,
            id="z11-takeover",
        ),
    ],
)
def test_o3_overlay_symbol_shows_ride_or_base_state(presses, symbol):
    director, _ = make(scene("a"))
    t = 10.0
    for button, pressed in presses:
        director.handle(ButtonEvent(button, pressed, t))
        t += 0.1

    assert director.view(t).overlay.symbol is symbol


@pytest.mark.parametrize(
    ("frames", "progress"),
    [pytest.param(301, 0.5, id="middle"), pytest.param(1, 0.0, id="one")],
)
def test_o3_progress_runs_over_the_whole_scene(frames, progress):
    director, _ = make(scene("a", frames))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 1.0 + 150 / FPS + SOFT)

    assert director.view(7.0).overlay.progress == pytest.approx(progress)


def test_o3_without_the_progress_bar_the_overlay_has_no_progress():
    director, _ = make(
        scene("a"), overlay=OverlaySettings(progress_bar=Visibility.NEVER)
    )
    tap(director, PLAY, 1.0)

    assert director.view(1.5).overlay.progress is None


@pytest.mark.parametrize(
    ("after", "strength"),
    [
        (0.0, 1.0),
        (BUMP_FLASH / 4, 0.75),
        (BUMP_FLASH, EDGE_HOLD),
        (5.0, EDGE_HOLD),
    ],
)
def test_o9_edge_flashes_at_the_bound_then_holds_while_pushing(after, strength):
    director, _ = make(scene("a"))
    press(director, BACK, 1.0)
    edge = director.view(1.0 + after).edge

    assert edge.side is Direction.BACKWARD
    assert edge.strength == pytest.approx(strength)


@pytest.mark.parametrize(
    ("after", "strength"),
    [(0.0, EDGE_HOLD), (BUMP_FLASH / 2, EDGE_HOLD / 2), (BUMP_FLASH, 0.0)],
)
def test_o9_edge_fades_out_once_the_ride_stops_pushing(after, strength):
    director, _ = make(scene("a"))
    press(director, BACK, 1.0)
    release(director, BACK, 3.0)
    edge = director.view(3.0 + after).edge

    shown = 0.0 if edge is None else edge.strength
    assert shown == pytest.approx(strength, abs=1e-9)


def test_o9_every_press_against_the_bound_flashes_again():
    director, _ = make(scene("a"))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 1.2)  # Pause, so the start stays put (Z13)
    press(director, BACK, 1.5)
    release(director, BACK, 3.0)
    press(director, BACK, 3.1)

    assert director.view(3.1).edge == Edge(Direction.BACKWARD, 1.0)


def test_o9_edge_at_the_end_is_on_the_forward_side():
    director, _ = make(scene("a", 60))
    press(director, FORWARD, 1.0)

    assert director.view(1.5).edge is None  # still on the way
    edge = director.view(10.0).edge
    assert edge.side is Direction.FORWARD
    assert edge.strength == pytest.approx(EDGE_HOLD)


def test_o9_no_edge_when_playback_reaches_the_end_on_its_own():
    director, _ = make(scene("a", 60))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 1.2)
    end = 1.2 + run(60)

    assert all(
        director.view(end + dt).edge is None
        for dt in (0.0, ENDE / 2, ENDE + RUECKLAUF / 2)
    )


def test_o9_no_edge_in_the_service_mode():
    director, _ = make(scene("a"))
    press(director, BACK, 1.0)
    press(director, PREV, 1.1)
    press(director, NEXT, 1.1)
    view = director.view(1.1 + HALTEN + 0.1)

    assert view.service is not None
    assert view.edge is None


def test_o4_pause_symbol_stays_while_paused():
    director, _ = make(scene("a"))
    tap(director, PLAY, 5.0)
    view = director.view(5.0 + TIMEOUT - 1.0)

    # The overlay has faded, its pause symbol stays.
    assert (view.paused, view.overlay.alpha, view.overlay.symbol) == (
        True,
        0.0,
        Symbol.PAUSE,
    )


def test_o4_pause_symbol_follows_play_at_once_during_a_ride():
    director, _ = make(scene("a"))
    press(director, FORWARD, 5.0)
    tap(director, PLAY, 5.5)
    view = director.view(5.6)

    assert (view.paused, view.overlay.symbol) == (True, Symbol.FORWARD)


def test_o6_a_frame_without_a_known_time_shows_no_label():
    director, _ = make(scene("a"))
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 2.0 + SOFT)  # paused at frame 30

    assert director.view(2.5 + SOFT).overlay.time_label is None


@pytest.mark.parametrize(
    ("fresh", "pause_t", "label"),
    [
        pytest.param(True, 3.0, "JETZT", id="newest-frame"),
        pytest.param(True, 1.5, "Tag 01 · 12:07", id="before-newest"),
        pytest.param(False, 3.0, "Tag 01 · 12:29", id="l6-stale"),
    ],
)
def test_o7_live_scene_shows_jetzt_at_the_newest_frame(fresh, pause_t, label):
    times = {
        ("live", i): FrameTime(1, i * 60.0, datetime(2026, 7, 1, 12, i), True)
        for i in range(30)
    }
    director, _ = make(scene("live", 30, live=True, fresh=fresh), times=times)
    tap(director, PLAY, 1.0)
    tap(director, PLAY, pause_t)

    assert director.view(pause_t + 0.1).overlay.time_label == label


def test_o7_jetzt_stays_while_playback_catches_up_with_a_new_frame():
    times = {
        ("live", i): FrameTime(1, i * 60.0, None, False) for i in range(31)
    }
    director, catalog = make(
        scene("live", 30, live=True, fresh=True), times=times
    )
    tap(director, PLAY, 1.0)
    end = 1.0 + run(30)
    director.update(end + 0.1)
    grow(catalog, "live", 31)

    view = director.view(end + 0.1)

    assert (view.frame, view.overlay.time_label) == (29, "JETZT")


ALWAYS, ON_PRESS, NEVER = (
    Visibility.ALWAYS,
    Visibility.ON_PRESS,
    Visibility.NEVER,
)
EVERY = ("title", "symbol", "progress_bar", "day", "hours", "minutes")
# 14:32 on the third day of the recording, on a confirmed clock.
FRAME_TIME = FrameTime(
    3, 2 * 86400 + 14 * 3600 + 32 * 60, datetime(2026, 5, 3, 14, 32), True
)


def all_set(visibility):
    """Every overlay element at visibility."""
    return OverlaySettings(**{name: visibility for name in EVERY})


def test_o10_elements_set_to_always_show_without_a_press():
    director, _ = make(scene("a"), overlay=all_set(ALWAYS))
    overlay = director.view(V + 10.0).overlay

    assert overlay.title == "A"
    assert (overlay.symbol, overlay.alpha, overlay.band) == (
        Symbol.PLAY,
        0.0,
        False,
    )
    assert (
        overlay.title_alpha,
        overlay.symbol_alpha,
        overlay.progress_alpha,
    ) == (1.0, 1.0, 1.0)


def test_o10_elements_set_to_never_do_not_show_after_a_press():
    director, _ = make(
        scene("a"), times={("a", FPS): FRAME_TIME}, overlay=all_set(NEVER)
    )
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 2.0 + SOFT)  # paused at frame 30

    assert director.view(2.5 + SOFT).overlay is None


def test_o10_the_title_shows_on_a_press_and_fades_with_the_overlay():
    director, _ = make(scene("a"), overlay=OverlaySettings(title=ON_PRESS))
    assert director.view(V + 1.0).overlay is None
    tap(director, PLAY, V + 1.0)
    tap(director, PLAY, V + 1.5)  # playing again

    pressed = director.view(V + 2.0).overlay
    assert (pressed.title, pressed.title_alpha) == ("A", 1.0)
    gone = V + 1.5 + TAP + NACHLAUF + OVERLAY_FADE + 0.01
    assert director.view(gone).overlay is None


def test_o10_a_symbol_set_to_never_hides_the_pause_symbol_too():
    director, _ = make(scene("a"), overlay=OverlaySettings(symbol=NEVER))
    tap(director, PLAY, 5.0)
    view = director.view(5.0 + TAP + NACHLAUF + OVERLAY_FADE + 0.01)

    assert view.paused
    assert view.overlay is None


def test_o10_settings_take_effect_at_once():
    director, _ = make(scene("a"))
    assert director.view(V + 1.0).overlay is None

    director.set_settings(
        PlayerSettings(preview_s=V, overlay=OverlaySettings(title=ALWAYS))
    )

    assert director.view(V + 1.1).overlay.title == "A"


@pytest.mark.parametrize(
    ("day", "hours", "minutes", "pressed", "resting"),
    [
        (ALWAYS, ON_PRESS, ON_PRESS, "Tag 03 · 14:32", "Tag 03"),
        (NEVER, ALWAYS, ON_PRESS, "14:32", "14 h"),
        (ON_PRESS, ON_PRESS, NEVER, "Tag 03 · 14 h", None),
        # Minutes never show more than hours.
        (ON_PRESS, NEVER, ALWAYS, "Tag 03", None),
    ],
)
def test_o10_each_part_of_the_time_label_follows_its_setting(
    day, hours, minutes, pressed, resting
):
    chosen = OverlaySettings(day=day, hours=hours, minutes=minutes)
    director, _ = make(
        scene("a"), times={("a", FPS): FRAME_TIME}, overlay=chosen
    )
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 2.0 + SOFT)  # paused at frame 30; O4 keeps it
    rest = 2.0 + SOFT + TAP + NACHLAUF + OVERLAY_FADE + 0.01

    assert director.view(2.5 + SOFT).overlay.time_label == pressed
    assert director.view(rest).overlay.time_label == resting


@pytest.mark.parametrize(
    ("confirmed", "day", "minutes", "label"),
    [
        pytest.param(True, ALWAYS, ALWAYS, "Tag 03 · 14:32", id="confirmed"),
        pytest.param(True, ALWAYS, NEVER, "Tag 03 · 14 h", id="no-minutes"),
        pytest.param(True, NEVER, ALWAYS, "14:32", id="no-day"),
        pytest.param(False, ALWAYS, ALWAYS, "Tag 03", id="l9-unconfirmed"),
        pytest.param(
            False, ALWAYS, NEVER, "Tag 03", id="l9-unconfirmed-no-minutes"
        ),
        pytest.param(False, NEVER, ALWAYS, None, id="l9-unconfirmed-no-day"),
    ],
)
def test_o6_the_label_shows_a_clock_time_only_when_it_is_confirmed(
    confirmed, day, minutes, label
):
    chosen = OverlaySettings(day=day, hours=ALWAYS, minutes=minutes)
    frame_time = dataclasses.replace(FRAME_TIME, wall_confirmed=confirmed)
    director, _ = make(
        scene("a"), times={("a", FPS): frame_time}, overlay=chosen
    )
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 2.0 + SOFT)  # paused at frame 30

    assert director.view(2.5 + SOFT).overlay.time_label == label


def test_o10_a_part_shown_always_stays_while_the_rest_fades():
    chosen = OverlaySettings(day=ALWAYS)
    director, _ = make(
        scene("a"), times={("a", FPS): FRAME_TIME}, overlay=chosen
    )
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 2.0 + SOFT)
    fading = 2.0 + SOFT + TAP + NACHLAUF + OVERLAY_FADE / 2

    parts = director.view(fading).overlay.time_parts
    assert [(p.text, p.alpha) for p in parts] == [
        ("Tag 03", 1.0),
        ("14:32", pytest.approx(0.5)),
    ]


def test_o10_jetzt_shows_while_a_part_of_the_time_shows():
    times = {
        ("live", i): FrameTime(1, i * 60.0, None, False) for i in range(30)
    }
    chosen = OverlaySettings(day=NEVER, hours=ALWAYS, minutes=NEVER)
    director, _ = make(
        scene("live", 30, live=True, fresh=True), times=times, overlay=chosen
    )
    tap(director, PLAY, 1.0)
    tap(director, PLAY, 3.0)
    rest = 3.0 + TAP + NACHLAUF + OVERLAY_FADE + 0.01

    assert director.view(rest).overlay.time_label == "JETZT"


# Texts


def test_s6_position_text_counts_with_two_digits():
    assert position_text(3, 12) == "ZEITMASCHINE — 03 / 12"


@pytest.mark.parametrize(
    ("real", "runtime", "text"),
    [
        (7 * DAY, 45.0, "7 Tage in 45 Sekunden"),
        (2 * DAY, 1.0, "2 Tage in 1 Sekunde"),
        (2 * DAY - 1, 119.4, "48 Stunden in 119 Sekunden"),
        (2 * 3600, 120.0, "2 Stunden in 2 Minuten"),
        (2 * 3600 - 1, 0.2, "120 Minuten in 1 Sekunde"),
        (5 * 3600 + 1700, 30.0, "5 Stunden in 30 Sekunden"),
    ],
)
def test_s6_duration_text_picks_the_unit_and_number(real, runtime, text):
    assert duration_text(real, runtime) == text


@pytest.mark.parametrize(
    ("real", "text"),
    [
        (3 * DAY, "seit 3 Tagen · live"),
        (5 * 3600, "seit 5 Stunden · live"),
        (10 * 60, "seit 10 Minuten · live"),
        (30.0, "seit 30 Sekunden · live"),
        (1.0, "seit 1 Sekunde · live"),
    ],
)
def test_l5_live_text_uses_the_dative(real, text):
    assert live_text(real) == text
