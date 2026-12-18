# One fake Pi for every zm command; its rules share it.
# pylint: disable=too-many-lines
"""zm install, update, rollback, mode (step 4.3), wlan (step 5.4) and the
web service (web step 5.8).

zm runs as it is, in bash, with fake system commands first on PATH
(tests/zm_fakes.py) and ZM_ROOT pointing at a fake root with /etc,
/boot/firmware and /proc. The installation's user is xstage, never pi.
"""

import copy
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
import zm_fakes

from zeitmaschine.pi import network
from zeitmaschine.web.buttons import DEFAULTS, parse_gpio_keys

PROJECT = Path(__file__).parents[1]
USER = "xstage"
OLD_HEAD, NEW_HEAD = "a" * 40, "b" * 40
ORIGIN = "https://github.com/xstageproject/TimelapseRecorder.git"
BLOCK_BEGIN = "# BEGIN zeitmaschine (written by zm, do not edit)"
BLOCK_END = "# END zeitmaschine"
DISABLED = "# disabled by zm: "
# What the old installation's README told people to put in config.txt,
# trailing blanks and "sudo " included, then the spelling config.txt
# really uses.
OLD_LINES = [
    'sudo dtoverlay gpio-key gpio=2 keycode=30 label="a" gpio_pull=2 ',
    'sudo dtoverlay gpio-key gpio=3 keycode=31 label="s" gpio_pull=2',
    'sudo dtoverlay gpio-key gpio=4 keycode=32 label="d" gpio_pull=2',
    'sudo dtoverlay gpio-key gpio=17 keycode=17 label="w" gpio_pull=2 ',
    'sudo dtoverlay gpio-key gpio=27 keycode=18 label="e" gpio_pull=2',
    'sudo dtoverlay gpio-key gpio=22 keycode=1 label="Esc" gpio_pull=2',
    'sudo dtoverlay gpio-key gpio=10 keycode=408 label="reboot" gpio_pull=2',
    'dtoverlay=gpio-key,gpio=22,keycode=1,label="Esc",gpio_pull=2',
]
OTHER_LINES = [
    "# http://rptl.io/configtxt",
    "dtparam=audio=on",
    "#dtoverlay=gpio-key,gpio=26,keycode=57",
    "camera_auto_detect=1",
    "",
    "[all]",
]
OLD_CONFIG = "\n".join(OTHER_LINES + OLD_LINES) + "\n"
RTC_LINE = "dtoverlay=i2c-rtc-gpio,ds3231,i2c_gpio_sda=23,i2c_gpio_scl=24"
FIVE_BUTTONS = [
    "dtoverlay=gpio-key,gpio=2,keycode=30,label=a",
    "dtoverlay=gpio-key,gpio=3,keycode=31,label=s",
    "dtoverlay=gpio-key,gpio=4,keycode=32,label=d",
    "dtoverlay=gpio-key,gpio=17,keycode=16,label=q",
    "dtoverlay=gpio-key,gpio=18,keycode=18,label=e",
]
OLD_AUTOSTART = "[Desktop Entry]\nExec=python3 timelapse.py\n"
TRIXIE = (
    'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nVERSION_ID="13"\n'
    "VERSION_CODENAME=trixie\nID=debian\n"
)
BOOKWORM = (
    'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nVERSION_ID="12"\n'
    "VERSION_CODENAME=bookworm\nID=debian\n"
)
UNITS = [
    "zeitmaschine.target",
    "zeitmaschine-player.service",
    "zeitmaschine-recorder.service",
    "zeitmaschine-watcher.service",
    "zeitmaschine-web.service",
    "zeitmaschine-desktop.service",
    "zeitmaschine-festival.service",
    "zeitmaschine-wlan@.service",
    "zeitmaschine-wlan-boot.service",
    "zeitmaschine-update.service",
]
WEB = "zeitmaschine-web.service"
SERVICES = ["zeitmaschine-player.service", "zeitmaschine-recorder.service", WEB]
HEALTH_URL = "http://127.0.0.1/api/health"
UPDATE_STATUS = "update-status.json"
BOOT_ID = "6f1c2d3e-4a5b-4c6d-8e7f-9a0b1c2d3e4f"
# What the fake kernel hands out as a new UUID.
JOIN_UUID = "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f"
UUID = network.HOTSPOT_UUID
# Twelve of 32 characters, no l, o, 0 or 1, in groups of four.
PASSWORD = re.compile("[a-km-np-z2-9]{4}-[a-km-np-z2-9]{4}-[a-km-np-z2-9]{4}")
FESTIVAL_RUNNING = [
    "multi-user.target",
    "NetworkManager.service",
    "zeitmaschine.target",
    "zeitmaschine-player.service",
    "zeitmaschine-recorder.service",
    WEB,
]


@dataclass(frozen=True)
class Run:
    """One zm run: exit code, output and the fake commands it called."""

    code: int
    out: str
    err: str
    calls: list[list[str]]


