"""The player's side of the WLAN (step 5.4): E8 through nmcli and units."""

import logging
import os
import subprocess
import time

import pytest

from zeitmaschine.pi import network, system
from zeitmaschine.pi.network import (
    HOTSPOT_UUID,
    Fallback,
    JoinOutcome,
    JoinReason,
    JoinState,
    NetworkMode,
    NetworkState,
    VisibleNetwork,
)

CLIENT_UUID = "0b3e5d1c-1111-4222-8333-944455556666"
PASSWORD = "abcd-efgh-2345"


def done(stdout="", code=0, stderr=""):
    """What subprocess.run returns."""
    return subprocess.CompletedProcess([], code, stdout, stderr)


# Recorded from nmcli -t -f GENERAL.CON-UUID,IP4.ADDRESS device show wlan0
# and nmcli -e no -g 802-11-wireless.ssid connection show uuid UUID.
HOTSPOT = {
    "device": done(
        f"GENERAL.CON-UUID:{HOTSPOT_UUID}\nIP4.ADDRESS[1]:10.42.0.1/24\n"
    ),
    "ssid": done("Zeitmaschine\n"),
}
CLIENT = {
    "device": done(
        f"GENERAL.CON-UUID:{CLIENT_UUID}\nIP4.ADDRESS[1]:192.168.1.20/24\n"
    ),
    "ssid": done("Atelier: 2. Stock\n"),
}
DISCONNECTED = {"device": done("GENERAL.CON-UUID:\n")}


@pytest.fixture(name="pi")
def fixture_pi(monkeypatch, tmp_path):
    """subprocess.run answers nmcli as in nmcli and records systemctl;
    the password file is in tmp_path, the fallback file there too, but
    missing."""

    class Fake:  # pylint: disable=too-few-public-methods
        """nmcli's answers, by "device" and "ssid"; the systemctl run."""

        def __init__(self):
            self.nmcli = CLIENT
            self.systemctl = done()
            self.started = []
            self.nmcli_runs = 0

        def run(self, command, **_):
            """subprocess.run: an answer, or raised."""
            if command[0] == "systemctl":
                self.started.append(command)
                answer = self.systemctl
            else:
                self.nmcli_runs += 1
                answer = self.nmcli["device" if "device" in command else "ssid"]
            if isinstance(answer, Exception):
                raise answer
            return answer

    password = tmp_path / "wlan-password"
    password.write_text(PASSWORD + "\n")
    monkeypatch.setattr(network, "PASSWORD_FILE", password)
    monkeypatch.setattr(network, "FALLBACK_FILE", tmp_path / "wlan-auto")
    fake = Fake()
    monkeypatch.setattr(subprocess, "run", fake.run)
    return fake


@pytest.mark.parametrize(
    "answers, state",
    [
        pytest.param(
            HOTSPOT,
            NetworkState(
                NetworkMode.HOTSPOT, "Zeitmaschine", "10.42.0.1", PASSWORD
            ),
            id="hotspot",
        ),
        pytest.param(
            CLIENT,
            NetworkState(
                NetworkMode.CLIENT, "Atelier: 2. Stock", "192.168.1.20"
            ),
            id="client-connected",
        ),
        pytest.param(
            DISCONNECTED, NetworkState(NetworkMode.CLIENT), id="disconnected"
        ),
        pytest.param(
            {"device": FileNotFoundError(2, "No such file", "nmcli")},
            NetworkState(),
            id="no-nmcli",
        ),
        pytest.param(
            {"device": subprocess.TimeoutExpired("nmcli", 2)},
            NetworkState(),
            id="nmcli-hangs",
        ),
        pytest.param(
            {"device": done(code=8, stderr="NetworkManager is not running")},
            NetworkState(),
            id="no-network-manager",
        ),
        pytest.param(
            {"device": done(code=10, stderr="Device 'wlan0' not found")},
            NetworkState(),
            id="no-wlan0",
        ),
        pytest.param(
            {"device": done("Error: \x00\x7f garbage\n")},
            NetworkState(),
            id="garbage",
        ),
        pytest.param(
            HOTSPOT | {"ssid": subprocess.TimeoutExpired("nmcli", 2)},
            NetworkState(),
            id="ssid-hangs",
        ),
    ],
)
def test_e8_network_state_from_nmcli(pi, answers, state):
    pi.nmcli = answers

    assert system.linux_actions().network_state() == state


