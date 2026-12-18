"""Connectivity probes: phones in the hotspot hear "online", no sign-in
sheet pops up (step 5.7a, changed to online answers)."""

import socket

import pytest
from fastapi.testclient import TestClient
from web_helpers import read_events

from zeitmaschine.core.config import Config
from zeitmaschine.core.scenes.format import write_data_version
from zeitmaschine.web.app import PLACEHOLDER, create_app
from zeitmaschine.web.captive import ONLINE_ANSWERS, PROBE_PATHS
from zeitmaschine.web.system import FakeSystem

SPA = '<!doctype html><html lang="de"><div id="root"></div></html>'

# The address the request arrived on (base_url) and the redirect it gets.
LOCAL_ADDRESSES = [
    ("http://192.168.4.1", "http://192.168.4.1/"),
    ("http://[fd00::1]", "http://[fd00::1]/"),
    ("http://[::ffff:192.168.4.1]", "http://192.168.4.1/"),
    ("http://192.168.4.1:8000", "http://192.168.4.1:8000/"),
]

APPLE = (
    b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>\n"
)
FIREFOX = (
    b'<meta http-equiv="refresh" content="0;'
    b'url=https://support.mozilla.org/kb/captive-portal"/>'
)
# Each probe and the real server's online answer, written out here so a
# typo in captive.py cannot pass: status, body, media type.
ONLINE = [
    ("/generate_204", 204, b"", None),
    ("/gen_204", 204, b"", None),
    ("/hotspot-detect.html", 200, APPLE, "text/html"),
    ("/library/test/success.html", 200, APPLE, "text/html"),
    ("/connecttest.txt", 200, b"Microsoft Connect Test", "text/plain"),
    ("/ncsi.txt", 200, b"Microsoft NCSI", "text/plain"),
    ("/canonical.html", 200, FIREFOX, "text/html"),
    ("/success.txt", 200, b"success\n", "text/plain"),
]


@pytest.fixture(autouse=True)
def fixture_host_name(monkeypatch):
    """The machine's host name, as on the Pi."""
    monkeypatch.setattr(socket, "gethostname", lambda: "zeitmaschine")


def make_app(data_dir, static_dir):
    """The app over data_dir; its poller never ticks by itself."""
    write_data_version(data_dir)
    return create_app(
        Config(data_dir),
        FakeSystem(),
        static_dir=static_dir,
        status_period_s=3600.0,
        boot_config=data_dir / "none",
    )


@pytest.fixture(name="app")
def fixture_app(tmp_path):
    """The app with a built frontend, so a fallback would answer SPA."""
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(SPA, encoding="utf-8")
    return make_app(tmp_path, static_dir)


def request(app, method, path, *, base_url="http://192.168.4.1", **kwargs):
    """One request to app, arriving at base_url; redirects not followed."""
    with TestClient(app, base_url=base_url, follow_redirects=False) as client:
        return client.request(method, path, **kwargs)


@pytest.mark.parametrize("path, status, body, media_type", ONLINE)
def test_probe_gets_the_online_answer(app, path, status, body, media_type):
    response = request(app, "GET", path)

    assert response.status_code == status
    assert response.content == body
    if media_type is None:
        assert "content-type" not in response.headers
    else:
        assert response.headers["content-type"].split(";")[0] == media_type
    assert response.headers["cache-control"] == "no-store"
    assert "location" not in response.headers


def test_every_online_probe_is_tested():
    assert sorted(ONLINE_ANSWERS) == sorted(path for path, *_ in ONLINE)


@pytest.mark.parametrize("path, status, _body, _media_type", ONLINE)
def test_probe_answers_head_too(app, path, status, _body, _media_type):
    response = request(app, "HEAD", path)

    assert response.status_code == status
    assert "location" not in response.headers


@pytest.mark.parametrize("path, status, body, _media_type", ONLINE)
def test_probe_matches_in_any_case(app, path, status, body, _media_type):
    for variant in [path.upper(), path.title()]:
        response = request(app, "GET", variant)

        assert response.status_code == status, variant
        assert response.content == body, variant


@pytest.mark.parametrize(
    "host",
    [
        "captive.apple.com",
        "connectivitycheck.gstatic.com",
        "zeitmaschine.local",
        "192.168.4.1",
    ],
)
def test_probe_answers_online_whatever_the_host(app, host):
    for path, status, body, _ in ONLINE:
        response = request(app, "GET", path, headers={"Host": host})

        assert response.status_code == status, path
        assert response.content == body, path


@pytest.mark.parametrize("base_url, location", LOCAL_ADDRESSES)
@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_windows_redirect_page_leads_to_the_interface(
    app, method, base_url, location
):
    response = request(
        app,
        method,
        "/redirect",
        base_url=base_url,
        headers={"Host": "www.msftconnecttest.com"},
    )

    assert response.status_code == 302
    assert response.headers["location"] == location
    assert response.headers["cache-control"] == "no-store"


def test_probe_answers_online_without_a_local_address(app):
    async def no_server(scope, receive, send):
        await app({**scope, "server": None}, receive, send)

    response = request(no_server, "GET", "/generate_204")

    assert response.status_code == 204