class Pi:  # pylint: disable=too-many-instance-attributes
    """A Trixie Pi in top: fake root, home, checkout and PATH."""

    def __init__(self, top):
        self.root = top / "root"
        self.home = top / "home" / USER
        self.repo = top / "repo"
        self.config_txt = self.root / "boot/firmware/config.txt"
        self.autostart = self.root / "etc/xdg/autostart/timelapse.desktop"
        self.data_dir = self.home / "zeitmaschine-data"
        self.venvs = self.home / ".local/share/zeitmaschine/venvs"
        self.previous = self.repo / ".git/zm-previous-head"
        self.helper = self.root / "usr/local/sbin/zeitmaschine-wlan"
        self.password = self.root / "etc/zeitmaschine/wlan-password"
        self.fallback = self.root / "run/zeitmaschine/wlan-auto"
        self.profile = (
            self.root / "etc/NetworkManager/system-connections"
            "/zeitmaschine-hotspot.nmconnection"
        )
        self.journal = top / "journal.log"
        self._log = top / "calls.log"
        self._state = top / "state.json"
        self._bin = top / "bin"
        lock = (PROJECT / "requirements.lock").read_text(encoding="utf-8")
        self.state = {
            "uid": "1000",
            "user": USER,
            "home": str(self.home),
            "groups": [USER, "sudo"],
            "arch": "aarch64",
            "dpkg_arch": "arm64",
            "python": "3.13.5",
            "timezone": "Europe/Berlin",
            "packages": ["git"],
            "failing": [],
            "pip_fails": "",
            "broken": [],
            "enabled": [],
            "active": [
                "multi-user.target",
                "graphical.target",
                "NetworkManager.service",
            ],
            "default": "graphical.target",
            "player": "beats",
            "web": "answers",
            "first_frame_sleeps": 0,
            "player_commit": None,
            "life": None,
            "nrestarts": 0,
            "heartbeat": str(self.data_dir / "player-heartbeat.json"),
            "head": OLD_HEAD,
            "upstream": OLD_HEAD,
            "fetched": OLD_HEAD,
            "main_exists": True,
            "lost": "",
            "reports": [],
            "tips": {},
            "kills": "",
            "locked": False,
            "tracking": "origin/main",
            "locks": {OLD_HEAD: lock, NEW_HEAD: lock + "# newer\n"},
            "changed": [],
            "dirty": False,
            "branch": "main",
            "origin": ORIGIN,
            "nm_running": True,
            "nm_profile": None,
            "wlan": "client",
            "in_range": [],
            "radio": "enabled",
            "nm_timeout": None,
            "up_kills_caller": False,
            "load_refusals": [],
            "join_profiles": {},
            "join_outcome": "joins",
            "joined": "",
            "start_fails": [],
            "without_web": [],
        }
        self.env = {
            "PATH": f"{self._bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "USER": USER,
            "LANG": "C",
            "ZM_ROOT": str(self.root),
            "ZM_FAKE_LOG": str(self._log),
            "ZM_FAKE_STATE": str(self._state),
        }

    def create(self):
        """The files of a fresh Pi with the old installation's leftovers."""
        for path, text in [
            (self.root / "etc/os-release", TRIXIE),
            (self.config_txt, OLD_CONFIG),
            (self.root / "proc/meminfo", "MemTotal: 3884136 kB\n"),
            (self.root / "proc/uptime", "100.00 350.00\n"),
            (self.root / "proc/sys/kernel/random/boot_id", BOOT_ID + "\n"),
            (self.root / "proc/sys/kernel/random/uuid", JOIN_UUID + "\n"),
            (self.autostart, OLD_AUTOSTART),
        ]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.home.mkdir(parents=True)
        (self.repo / ".git").mkdir(parents=True)
        shutil.copy2(PROJECT / "zm", self.repo / "zm")
        shutil.copytree(PROJECT / "deploy", self.repo / "deploy")
        shutil.copy2(PROJECT / "requirements.lock", self.repo)
        self._log.touch()
        self.journal.touch()
        zm_fakes.install(self._bin)
        return self

    def zm(self, *args, env=None):
        """Run zm with the state as it is now."""
        return self.run(self.repo / "zm", *args, env=env)

    def run(self, program, *args, env=None):
        """Run program on this Pi with the state as it is now."""
        self._state.write_text(json.dumps(self.state), encoding="utf-8")
        start = len(self._log.read_text(encoding="utf-8").splitlines())
        result = subprocess.run(
            [str(program), *args],
            env=self.env | (env or {}),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.state = json.loads(self._state.read_text(encoding="utf-8"))
        lines = self._log.read_text(encoding="utf-8").splitlines()[start:]
        return Run(
            result.returncode,
            result.stdout,
            result.stderr,
            [line.split(zm_fakes.SEPARATOR) for line in lines],
        )

    def current_venv(self):
        """Where venvs/current points."""
        return (self.venvs / "current").readlink()

    def files(self):
        """Every file under the fake root, home and checkout, with content."""
        return {
            path: path.read_bytes() if path.is_file() else None
            for top in (self.root, self.home, self.repo)
            for path in sorted(top.rglob("*"))
        }


@pytest.fixture(name="new_pi")
def fixture_new_pi(tmp_path):
    """A fresh Pi."""
    return Pi(tmp_path).create()


@pytest.fixture(name="installed", scope="module")
def fixture_installed(tmp_path_factory):
    """A Pi after zm install, kept as a copy, and its state."""
    top = tmp_path_factory.mktemp("installed")
    pi = Pi(top / "pi").create()
    assert pi.zm("install").code == 0
    shutil.copytree(top / "pi", top / "copy", symlinks=True)
    return top, pi.state


@pytest.fixture(name="pi")
def fixture_pi(installed):
    """A Pi after zm install, the player running in festival mode.

    Restored from the copy to the same path: the files name their paths.
    """
    top, state = installed
    shutil.rmtree(top / "pi")
    shutil.copytree(top / "copy", top / "pi", symlinks=True)
    pi = Pi(top / "pi")
    pi.state = copy.deepcopy(state) | {"active": list(FESTIVAL_RUNNING)}
    return pi


# pylint: disable-next=too-many-return-statements
def changes_something(call):
    """A call that changes the system, as opposed to only asking it."""
    name, *args = call
    if name == "mv":  # the update's state for the screen only tells
        return not any(UPDATE_STATUS in arg for arg in args)
    if name in ("sudo", "apt-get", "usermod", "chgrp"):
        return True
    if name == "nmcli":
        return any(verb in args for verb in ("load", "up", "down"))
    if name == "systemctl":
        return args[0] not in ("is-enabled", "is-active", "get-default", "show")
    if name == "git":
        return zm_fakes.git_verb(args)[0] in ("pull", "reset", "checkout")
    if name == "python3":
        return "venv" in args
    if name == "venv-python":
        python_cli = args[:2] == ["-m", "zeitmaschine"]
        return "install" in args or python_cli and "--dry-run" not in args
    return False


def changes_nothing_twice(pi, call):
    """python -m zeitmaschine migrate and zeitmaschine-wlan setup, which
    change nothing when run again."""
    return call[:4] == ["venv-python", "-m", "zeitmaschine", "migrate"] or (
        call == ["sudo", str(pi.helper), "setup"]
    )


def first(calls, *prefix):
    """Index of the first call starting with prefix."""
    return next(
        i for i, call in enumerate(calls) if call[: len(prefix)] == [*prefix]
    )


def block_of(lines):
    """The lines between zm's markers."""
    return lines[lines.index(BLOCK_BEGIN) + 1 : lines.index(BLOCK_END)]


def test_install_checks_first_then_runs_its_steps_in_order(new_pi):
    run = new_pi.zm("install")

    assert run.code == 0, run.err
    calls = run.calls
    steps = [
        first(calls, "uname"),
        first(calls, "python3", "--version"),
        first(calls, "apt-get", "install"),
        first(calls, "python3", "-m", "venv", "--system-site-packages"),
        first(calls, "venv-python", "-m", "pip", "install", "--require-hashes"),
        first(calls, "venv-python", "-m", "pip", "install", "--no-deps"),
        first(calls, "usermod", "-aG", "video,render,input", USER),
        first(calls, "sudo", "cp", "-p", str(new_pi.config_txt)),
        first(calls, "sudo", "mv", f"{new_pi.config_txt}.zm-new"),
        # The boot partition is vfat: on the card before a power cut.
        first(calls, "sudo", "sync", "-f", str(new_pi.config_txt)),
        first(calls, "sudo", "mv", str(new_pi.autostart)),
        first(calls, "venv-python", "-m", "zeitmaschine", "migrate"),
        first(calls, "sudo", str(new_pi.helper), "setup"),
        first(calls, "sudo", "systemctl", "daemon-reload"),
        first(calls, "systemctl", "enable"),
        first(calls, "systemctl", "enable", WEB),
        first(calls, "systemctl", "set-default", "zeitmaschine.target"),
    ]
    assert steps == sorted(steps)
    assert not any(changes_something(call) for call in calls[: steps[1]])


@pytest.mark.parametrize(
    "change, found",
    [
        pytest.param({"arch": "armv7l"}, "armv7l kernel", id="32-bit-kernel"),
        pytest.param(
            {"dpkg_arch": "armhf"}, "armhf packages", id="32-bit-on-64-bit"
        ),
        pytest.param({"python": "3.11.2"}, "Python 3.11.2", id="python-3.11"),
        pytest.param(
            {"os": BOOKWORM}, "Debian GNU/Linux 12 (bookworm)", id="bookworm"
        ),
    ],
)
def test_preflight_refuses_another_system_in_one_line_changing_nothing(
    new_pi, change, found
):
    if "os" in change:
        (new_pi.root / "etc/os-release").write_text(change.pop("os"))
    new_pi.state |= change
    before = new_pi.files()

    run = new_pi.zm("install")

    assert run.code != 0
    assert len(run.err.splitlines()) == 1
    assert found in run.err
    assert "fresh Raspberry Pi OS 64-bit Trixie" in run.err
    assert "Bookworm's Python 3.11" in run.err
    assert new_pi.files() == before
    assert not any(changes_something(call) for call in run.calls)


@pytest.mark.parametrize(
    "change, config_toml, warning",
    [
        pytest.param(
            {"timezone": "Etc/UTC"},
            None,
            "the time zone is Etc/UTC, not Europe/Berlin",
            id="time-zone",
        ),
        pytest.param(
            {},
            "[loader]\ncache_mb = 2_048  # a lot\n",
            "cache_mb = 2048 is more than a quarter of the RAM (3793 MB)",
            id="cache-over-a-quarter-of-the-ram",
        ),
    ],
)
def test_preflight_warns_but_installs(new_pi, change, config_toml, warning):
    new_pi.state |= change
    if config_toml is not None:
        new_pi.data_dir.mkdir()
        (new_pi.data_dir / "config.toml").write_text(config_toml)

    run = new_pi.zm("install")

    assert run.code == 0, run.err
    assert warning in run.err


def test_e7_config_txt_block_has_only_the_five_buttons(pi):
    lines = pi.config_txt.read_text().splitlines()

    gpio_lines = [line for line in block_of(lines) if "gpio-key" in line]
    assert gpio_lines == FIVE_BUTTONS


def test_l9_the_battery_clock_is_set_up_for_the_user(pi):
    """Its overlay, on the pins the web guide shows (board.ts), and its
    device for the web service, which runs as the user."""
    block = block_of(pi.config_txt.read_text().splitlines())
    rule = pi.root / "etc/udev/rules.d/60-zeitmaschine.rules"

    assert block.count(RTC_LINE) == 1
    assert (
        f'SUBSYSTEM=="rtc", KERNEL=="rtc0", OWNER="{USER}"'
        in rule.read_text().splitlines()
    )


def test_guide_fallback_pins_are_the_block_zm_writes(pi):
    """web/buttons.py DEFAULTS (step 5.7c) equal deploy/config-txt.block as
    zm renders it, with NEXT_GPIO=18: the guide's fallback is the wiring."""
    block = "\n".join(block_of(pi.config_txt.read_text().splitlines()))

    assert "gpio=18,keycode=18" in block
    assert block.count("dtoverlay=gpio-key,") == len(DEFAULTS)
    assert parse_gpio_keys(block) == {
        button: default.gpio for button, default in DEFAULTS.items()
    }


def test_config_txt_old_gpio_key_lines_are_disabled_after_a_backup(pi):
    lines = pi.config_txt.read_text().splitlines()
    outside = lines[: lines.index(BLOCK_BEGIN)]
    assert outside == OTHER_LINES + [DISABLED + line for line in OLD_LINES]
    backups = list(pi.config_txt.parent.glob("config.txt.zm-backup-*"))
    assert [backup.read_text() for backup in backups] == [OLD_CONFIG]


@pytest.mark.parametrize(
    "markers",
    [
        pytest.param([BLOCK_END, BLOCK_BEGIN], id="end-before-begin"),
        pytest.param([BLOCK_BEGIN], id="begin-only"),
        pytest.param([BLOCK_END], id="end-only"),
        pytest.param([BLOCK_BEGIN, BLOCK_BEGIN, BLOCK_END], id="nested"),
        pytest.param([BLOCK_BEGIN, BLOCK_END] * 2, id="two-blocks"),
    ],
)
def test_install_refuses_a_broken_block_in_one_line_changing_nothing(
    new_pi, markers
):
    lines = [line for marker in markers for line in (marker, "keep")]
    new_pi.config_txt.write_text(OLD_CONFIG + "\n".join(lines) + "\n")
    before = new_pi.files()

    run = new_pi.zm("install")

    assert run.code != 0
    assert run.err.splitlines() == [run.err.strip()]
    assert "broken zeitmaschine block" in run.err
    assert new_pi.files() == before
    assert not any(changes_something(call) for call in run.calls)


def test_install_again_changes_nothing(new_pi):
    assert new_pi.zm("install").code == 0
    before = new_pi.files()

    run = new_pi.zm("install")

    assert run.code == 0, run.err
    assert new_pi.files() == before
    changing = [c for c in run.calls if changes_something(c)]
    assert [c for c in changing if not changes_nothing_twice(new_pi, c)] == []


def test_install_enables_the_web_unit_once(new_pi):
    first_run = new_pi.zm("install")

    run = new_pi.zm("install")

    assert first_run.code == run.code == 0, run.err
    enable = ["sudo", "systemctl", "enable", WEB]
    assert first_run.calls.count(enable) == 1
    assert enable not in run.calls
    assert WEB in new_pi.state["enabled"]


def test_install_syncs_what_it_wrote_before_the_reboot(new_pi):
    """An undervolted Pi 3 cut off right after zm install kept the new
    unit and helper as empty files; a second run writes nothing, so it
    does not sync."""
    first_run = new_pi.zm("install")

    run = new_pi.zm("install")

    assert first_run.code == run.code == 0, run.err
    sync = ["sudo", "sync"]
    assert first_run.calls.index(sync) < first(
        first_run.calls, "sudo", "systemctl", "daemon-reload"
    )
    assert sync not in run.calls


def test_install_installs_and_enables_avahi_for_the_local_name(new_pi):
    run = new_pi.zm("install")

    assert run.code == 0, run.err
    install = run.calls[first(run.calls, "apt-get", "install")]
    assert "avahi-daemon" in install
    assert "avahi-daemon.service" in new_pi.state["enabled"]


def test_install_leaves_an_enabled_avahi_alone(new_pi):
    new_pi.state["packages"].append("avahi-daemon")
    new_pi.state["enabled"].append("avahi-daemon.service")

    run = new_pi.zm("install")

    assert run.code == 0, run.err
    apt = [call for call in run.calls if call[0] == "apt-get"]
    assert not any("avahi-daemon" in call for call in apt)
    enable = ["sudo", "systemctl", "enable", "avahi-daemon.service"]
    assert enable not in run.calls


def test_install_leaves_a_masked_avahi_and_still_sets_the_boot_target(new_pi):
    """enable fails on a masked unit; the install goes on without it."""
    new_pi.state["masked"] = ["avahi-daemon.service"]

    run = new_pi.zm("install")

    assert run.code == 0, run.err
    assert "avahi-daemon.service is masked; left as it is" in run.err
    enable = ["sudo", "systemctl", "enable", "avahi-daemon.service"]
    assert enable not in run.calls
    assert new_pi.state["default"] == "zeitmaschine.target"


def unit_lines(pi, name):
    """The installed unit's lines without comments and blank lines."""
    text = (pi.root / "etc/systemd/system" / name).read_text()
    return [
        line for line in text.splitlines() if line and not line.startswith("#")
    ]


def test_web_unit_runs_as_the_user_on_port_80_with_low_priority(pi):
    """Decision 3: port 80 by capability, never root, and the clock the
    phone sets (L9); P1, P5: it yields to the player and the recorder; it
    runs in both modes."""
    venv = pi.venvs / "current"

    assert unit_lines(pi, WEB) == [
        "[Unit]",
        "Description=Zeitmaschine web interface",
        "StartLimitIntervalSec=0",
        "[Service]",
        f"User={USER}",
        "SupplementaryGroups=video",
        f"WorkingDirectory={pi.home}",
        "AmbientCapabilities=CAP_NET_BIND_SERVICE CAP_SYS_TIME",
        f"ExecStart={venv}/bin/python -m zeitmaschine web"
        f" --data-dir {pi.data_dir}",
        # Only the user's: the request to join a WLAN (E8).
        "RuntimeDirectory=zeitmaschine-web",
        "RuntimeDirectoryMode=0700",
        "Restart=always",
        "RestartSec=2",
        "RestartSteps=5",
        "RestartMaxDelaySec=30",
        # Code from before the web service: its usage error, for good.
        "RestartPreventExitStatus=2",
        "Nice=10",
        "CPUWeight=20",
        "IOWeight=20",
        "MemoryMax=200M",
        "[Install]",
        "WantedBy=multi-user.target",
    ]


def test_web_unit_is_wanted_in_both_modes_as_the_recorder(pi):
    """Festival mode requires multi-user.target, the desktop pulls it in."""
    target = unit_lines(pi, "zeitmaschine.target")
    recorder = unit_lines(pi, "zeitmaschine-recorder.service")

    assert "Requires=multi-user.target" in target
    assert recorder[-1] == unit_lines(pi, WEB)[-1]


@pytest.mark.parametrize(
    "env, state",
    [
        pytest.param({}, {}, id="as-the-user"),
        pytest.param(
            {"SUDO_USER": USER, "USER": "root", "HOME": "/root"},
            {"uid": "0"},
            id="under-sudo",
        ),
    ],
)
def test_units_are_rendered_for_the_invoking_user_never_pi(new_pi, env, state):
    new_pi.state |= state

    assert new_pi.zm("install", env=env).code == 0

    unit_dir = new_pi.root / "etc/systemd/system"
    texts = {name: (unit_dir / name).read_text() for name in UNITS}
    for name in ("player", "recorder", "watcher"):
        text = texts[f"zeitmaschine-{name}.service"]
        assert f"User={USER}\n" in text
        venv = new_pi.venvs / "current"
        assert f"{venv}/bin/python -m zeitmaschine" in text
        assert f"--data-dir {new_pi.data_dir}\n" in text
    rule = new_pi.root / "etc/polkit-1/rules.d/50-zeitmaschine.rules"
    entry = new_pi.home / "Desktop/zeitmaschine-starten.desktop"
    texts |= {"rule": rule.read_text(), "entry": entry.read_text()}
    assert f'subject.user !== "{USER}"' in texts["rule"]
    for text in texts.values():
        assert not re.search("@[A-Z_]+@", text)
        assert "/home/new_pi" not in text
        assert "User=new_pi" not in text


def test_old_autostart_is_renamed_and_zm_mode_desktop_keeps_it_so(pi):
    assert pi.zm("mode", "desktop").code == 0

    assert not pi.autostart.exists()
    disabled = pi.autostart.with_name("timelapse.desktop.disabled-by-zm")
    assert disabled.read_text() == OLD_AUTOSTART


def venvs(pi):
    """The venv directories, without the current link."""
    return sorted(path for path in pi.venvs.iterdir() if not path.is_symlink())


def fetch(pi):
    """The call by which zm update fetches origin's main."""
    return [
        "git",
        "-C",
        str(pi.repo),
        "-c",
        "http.lowSpeedLimit=1000",
        "-c",
        "http.lowSpeedTime=30",
        "fetch",
        "--quiet",
        "origin",
        "+refs/heads/main:refs/remotes/origin/main",
    ]


def checkout(pi):
    """The call by which zm update moves the checkout to origin's main."""
    return [
        "git",
        "-C",
        str(pi.repo),
        "checkout",
        "--quiet",
        "-B",
        "main",
        "refs/remotes/origin/main",
    ]


def test_update_builds_then_stops_switches_migrates_starts_and_checks(pi):
    pi.state["upstream"] = NEW_HEAD
    before = pi.current_venv()

    run = pi.zm("update")

    assert run.code == 0, run.err
    calls = run.calls
    # The new venv while the old code runs; the checkout only while the
    # services are stopped.
    steps = [
        calls.index(fetch(pi)),
        first(calls, "venv-python", "-m", "pip", "install", "--require-hashes"),
        first(calls, "systemctl", "stop", *SERVICES),
        calls.index(checkout(pi)),
        first(calls, "mv", "-T"),
        first(calls, "venv-python", "-m", "zeitmaschine", "migrate"),
        first(calls, "systemctl", "start", "zeitmaschine-recorder.service"),
        first(calls, "systemctl", "start", "zeitmaschine-player.service"),
    ]
    assert steps == sorted(steps)
    assert pi.state["head"] == NEW_HEAD
    assert pi.current_venv() != before
    assert pi.previous.read_text() == (f"{OLD_HEAD} {NEW_HEAD} {before} main\n")


STOP, START = ["systemctl", "stop"], ["systemctl", "start"]


def reports(pi):
    """The update states zm wrote for the screen, without the uptime."""
    return [
        {k: v for k, v in r.items() if k != "uptime"}
        for r in pi.state["reports"]
    ]


def change_deploy(pi, name):
    """deploy/NAME (or zm) in the checkout as a newer commit has it."""
    path = pi.repo / name if name == "zm" else pi.repo / "deploy" / name
    with path.open("a", encoding="utf-8") as file:
        file.write("# changed by a newer commit\n")


def health_checks(calls):
    """The web health checks zm ran: python3 -I -c SCRIPT URL TIMEOUT_S."""
    return [call[4:] for call in calls if call[:3] == ["python3", "-I", "-c"]]


def test_update_restarts_the_web_service_and_checks_it_after_the_player(pi):
    pi.state["upstream"] = NEW_HEAD

    run = pi.zm("update")

    assert run.code == 0, run.err
    assert "the player and the web service run" in run.out
    calls = run.calls
    steps = [
        first(calls, "systemctl", "stop", *SERVICES),
        first(calls, "systemctl", "start", "zeitmaschine-recorder.service"),
        first(calls, "systemctl", "start", "zeitmaschine-player.service"),
        # Last: a web that fails to start must not cost the player (P1).
        first(calls, "systemctl", "start", WEB),
        # The player's check, unchanged: its heartbeat beat on.
        first(calls, "systemctl", "show", "-p", "NRestarts"),
        first(calls, "python3", "-I", "-c"),
    ]
    assert steps == sorted(steps)
    assert health_checks(calls) == [[HEALTH_URL, "2"]]
    assert WEB in pi.state["active"]


@pytest.mark.parametrize(
    "web, answer",
    [
        pytest.param(
            "silent",
            f"GET {HEALTH_URL}: URLError: <urlopen error [Errno 2]",
            id="no-answer",
        ),
        pytest.param(
            "not-ok",
            f'GET {HEALTH_URL}: the answer has no "ok": true after 30 s',
            id="answer-not-ok",
        ),
    ],
)
def test_update_with_a_failed_web_health_check_rolls_back_like_the_player(
    pi, web, answer
):
    pi.state |= {"upstream": NEW_HEAD, "web": web}
    before = pi.current_venv()

    run = pi.zm("update")

    assert run.code != 0
    assert answer in run.err
    assert run.err.splitlines()[-1].endswith(f"Rolled back to {OLD_HEAD}.")
    assert "heartbeat" not in run.err
    assert pi.state["head"] == OLD_HEAD
    assert pi.current_venv() == before
    calls = run.calls
    # Polled as the player's check: at once, then every 2 s for 30 s.
    assert len(health_checks(calls)) == 16
    back = first(calls, "git", "-C", str(pi.repo), "reset", "--keep", OLD_HEAD)
    assert first(calls, "python3", "-I", "-c") < back
    after = calls[back:]
    # Stopped after the last check, before the checkout goes back.
    last_check = max(
        i for i, call in enumerate(calls) if call[:3] == ["python3", "-I", "-c"]
    )
    first(calls[last_check:back], "systemctl", "stop", *SERVICES)
    assert first(after, "systemctl", "start", WEB)
    assert first(after, "systemctl", "start", "zeitmaschine-player.service")
    assert not [call for call in after if "pip" in call]


def test_a_web_that_fails_to_start_still_lets_the_player_start(pi):
    """P1: the web fails during the update and again going back; the
    player starts both times, and both failures are told."""
    pi.state |= {"upstream": NEW_HEAD, "start_fails": [WEB]}

    run = pi.zm("update")

    assert run.code != 0
    assert run.err.splitlines()[-1] == (
        "zm: update failed: a service did not start. Going back to"
        f" {OLD_HEAD} failed too: a service did not start"
    )
    assert pi.state["head"] == OLD_HEAD
    back = first(run.calls, "git", "-C", str(pi.repo), "reset", "--keep")
    player = ["systemctl", "start", "zeitmaschine-player.service"]
    web_start = ["systemctl", "start", WEB]
    for calls in (run.calls[:back], run.calls[back:]):
        assert player in calls
        assert calls.index(player) < calls.index(web_start)
    assert "zeitmaschine-player.service" in pi.state["active"]
    assert health_checks(run.calls) == []


def test_a_recorder_that_fails_to_start_still_lets_player_and_web_start(pi):
    """P1: the recorder fails during the update and again going back; the
    player and the web start both times, and the update rolls back."""
    recorder = "zeitmaschine-recorder.service"
    pi.state |= {"upstream": NEW_HEAD, "start_fails": [recorder]}

    run = pi.zm("update")

    assert run.code != 0
    assert run.err.splitlines()[-1] == (
        "zm: update failed: a service did not start. Going back to"
        f" {OLD_HEAD} failed too: a service did not start"
    )
    assert pi.state["head"] == OLD_HEAD
    back = first(run.calls, "git", "-C", str(pi.repo), "reset", "--keep")
    starts = [
        ["systemctl", "start", unit]
        for unit in (recorder, "zeitmaschine-player.service", WEB)
    ]
    for calls in (run.calls[:back], run.calls[back:]):
        assert [calls.index(start) for start in starts] == sorted(
            calls.index(start) for start in starts
        )
    assert "zeitmaschine-player.service" in pi.state["active"]
    assert WEB in pi.state["active"]
    assert recorder not in pi.state["active"]
    assert health_checks(run.calls) == []


def test_a_failed_player_check_rolls_back_before_the_web_check(pi):
    pi.state |= {"upstream": NEW_HEAD, "player": "silent", "web": "silent"}

    run = pi.zm("update")

    assert run.code != 0
    assert "no heartbeat in" in run.err
    assert health_checks(run.calls) == []
    assert pi.state["head"] == OLD_HEAD


def test_update_on_a_pi_installed_before_the_web_service_leaves_it_out(pi):
    """systemctl would fail on the unit; zm install brings it."""
    (pi.root / "etc/systemd/system" / WEB).unlink()
    pi.state["upstream"] = NEW_HEAD

    run = pi.zm("update")

    assert run.code == 0, run.err
    assert pi.state["head"] == NEW_HEAD
    assert f"no {WEB} yet; ./zm install sets up the web interface" in run.err
    assert not [call for call in run.calls if WEB in call]
    assert health_checks(run.calls) == []


def test_update_with_an_unchanged_lock_keeps_the_venv_and_runs_no_pip(pi):
    pi.state["upstream"] = NEW_HEAD
    pi.state["locks"][NEW_HEAD] = pi.state["locks"][OLD_HEAD]
    before = pi.current_venv()

    run = pi.zm("update")

    assert run.code == 0, run.err
    assert pi.current_venv() == before
    assert not [call for call in run.calls if "pip" in call]


def test_update_keeps_the_venv_before_and_deletes_older_ones(pi):
    newest = "c" * 40
    pi.state["locks"][newest] = pi.state["locks"][NEW_HEAD] + "# newest\n"
    pi.state["upstream"] = NEW_HEAD
    assert pi.zm("update").code == 0
    before = pi.current_venv()
    pi.state["upstream"] = newest

    assert pi.zm("update").code == 0

    assert venvs(pi) == sorted([before, pi.current_venv()])


def test_update_with_a_failed_health_check_rolls_back_without_pip(pi):
    pi.state |= {"upstream": NEW_HEAD, "player": "silent"}
    before = pi.current_venv()

    run = pi.zm("update")

    assert run.code != 0
    assert f"Rolled back to {OLD_HEAD}" in run.err
    assert pi.state["head"] == OLD_HEAD
    assert pi.current_venv() == before
    calls = run.calls
    started = first(calls, "systemctl", "start", "zeitmaschine-player.service")
    back = first(calls, "git", "-C", str(pi.repo), "reset", "--keep", OLD_HEAD)
    after = calls[back:]
    assert started < back
    assert first(after, "systemctl", "start", "zeitmaschine-player.service")
    assert not [call for call in after if "pip" in call]


@pytest.mark.parametrize(
    "change, reason",
    [
        pytest.param(
            {"player_commit": OLD_HEAD},
            f"the heartbeat names commit {OLD_HEAD} (started ",
            id="runs-the-old-commit",
        ),
        pytest.param(
            {"player_commit": "unknown"},
            "the heartbeat names commit unknown (started ",
            id="cannot-read-its-commit",
        ),
        pytest.param({"player": "crashes"}, "did not go on", id="crash-loop"),
        pytest.param(
            {"player": "restarted"},
            "systemd restarted zeitmaschine-player.service during the check",
            id="restarted-between-beats",
        ),
        pytest.param(
            {"player": "early"},
            f"the heartbeat of {NEW_HEAD} says started ",
            id="started-before-the-update",
        ),
    ],
)
def test_update_rolls_back_unless_the_new_player_beats_on(pi, change, reason):
    pi.state |= {"upstream": NEW_HEAD} | change

    run = pi.zm("update")

    assert run.code != 0
    assert reason in run.err
    assert f"Rolled back to {OLD_HEAD}" in run.err
    assert pi.state["head"] == OLD_HEAD


def test_update_takes_a_third_beat_at_the_end_of_the_check(pi):
    # zm polls, then sleeps 2 s and polls 15 times: a first frame at the
    # 13th sleep makes the third beat come at the last poll.
    pi.state |= {"upstream": NEW_HEAD, "first_frame_sleeps": 13}

    run = pi.zm("update")

    assert run.code == 0, run.err
    assert pi.state["head"] == NEW_HEAD


def test_a_pip_failing_half_way_leaves_the_running_venv_and_version(pi):
    pi.state |= {"upstream": NEW_HEAD, "pip_fails": "# newer"}
    before = pi.current_venv()
    kept = venvs(pi)

    run = pi.zm("update")

    assert run.code != 0
    assert "pip could not install" in run.err
    assert run.err.splitlines()[-1].endswith("Nothing was changed.")
    assert pi.state["head"] == OLD_HEAD
    assert pi.current_venv() == before
    assert venvs(pi) == kept
    # The services ran on all along: none is stopped or started again.
    assert not [c for c in run.calls if c[:2] in (STOP, START)]
    report = pi.state["reports"][-1]
    assert (report["state"], report["code"], report["back"]) == (
        "failed",
        "pip",
        "unchanged",
    )


@pytest.mark.parametrize(
    "broken, failed",
    [
        pytest.param(
            ["git reset"], f"git reset --keep {OLD_HEAD} failed", id="reset"
        ),
        pytest.param(
            ["systemctl start"], "a service did not start", id="start"
        ),
    ],
)
def test_a_failing_automatic_rollback_gives_the_reason_and_what_failed(
    pi, broken, failed
):
    pi.state |= {"upstream": NEW_HEAD, "failing": ["migrate"]}
    pi.state["broken"] = broken

    run = pi.zm("update")

    assert run.code != 0
    assert run.err.splitlines()[-1] == (
        f"zm: update failed: migrate failed. Going back to {OLD_HEAD}"
        f" failed too: {failed}"
    )


@pytest.mark.parametrize(
    "change, reason",
    [
        pytest.param({"dirty": True}, "has local changes", id="dirty-tree"),
        pytest.param(
            {"active": ["multi-user.target", "graphical.target"]},
            "the player is not running",
            id="desktop-running",
        ),
        pytest.param(
            {"broken": ["git fetch"]},
            "could not fetch main from origin: error: fetch failed",
            id="no-internet",
        ),
        pytest.param(
            {"lost": "c" * 40},
            "commit ccccccc is on no other branch nor on origin; zm update"
            " would drop it",
            id="would-drop-a-commit",
        ),
    ],
)
def test_update_refuses_in_one_line_and_pulls_nothing(pi, change, reason):
    pi.state |= {"upstream": NEW_HEAD} | change

    run = pi.zm("update")

    assert run.code != 0
    assert run.err.splitlines() == [run.err.strip()]
    assert reason in run.err
    assert pi.state["head"] == OLD_HEAD
    assert not any(changes_something(call) for call in run.calls)
    # The screen is told too (player/service.py, update_line).
    assert pi.state["reports"][-1]["state"] == "refused"
    assert reason in pi.state["reports"][-1]["reason"]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"tracking": None}, id="branch-without-upstream"),
        pytest.param({"tracking": None, "main_exists": False}, id="no-main"),
        pytest.param({"branch": "HEAD", "tracking": None}, id="detached"),
    ],
)
def test_update_follows_origins_main_from_any_branch(pi, change):
    """The Pi's checkout is pushed to from a Mac, on a branch with no
    upstream: zm update fetches main by name and switches to it."""
    pi.state |= {"upstream": NEW_HEAD, "branch": "zm/5-service"} | change

    run = pi.zm("update")

    assert run.code == 0, run.err
    assert run.calls.index(fetch(pi)) < run.calls.index(checkout(pi))
    assert pi.state["head"] == NEW_HEAD
    assert pi.state["branch"] == "main"


