"""`GET /api/events`: one poller reads the files, every client gets changes.

The poller's cost on the Pi does not grow with the number of phones. Each
client gets a snapshot of every event on connect, then only what changed;
FastAPI sends a keep-alive comment after 15 s without an event.
"""

import asyncio
import logging
from collections.abc import AsyncIterable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from zeitmaschine.core.scenes.catalog import Catalog
from zeitmaschine.web.scenes import SceneSummary, scene_summaries
from zeitmaschine.web.status import StatusReader, SystemStatus
from zeitmaschine.web.status import read_system as probe_system
from zeitmaschine.web.system import System

logger = logging.getLogger(__name__)

STATUS_PERIOD_S = 1.0
SYSTEM_PERIOD_S = 5.0
# Not None, which an event value may be.
_NOTHING = object()


class EventHub:  # pylint: disable=too-many-instance-attributes
    """The latest value of each event, and the clients waiting for changes.

    Clients are woken through one asyncio.Event each, and each sends what
    differs from what it sent last, so a slow client skips stale values
    instead of queueing them.
    """

    def __init__(
        self,
        reader: StatusReader,
        catalog: Catalog,
        system: System,
        status_period_s: float = STATUS_PERIOD_S,
    ) -> None:
        self._reader = reader
        self._catalog = catalog
        self._system = system
        self._status_period_s = status_period_s
        self._system_status: SystemStatus | None = None
        self._latest: dict[str, Any] = {}
        self._closing = False
        # Reader and catalog are not thread-safe; the poller and
        # refresh_status() take turns.
        self._status_lock = asyncio.Lock()
        self.clients: set[asyncio.Event] = set()

    def latest(self, name: str) -> Any:
        """The current value of an event; None before the first."""
        return self._latest.get(name)

    def publish(self, name: str, value: Any) -> None:
        """Set an event's value; wakes the clients if it changed."""
        if self._latest.get(name) == value:
            return
        self._latest[name] = value
        for wake in self.clients:
            wake.set()

    def close(self) -> None:
        """End every client's stream, so a stop need not wait for them."""
        self._closing = True
        for wake in self.clients:
            wake.set()

    async def poll(self) -> None:
        """Read everything once; done before the first client connects."""
        self._system_status = await asyncio.to_thread(
            probe_system, self._system
        )
        await self._poll_status()

    async def run(self) -> None:
        """Poll until cancelled: status every period, the system less often."""
        loop = asyncio.get_running_loop()
        next_system = loop.time() + SYSTEM_PERIOD_S
        while True:
            await asyncio.sleep(self._status_period_s)
            try:
                # None: the first probe failed.
                if self._system_status is None or loop.time() >= next_system:
                    next_system = loop.time() + SYSTEM_PERIOD_S
                    self._system_status = await asyncio.to_thread(
                        probe_system, self._system
                    )
                await self._poll_status()
            except Exception:  # pylint: disable=broad-exception-caught
                # One bad read must not end the stream for every client.
                logger.exception("status poll failed")

    async def refresh_status(self) -> None:
        """Poll status and scenes now, so phones see a change at once."""
        try:
            await self._poll_status()
        except Exception:  # pylint: disable=broad-exception-caught
            # The change is made; the next poll will show it.
            logger.exception("status poll failed")

    async def stream(self) -> AsyncIterable[ServerSentEvent]:
        """A client's events until it disconnects or the hub closes."""
        wake = asyncio.Event()
        self.clients.add(wake)
        sent: dict[str, Any] = {}
        try:
            while not self._closing:
                wake.clear()
                for name, value in list(self._latest.items()):
                    if sent.get(name, _NOTHING) != value:
                        sent[name] = value
                        yield ServerSentEvent(event=name, data=value)
                await wake.wait()
        finally:
            self.clients.discard(wake)

    async def _poll_status(self) -> None:
        async with self._status_lock:
            # Scenes first: a status that cannot be built must not keep
            # the scene list from the phones.
            scenes = await asyncio.to_thread(self._read_scenes)
            self.publish("scenes", scenes)
            status = await asyncio.to_thread(
                self._reader.read, self._system_status
            )
            self.publish("status", status)

    def _read_scenes(self) -> list[SceneSummary]:
        # The status is read from this refresh too: one catalog, one read.
        self._catalog.refresh()
        return scene_summaries(self._catalog)


router = APIRouter(prefix="/api")


@router.get("/events", response_class=EventSourceResponse)
async def events(request: Request) -> AsyncIterable[ServerSentEvent]:
    """Named events `status` (a Status) and `scenes` (a list of scenes).

    The payloads are those of `GET /api/status` and the scene list.
    """
    async for event in request.app.state.hub.stream():
        yield event
