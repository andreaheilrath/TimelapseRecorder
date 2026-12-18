"""Helpers shared by the web service's tests."""

import contextlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from zeitmaschine.core.config import Config
from zeitmaschine.core.scenes.format import write_data_version
from zeitmaschine.web.app import create_app
from zeitmaschine.web.system import FakeSystem

# What the app's own pages send: the guard refuses other changing requests.
OWN_PAGE = {"base_url": "http://localhost", "headers": {"X-Zeitmaschine": "1"}}

# Long enough for many polls, short of FastAPI's 15 s keep-alive.
EVENT_WAIT_S = 5.0


@contextlib.contextmanager
def web(data_dir, *, system=None, static_dir=None, config=None, **options):
    """A running app over data_dir, or config's; options go to create_app.

    Unless options set status_period_s, the poller never ticks by itself:
    a change seen after a request was published by the request. Unless
    they set boot_config, there is no config.txt, as on the Mac.
    """
    write_data_version(data_dir)
    defaults = {
        "status_period_s": 3600.0,
        "boot_config": data_dir / "no-config.txt",
    }
    app = create_app(
        config or Config(data_dir),
        system or FakeSystem(),
        static_dir=static_dir or data_dir / "no-static",
        **defaults | options,
    )
    with TestClient(app, **OWN_PAGE) as client:
        yield client


def read_events(response):
    """The stream's events as (name, payload), until the deadline."""
    deadline = time.monotonic() + EVENT_WAIT_S
    name = data = None
    for line in response.iter_lines():
        if time.monotonic() > deadline:
            pytest.fail("no expected event before the deadline")
        if line.startswith("event: "):
            name = line.removeprefix("event: ")
        elif line.startswith("data: "):
            data = json.loads(line.removeprefix("data: "))
        elif line == "" and name is not None:
            yield name, data
            name = data = None