def test_update_already_on_origins_main_restarts_nothing(pi):
    run = pi.zm("update")

    assert run.code == 0, run.err
    assert f"already up to date ({OLD_HEAD})" in run.out
    assert not [call for call in run.calls if call[:2] == ["systemctl", "stop"]]
    assert reports(pi)[-1] == {
        "state": "current",
        "commit": "aaaaaaa",
        "install": "no",
        "boot": BOOT_ID,
    }


def test_update_tells_the_screen_each_step_and_the_new_commit(pi):
    pi.state["upstream"] = NEW_HEAD
    change_deploy(pi, "zeitmaschine-player.service")

    assert pi.zm("update").code == 0

    boot = {"boot": BOOT_ID}
    assert reports(pi) == [
        {"state": "running", "step": "fetch"} | boot,
        {"state": "running", "step": "install", "commit": "bbbbbbb"} | boot,
        {"state": "running", "step": "restart", "commit": "bbbbbbb"} | boot,
        {"state": "running", "step": "check", "commit": "bbbbbbb"} | boot,
        {"state": "done", "commit": "bbbbbbb", "install": "yes"} | boot,
    ]
    status = json.loads((pi.data_dir / UPDATE_STATUS).read_text())
    assert status == pi.state["reports"][-1]
    # Seconds since boot, which the health check's sleeps move on.
    uptimes = [float(r["uptime"]) for r in pi.state["reports"]]
    assert uptimes == sorted(uptimes)
    assert uptimes[0] >= 100.0


