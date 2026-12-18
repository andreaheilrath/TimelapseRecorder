"""Only the app's own pages may change anything (cross-site requests)."""

import socket

import pytest
from web_helpers import web

from zeitmaschine.web.system import FakeSystem


@pytest.fixture(autouse=True)
def fixture_host_name(monkeypatch):
    """The machine's host name, as on the Pi."""
    monkeypatch.setattr(socket, "gethostname", lambda: "zeitmaschine")


def test_changing_request_without_the_header_is_refused(tmp_path):
    system = FakeSystem()

    with web(tmp_path, system=system) as client:
        del client.headers["X-Zeitmaschine"]
        response = client.post("/api/system/shutdown")

    assert response.status_code == 403
    assert "Weboberfläche" in response.json()["detail"]
    assert not system.actions


@pytest.mark.parametrize(
    "host, allowed",
    [
        ("192.168.1.20", True),
        ("192.168.1.20:8000", True),
        ("[fd00::20]:8000", True),
        ("[::1]", True),
        ("localhost:5173", True),
        ("zeitmaschine", True),
        ("Zeitmaschine.local:8000", True),
        ("evil.example", False),
        ("zeitmaschine.evil.example", False),
        ("192.168.1.20.nip.io", False),
        ("evil.com@127.0.0.1", False),
        ("127.0.0.1#.evil.com", False),
        ("127.0.0.1/evil", False),
        ("127.0.0.1:", False),
        ("", False),
    ],
)
def test_changing_request_must_name_this_machine_as_host(
    tmp_path, host, allowed
):
    system = FakeSystem()

    with web(tmp_path, system=system) as client:
        response = client.post("/api/system/shutdown", headers={"Host": host})

    assert response.status_code == (202 if allowed else 403)
    assert system.actions == (["shutdown"] if allowed else [])


@pytest.mark.parametrize(
    "host, allowed",
    [
        ("zeitmaschine.local", True),
        ("zeitmaschine.fritz.box", True),
        ("zeitmaschine", True),
        ("fritz.box", False),
        ("zeitmaschine.evil.example", False),
    ],
)
def test_a_dotted_host_name_is_also_its_local_name(
    tmp_path, monkeypatch, host, allowed
):
    """The System page links http://<first label>.local/ (local_name)."""
    monkeypatch.setattr(socket, "gethostname", lambda: "Zeitmaschine.fritz.box")
    system = FakeSystem()

    with web(tmp_path, system=system) as client:
        response = client.post("/api/system/shutdown", headers={"Host": host})

    assert response.status_code == (202 if allowed else 403)


def test_get_needs_no_header(tmp_path):
    with web(tmp_path) as client:
        del client.headers["X-Zeitmaschine"]
        response = client.get("/api/system")

    assert response.status_code == 200