@pytest.mark.parametrize(
    "server",
    [
        ("fe80::1%wlan0", 80),
        ("fd00::1%wlan0", 80),
        ("fe80::1", 80),
        ("169.254.10.20", 80),
        ("::ffff:169.254.10.20", 8000),
    ],
)
def test_redirect_on_a_link_local_or_zoned_address_is_a_404(app, server):
    async def arrived_on(scope, receive, send):
        await app({**scope, "server": server}, receive, send)

    response = request(arrived_on, "GET", "/redirect")

    assert response.status_code == 404
    assert "location" not in response.headers


def test_redirect_without_a_local_address_is_a_404(app):
    async def no_server(scope, receive, send):
        await app({**scope, "server": None}, receive, send)

    response = request(no_server, "GET", "/redirect")

    assert response.status_code == 404
    assert "location" not in response.headers


def test_probe_answers_without_a_static_build(tmp_path):
    app = make_app(tmp_path, tmp_path / "no-static")

    response = request(app, "GET", "/hotspot-detect.html")

    assert response.status_code == 200
    assert response.content == APPLE


def test_health_is_unchanged(app):
    response = request(app, "GET", "/api/health")

    assert response.status_code == 200
    assert response.json() == {"ok": True}


@pytest.mark.parametrize("path", ["/", "/unknown", "/generate_204/x"])
def test_other_paths_still_answer_the_spa(app, path):
    response = request(app, "GET", path)

    assert response.status_code == 200
    assert response.text == SPA


FOREIGN_HOSTS = ["zeitmaschine.fritz.box", "connectivitycheck.gstatic.com"]


@pytest.mark.parametrize("host", FOREIGN_HOSTS)
@pytest.mark.parametrize("method", ["GET", "HEAD"])
@pytest.mark.parametrize("path", ["/", "/szenen", "/unknown"])
def test_page_under_a_foreign_host_redirects_to_the_local_address(
    app, path, method, host
):
    response = request(app, method, path, headers={"Host": host})

    assert response.status_code == 302
    assert response.headers["location"] == "http://192.168.4.1/"
    assert response.headers["cache-control"] == "no-store"


def test_page_without_a_host_redirects_to_the_local_address(app):
    async def no_host(scope, receive, send):
        if scope["type"] == "http":
            headers = [(k, v) for k, v in scope["headers"] if k != b"host"]
            scope = {**scope, "headers": headers}
        await app(scope, receive, send)

    response = request(no_host, "GET", "/")

    assert response.status_code == 302
    assert response.headers["location"] == "http://192.168.4.1/"


def test_page_under_a_foreign_host_without_a_local_address_is_a_404(app):
    async def no_server(scope, receive, send):
        await app({**scope, "server": None}, receive, send)

    response = request(
        no_server, "GET", "/", headers={"Host": FOREIGN_HOSTS[0]}
    )

    assert response.status_code == 404
    assert "location" not in response.headers


@pytest.mark.parametrize(
    "host",
    ["192.168.4.1", "localhost:5173", "192.168.178.23:8000", "zeitmaschine"],
)
def test_own_host_gets_page_api_and_changes(app, host):
    headers = {"Host": host}
    with TestClient(app, base_url="http://192.168.4.1") as client:
        page = client.get("/", headers=headers)
        api = client.get("/api/status", headers=headers)
        with client.stream("GET", "/api/events", headers=headers) as stream:
            name, _ = next(read_events(stream))
        change = client.post(
            "/api/system/shutdown",
            headers=headers | {"X-Zeitmaschine": "1"},
        )

    assert page.status_code == 200
    assert page.text == SPA
    assert api.status_code == 200
    assert name
    assert change.status_code == 202
    assert app.state.system.actions == ["shutdown"]


@pytest.mark.parametrize("host", FOREIGN_HOSTS)
@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/api/status"),
        ("GET", "/api/events"),
        ("HEAD", "/api/health"),
        ("POST", "/api/system/shutdown"),
    ],
)
def test_api_under_a_foreign_host_is_refused(app, method, path, host):
    response = request(
        app,
        method,
        path,
        headers={"Host": host, "X-Zeitmaschine": "1"},
    )

    assert response.status_code == 403
    if method != "HEAD":
        assert "fremden Rechnernamen" in response.json()["detail"]
    assert not app.state.system.actions


def test_root_without_a_static_build_answers_the_placeholder(tmp_path):
    app = make_app(tmp_path, tmp_path / "no-static")

    response = request(app, "GET", "/")

    assert response.status_code == 200
    assert response.text == PLACEHOLDER


def test_unknown_api_path_is_still_a_404(app):
    assert request(app, "GET", "/api/unknown").status_code == 404


def test_post_to_a_probe_path_is_not_redirected(app):
    response = request(app, "POST", "/generate_204")

    assert response.status_code == 405
    assert "location" not in response.headers


def test_probes_stay_out_of_the_openapi_schema(app):
    paths = {path.lower() for path in app.openapi()["paths"]}

    assert paths.isdisjoint(PROBE_PATHS)
