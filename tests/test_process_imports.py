"""Each process loads only what it uses: the Pi's memory is tight.

The player never loads OpenCV (tests/test_app.py, P5), the web service
neither OpenCV nor pygame, the watcher neither of them nor numpy, the
recorder no pygame.
"""

import json
import subprocess
import sys

import pytest

# The command line and every module of the web package imported, the config
# read as the web command reads it (with a [keys] table, whose check needs
# pygame), the app started and a recording started through it, in a fresh
# interpreter, so no other test's import hides one.
_WEB_RUN = r"""
import importlib
import json
import pkgutil
import sys
from pathlib import Path

from fastapi.testclient import TestClient

import zeitmaschine.__main__
import zeitmaschine.web
from zeitmaschine.core.config import load_config
from zeitmaschine.core.scenes.format import write_data_version
from zeitmaschine.web.app import create_app
from zeitmaschine.web.system import FakeSystem

for module in pkgutil.iter_modules(zeitmaschine.web.__path__):
    importlib.import_module(f"zeitmaschine.web.{module.name}")
data_dir = Path(sys.argv[1])
write_data_version(data_dir)
(data_dir / "config.toml").write_text('[keys]\nplay = "space"\n')
app = create_app(
    load_config(data_dir, check_keys=False),
    FakeSystem(),
    static_dir=data_dir / "no-static",
    status_period_s=3600.0,
)
with TestClient(
    app, base_url="http://localhost", headers={"X-Zeitmaschine": "1"}
) as client:
    started = client.post(
        "/api/recording", json={"title": "Garten", "interval_s": 30}
    ).status_code
print(json.dumps({
    "started": started,
    "recorder": "zeitmaschine.recorder.recorder" in sys.modules,
    "cv2": "cv2" in sys.modules,
    "pygame": "pygame" in sys.modules,
}))
"""


def test_web_never_loads_the_recorder_cv2_or_pygame(tmp_path):
    # The web process shares the Pi with player and recorder: OpenCV and
    # pygame would only cost it memory (decision 13: only the recorder opens
    # the camera; only the player draws).
    result = subprocess.run(
        [sys.executable, "-c", _WEB_RUN, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )

    outcome = json.loads(result.stdout.splitlines()[-1])
    assert outcome == {
        "started": 200,
        "recorder": False,
        "cv2": False,
        "pygame": False,
    }


# `python -m zeitmaschine <command>` in a fresh interpreter, with a [keys]
# table in config.toml, whose check would load pygame. The command's own
# work is stubbed out once its module is loaded: only the imports count.
_COMMAND_RUN = r"""
import functools
import importlib
import json
import sys
from pathlib import Path

from zeitmaschine import __main__ as cli

command, module, owner, name, data_dir = sys.argv[1:]
data_dir = Path(data_dir)
(data_dir / "config.toml").write_text('[keys]\nplay = "space"\n')
target = functools.reduce(
    getattr, owner.split(".") if owner else [], importlib.import_module(module)
)
setattr(target, name, lambda *args, **kwargs: 0)
code = cli.main([command, "--data-dir", str(data_dir)])
print(json.dumps({
    "code": code,
    "loaded": sorted(
        m for m in ("cv2", "numpy", "pygame", "zeitmaschine.recorder.recorder")
        if m in sys.modules
    ),
}))
"""


@pytest.mark.parametrize(
    ("command", "stub", "banned"),
    [
        (
            "web",
            "zeitmaschine.web.app:Server.run",
            {"cv2", "pygame", "zeitmaschine.recorder.recorder"},
        ),
        (
            "watch-desktop",
            "zeitmaschine.pi.watcher:run",
            {"cv2", "numpy", "pygame"},
        ),
        ("record", "zeitmaschine.recorder.recorder:record", {"pygame"}),
    ],
    ids=["web", "watcher", "recorder"],
)
def test_a_command_loads_nothing_its_process_does_not_use(
    tmp_path, command, stub, banned
):
    module, _, attribute = stub.partition(":")
    owner, _, name = attribute.rpartition(".")
    result = subprocess.run(
        [sys.executable, "-c", _COMMAND_RUN, command, module, owner, name]
        + [str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )

    outcome = json.loads(result.stdout.splitlines()[-1])
    assert outcome["code"] == 0
    assert not banned & set(outcome["loaded"])
