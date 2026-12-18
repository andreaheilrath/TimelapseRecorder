"""The web service: API routers, the event poller and the built frontend.

A separate process from player and recorder, so it cannot disturb them
(P1, P5); its file I/O runs in threads, off the event loop. It reaches no
other host: no telemetry, no docs UI from a CDN.
"""

import asyncio
import contextlib
import ipaddress
import logging
import re
import socket
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from zeitmaschine.core.config import Config
from zeitmaschine.core.scenes import trash
from zeitmaschine.core.scenes.catalog import Catalog
from zeitmaschine.web import camera, captive
from zeitmaschine.web import clock as clock_api
from zeitmaschine.web import events, player, recording, scenes, status
from zeitmaschine.web import system as system_api
from zeitmaschine.web import trash as trash_api
from zeitmaschine.web.buttons import BOOT_CONFIG
from zeitmaschine.web.events import STATUS_PERIOD_S, EventHub
from zeitmaschine.web.status import StatusReader
from zeitmaschine.web.system import System
from zeitmaschine.web.thumbs import Thumbs
from zeitmaschine.web.trash import TrashList

logger = logging.getLogger(__name__)

# Built by `./tool.sh web-build` (step 5.4).
STATIC_DIR = Path(__file__).parent / "static"

PLACEHOLDER = """<!doctype html>
<html lang="de">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Zeitmaschine</title>
<p>Die Weboberfläche ist noch nicht gebaut.</p>
</html>
"""


def create_app(  # pylint: disable=too-many-arguments
    config: Config,
    system: System,
    *,
    static_dir: Path = STATIC_DIR,
    status_period_s: float = STATUS_PERIOD_S,
    clock: Callable[[], float] = time.time,
    boot_config: Path = BOOT_CONFIG,
) -> FastAPI:
    """The app; clock is the machine's wall clock and boot_config the Pi's
    config.txt with the buttons' pins, both injected for tests."""
    # One catalog for status, scene list and thumbnails, refreshed by the
    # poller; hidden scenes are listed here (S11).
    catalog = Catalog(config.data_dir, wall_clock=clock, include_hidden=True)
    hub = EventHub(
        StatusReader(config, catalog, clock), catalog, system, status_period_s
    )

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Purges cut short take space that no list shows.
        sweeping = asyncio.create_task(
            asyncio.to_thread(trash.sweep, config.data_dir)
        )
        try:
            await hub.poll()
        except Exception:  # pylint: disable=broad-exception-caught
            # The poller keeps trying; until it succeeds the status is 503.
            logger.exception("first status poll failed")
        poller = asyncio.create_task(hub.run())
        try:
            yield
        finally:
            poller.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await poller
            await sweeping

    app = FastAPI(
        title="Zeitmaschine",
        lifespan=lifespan,
        # The docs pages load their scripts from a CDN.
        docs_url=None,
        redoc_url=None,
        telemetry={"tracing": False, "metrics": False, "logs": False},
        # Operation ids become the frontend's hook names (getStatus).
        generate_unique_id_function=_route_name,
    )
    app.state.config = config
    app.state.clock = clock
    app.state.system = system
    app.state.boot_config = boot_config
    app.state.hub = hub
    app.state.catalog = catalog
    app.state.thumbs = Thumbs()
    app.state.trash = TrashList(config.data_dir)
    app.add_middleware(_own_pages_only)
    app.include_router(status.router)
    app.include_router(events.router)
    app.include_router(recording.router)
    app.include_router(scenes.router)
    app.include_router(trash_api.router)
    app.include_router(camera.router)
    app.include_router(system_api.router)
    app.include_router(clock_api.router)
    app.include_router(player.router)
    app.include_router(captive.router)

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        _: Request, error: RequestValidationError
    ) -> JSONResponse:
        # As FastAPI's own, but without echoing each bad input: a NaN or
        # infinity from the body cannot be written back as JSON (a 500).
        errors = [
            {key: value for key, value in item.items() if key != "input"}
            for item in error.errors()
        ]
        return JSONResponse(
            status_code=422, content={"detail": jsonable_encoder(errors)}
        )

    @app.get("/api/health")
    async def get_health() -> Health:
        """Answers while the service runs."""
        return Health(ok=True)

    app.mount("/", _Frontend(directory=static_dir, check_dir=False, html=True))
    return app