def test_e8_hotspot_without_a_readable_password_shows_none(pi):
    pi.nmcli = HOTSPOT
    network.PASSWORD_FILE.chmod(0)

    assert network.read_state().password is None


@pytest.mark.parametrize(
    "answers, text, fallback",
    [
        pytest.param(
            HOTSPOT, "no-network\n", Fallback.NO_NETWORK, id="no-network"
        ),
        pytest.param(
            HOTSPOT,
            "not-connected\n",
            Fallback.NOT_CONNECTED,
            id="not-connected",
        ),
        pytest.param(HOTSPOT, None, None, id="by-hand"),
        pytest.param(HOTSPOT, "bogus\n", None, id="unknown-reason"),
        # Only a hotspot came up by itself; never a client network.
        pytest.param(CLIENT, "no-network\n", None, id="client"),
    ],
)
def test_e8_network_state_says_why_the_hotspot_came_up_by_itself(
    pi, answers, text, fallback
):
    pi.nmcli = answers
    if text is not None:
        network.FALLBACK_FILE.write_text(text, encoding="utf-8")

    assert network.read_state().fallback is fallback


def test_e8_an_unreadable_fallback_file_is_no_fallback(pi):
    pi.nmcli = HOTSPOT
    network.FALLBACK_FILE.write_text("no-network\n", encoding="utf-8")
    network.FALLBACK_FILE.chmod(0)

    assert network.read_state().fallback is None


def test_e8_network_state_without_the_password_when_asked(pi):
    pi.nmcli = HOTSPOT

    state = network.read_state(password=False)

    assert state == NetworkState(
        NetworkMode.HOTSPOT, "Zeitmaschine", "10.42.0.1"
    )


def test_e8_the_log_says_when_the_hotspot_came_up_by_itself(pi, caplog):
    pi.nmcli = HOTSPOT
    network.FALLBACK_FILE.write_text("not-connected\n", encoding="utf-8")

    with caplog.at_level(logging.INFO):
        system.linux_actions().network_state()

    assert (
        "WLAN: Hotspot, Zeitmaschine, 10.42.0.1,"
        " automatisch: WLAN nicht erreichbar"
    ) in caplog.text


