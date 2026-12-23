"""Live progress for the interface."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from weakref import WeakSet

QUEUE_SIZE = 1_000  # a page that is still open reads far quicker than the worker writes


class Events:
    """Passes each event on to everyone who is subscribed at that moment.

    `publish` never waits: a subscriber that does not keep up loses its oldest events.
    Use it from the event loop only.
    """

    def __init__(self) -> None:
        # Weak, so that a subscription nobody ever read from is forgotten too.
        self._queues: WeakSet[asyncio.Queue[dict[str, Any]]] = WeakSet()

    @property
    def subscribers(self) -> int:
        return len(self._queues)

    def publish(self, event: dict[str, Any]) -> None:
        for queue in self._queues:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(dict(event))

    def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        """Every event from this call on, until the reader stops or is cancelled."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(QUEUE_SIZE)
        self._queues.add(queue)
        return self._read(queue)

    async def _read(self, queue: asyncio.Queue[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
        try:
            while True:
                yield await queue.get()
        finally:
            self._queues.discard(queue)