@pytest.mark.parametrize(
    "change, back",
    [
        pytest.param({"player": "silent"}, "yes", id="rolled-back"),
        pytest.param(
            {"player": "silent", "broken": ["git reset"]},
            "no",
            id="going-back-failed",
        ),
    ],
)
def test_a_failed_update_tells_the_screen_why_and_where_it_went_back(
    pi, change, back
):
    pi.state |= {"upstream": NEW_HEAD} | change

    assert pi.zm("update").code != 0

    report = pi.state["reports"][-1]
    assert report["state"] == "failed"
    assert report["code"] == "player"
    assert report["reason"].startswith("no heartbeat in ")
    assert report["commit"] == "aaaaaaa"
    assert report["back"] == back


def test_an_update_stopped_after_the_checkout_goes_back_before_it_exits(pi):
    """systemd stops the unit (reboot, shutdown) with SIGTERM: zm goes
    back, so the next boot finds the old code on its own venv."""
    pi.state |= {"upstream": NEW_HEAD, "kills": "migrate"}
    before = pi.current_venv()

    run = pi.zm("update")

    assert run.code != 0
    assert "zm update stopped halfway (exit 143)" in run.err
    assert run.err.splitlines()[-1].endswith(f"Rolled back to {OLD_HEAD}.")
    assert pi.state["head"] == OLD_HEAD
    assert pi.current_venv() == before
    assert "zeitmaschine-player.service" in pi.state["active"]
    assert WEB in pi.state["active"]
    report = pi.state["reports"][-1]
    assert (report["state"], report["code"], report["back"]) == (
        "failed",
        "interrupted",
        "yes",
    )


def test_an_update_stopped_while_it_goes_back_still_goes_back(pi):
    """The health check failed and zm goes back; systemd stops the unit
    meanwhile: going back is done again, to the end, and said so."""
    pi.state |= {
        "upstream": NEW_HEAD,
        "player": "early",
        "kill_at": "systemctl stop",
        "kill_nth": 2,  # the first is the update's own
    }
    before = pi.current_venv()

    run = pi.zm("update")

    assert run.code != 0
    assert run.err.splitlines()[-1].endswith(f"Rolled back to {OLD_HEAD}.")
    assert pi.state["head"] == OLD_HEAD
    assert pi.current_venv() == before
    assert "zeitmaschine-player.service" in pi.state["active"]
    report = pi.state["reports"][-1]
    assert (report["state"], report["code"], report["back"]) == (
        "failed",
        "interrupted",
        "yes",
    )


def test_a_second_stop_does_not_cut_going_back_short(pi):
    """systemd sends TERM to the whole unit, a hand presses Ctrl-C twice:
    once zm goes back on a stop, further ones change nothing."""
    pi.state |= {
        "upstream": NEW_HEAD,
        "player": "early",
        "kill_at": "systemctl stop",
        "kill_nth": [2, 3],  # going back, then going back once more
    }
    before = pi.current_venv()

    run = pi.zm("update")

    assert pi.state["kill_seen"] == 3
    assert run.err.splitlines()[-1].endswith(f"Rolled back to {OLD_HEAD}.")
    assert pi.state["head"] == OLD_HEAD
    assert pi.current_venv() == before
    assert "zeitmaschine-player.service" in pi.state["active"]
    assert pi.state["reports"][-1]["back"] == "yes"


def test_an_update_stopped_once_it_is_done_stays_done(pi):
    """zm stopped after the done state: the new version runs and stays."""
    status = pi.data_dir / UPDATE_STATUS
    pi.state |= {
        "upstream": NEW_HEAD,
        # fetch, install, restart, check, done
        "kill_at": f"mv {status}.zm-new {status}",
        "kill_nth": 5,
    }

    run = pi.zm("update")

    assert pi.state["kill_seen"] == 5
    assert "Rolled back" not in run.err
    assert pi.state["head"] == NEW_HEAD
    assert pi.state["reports"][-1]["state"] == "done"


def test_an_update_that_stops_on_an_error_still_tells_the_screen(pi):
    """A command failing under set -e ends zm wherever it is."""
    pi.state["upstream"] = NEW_HEAD
    pi.previous.mkdir()  # write_file cannot rename onto it

    run = pi.zm("update")

    assert run.code != 0
    assert pi.state["head"] == OLD_HEAD
    assert not [c for c in run.calls if c[:2] in (STOP, START)]
    report = pi.state["reports"][-1]
    assert (report["state"], report["code"], report["back"]) == (
        "failed",
        "interrupted",
        "unchanged",
    )


@pytest.mark.parametrize("command", ["update", "rollback"])
def test_one_update_or_rollback_at_a_time(pi, command):
    pi.state["upstream"] = NEW_HEAD
    pi.previous.write_text(f"{NEW_HEAD} {OLD_HEAD} {pi.current_venv()} main\n")
    pi.state["locked"] = True  # the update unit runs

    run = pi.zm(command)

    assert run.code != 0
    assert "another zm update or rollback is running" in run.err
    assert pi.state["head"] == OLD_HEAD
    # The screen goes on showing the update that runs.
    assert pi.state["reports"] == []
    assert not any(changes_something(call) for call in run.calls)


def test_update_refuses_a_main_without_requirements_lock(pi):
    pi.state["upstream"] = "d" * 40

    run = pi.zm("update")

    assert run.code != 0
    assert "has no requirements.lock" in run.err
    assert pi.state["head"] == OLD_HEAD
    assert pi.state["reports"][-1]["code"] == "lock"
    assert not any(changes_something(call) for call in run.calls)


@pytest.mark.parametrize(
    "player, command",
    [
        pytest.param("beats", "rollback", id="zm-rollback"),
        pytest.param("silent", None, id="automatic-rollback"),
    ],
)
def test_going_back_returns_to_the_branch_the_update_came_from(
    pi, player, command
):
    pi.state |= {"upstream": NEW_HEAD, "branch": "zm/5-service"}
    pi.state["player"] = player
    pi.zm("update")
    if command:
        assert pi.state["branch"] == "main"
        assert pi.zm(command).code == 0

    assert pi.state["branch"] == "zm/5-service"
    assert pi.state["head"] == OLD_HEAD
    assert pi.previous.read_text().split()[-1] == "zm/5-service"


def test_going_back_from_a_detached_head_detaches_again(pi):
    pi.state |= {"upstream": NEW_HEAD, "branch": "HEAD", "player": "silent"}

    assert pi.zm("update").code != 0

    assert (pi.state["branch"], pi.state["head"]) == ("HEAD", OLD_HEAD)


def test_rollback_returns_to_the_commit_and_venv_before_without_pip(pi):
    pi.state["upstream"] = NEW_HEAD
    before = pi.current_venv()
    assert pi.zm("update").code == 0

    run = pi.zm("rollback")

    assert run.code == 0, run.err
    assert pi.state["head"] == OLD_HEAD
    assert pi.current_venv() == before
    assert not [call for call in run.calls if "pip" in call]
    # Stopped first: the checkout and the venv go back back to back.
    steps = [
        first(run.calls, "systemctl", "stop", *SERVICES),
        first(run.calls, "git", "-C", str(pi.repo), "reset", "--keep"),
        first(run.calls, "mv", "-T"),
        first(run.calls, "systemctl", "start"),
        first(run.calls, "systemctl", "start", WEB),
    ]
    assert steps == sorted(steps)
    assert WEB in pi.state["active"]


def test_rollback_in_desktop_mode_starts_the_web_but_not_the_player(pi):
    """The web runs in both modes (E7): the phone stays the remote."""
    pi.state["upstream"] = NEW_HEAD
    assert pi.zm("update").code == 0
    pi.state["active"] = [
        "multi-user.target",
        "graphical.target",
        "NetworkManager.service",
        "zeitmaschine-recorder.service",
        WEB,
    ]

    run = pi.zm("rollback")

    assert run.code == 0, run.err
    assert ["systemctl", "start", WEB] in run.calls
    assert ["systemctl", "start", "zeitmaschine-player.service"] not in (
        run.calls
    )
    assert WEB in pi.state["active"]
    assert "zeitmaschine-player.service" not in pi.state["active"]


def test_rollback_to_a_commit_before_the_web_stops_it_for_good(pi):
    """Its code has no web subcommand: started, the unit would fail."""
    pi.state |= {"upstream": NEW_HEAD, "without_web": [OLD_HEAD]}
    assert pi.zm("update").code == 0

    run = pi.zm("rollback")

    assert run.code == 0, run.err
    assert first(run.calls, "systemctl", "stop", *SERVICES)
    assert ["systemctl", "start", WEB] not in run.calls
    assert ["systemctl", "start", "zeitmaschine-player.service"] in run.calls
    assert WEB not in pi.state["active"]


