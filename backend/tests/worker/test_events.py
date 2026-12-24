import asyncio
import gc
from typing import Any

import pytest

from segue.worker.events import QUEUE_SIZE, Events

pytestmark = pytest.mark.anyio


def number(n: int) -> dict[str, Any]:
    return {"type": "song", "id": n, "status": "moved"}


async def test_events_arrive_from_the_moment_of_subscribing() -> None:
    events = Events()
    events.publish(number(1))
    stream = events.subscribe()
    events.publish(number(2))  # before anyone asked for the first event
    events.publish(number(3))
    assert await anext(stream) == number(2)
    assert await anext(stream) == number(3)
    waiting = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0)
    events.publish(number(4))
    assert await waiting == number(4)


async def test_each_subscriber_has_its_own_copy() -> None:
    events = Events()
    first, second = events.subscribe(), events.subscribe()
    event = number(1)
    events.publish(event)
    event["id"] = 99
    got = await anext(first)
    got["id"] = 100
    assert await anext(second) == number(1)


async def test_a_slow_subscriber_loses_the_oldest_events() -> None:
    events = Events()
    slow = events.subscribe()
    for n in range(QUEUE_SIZE + 5):
        events.publish(number(n))
    got = [(await anext(slow))["id"] for _ in range(QUEUE_SIZE)]
    assert got == list(range(5, QUEUE_SIZE + 5))


async def test_leaving_removes_the_subscriber() -> None:
    events = Events()

    async def read() -> None:
        async for _ in events.subscribe():
            pass

    task = asyncio.create_task(read())
    await asyncio.sleep(0)
    assert events.subscribers == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert events.subscribers == 0

    events.publish(number(1))  # to nobody
    stream = events.subscribe()
    events.publish(number(2))
    async for _ in stream:
        break
    await stream.aclose()  # type: ignore[attr-defined]
    assert events.subscribers == 0


async def test_a_subscriber_that_never_read_is_forgotten() -> None:
    events = Events()
    stream = events.subscribe()
    assert events.subscribers == 1
    del stream
    gc.collect()
    assert events.subscribers == 0


async def test_closing_ends_every_subscription() -> None:
    events = Events()
    reading, behind, full = events.subscribe(), events.subscribe(), events.subscribe()
    waiting = asyncio.ensure_future(anext(reading))
    await asyncio.sleep(0)
    for n in range(QUEUE_SIZE):
        events.publish(number(n))
    assert await waiting == number(0)
    events.close()
    assert [event async for event in behind][-1] == number(QUEUE_SIZE - 1)  # what was sent first
    assert len([event async for event in full]) == QUEUE_SIZE - 1  # no room for one more
    assert [event async for event in events.subscribe()] == []  # too late
    await reading.aclose()  # type: ignore[attr-defined]
    assert events.subscribers == 0