class Health(BaseModel):
    """The service answers."""

    ok: bool


def _route_name(route: APIRoute) -> str:
    return route.name


class Server(uvicorn.Server):
    """Ends the event streams as soon as a stop begins.

    uvicorn waits for open responses before the lifespan's shutdown, and
    an event stream never ends by itself: without this, a stop with phones
    connected would wait out the graceful timeout and cancel them.
    """

    async def shutdown(
        self, sockets: list[socket.socket] | None = None
    ) -> None:
        self.config.app.state.hub.close()
        await super().shutdown(sockets)


def _own_pages_only(app: ASGIApp) -> ASGIApp:
    """Refuses /api requests that the app's own pages did not send, and
    sends page loads under a foreign host name to the local address.

    Only the WLAN password guards the machine (decision 2), so any page a
    phone on the WLAN opens could otherwise power it off with a plain form
    post. Another site cannot add a custom header without a CORS preflight,
    which this app never answers. A site re-resolved to the machine's
    address (DNS rebinding) counts as same-origin, but still sends its own
    name as Host: /api answers it 403 for every method. A page loaded under
    a foreign name (a hotspot DNS answer, a router's name) is redirected to
    the address, so its own /api requests then name this machine
    (decision 17).
    """

    async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
        answer = _answer(scope) if scope["type"] == "http" else None
        if answer is None:
            await app(scope, receive, send)
        else:
            await answer(scope, receive, send)

    return guarded


def _answer(scope: Scope) -> Response | None:
    """The guard's answer in place of the app's; None if it may pass."""
    path: str = scope["path"]
    headers = Headers(scope=scope)
    own = _own_host(headers.get("host", ""))
    if path == "/api" or path.startswith("/api/"):
        refusal = _refusal(scope["method"], headers, own)
        return (
            None if refusal is None else JSONResponse({"detail": refusal}, 403)
        )
    if own or scope["method"] not in {"GET", "HEAD"} or captive.is_probe(path):
        return None
    return captive.interface_redirect(scope.get("server"))


def _refusal(method: str, headers: Headers, own: bool) -> str | None:
    """Why an /api request is refused; None if it may pass."""
    if not own:
        return "Abgelehnt: Die Anfrage nennt einen fremden Rechnernamen."
    if method in {"GET", "HEAD", "OPTIONS"}:
        return None
    if headers.get("x-zeitmaschine") != "1":
        return "Abgelehnt: Die Anfrage kommt nicht von der Weboberfläche."
    return None


# A Host header: name[:port] or [IPv6][:port], the port digits only.
_HOST = re.compile(
    r"(?:\[(?P<ipv6>[^\]]+)\]|(?P<name>[^\s:@/#?\\\[\]]+))(?::\d+)?"
)


def _own_host(host: str) -> bool:
    """host (from the Host header) names this machine: an address,
    localhost, or its host name with or without .local."""
    match = _HOST.fullmatch(host)
    if match is None:
        return False
    if match["ipv6"] is not None:
        try:
            ipaddress.IPv6Address(match["ipv6"])
        except ValueError:
            return False
        return True
    name = match["name"].lower()
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        host = socket.gethostname().lower().removesuffix(".local")
        # The full host name, or its first label, as in local_name's
        # http://<first label>.local/ the System page links to.
        own = {host, host.split(".", 1)[0]}
        return name == "localhost" or name.removesuffix(".local") in own


class _Frontend(StaticFiles):
    """The built frontend; a path it does not know answers index.html.

    The frontend routes on the client, so a reload on /szenen must load
    the app. Unknown /api and /assets paths stay a 404: an old cached
    index.html asking for replaced assets must not get HTML as script.
    """

    async def check_config(self) -> None:
        """A missing folder is no error: get_response answers PLACEHOLDER."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        assert self.directory is not None
        if not await asyncio.to_thread(Path(self.directory).is_dir):
            return HTMLResponse(PLACEHOLDER)
        asset = path.startswith("assets/")
        try:
            response = await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or asset:
                raise
            response = await super().get_response("index.html", scope)
        # Asset names carry a content hash; index.html names the current
        # ones, so a phone must ask for it again after an update.
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if asset else "no-cache"
        )
        return response