def test_dry_run_of_a_rollback_to_a_commit_before_the_web_starts_no_web(pi):
    """The dry run leaves the checkout as it is: zm asks the commit."""
    pi.state["without_web"] = [NEW_HEAD]
    # A rollback to NEW_HEAD, as if the update before had reached OLD_HEAD.
    pi.previous.write_text(f"{NEW_HEAD} {OLD_HEAD} {pi.current_venv()}\n")

    run = pi.zm("rollback", "--dry-run")

    assert run.code == 0, run.err
    assert "systemctl stop" in run.out
    assert not [
        line
        for line in run.out.splitlines()
        if "systemctl start" in line and WEB in line
    ]
    assert "systemctl start zeitmaschine-recorder.service" in run.out


def test_rollback_leaves_config_txt_as_install_wrote_it(pi):
    installed = pi.config_txt.read_bytes()
    pi.state["upstream"] = NEW_HEAD
    assert pi.zm("update").code == 0

    assert pi.zm("rollback").code == 0

    assert pi.config_txt.read_bytes() == installed


@pytest.mark.parametrize(
    "previous, head, reason",
    [
        pytest.param(
            f"{OLD_HEAD} {NEW_HEAD} VENV",
            "c" * 40,
            "would drop the commits since",
            id="head-moved-since-the-update",
        ),
        # An update OLD -> NEW that went back by itself, or a rollback.
        pytest.param(
            f"{OLD_HEAD} {NEW_HEAD} VENV",
            OLD_HEAD,
            f"already back at {OLD_HEAD}, the commit before the last zm"
            " update; nothing to roll back",
            id="already-back",
        ),
        pytest.param(
            OLD_HEAD,
            NEW_HEAD,
            "no rollback recorded by this zm version; run ./zm update first",
            id="written-by-an-older-zm",
        ),
    ],
)
def test_rollback_refuses_in_one_line_changing_nothing(
    pi, previous, head, reason
):
    venv = pi.current_venv()
    pi.previous.write_text(previous.replace("VENV", str(venv)) + "\n")
    pi.state["head"] = head

    run = pi.zm("rollback")

    assert run.code != 0
    assert run.err.splitlines() == [run.err.strip()]
    assert reason in run.err
    assert pi.state["head"] == head
    assert pi.current_venv() == venv
    assert not any(changes_something(call) for call in run.calls)


@pytest.mark.parametrize(
    "command, changed, note",
    [
        pytest.param("update", None, None, id="code"),
        pytest.param(
            "update",
            "zeitmaschine-player.service",
            "run ./zm install again\n",
            id="unit",
        ),
        pytest.param(
            "update",
            "config-txt.block",
            "run ./zm install again, then sudo reboot",
            id="config-txt-block",
        ),
        pytest.param("update", "zm", "run ./zm install again\n", id="zm"),
        pytest.param(
            "rollback",
            "zeitmaschine-player.service",
            "run ./zm install again\n",
            id="rollback",
        ),
    ],
)
def test_a_changed_deploy_folder_or_zm_asks_for_zm_install(
    pi, command, changed, note
):
    pi.state["upstream"] = NEW_HEAD
    if command == "rollback":
        assert pi.zm("update").code == 0
    if changed is not None:
        change_deploy(pi, changed)

    run = pi.zm(command)

    assert run.code == 0, run.err
    if note is None:
        assert "zm install" not in run.out
    else:
        assert note in run.out


def test_the_zm_install_hint_stays_until_zm_install_ran(pi):
    """It compares with what is installed, not one commit with the next."""
    newest = "c" * 40
    pi.state["locks"][newest] = pi.state["locks"][NEW_HEAD]
    pi.state["upstream"] = NEW_HEAD
    change_deploy(pi, "zeitmaschine-player.service")
    assert pi.zm("update").code == 0
    pi.state["upstream"] = newest

    run = pi.zm("update")
    current = pi.zm("update")

    assert "run ./zm install again" in run.out
    assert pi.state["reports"][-1]["install"] == "yes"
    assert current.out.startswith("zm: already up to date")
    assert pi.state["reports"][-1]["install"] == "yes"
    assert pi.zm("install").code == 0
    assert pi.zm("update").code == 0
    assert pi.state["reports"][-1]["install"] == "no"


def test_the_install_hint_reads_a_rules_folder_the_user_may_not_search(pi):
    """polkit's rules.d is often mode 700: the user cannot even see
    whether the rule is there, so zm reads it as root."""
    pi.state["upstream"] = OLD_HEAD  # already current: only the check
    rules = pi.root / "etc/polkit-1/rules.d"
    rules.chmod(0o000)
    try:
        run = pi.zm("update")
    finally:
        rules.chmod(0o755)

    assert ["sudo", "cat", "--", str(rules / "50-zeitmaschine.rules")] in (
        run.calls
    )
    sudo_cats = [call for call in run.calls if call[:2] == ["sudo", "cat"]]
    assert len(sudo_cats) == 1  # not for every file


@pytest.mark.parametrize(
    "now, mode, target",
    [
        pytest.param("zeitmaschine.target", "desktop", "graphical.target"),
        pytest.param("graphical.target", "festival", "zeitmaschine.target"),
    ],
)
def test_e7_zm_mode_switches_the_boot_target_and_now(pi, now, mode, target):
    pi.state |= {"default": now, "active": ["multi-user.target", now]}

    run = pi.zm("mode", mode)

    assert run.code == 0, run.err
    assert ["sudo", "systemctl", "set-default", target] in run.calls
    assert ["sudo", "systemctl", "isolate", target] in run.calls
    assert pi.state["default"] == target
    assert target in pi.state["active"]


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("update",), id="update"),
        pytest.param(("rollback",), id="rollback"),
        pytest.param(("status",), id="status"),
        pytest.param(("logs",), id="logs"),
        pytest.param(("mode", "desktop"), id="mode"),
        pytest.param(("wlan", "hotspot"), id="wlan-hotspot"),
        pytest.param(("wlan", "client"), id="wlan-client"),
        pytest.param(("wlan", "new-password"), id="wlan-new-password"),
        pytest.param(("wlan", "status"), id="wlan-status"),
        pytest.param(("bench",), id="bench"),
        pytest.param(("scene", "new", "Live"), id="scene"),
        pytest.param(("migrate",), id="migrate"),
        pytest.param(("import-legacy", "/media/stick"), id="import-legacy"),
    ],
)
def test_dry_run_changes_nothing(pi, args):
    pi.state |= {"upstream": NEW_HEAD, "wlan": "hotspot"}
    # A rollback to NEW_HEAD, as if the update before had reached OLD_HEAD.
    pi.previous.write_text(f"{NEW_HEAD} {OLD_HEAD} {pi.current_venv()}\n")
    before = pi.files()

    run = pi.zm(*args, "--dry-run")

    assert run.code == 0, run.err
    assert pi.files() == before
    assert not any(changes_something(call) for call in run.calls)
    assert pi.state["head"] == OLD_HEAD
    assert pi.state["wlan"] == "hotspot"


def test_dry_run_of_install_lists_the_checks_and_changes_nothing(new_pi):
    before = new_pi.files()

    run = new_pi.zm("install", "--dry-run")

    assert run.code == 0, run.err
    assert "preflight ok: Debian GNU/Linux 13 (trixie)" in run.out
    assert "+ sudo apt-get install -y python3-venv python3-evdev" in run.out
    for line in OLD_LINES:
        assert f"zm: config.txt: disabling {line}" in run.out
    assert new_pi.files() == before
    assert not any(changes_something(call) for call in run.calls)


def test_dry_run_of_update_lists_the_venv_a_changed_lock_needs(pi):
    # As far as fetched: the dry run fetches nothing.
    pi.state |= {"upstream": NEW_HEAD, "fetched": NEW_HEAD}

    run = pi.zm("update", "--dry-run")

    assert run.code == 0, run.err
    assert " -m pip install --require-hashes -r " in run.out
    assert f"+ check: the web service answers GET {HEALTH_URL}" in run.out


def test_status_prints_origin_branch_upstream_and_wlan(pi):

    run = pi.zm("status")

    assert run.code == 0, run.err
    assert f"origin:  {ORIGIN}, branch main, upstream origin/main" in run.out
    assert (
        "wlan:    client now (Atelier, 192.168.1.20), client at boot\n"
        in run.out
    )


def test_status_lists_the_web_service(pi):
    run = pi.zm("status")

    assert run.code == 0, run.err
    assert f"{WEB:<30} yes\n" in run.out


WLAN_PREFLIGHT = [
    pytest.param(
        {"active": ["multi-user.target", "graphical.target"]},
        "NetworkManager is not running",
        id="no-network-manager",
    ),
    pytest.param(
        {"radio": "disabled"},
        "the WLAN is off; the hotspot (E8) needs it. Set the WLAN country"
        " (sudo raspi-config: Localisation Options, WLAN Country), then:"
        " nmcli radio wifi on.",
        id="wlan-off-no-country",
    ),
    pytest.param(
        {"broken": ["nmcli radio"]},
        "could not ask NetworkManager about the WLAN radio",
        id="radio-unknown",
    ),
]


@pytest.mark.parametrize("change, reason", WLAN_PREFLIGHT)
def test_e8_preflight_refuses_without_the_wlan_changing_nothing(
    new_pi, change, reason
):
    new_pi.state |= change
    before = new_pi.files()

    run = new_pi.zm("install")

    assert run.code != 0
    assert run.err.splitlines() == [run.err.strip()]
    assert reason in run.err
    assert new_pi.files() == before
    assert not any(changes_something(call) for call in run.calls)


@pytest.mark.parametrize("variable", ["LANG", "LC_MESSAGES"])
def test_e8_preflight_reads_the_radio_in_a_german_session(new_pi, variable):
    """ssh's SendEnv may bring the Mac's locale; nmcli translates."""
    run = new_pi.zm("install", env={variable: "de_DE.UTF-8"})

    assert run.code == 0, run.err


def test_e8_a_german_session_reads_the_boot_mode(pi):
    """zm install would else turn hotspot at boot into client mode."""
    assert pi.zm("wlan", "hotspot").code == 0
    german = {"LANG": "de_DE.UTF-8"}

    assert pi.zm("install", env=german).code == 0

    assert keyfile(pi.profile)["connection.autoconnect"] == "true"
    assert pi.zm("wlan", "status", env=german).out.endswith(
        ", hotspot at boot\n"
    )


@pytest.mark.parametrize("change, _reason", WLAN_PREFLIGHT)
def test_e8_install_without_systemd_skips_the_wlan_checks(
    new_pi, change, _reason
):
    """A container (tool.sh test-install) has no NetworkManager."""
    new_pi.state |= change | {"nm_running": False}

    run = new_pi.zm("install", "--no-systemd")

    assert run.code == 0, run.err


def keyfile(path):
    """A keyfile's values by section.key."""
    values, section = {}, ""
    for line in path.read_text().splitlines():
        if line.startswith("["):
            section = line.strip("[]")
        elif "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[f"{section}.{key}"] = value
    return values


def mode_of(path):
    """The permission bits of path."""
    return path.stat().st_mode & 0o777


def nm_changes(run):
    """The units started and the nmcli calls that change something."""
    return [
        call
        for call in run.calls
        if call[:3] == ["sudo", "systemctl", "start"]
        or call[0] == "nmcli"
        and changes_something(call)
    ]


def load(pi):
    """nmcli loading the hotspot profile."""
    return ["nmcli", "connection", "load", str(pi.profile)]


def nmcli_hotspot(verb):
    """nmcli switching the hotspot profile up or down."""
    return ["nmcli", "--wait", "15", "connection", verb, "uuid", UUID]


def test_e8_install_sets_up_the_hotspot_off_for_the_player_to_find(pi):
    profile = keyfile(pi.profile)
    psk = profile.pop("wifi-security.psk")
    assert profile == {
        "connection.id": "Zeitmaschine",
        "connection.uuid": network.HOTSPOT_UUID,
        "connection.type": "wifi",
        "connection.interface-name": "wlan0",
        "connection.autoconnect": "false",
        "connection.autoconnect-priority": "100",
        "wifi.mode": "ap",
        "wifi.ssid": "Zeitmaschine",
        "wifi.band": "bg",
        "wifi-security.key-mgmt": "wpa-psk",
        "wifi-security.proto": "rsn;",
        "wifi-security.pairwise": "ccmp;",
        "wifi-security.group": "ccmp;",
        "wifi-security.pmf": "1",
        "ipv4.method": "shared",
        "ipv4.address1": "10.42.0.1/24",
        "ipv6.method": "disabled",
    }
    assert psk == pi.password.read_text().strip()
    assert mode_of(pi.profile) == 0o600
    assert pi.state["nm_profile"] == pi.profile.read_text()
    assert pi.state["wlan"] == "client"
    drop_in = pi.root / "etc/NetworkManager/dnsmasq-shared.d/zeitmaschine.conf"
    # A for every name; AAAA and the rest answered here, not upstream.
    assert drop_in.read_text().splitlines()[-2:] == [
        "address=/#/10.42.0.1",
        "address=/#/",
    ]


