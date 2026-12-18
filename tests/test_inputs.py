"""Keyboard input source on pygame's event queue (step 2.4): E2, E6, E7."""

import pygame
import pytest

from zeitmaschine.core.config import Config
from zeitmaschine.core.events import Button, KeyEvent, RawEvent, ServiceKey
from zeitmaschine.inputs.keyboard import KeyboardSource


@pytest.fixture(name="post")
def fixture_post():
    """Posts pygame events to an empty queue; quits SDL afterwards."""
    pygame.display.init()
    window = pygame.Window("test", size=(10, 10))
    pygame.event.get()

    def post(kind, **attributes):
        pygame.event.post(pygame.event.Event(kind, **attributes))

    yield post
    window.destroy()
    pygame.quit()


def keyboard():
    """A source with D for Forward."""
    return KeyboardSource({pygame.K_d: Button.FORWARD})


def test_e2_mapped_keys_become_raw_edges_and_other_keys_are_ignored(post):
    source = keyboard()
    post(pygame.KEYDOWN, key=pygame.K_d)
    post(pygame.KEYDOWN, key=pygame.K_x)
    post(pygame.KEYUP, key=pygame.K_d)
    post(pygame.MOUSEMOTION, pos=(1, 1))

    events = source.poll(5.0)

    assert events == [
        RawEvent(Button.FORWARD, True, False, 5.0),
        RawEvent(Button.FORWARD, False, False, 5.0),
    ]
    assert not (source.desktop_requested or source.quit_requested)


@pytest.mark.parametrize(
    ("kind", "attributes", "desktop", "quit_"),
    [
        pytest.param(
            pygame.KEYDOWN, {"key": pygame.K_ESCAPE}, True, False, id="e7-esc"
        ),
        pytest.param(pygame.QUIT, {}, False, True, id="window-closed"),
    ],
)
def test_e7_escape_requests_the_desktop_and_closing_the_window_quits(
    post, kind, attributes, desktop, quit_
):
    source = keyboard()
    post(kind, **attributes)

    assert not source.poll(1.0)
    assert (source.desktop_requested, source.quit_requested) == (desktop, quit_)


@pytest.mark.parametrize(
    ("key", "service_key"),
    [
        (pygame.K_F1, ServiceKey.OPEN),
        (pygame.K_UP, ServiceKey.UP),
        (pygame.K_LEFT, ServiceKey.UP),
        (pygame.K_DOWN, ServiceKey.DOWN),
        (pygame.K_RIGHT, ServiceKey.DOWN),
        (pygame.K_RETURN, ServiceKey.ENTER),
        (pygame.K_KP_ENTER, ServiceKey.ENTER),
        (pygame.K_BACKSPACE, ServiceKey.CLOSE),
    ],
)
def test_e6_service_keys_become_key_events_on_their_press_only(
    post, key, service_key
):
    source = keyboard()
    post(pygame.KEYDOWN, key=key)
    post(pygame.KEYUP, key=key)

    assert source.poll(3.0) == [KeyEvent(service_key, 3.0)]
    assert not (source.desktop_requested or source.quit_requested)


def test_e6_a_key_named_in_keys_stays_that_button(post):
    source = KeyboardSource({pygame.K_LEFT: Button.BACK})
    post(pygame.KEYDOWN, key=pygame.K_LEFT)
    post(pygame.KEYUP, key=pygame.K_LEFT)

    assert source.poll(2.0) == [
        RawEvent(Button.BACK, True, False, 2.0),
        RawEvent(Button.BACK, False, False, 2.0),
    ]


def test_e7_escape_still_only_requests_the_desktop(post):
    source = keyboard()
    post(pygame.KEYDOWN, key=pygame.K_ESCAPE)
    post(pygame.KEYDOWN, key=pygame.K_F1)

    assert source.poll(1.0) == [KeyEvent(ServiceKey.OPEN, 1.0)]
    assert source.desktop_requested


def test_the_default_keys_drive_the_buttons_on_a_mac(post, tmp_path):
    source = KeyboardSource(Config(tmp_path).keys)
    for name in "asdqe":
        post(pygame.KEYDOWN, key=pygame.key.key_code(name))

    events = source.poll(4.0)

    assert [(e.button, e.pressed) for e in events] == [
        (Button.BACK, True),
        (Button.PLAY, True),
        (Button.FORWARD, True),
        (Button.PREV, True),
        (Button.NEXT, True),
    ]