def test_e8_network_state_reads_nmcli_at_most_every_cache_s(pi, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(network.time, "monotonic", lambda: now[0])
    actions = system.linux_actions()
    actions.network_state()
    reads = pi.nmcli_runs

    now[0] += network.CACHE_S - 0.1
    actions.network_state()
    assert pi.nmcli_runs == reads
    now[0] += 0.1
    actions.network_state()
    assert pi.nmcli_runs == 2 * reads


def test_e8_a_failed_read_keeps_the_last_known_state_for_a_while(
    pi, monkeypatch
):
    """A busy Pi: nmcli times out once; the hotspot entry stays put."""
    now = [100.0]
    monkeypatch.setattr(network.time, "monotonic", lambda: now[0])
    actions = system.linux_actions()
    pi.nmcli = HOTSPOT
    assert actions.network_state().mode is NetworkMode.HOTSPOT

    pi.nmcli = {"device": subprocess.TimeoutExpired("nmcli", 2)}
    now[0] += network.CACHE_S
    assert actions.network_state().mode is NetworkMode.HOTSPOT
    now[0] += network.CACHE_S
    assert actions.network_state().mode is NetworkMode.HOTSPOT
    now[0] += network.CACHE_S
    assert actions.network_state().mode is NetworkMode.UNKNOWN


def test_e8_a_failed_read_right_after_a_switch_says_unknown(pi, monkeypatch):
    monkeypatch.setattr(network.time, "monotonic", lambda: 100.0)
    actions = system.linux_actions()
    assert actions.network_state().mode is NetworkMode.CLIENT

    actions.set_hotspot(True)
    pi.nmcli = {"device": subprocess.TimeoutExpired("nmcli", 2)}

    assert actions.network_state().mode is NetworkMode.UNKNOWN


def test_e8_a_switch_shows_its_outcome_at_the_next_read(pi, monkeypatch):
    monkeypatch.setattr(network.time, "monotonic", lambda: 100.0)
    actions = system.linux_actions()
    assert actions.network_state().mode is NetworkMode.CLIENT

    actions.set_hotspot(True)
    pi.nmcli = HOTSPOT

    assert actions.network_state().mode is NetworkMode.HOTSPOT


def test_e8_after_a_switch_every_read_asks_nmcli_until_it_settled(
    pi, monkeypatch
):
    """NetworkManager joins and gets an address some seconds later."""
    now = [100.0]
    monkeypatch.setattr(network.time, "monotonic", lambda: now[0])
    actions = system.linux_actions()
    actions.set_hotspot(True)
    actions.network_state()
    reads = pi.nmcli_runs

    now[0] += 2.0
    actions.network_state()
    assert pi.nmcli_runs > reads
    now[0] = 100.0 + network.SETTLING_S
    actions.network_state()
    reads = pi.nmcli_runs
    now[0] += 2.0
    actions.network_state()
    assert pi.nmcli_runs == reads


@pytest.mark.parametrize(
    "answers, action, unit",
    [
        pytest.param(
            HOTSPOT,
            ("set_hotspot", False),
            "zeitmaschine-wlan@client.service",
            id="hotspot-off",
        ),
        pytest.param(
            CLIENT,
            ("set_hotspot", True),
            "zeitmaschine-wlan@hotspot.service",
            id="hotspot-on",
        ),
        pytest.param(
            DISCONNECTED,
            ("set_hotspot", True),
            "zeitmaschine-wlan@hotspot.service",
            id="hotspot-on-unconnected",
        ),
        pytest.param(
            {"device": done(code=8)},
            ("set_hotspot", True),
            "zeitmaschine-wlan@hotspot.service",
            id="hotspot-on-mode-unknown",
        ),
        pytest.param(
            HOTSPOT,
            ("new_wlan_password",),
            "zeitmaschine-wlan@new-password.service",
            id="new-password",
        ),
    ],
)
def test_e8_a_wlan_action_starts_its_unit_without_a_password_prompt(
    pi, answers, action, unit
):
    pi.nmcli = answers
    name, *args = action

    assert getattr(system.linux_actions(), name)(*args) is True

    assert pi.started == [["systemctl", "--no-ask-password", "start", unit]]


@pytest.mark.parametrize(
    "answers, systemctl, action, started",
    [
        pytest.param(
            CLIENT,
            done(code=1, stderr="Job failed"),
            ("set_hotspot", True),
            1,
            id="hotspot-on-refused",
        ),
        pytest.param(
            CLIENT,
            subprocess.TimeoutExpired("systemctl", 30),
            ("new_wlan_password",),
            1,
            id="new-password-hangs",
        ),
    ],
)
def test_e8_a_failed_wlan_action_returns_false(
    pi, answers, systemctl, action, started
):
    pi.nmcli = answers
    pi.systemctl = systemctl
    name, *args = action

    assert getattr(system.linux_actions(), name)(*args) is False

    assert len(pi.started) == started


def test_update_queues_its_unit_without_waiting_or_a_password_prompt(pi):
    """zm update stops the player on its way: the player only queues it."""
    assert system.linux_actions().start_update() is True

    assert pi.started == [
        [
            "systemctl",
            "--no-ask-password",
            "start",
            "--no-block",
            "zeitmaschine-update.service",
        ]
    ]


@pytest.mark.parametrize(
    "state, running",
    [
        ("activating", True),  # a oneshot unit while it runs
        ("inactive", False),
        ("failed", False),
    ],
)
def test_update_running_asks_systemd_for_the_units_state(pi, state, running):
    pi.systemctl = done(stdout=state + "\n")

    assert system.linux_actions().update_running() is running

    assert pi.started == [
        [
            "systemctl",
            "show",
            "-p",
            "ActiveState",
            "--value",
            "zeitmaschine-update.service",
        ]
    ]


def test_an_update_systemd_refuses_returns_false(pi):
    pi.systemctl = done(code=5, stderr="Unit not found")

    assert system.linux_actions().start_update() is False


def test_e8_the_hotspot_password_is_never_logged(pi, caplog):
    pi.nmcli = HOTSPOT
    actions = system.linux_actions()

    with caplog.at_level(logging.DEBUG):
        assert actions.network_state().password == PASSWORD
        actions.set_hotspot(False)
        actions.new_wlan_password()
        actions.network_state()

    assert "WLAN: Hotspot, Zeitmaschine, 10.42.0.1" in caplog.text
    assert PASSWORD not in caplog.text


@pytest.mark.parametrize(
    ("host_name", "name"),
    [
        pytest.param("zeitmaschine", "zeitmaschine.local", id="plain"),
        pytest.param("Zeitmaschine-2", "zeitmaschine-2.local", id="case"),
        pytest.param("zeitmaschine.local", "zeitmaschine.local", id="local"),
        pytest.param("zm.fritz.box", "zm.local", id="fqdn"),
        pytest.param("localhost", None, id="localhost"),
        pytest.param("", None, id="empty"),
    ],
)
def test_e8_the_local_name_is_the_host_names_first_label(host_name, name):
    assert network.local_name(host_name) == name


def test_e8_the_local_name_reads_the_host_name(monkeypatch):
    monkeypatch.setattr(network.socket, "gethostname", lambda: "zm-pi4")

    assert network.local_name() == "zm-pi4.local"


# --- E8: joining a new WLAN from the web interface ----------------------


@pytest.mark.parametrize(
    "ssid, problem",
    [
        ("Atelier", False),
        ("x" * 32, False),
        # 16 umlauts are 32 bytes in UTF-8, 17 are 34.
        ("Ä" * 16, False),
        ("Ä" * 17, True),
        ("x" * 33, True),
        ("", True),
        ("Atel\nier", True),
        ("Atel\x7fier", True),
    ],
)
def test_e8_a_wlan_name_is_1_to_32_bytes_without_control_characters(
    ssid, problem
):
    assert (network.ssid_problem(ssid) is not None) == problem


@pytest.mark.parametrize(
    "password, problem",
    [
        ("", False),  # an open network
        ("12345678", False),
        (r" ~!\;#=x ", False),
        ("p" * 63, False),
        ("1234567", True),
        ("p" * 64, True),
        ("geheimär", True),
        ("geheim\t42", True),
    ],
)
def test_e8_a_wlan_password_is_none_or_8_to_63_printable_ascii(
    password, problem
):
    assert (network.password_problem(password) is not None) == problem


def write_result(path, text, age_s=0.0):
    """join's outcome file, written age_s ago."""
    path.write_text(text, encoding="utf-8")
    at = time.time() - age_s
    os.utime(path, (at, at))
    return at


@pytest.mark.parametrize(
    "text, state, reason",
    [
        ("joining\n\nAtelier\n", JoinState.JOINING, None),
        ("connected\n\nAtelier\n", JoinState.CONNECTED, None),
        (
            "failed\nwrong-password\nAtelier\n",
            JoinState.FAILED,
            JoinReason.WRONG_PASSWORD,
        ),
        (
            "failed\nnot-found\nAtelier\n",
            JoinState.FAILED,
            JoinReason.NOT_FOUND,
        ),
        ("failed\ntimeout\nAtelier\n", JoinState.FAILED, JoinReason.TIMEOUT),
        ("failed\ninvalid\nAtelier\n", JoinState.FAILED, JoinReason.INVALID),
        ("failed\nbogus\nAtelier\n", JoinState.FAILED, JoinReason.FAILED),
    ],
)
def test_e8_the_join_outcome_from_the_helpers_file(
    tmp_path, text, state, reason
):
    path = tmp_path / "wlan-join"
    at = write_result(path, text)

    assert network.read_join(path) == JoinOutcome("Atelier", state, reason, at)


def test_e8_a_join_joining_for_too_long_was_cut_off(tmp_path):
    path = tmp_path / "wlan-join"
    write_result(path, "joining\n\nAtelier\n", network.JOIN_STALE_S + 1)

    outcome = network.read_join(path)

    assert outcome.state is JoinState.FAILED
    assert outcome.reason is JoinReason.FAILED


@pytest.mark.parametrize("text", ["", "joining\n", "bogus\n\nAtelier\n"])
def test_e8_no_or_a_broken_outcome_file_is_no_join(tmp_path, text):
    path = tmp_path / "wlan-join"
    if text:
        path.write_text(text)

    assert network.read_join(path) is None


def claimed_by_the_unit(request, taken):
    """A start_unit that takes the request as the helper does."""

    def start(unit):
        taken.append(
            (unit, request.read_text(), request.stat().st_mode & 0o777)
        )
        request.unlink()
        return True

    return start


def test_e8_the_request_reaches_the_unit_only_for_this_user(tmp_path):
    request = tmp_path / "wlan-join"
    taken = []

    assert network.request_join(
        "Café",
        "geheim 42",
        claimed_by_the_unit(request, taken),
        request=request,
    )

    assert taken == [
        ("zeitmaschine-wlan-join.service", "Café\ngeheim 42\n", 0o600)
    ]


def test_e8_a_request_never_writes_through_a_link(tmp_path):
    request = tmp_path / "wlan-join"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("keep\n")
    request.symlink_to(elsewhere)
    taken = []

    assert network.request_join(
        "Atelier", "", claimed_by_the_unit(request, taken), request=request
    )

    assert elsewhere.read_text() == "keep\n"
    assert taken[0][1] == "Atelier\n\n"


def test_e8_a_request_the_unit_does_not_start_for_is_deleted(tmp_path):
    request = tmp_path / "wlan-join"

    assert not network.request_join(
        "Atelier", "geheim 42", lambda unit: False, request=request
    )

    assert not request.exists()


def test_e8_a_request_the_unit_does_not_take_is_deleted(tmp_path, caplog):
    request = tmp_path / "wlan-join"

    started = network.request_join(
        "Atelier",
        "geheim 42",
        lambda unit: True,
        request=request,
        claim_s=0.05,
        poll_s=0.01,
    )

    assert not started
    assert not request.exists()
    assert "did not take the request" in caplog.text
    assert "geheim" not in caplog.text


def test_e8_a_request_in_a_missing_folder_fails_without_raising(tmp_path):
    request = tmp_path / "gone" / "wlan-join"

    assert not network.request_join(
        "Atelier", "geheim 42", lambda unit: True, request=request
    )


def test_e8_the_networks_in_range_strongest_first_each_once(monkeypatch):
    asked = []
    listing = (
        "54:WPA2:Atelier\n"
        "81:WPA1 WPA2:Nachbarn: 2. OG\n"
        "70:WPA2:Atelier\n"
        "40::Bahnhof\n"
        "30:WPA2:\n"  # a hidden network
        "--:--:Fern\n"
    )
    monkeypatch.setattr(
        network, "_nmcli", lambda *args: asked.append(args) or listing
    )

    assert network.visible_networks() == [
        VisibleNetwork("Nachbarn: 2. OG", 81, True),
        VisibleNetwork("Atelier", 70, True),
        VisibleNetwork("Bahnhof", 40, False),
        VisibleNetwork("Fern", None, False),
    ]
    # Never a new scan: the user may not, and it would take seconds.
    assert asked[0][-2:] == ("--rescan", "no")


def test_e8_no_networks_where_nmcli_fails(monkeypatch):
    monkeypatch.setattr(network, "_nmcli", lambda *args: None)

    assert network.visible_networks() == []