def test_e8_install_creates_the_password_once_for_root_and_the_user(
    new_pi,
):
    run = new_pi.zm("install")
    password = new_pi.password.read_text()

    assert new_pi.zm("install").code == 0

    assert PASSWORD.fullmatch(password.strip())
    assert new_pi.password.read_text() == password
    assert mode_of(new_pi.password) == 0o640
    hidden = new_pi.password.with_name(f".{new_pi.password.name}.zm-new")
    assert ["chgrp", USER, str(hidden)] in run.calls


def test_e8_temporary_files_are_hidden_from_network_manager_and_dnsmasq(
    new_pi,
):
    """Both skip hidden files: one a power cut leaves is never read."""
    run = new_pi.zm("install")

    written = [call[-1] for call in run.calls if call[0] == "chgrp"]
    assert len(written) == 3
    assert all(Path(path).name.startswith(".") for path in written)


def test_e8_the_helper_is_executable_before_it_has_its_name(new_pi):
    run = new_pi.zm("install")

    new = f"{new_pi.helper}.zm-new"
    assert first(run.calls, "sudo", "chmod", "755", new) < first(
        run.calls, "sudo", "mv", new, str(new_pi.helper)
    )
    assert mode_of(new_pi.helper) == 0o755


@pytest.mark.parametrize(
    "args, mode",
    [
        pytest.param([], 0o755, id="install"),
        pytest.param(["--dry-run"], 0o644, id="dry-run"),
    ],
)
def test_e8_install_again_makes_the_helper_executable(pi, args, mode):
    """Content unchanged, mode lost: a unit could not run it."""
    pi.helper.chmod(0o644)

    run = pi.zm("install", *args)

    assert run.code == 0, run.err
    assert mode_of(pi.helper) == mode
    assert ("+ sudo chmod 755 " in run.out) == bool(args)


@pytest.mark.parametrize(
    "before, mode, switch, boot",
    [
        # Hotspot at boot only once it runs: never one that cannot.
        pytest.param([], "hotspot", ["up", "load"], "true", id="hotspot"),
        pytest.param(
            ["hotspot"], "client", ["load", "down"], "false", id="client"
        ),
    ],
)
def test_e8_zm_wlan_switches_through_the_unit_and_the_mode_holds_at_boot(
    pi, before, mode, switch, boot
):
    for earlier in before:
        assert pi.zm("wlan", earlier).code == 0

    run = pi.zm("wlan", mode)

    assert run.code == 0, run.err
    assert nm_changes(run) == [
        ["sudo", "systemctl", "start", f"zeitmaschine-wlan@{mode}.service"],
        *(
            load(pi) if step == "load" else nmcli_hotspot(step)
            for step in switch
        ),
    ]
    assert pi.state["wlan"] == mode
    assert keyfile(pi.profile)["connection.autoconnect"] == boot
    assert pi.state["nm_profile"] == pi.profile.read_text()
    assert f"wlan:    {mode} now (" in run.out
    assert f"), {mode} at boot\n" in run.out


@pytest.mark.parametrize("mode", ["hotspot", "client"])
def test_e8_zm_wlan_into_the_mode_it_is_in_changes_nothing(pi, mode):
    """The joined phones stay; nmcli refuses to take down what is not up."""
    assert pi.zm("wlan", mode).code == 0

    run = pi.zm("wlan", mode)

    assert run.code == 0, run.err
    assert nm_changes(run) == [
        ["sudo", "systemctl", "start", f"zeitmaschine-wlan@{mode}.service"]
    ]
    assert pi.state["wlan"] == mode


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"radio": "disabled"}, id="wlan-off"),
        pytest.param({"nm_timeout": "up"}, id="timeout"),
    ],
)
def test_e8_a_hotspot_that_does_not_come_up_leaves_client_mode(pi, change):
    """Also at the next boot, and the player shows the failure."""
    pi.state |= change

    run = pi.zm("wlan", "hotspot")

    assert run.code != 0
    assert "WLAN hotspot failed" in run.err
    assert pi.state["wlan"] == "client"
    assert keyfile(pi.profile)["connection.autoconnect"] == "false"
    assert pi.state["nm_profile"] == pi.profile.read_text()
    assert load(pi) not in nm_changes(run)
    assert "the hotspot did not come up; client mode again" in (
        pi.journal.read_text()
    )
    assert pi.zm("wlan", "status").out.endswith(", client at boot\n")


@pytest.mark.parametrize(
    "stale, change, now, journal",
    [
        # The probe of the review: the old order's undo, refused, wrote
        # autoconnect=true back.
        pytest.param(
            False,
            {"radio": "disabled", "load_refusals": [False, True]},
            "client",
            "the hotspot did not come up",
            id="up-fails",
        ),
        pytest.param(
            True,
            {"load_refusals": [True]},
            "client",
            "did not load the hotspot profile",
            id="first-load-refused",
        ),
        pytest.param(
            False,
            {"load_refusals": [True]},
            "hotspot",
            "the hotspot is on, but may be off after a reboot",
            id="last-load-refused",
        ),
        pytest.param(
            True,
            {"load_refusals": [False, True]},
            "hotspot",
            "the hotspot is on, but may be off after a reboot",
            id="second-of-two-loads-refused",
        ),
        # A power cut or SIGKILL while nmcli waits for the hotspot.
        pytest.param(
            False, {"up_kills_caller": True}, "client", "", id="killed-in-up"
        ),
    ],
)
def test_e8_a_failed_switch_to_the_hotspot_never_leaves_it_on_at_boot(
    pi, stale, change, now, journal
):
    """Hotspot at boot only once it ran: a WLAN off, a profile refused or
    a kill must not lock the Pi out of the home WLAN after a reboot."""
    if stale:  # a profile an older zm wrote: the switch writes it anew
        pi.profile.write_text(pi.profile.read_text().replace("=bg", "=a"))
        pi.state["nm_profile"] = pi.profile.read_text()
    pi.state |= change

    run = pi.zm("wlan", "hotspot")

    assert run.code != 0
    assert pi.state["wlan"] == now
    assert keyfile(pi.profile)["connection.autoconnect"] == "false"
    assert "autoconnect=false" in pi.state["nm_profile"].splitlines()
    assert journal in pi.journal.read_text()


@pytest.mark.parametrize(
    "args, state",
    [
        pytest.param(["install"], {}, id="network-manager"),
        pytest.param(
            ["install", "--no-systemd"],
            {"nm_running": False},
            id="keyfile",
        ),
    ],
)
def test_e8_a_keyfile_without_autoconnect_is_hotspot_at_boot(pi, args, state):
    """NetworkManager may drop the default, autoconnect=true, on a rewrite."""
    assert pi.zm("wlan", "hotspot").code == 0
    lines = pi.profile.read_text().splitlines(keepends=True)
    lines.remove("autoconnect=true\n")
    pi.profile.write_text("".join(lines))
    pi.state |= {"nm_profile": pi.profile.read_text()} | state

    assert pi.zm(*args).code == 0

    assert keyfile(pi.profile)["connection.autoconnect"] == "true"


def test_e8_install_again_keeps_the_wlan_mode(pi):
    assert pi.zm("wlan", "hotspot").code == 0

    run = pi.zm("install")

    assert run.code == 0, run.err
    assert nm_changes(run) == []
    assert pi.state["wlan"] == "hotspot"
    assert keyfile(pi.profile)["connection.autoconnect"] == "true"


@pytest.mark.parametrize(
    "mode, reactivated",
    [
        pytest.param("hotspot", [nmcli_hotspot("up")], id="hotspot"),
        pytest.param("client", [], id="client"),
    ],
)
def test_e8_new_password_replaces_the_old_and_drops_joined_phones(
    pi, mode, reactivated
):
    assert pi.zm("wlan", mode).code == 0
    old = pi.password.read_text()

    run = pi.zm("wlan", "new-password")

    assert run.code == 0, run.err
    new = pi.password.read_text().strip()
    assert PASSWORD.fullmatch(new)
    assert new != old.strip()
    assert keyfile(pi.profile)["wifi-security.psk"] == new
    assert mode_of(pi.password) == 0o640
    assert nm_changes(run) == [
        [
            "sudo",
            "systemctl",
            "start",
            "zeitmaschine-wlan@new-password.service",
        ],
        load(pi),
        *reactivated,
    ]
    assert pi.state["wlan"] == mode


@pytest.mark.parametrize(
    "broken",
    [
        # Like a full disk: the password file cannot be written.
        pytest.param("id -gn", id="password-file-fails"),
        pytest.param("nmcli load", id="network-manager-refuses"),
    ],
)
def test_e8_a_failed_new_password_keeps_the_old_one_everywhere(pi, broken):
    """The service mode shows the password the hotspot really has."""
    assert pi.zm("wlan", "hotspot").code == 0
    before = pi.password.read_text(), pi.profile.read_text()
    pi.state["broken"] = [broken]

    run = pi.zm("wlan", "new-password")

    assert run.code != 0
    assert (pi.password.read_text(), pi.profile.read_text()) == before
    assert pi.state["nm_profile"] == before[1]
    assert not list(pi.password.parent.glob(".*"))


def test_e8_a_switch_nmcli_stops_waiting_for_may_still_be_completing(pi):
    assert pi.zm("wlan", "hotspot").code == 0
    pi.state["nm_timeout"] = "down"

    run = pi.zm("wlan", "client")

    assert run.code != 0
    assert "WLAN client failed" in run.err
    assert "the switch may still be completing" in pi.journal.read_text()


@pytest.mark.parametrize("instance", ["bogus", "Hotspot"])
def test_e8_the_helper_refuses_an_unknown_instance(pi, instance):
    before = pi.files()

    run = pi.run(pi.helper, instance)

    assert run.code != 0
    assert "usage: zeitmaschine-wlan" in run.err
    assert pi.files() == before
    assert not any(changes_something(call) for call in run.calls)


def test_e8_the_password_is_never_in_zms_output_logs_or_command_lines(
    new_pi,
):
    runs = [new_pi.zm("install")]
    passwords = [new_pi.password.read_text().strip()]
    for args in [
        ("wlan", "hotspot"),
        ("wlan", "new-password"),
        ("wlan", "status"),
        ("status",),
        ("wlan", "new-password", "--dry-run"),
    ]:
        runs.append(new_pi.zm(*args))
        passwords.append(new_pi.password.read_text().strip())

    assert all(run.code == 0 for run in runs)
    assert len(set(passwords)) == 2
    seen = [new_pi.journal.read_text()]
    for run in runs:
        seen += [run.out, run.err, *(arg for call in run.calls for arg in call)]
    for password in passwords:
        assert not [text for text in seen if password in text]


def test_e8_zm_wlan_without_network_manager_fails_and_says_why(pi):
    pi.state["nm_running"] = False

    run = pi.zm("wlan", "hotspot")

    assert run.code != 0
    assert "WLAN hotspot failed" in run.err
    assert "NetworkManager is not running" in pi.journal.read_text()
    assert pi.zm("wlan", "status").out == (
        "wlan:    unknown: Error: NetworkManager is not running.\n"
    )


# --- E8: join a new WLAN from the web interface --------------------------

JOIN = "zeitmaschine-wlan-join.service"
# A name and a password with what a keyfile must escape: spaces at the
# ends, a backslash, semicolons and an umlaut (two bytes in UTF-8).
JOIN_SSID = "Café; 12"
JOIN_PSK = " geheim\\ 42 "


def join_request(pi, request):
    """The web service's request file, mode 600, as bytes or text."""
    path = pi.root / "run/zeitmaschine-web/wlan-join"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = request.encode() if isinstance(request, str) else request
    path.write_bytes(data)
    path.chmod(0o600)
    return path


def join_result(pi):
    """The outcome's lines: state, reason, network name."""
    path = pi.root / "run/zeitmaschine/wlan-join"
    return path.read_text().splitlines() if path.exists() else None


def join_files(pi):
    """The profiles join wrote."""
    folder = pi.root / "etc/NetworkManager/system-connections"
    return sorted(folder.glob("zeitmaschine-join-*"))


def join_in_hotspot_mode(pi, ssid=JOIN_SSID, psk=JOIN_PSK):
    """The hotspot on, then the helper's join of ssid with psk."""
    assert pi.zm("wlan", "hotspot").code == 0
    join_request(pi, f"{ssid}\n{psk}\n")
    return pi.run(pi.helper, "join")


