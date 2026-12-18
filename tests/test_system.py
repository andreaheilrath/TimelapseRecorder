"""The Pi's system actions (step 4.3): E6, E7."""

import logging
import subprocess

import pytest

from zeitmaschine.pi import system


@pytest.fixture(name="systemctl")
def fixture_systemctl(monkeypatch):
    """subprocess.run records the commands; set result to fail them."""

    class Fake:  # pylint: disable=too-few-public-methods
        """The commands run, and what the next one does."""

        def __init__(self):
            self.commands = []
            self.result = subprocess.CompletedProcess([], 0, "", "")

        def run(self, command, **_):
            """subprocess.run: returns result, or raises it."""
            self.commands.append(command)
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    fake = Fake()
    monkeypatch.setattr(system.subprocess, "run", fake.run)
    return fake


@pytest.mark.parametrize(
    "action, command",
    [
        pytest.param(
            lambda: system.linux_actions().switch_to_desktop(),
            ["start", "zeitmaschine-desktop.service"],
            id="e7-desktop",
        ),
        pytest.param(
            system.start_festival,
            ["start", "zeitmaschine-festival.service"],
            id="e7-back-to-the-player",
        ),
        pytest.param(
            lambda: system.linux_actions().shutdown(),
            ["poweroff"],
            id="e6-shutdown",
        ),
        pytest.param(
            lambda: system.linux_actions().reboot(),
            ["reboot"],
            id="e6-reboot",
        ),
    ],
)
def test_e6_e7_an_action_runs_systemctl_without_a_password(
    systemctl, action, command
):
    assert action() is True
    assert systemctl.commands == [["systemctl", "--no-ask-password", *command]]


@pytest.mark.parametrize(
    "result, logged",
    [
        pytest.param(
            subprocess.CompletedProcess([], 1, "", "Access denied"),
            "exit code 1: Access denied",
            id="refused",
        ),
        pytest.param(
            FileNotFoundError(2, "No such file", "systemctl"),
            "No such file",
            id="no-systemctl",
        ),
        pytest.param(
            subprocess.TimeoutExpired("systemctl", 30), "timed out", id="hangs"
        ),
    ],
)
def test_e6_e7_a_failed_action_is_logged_not_raised(
    systemctl, caplog, result, logged
):
    systemctl.result = result

    with caplog.at_level(logging.ERROR, logger="zeitmaschine.pi.system"):
        assert system.start_desktop() is False

    assert logged in caplog.text
