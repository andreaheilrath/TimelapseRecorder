"""Connectivity probes: a phone joining the Pi's hotspot hears "online",
so no sign-in sheet pops up; Android gets as far as it can (see below).

When a phone joins a WLAN, its OS fetches a known probe URL and expects a
known "online" answer. The hotspot's DNS sends every name to the Pi, so
the probe lands here, and each gets the answer its OS expects. Anything
else makes the phone think it is behind a captive portal: iOS then opens
a sign-in sheet on every join, a mini browser that closes on an app
switch and whose "Cancel" can drop the WLAN, and Android, seeing no
internet, may send traffic over mobile data, where the Pi is out of
reach. People open the interface by the QR code or the .local name
instead (pi.network.local_name).

Android only goes as far as "partial connectivity": its HTTPS probe
finds no TLS server on the Pi, which no answer here can change
(NetworkMonitor.sendParallelHttpProbes in AOSP's NetworkStack). Such a
network is not validated: with mobile data on, Android may keep that as
the default until the user accepts the limited connection.

The bodies are the bytes the real probe servers send (fetched from
captive.apple.com, connectivitycheck.gstatic.com, www.msftconnecttest.com,
www.msftncsi.com and detectportal.firefox.com, December 2026). Only these
paths answer, in any case, whatever the Host header says.
"""

import ipaddress

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from starlette.routing import Match
from starlette.types import Scope

_APPLE = (
    b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>\n"
)
_FIREFOX = (
    b'<meta http-equiv="refresh" content="0;url='
    b'https://support.mozilla.org/kb/captive-portal"/>'
)

# Path: status, body and media type of the real server's "online" answer.
ONLINE_ANSWERS: dict[str, tuple[int, bytes, str | None]] = {
    # Android, Chrome
    "/generate_204": (204, b"", None),
    "/gen_204": (204, b"", None),
    # Apple
    "/hotspot-detect.html": (200, _APPLE, "text/html"),
    "/library/test/success.html": (200, _APPLE, "text/html"),
    # Windows
    "/connecttest.txt": (200, b"Microsoft Connect Test", "text/plain"),
    "/ncsi.txt": (200, b"Microsoft NCSI", "text/plain"),
    # Firefox
    "/canonical.html": (200, _FIREFOX, "text/html"),
    "/success.txt": (200, b"success\n", "text/plain"),
}
# Windows opens this one in a browser when it does find a portal: it
# leads to the interface.
REDIRECT_PATHS = ("/redirect",)
PROBE_PATHS = (*ONLINE_ANSWERS, *REDIRECT_PATHS)


class _AnyCase(APIRoute):
    """A route whose lower-case path matches in any case: Apple's probes
    vary it."""

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        # Only for matching; the request keeps its path.
        return super().matches({**scope, "path": scope["path"].lower()})


async def answer_online(request: Request) -> Response:
    """The answer the probe's real server gives when online."""
    status, body, media_type = ONLINE_ANSWERS[request.url.path.lower()]
    return Response(
        body,
        status_code=status,
        media_type=media_type,
        # The phone must probe again on its next join, not reuse this.
        headers={"Cache-Control": "no-store"},
    )


async def redirect_to_interface(request: Request) -> Response:
    """302 to the interface at the address the request arrived on."""
    return interface_redirect(request.scope.get("server"))


def is_probe(path: str) -> bool:
    """path is one of the probe paths, in any case."""
    return path.lower() in PROBE_PATHS


def interface_redirect(server: tuple[str, int] | None) -> Response:
    """302 to the interface at ASGI's server address; 404 without one."""
    address = local_address(server)
    if address is None:
        return JSONResponse({"detail": "Not Found"}, 404)
    return RedirectResponse(
        f"http://{address}/",
        status_code=302,
        # The phone must probe again on its next join, not reuse this.
        headers={"Cache-Control": "no-store"},
    )


def local_address(server: tuple[str, int] | None) -> str | None:
    """host[:port] for a URL, from ASGI's server; None if not an IP.

    None too for a link-local address or one with a zone id: a URL cannot
    carry the zone, and without it the address names no single machine.
    """
    if server is None:
        return None
    host, port = server
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id is not None:
            return None
        if address.ipv4_mapped:
            address = address.ipv4_mapped
    if address.is_link_local:
        return None
    text = f"[{address}]" if address.version == 6 else str(address)
    return text if port == 80 else f"{text}:{port}"


router = APIRouter(route_class=_AnyCase)
for _path in PROBE_PATHS:
    router.add_api_route(
        _path,
        answer_online if _path in ONLINE_ANSWERS else redirect_to_interface,
        methods=["GET", "HEAD"],
        # Not part of the API: openapi.json and the client stay unchanged.
        include_in_schema=False,
    )