def test_e8_join_hands_the_network_to_network_manager_client_at_boot(pi):
    run = join_in_hotspot_mode(pi)

    assert run.code == 0, run.err
    [path] = join_files(pi)
    hex_ssid = JOIN_SSID.encode().hex()
    assert path.name == f"zeitmaschine-join-{hex_ssid}-{JOIN_UUID}.nmconnection"
    assert mode_of(path) == 0o600
    ssid_bytes = "".join(f"{byte};" for byte in JOIN_SSID.encode())
    assert keyfile(path) == {
        "connection.id": "Café;\\s12",
        "connection.uuid": JOIN_UUID,
        "connection.type": "wifi",
        "connection.interface-name": "wlan0",
        "connection.autoconnect": "true",
        "wifi.mode": "infrastructure",
        "wifi.ssid": ssid_bytes,
        "wifi-security.key-mgmt": "wpa-psk",
        "wifi-security.psk": "\\sgeheim\\\\\\s42\\s",
        "ipv4.method": "auto",
        "ipv6.method": "auto",
    }
    assert nm_changes(run) == [
        ["nmcli", "connection", "load", str(path)],
        load(pi),
        ["nmcli", "--wait", "3", "connection", "down", "uuid", UUID],
        ["nmcli", "--wait", "45", "connection", "up", "uuid", JOIN_UUID],
    ]
    assert pi.state["wlan"] == "joined"
    # Autoconnect only once joined.
    modify = ["connection", "modify", "uuid", JOIN_UUID]
    assert ["nmcli", *modify, "connection.autoconnect", "yes"] in run.calls
    assert keyfile(pi.profile)["connection.autoconnect"] == "false"
    assert join_result(pi) == ["connected", "", JOIN_SSID]
    assert (pi.root / "run/zeitmaschine/wlan-manual").exists()
    assert not (pi.root / "run/zeitmaschine-web/wlan-join").exists()
    assert not list((pi.root / "run/zeitmaschine").glob(".wlan-join*"))
    assert pi.zm("wlan", "status").out.endswith(", client at boot\n")


def test_e8_join_waits_for_the_web_answer_before_the_hotspot_goes(pi):
    run = join_in_hotspot_mode(pi)

    sleep = first(run.calls, "sleep", "3")
    assert sleep < first(run.calls, "nmcli", "--wait", "3", "connection")


def test_e8_join_of_an_open_network_writes_no_security(pi):
    run = join_in_hotspot_mode(pi, "Bahnhof", "")

    assert run.code == 0, run.err
    [path] = join_files(pi)
    assert not [key for key in keyfile(path) if key.startswith("wifi-sec")]
    assert keyfile(path)["wifi.ssid"] == "66;97;104;110;104;111;102;"


@pytest.mark.parametrize("reason", ["wrong-password", "not-found", "timeout"])
def test_e8_a_failed_join_brings_the_hotspot_back_and_says_why(pi, reason):
    pi.state["join_outcome"] = reason

    run = join_in_hotspot_mode(pi)

    assert run.code != 0
    assert pi.state["wlan"] == "hotspot"
    assert pi.state["join_profiles"] == {}
    assert join_files(pi) == []
    # Back as by zm wlan hotspot: the hotspot also after a reboot.
    assert keyfile(pi.profile)["connection.autoconnect"] == "true"
    assert join_result(pi) == ["failed", reason, JOIN_SSID]
    up = first(run.calls, "nmcli", "--wait", "45", "connection", "up")
    assert first(run.calls, "nmcli", "connection", "delete") > up
    assert pi.zm("wlan", "status").out.endswith(", hotspot at boot\n")


def test_e8_a_failed_join_in_the_boot_fallback_keeps_it_for_this_boot(pi):
    """Back home, a reboot still joins the home network."""
    assert pi.run(pi.helper, "hotspot").code == 0
    assert pi.zm("wlan", "client").code == 0
    pi.state["wlan"] = "hotspot"  # as zeitmaschine-wlan boot leaves it
    pi.fallback.write_text("no-network\n")
    pi.state["join_outcome"] = "wrong-password"
    join_request(pi, f"{JOIN_SSID}\n{JOIN_PSK}\n")

    run = pi.run(pi.helper, "join")

    assert run.code != 0
    assert pi.state["wlan"] == "hotspot"
    assert keyfile(pi.profile)["connection.autoconnect"] == "false"
    assert pi.fallback.read_text() == "no-network\n"


def test_e8_a_failed_join_from_client_mode_leaves_client_at_boot(pi):
    pi.state["join_outcome"] = "not-found"
    join_request(pi, f"{JOIN_SSID}\n{JOIN_PSK}\n")

    run = pi.run(pi.helper, "join")

    assert run.code != 0
    assert pi.state["wlan"] == "hotspot"
    assert pi.zm("wlan", "status").out.endswith(", client at boot\n")


def test_e8_a_hotspot_that_will_not_come_back_is_left_to_network_manager(
    pi,
):
    """Three tries, then autoconnect: NetworkManager keeps trying, and
    the next boot is the hotspot too."""
    pi.state |= {"join_outcome": "wrong-password", "radio": "disabled"}
    join_request(pi, f"{JOIN_SSID}\n{JOIN_PSK}\n")

    run = pi.run(pi.helper, "join")

    assert run.code != 0
    assert run.calls.count(nmcli_hotspot("up")) == 3
    assert keyfile(pi.profile)["connection.autoconnect"] == "true"
    assert "NetworkManager keeps trying" in run.err
    assert join_files(pi) == []


def test_e8_a_join_stopped_halfway_still_brings_the_hotspot_back(pi):
    """systemd's stop or the unit's timeout: SIGTERM to the helper."""
    pi.state |= {"kill_at": "nmcli --wait 3 connection down"}

    run = join_in_hotspot_mode(pi)

    assert run.code != 0
    assert pi.state["wlan"] == "hotspot"
    assert join_files(pi) == []
    assert keyfile(pi.profile)["connection.autoconnect"] == "true"
    assert join_result(pi) == ["failed", "failed", JOIN_SSID]


def test_e8_a_profile_network_manager_refuses_leaves_the_hotspot_on(pi):
    pi.state["load_refusals"] = [False, True]  # zm wlan hotspot's, join's

    run = join_in_hotspot_mode(pi)

    assert run.code != 0
    assert pi.state["wlan"] == "hotspot"
    assert join_files(pi) == []
    assert keyfile(pi.profile)["connection.autoconnect"] == "true"
    assert join_result(pi) == ["failed", "failed", JOIN_SSID]
    assert not [
        call for call in nm_changes(run) if "down" in call or "up" in call
    ]


def test_e8_a_new_join_of_the_same_network_replaces_the_older_profile(pi):
    assert join_in_hotspot_mode(pi).code == 0
    [older] = join_files(pi)
    newer_uuid = "1d2e3f40-5a6b-4c7d-8e9f-a0b1c2d3e4f5"
    (pi.root / "proc/sys/kernel/random/uuid").write_text(newer_uuid + "\n")

    run = join_in_hotspot_mode(pi)

    assert run.code == 0, run.err
    [path] = join_files(pi)
    assert newer_uuid in path.name
    assert not older.exists()
    assert ["nmcli", "connection", "delete", "uuid", JOIN_UUID] in run.calls


@pytest.mark.parametrize(
    "request_bytes",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"Atelier", id="no-newline"),
        pytest.param(b"\nlang genug\n", id="no-name"),
        pytest.param(b"x" * 33 + b"\n\n", id="name-too-long"),
        # 17 characters, 34 bytes in UTF-8.
        pytest.param(("Ä" * 17 + "\n\n").encode(), id="name-too-many-bytes"),
        pytest.param(b"Atel\tier\n\n", id="name-control"),
        pytest.param(b"Atelier\nkurz\n", id="password-too-short"),
        pytest.param(b"Atelier\n" + b"p" * 64 + b"\n", id="password-too-long"),
        pytest.param("Atelier\ngeheim ä 42\n".encode(), id="password-umlaut"),
        pytest.param(b"Atelier\ngeheim\x0742\n", id="password-control"),
    ],
)
def test_e8_join_refuses_an_invalid_request_changing_no_wlan(pi, request_bytes):
    request = join_request(pi, request_bytes)

    run = pi.run(pi.helper, "join")

    assert run.code != 0
    assert "no valid network and password" in run.err
    assert nm_changes(run) == []
    assert join_files(pi) == []
    assert join_result(pi) == ["failed", "invalid", ""]
    assert not request.exists()


@pytest.mark.parametrize("kind", ["folder", "hard-link"])
def test_e8_join_reads_no_folder_nor_hard_link_as_request(pi, kind):
    request = pi.root / "run/zeitmaschine-web/wlan-join"
    request.parent.mkdir(parents=True)
    if kind == "folder":
        request.mkdir()
        (request / "inside").write_text("Atelier\nlang genug\n")
    else:
        os.link(pi.password, request)

    run = pi.run(pi.helper, "join")

    assert run.code != 0
    assert nm_changes(run) == []
    assert join_result(pi) == ["failed", "invalid", ""]
    assert pi.password.exists()


def test_e8_join_reads_no_file_the_request_links_to(pi):
    request = pi.root / "run/zeitmaschine-web/wlan-join"
    request.parent.mkdir(parents=True)
    request.symlink_to(pi.password)

    run = pi.run(pi.helper, "join")

    assert run.code != 0
    assert nm_changes(run) == []
    assert join_result(pi) == ["failed", "invalid", ""]
    assert pi.password.exists()
    assert pi.password.read_text().strip() not in pi.journal.read_text()


def test_e8_join_without_a_request_changes_nothing(pi):
    before = pi.files()

    run = pi.run(pi.helper, "join")

    assert run.code != 0
    assert "no request from the web interface" in run.err
    assert pi.files() == before


def test_e8_the_join_password_is_never_in_output_logs_or_command_lines(pi):
    runs = [join_in_hotspot_mode(pi)]
    pi.state["join_outcome"] = "wrong-password"
    runs.append(join_in_hotspot_mode(pi))

    seen = [
        pi.journal.read_text(),
        *(" ".join(c) for r in runs for c in r.calls),
    ]
    seen += [text for run in runs for text in (run.out, run.err)]
    seen.append((pi.root / "run/zeitmaschine/wlan-join").read_text())
    for password in (JOIN_PSK, JOIN_PSK.strip(), "geheim"):
        assert not [text for text in seen if password in text]


def test_e8_the_web_starts_join_by_its_unit_which_runs_roots_helper(pi):
    assert pi.zm("wlan", "hotspot").code == 0
    join_request(pi, "Atelier\nlang genug\n")

    run = pi.run(pi.root.parent / "bin/systemctl", "start", JOIN)

    assert run.code == 0, run.err
    assert pi.state["wlan"] == "joined"
    lines = unit_lines(pi, JOIN)
    assert "ExecStart=/usr/local/sbin/zeitmaschine-wlan join" in lines
    assert "Type=oneshot" in lines
    assert "TimeoutStartSec=150" in lines
    assert "After=NetworkManager.service" in lines
    assert "IgnoreOnIsolate=yes" in lines
    assert "User=" not in " ".join(lines)


BOOT = "zeitmaschine-wlan-boot.service"
SCAN = ["nmcli", "-t", "-e", "no", "-f", "SSID", "device", "wifi", "list"]


def boot_run(pi):
    """The boot unit's command, as systemd runs it once per boot: the run
    and the seconds it took on the fake clock, which sleep and scans
    move."""
    before = uptime(pi)
    run = pi.run(pi.helper, "boot")
    return run, uptime(pi) - before


def uptime(pi):
    """The fake clock."""
    return float((pi.root / "proc/uptime").read_text().split()[0])


def scans(run):
    """How often the run scanned for networks."""
    return sum(call[: len(SCAN)] == SCAN for call in run.calls)


def test_e8_install_enables_the_boot_fallback_without_holding_up_the_player(
    pi,
):
    """Type=exec: started is enough, so the targets and the player behind
    them never wait the minute it may take."""
    assert unit_lines(pi, BOOT) == [
        "[Unit]",
        "Description=Zeitmaschine: hotspot at boot if no known WLAN (E8)",
        "After=NetworkManager.service wpa_supplicant.service",
        "[Service]",
        "Type=exec",
        "RemainAfterExit=yes",
        "ExecStart=/usr/local/sbin/zeitmaschine-wlan boot",
        "RuntimeMaxSec=180",
        "[Install]",
        "WantedBy=multi-user.target",
    ]
    assert BOOT in pi.state["enabled"]


