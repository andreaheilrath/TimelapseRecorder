"""Shared test setup: Hypothesis profiles, a headless SDL driver and the
Pi's time zone."""

import os
import time

import pytest
from hypothesis import settings

from zeitmaschine.recorder import recorder

# Later pygame tests must never open a window or need a display.
os.environ.setdefault("SDL_VIDEODRIVER", "offscreen")
# On macOS SDL gives every window an OpenGL context, which the offscreen
# driver can only create through EGL; with this hint it leaves the context
# to the caller and the renderer falls back to software.
os.environ.setdefault("SDL_VIDEO_EXTERNAL_CONTEXT", "1")

settings.register_profile("dev", settings())
settings.register_profile("ci", max_examples=2000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))


@pytest.fixture(name="berlin")
def fixture_berlin(monkeypatch):
    """The Pi's time zone as the local one, whatever the machine's is."""
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture(name="boot_id", autouse=True)
def fixture_boot_id(monkeypatch):
    """The boot id a Machine reads, so no test reads it from /proc."""
    monkeypatch.setattr(recorder, "boot_id", lambda: "boot-test")
