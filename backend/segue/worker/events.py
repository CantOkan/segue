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
        self._queues: WeakSet[asyncio.Queue[dict[str, Any] | None]] = WeakSet()
        self._is_closed = False

    @property
    def subscribers(self) -> int:
        return len(self._queues)

    def publish(self, event: dict[str, Any]) -> None:
        for queue in self._queues:
            _put(queue, dict(event))

    def close(self) -> None:
        """End every subscription, also those still to come: the app is about to stop."""
        self._is_closed = True
        for queue in self._queues:
            _put(queue, None)

    def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        """Every event from this call on, until the reader stops or is cancelled, or `close`."""
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(QUEUE_SIZE)
        self._queues.add(queue)
        if self._is_closed:
            _put(queue, None)
        return self._read(queue)

    async def _read(
        self, queue: asyncio.Queue[dict[str, Any] | None]
    ) -> AsyncIterator[dict[str, Any]]:
        try:
            while (event := await queue.get()) is not None:
                yield event
        finally:
            self._queues.discard(queue)


def _put(queue: asyncio.Queue[dict[str, Any] | None], event: dict[str, Any] | None) -> None:
    if queue.full():
        queue.get_nowait()
    queue.put_nowait(event)