@pytest.mark.parametrize(
    "in_range",
    [
        pytest.param([], id="nothing"),
        pytest.param(["Café Kosmos"], id="unknown-networks"),
    ],
)
def test_e8_boot_without_a_known_network_starts_the_hotspot_after_18_s(
    pi, in_range
):
    """For this boot only: autoconnect, the mode at boot, stays off, so a
    reboot at home joins the home network again."""
    pi.state |= {"wlan": "none", "in_range": in_range}
    profile = pi.profile.read_text()

    run, took = boot_run(pi)

    assert run.code == 0, run.err
    assert 18 <= took <= 20
    assert scans(run) == 2
    assert nm_changes(run) == [nmcli_hotspot("up")]
    assert pi.state["wlan"] == "hotspot"
    assert pi.profile.read_text() == profile
    assert keyfile(pi.profile)["connection.autoconnect"] == "false"
    assert pi.fallback.read_text() == "no-network\n"
    assert mode_of(pi.fallback) == 0o644
    assert pi.zm("wlan", "status").out == (
        "wlan:    hotspot now (Zeitmaschine, 10.42.0.1;"
        " automatic: no known Wi-Fi found), client at boot\n"
    )


@pytest.mark.parametrize(
    "wlan, scanned",
    [
        # A wrong password: NetworkManager tries, and tries again.
        pytest.param("joining", 0, id="joining"),
        pytest.param("none", 1, id="in-range"),
    ],
)
def test_e8_boot_with_a_known_network_not_joined_waits_60_s(pi, wlan, scanned):
    pi.state |= {"wlan": wlan, "in_range": ["Atelier"]}

    run, took = boot_run(pi)

    assert run.code == 0, run.err
    assert 60 <= took <= 62
    assert scans(run) == scanned
    assert nm_changes(run) == [nmcli_hotspot("up")]
    assert keyfile(pi.profile)["connection.autoconnect"] == "false"
    assert pi.fallback.read_text() == "not-connected\n"
    assert pi.zm("wlan", "status").out == (
        "wlan:    hotspot now (Zeitmaschine, 10.42.0.1;"
        " automatic: known Wi-Fi not joined), client at boot\n"
    )


def test_e8_boot_with_the_home_network_joined_changes_nothing(pi):
    pi.state |= {"in_range": ["Atelier"]}

    run, took = boot_run(pi)

    assert run.code == 0, run.err
    assert took == 0
    assert nm_changes(run) == []
    assert pi.state["wlan"] == "client"
    assert not pi.fallback.exists()


@pytest.mark.parametrize("wlan", ["hotspot", "none"])
def test_e8_boot_in_hotspot_mode_leaves_it_to_network_manager(pi, wlan):
    """Its autoconnect starts the hotspot, up already or not yet."""
    assert pi.zm("wlan", "hotspot").code == 0
    pi.state["wlan"] = wlan

    run, _ = boot_run(pi)

    assert run.code == 0, run.err
    assert nm_changes(run) == []
    assert scans(run) == 0
    assert pi.state["wlan"] == wlan
    assert not pi.fallback.exists()


def test_e8_boot_with_a_hotspot_that_does_not_come_up_stays_client(pi):
    pi.state |= {"wlan": "none", "radio": "disabled"}

    run, _ = boot_run(pi)

    assert run.code != 0
    assert "the hotspot did not come up; client mode stays" in run.err
    assert pi.state["wlan"] == "none"
    assert keyfile(pi.profile)["connection.autoconnect"] == "false"
    assert not pi.fallback.exists()


def test_e8_boot_waits_30_s_for_network_manager(pi):
    pi.state["nm_running"] = False

    run, took = boot_run(pi)

    assert run.code != 0
    assert "NetworkManager is not running" in run.err
    assert 30 <= took <= 32


@pytest.mark.parametrize(
    "mode, boot_mode", [("client", "client"), ("hotspot", "hotspot")]
)
def test_e8_a_switch_by_hand_after_the_fallback_is_no_longer_automatic(
    pi, mode, boot_mode
):
    pi.state["wlan"] = "none"
    assert boot_run(pi)[0].code == 0

    run = pi.zm("wlan", mode)

    assert run.code == 0, run.err
    assert not pi.fallback.exists()
    assert f"wlan:    {mode} now (" in run.out
    assert "automatic" not in run.out
    assert run.out.endswith(f", {boot_mode} at boot\n")


def test_e8_boot_runs_once_per_boot(pi):
    """An isolate to the desktop and back starts the unit again: the home
    network lost since then brings no hotspot (nothing switches later)."""
    pi.state |= {"in_range": ["Atelier"]}
    assert boot_run(pi)[0].code == 0
    pi.state |= {"wlan": "none", "in_range": []}

    run, took = boot_run(pi)

    assert run.code == 0, run.err
    assert "ran already this boot" in run.out
    assert took == 0
    assert nm_changes(run) == []
    assert pi.state["wlan"] == "none"
    assert not pi.fallback.exists()


def test_e8_boot_leaves_a_switch_by_hand_alone(pi):
    """zm wlan client over SSH while boot still waits: no hotspot."""
    pi.state |= {"wlan": "none"}
    assert pi.zm("wlan", "client").code == 0

    run, _ = boot_run(pi)

    assert run.code == 0, run.err
    assert "switched by hand meanwhile" in run.out
    assert nm_changes(run) == []
    assert pi.state["wlan"] == "none"
    assert not pi.fallback.exists()


def test_e8_logs_include_the_boot_fallback(pi):
    run = pi.zm("logs", "-n", "30")

    assert run.code == 0, run.err
    journal = next(call for call in run.calls if call[0] == "journalctl")
    assert ["-u", BOOT] == journal[journal.index(BOOT) - 1 :][:2]


def test_e6_e8_polkit_rule_allows_the_user_exactly_these_actions(pi):
    rule = pi.root / "etc/polkit-1/rules.d/50-zeitmaschine.rules"

    strings = set(re.findall(r'"([^"]*)"', rule.read_text()))

    assert strings == {
        USER,
        "org.freedesktop.systemd1.manage-units",
        "verb",
        "start",
        "unit",
        "zeitmaschine-desktop.service",
        "zeitmaschine-festival.service",
        "zeitmaschine-wlan@hotspot.service",
        "zeitmaschine-wlan@client.service",
        "zeitmaschine-wlan@new-password.service",
        "zeitmaschine-wlan-join.service",
        "zeitmaschine-update.service",
        "org.freedesktop.login1.power-off",
        "org.freedesktop.login1.power-off-multiple-sessions",
        "org.freedesktop.login1.reboot",
        "org.freedesktop.login1.reboot-multiple-sessions",
    }


def test_update_unit_runs_roots_own_copy_of_zm_for_the_user(pi):
    """The player starts it; the user may change the checkout, so root
    runs zm as zm install copied it."""
    helper = pi.root / "usr/local/sbin/zeitmaschine-update"
    lines = unit_lines(pi, "zeitmaschine-update.service")

    assert "ExecStart=/usr/local/sbin/zeitmaschine-update update" in lines
    assert (
        f"Environment=SUDO_USER={USER} ZM_REPO={pi.repo}"
        " ZM_UPDATE_BY=service-mode"
    ) in lines
    assert "User=" not in " ".join(lines)
    # Long enough for pip on a Pi 3; a hung step does not run for ever.
    assert "TimeoutStartSec=45min" in lines
    # Going back on a stop waits for the services to stop.
    assert "TimeoutStopSec=5min" in lines
    # The desktop entry or zm mode desktop must not stop it halfway.
    assert "IgnoreOnIsolate=yes" in lines
    assert helper.read_bytes() == (pi.repo / "zm").read_bytes()
    assert mode_of(helper) == 0o755


def test_roots_copy_of_zm_updates_the_checkout_zm_repo_names(pi):
    pi.state["upstream"] = NEW_HEAD
    helper = pi.root / "usr/local/sbin/zeitmaschine-update"

    run = pi.run(
        helper,
        "update",
        env={"ZM_REPO": str(pi.repo), "ZM_UPDATE_BY": "service-mode"},
    )

    assert run.code == 0, run.err
    assert fetch(pi) in run.calls
    assert pi.state["head"] == NEW_HEAD
    assert pi.state["reports"][-1]["state"] == "done"
    assert {r["by"] for r in pi.state["reports"]} == {"service-mode"}


def test_install_again_refreshes_roots_copy_of_zm(pi):
    helper = pi.root / "usr/local/sbin/zeitmaschine-update"
    helper.write_text("#!/bin/sh\necho old zm\n")
    helper.chmod(0o700)

    assert pi.zm("install").code == 0

    assert helper.read_bytes() == (pi.repo / "zm").read_bytes()
    assert mode_of(helper) == 0o755


def test_web_power_actions_are_allowed_as_the_web_units_user(pi):
    """The System page runs systemctl poweroff|reboot (web/system.py) as
    the unit's user: the shared rule's user, whose power-off and reboot
    the test above pins, so the web needs no rule of its own."""
    rule = (pi.root / "etc/polkit-1/rules.d/50-zeitmaschine.rules").read_text()

    assert f"User={USER}" in unit_lines(pi, WEB)
    assert f'subject.user !== "{USER}"' in rule
    assert WEB not in rule


# --- check_lost and switch_to_main with the real git -------------------


def zm_function(name):
    """The bash function NAME as zm defines it."""
    text = (PROJECT / "zm").read_text(encoding="utf-8")
    match = re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.M | re.S)
    return match.group(0)


def git(repo, *args):
    """git in repo, its output without the last newline."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture(name="clone")
def fixture_clone(tmp_path, monkeypatch):
    """A GitHub stand-in with main at a, b, c and a checkout of it from
    when main was at b, on a branch without upstream, as one pushed to
    from a Mac."""
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }.items():
        monkeypatch.setenv(key, value)
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    for message in ("a", "b"):
        git(origin, "commit", "-q", "--allow-empty", "-m", message)
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    git(clone, "switch", "-q", "-c", "zm/5-service")
    git(clone, "commit", "-q", "--allow-empty", "-m", "service")
    git(origin, "commit", "-q", "--allow-empty", "-m", "c")
    git(
        clone,
        "fetch",
        "-q",
        "origin",
        "+refs/heads/main:refs/remotes/origin/main",
    )
    return origin, clone


def run_switch_to_main(clone):
    """zm's check_lost, then switch_to_main, in clone: exit code, output."""
    script = "\n".join(
        [
            "set -euo pipefail",
            f"REPO={clone}",
            "MAIN=main ORIGIN_MAIN=refs/remotes/origin/main DRY_RUN=0",
            'git_query() { git -C "$REPO" "$@"; }',
            'as_user() { "$@"; }',
            'refuse_update() { shift; echo "refused: $*"; exit 3; }',
            zm_function("short"),
            zm_function("check_lost"),
            zm_function("switch_to_main"),
            'check_lost; switch_to_main || { echo "$REASON"; exit 4; }',
        ]
    )
    run = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, check=False
    )
    return run.returncode, run.stdout + run.stderr


def test_switch_to_main_from_a_branch_without_upstream(clone):
    origin, clone = clone

    code, out = run_switch_to_main(clone)

    assert (code, out) == (0, "")
    assert git(clone, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(clone, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")
    # The branch it came from keeps its commit.
    assert git(clone, "log", "-1", "--format=%s", "zm/5-service") == "service"


def test_switch_to_main_from_a_detached_head_on_a_branch(clone):
    _, clone = clone
    git(clone, "switch", "-q", "--detach", "zm/5-service")

    assert run_switch_to_main(clone)[0] == 0


@pytest.mark.parametrize(
    "where", ["main", "detached"], ids=["on-main", "detached-head"]
)
def test_switch_to_main_refuses_to_drop_a_commit_only_the_pi_has(clone, where):
    _, clone = clone
    git(clone, "switch", "-q", "main" if where == "main" else "--detach")
    git(clone, "commit", "-q", "--allow-empty", "-m", "only here")
    head = git(clone, "rev-parse", "HEAD")

    code, out = run_switch_to_main(clone)

    assert code == 3
    assert f"refused: commit {head[:7]} is on no other branch" in out
    assert git(clone, "rev-parse", "HEAD") == head


def test_switch_to_main_takes_a_local_main_behind_origin_along(clone):
    """Local main at b, all of it on origin: moved to c, nothing lost."""
    origin, clone = clone
    git(clone, "switch", "-q", "main")

    assert run_switch_to_main(clone)[0] == 0
    assert git(clone, "rev-parse", "main") == git(origin, "rev-parse", "main")
