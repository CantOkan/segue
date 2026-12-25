"""Which song the worker is moving and which one it has moved last, for the line above the shelf."""

from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import ARTIST, RATE, Listener, Rig, limits, open_rig, until

from segue.config import Settings
from segue.worker.context import Latest

pytestmark = pytest.mark.anyio


@pytest.fixture
async def rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake_youtube: FakeYouTube,
) -> AsyncIterator[Rig]:
    async with open_rig(settings, clock, http, internet, fake_youtube) as made:
        yield made


def titles(latest: Latest) -> tuple[str | None, str | None]:
    """The song that moves and the one that has moved."""
    moving, moved = latest.moving, latest.moved
    return moving and moving.title, moved and moved.title


async def told(rig: Rig) -> list[tuple[str | None, str | None]]:
    """What one pass tells the interface, event by event."""
    listener = Listener(rig.events)
    await rig.runner.run_once()
    rig.events.publish({"type": "end"})
    await until(lambda: listener.seen[-1:] == [{"type": "end"}])
    found = [one["latest"] for one in listener.seen if one["type"] == "latest"]
    return [
        tuple(one[key] and one[key]["title"] for key in ("moving", "moved"))  # type: ignore[misc]
        for one in found
    ]


async def test_at_first_there_is_nothing_to_tell(rig: Rig) -> None:
    assert rig.runner.latest == Latest()


async def test_each_song_is_told_when_it_begins(rig: Rig) -> None:
    rig.library(["One", "Two"])
    assert await told(rig) == [("One", None), ("Two", "One"), (None, "Two")]
    assert titles(rig.runner.latest) == (None, "Two")


async def test_it_carries_the_artist_and_both_times(rig: Rig) -> None:
    rig.library(["One"])
    began = rig.clock.now
    seen: list[Latest] = []

    def slow(_: float) -> None:
        seen.append(rig.runner.latest)

    rig.on_sleep = slow
    rig.fake.fail_next_call("videos.rate", 503, "backendError")
    await rig.runner.run_once()
    moving = seen[0].moving
    assert moving is not None
    assert (moving.title, moving.artist, moving.at) == ("One", ARTIST, began)
    moved = rig.runner.latest.moved
    assert moved is not None
    assert (moved.title, moved.artist) == ("One", ARTIST)
    assert moved.at == rig.clock.now > began + timedelta(seconds=1)


async def test_a_song_that_did_not_get_there_has_not_moved(rig: Rig) -> None:
    rig.library(["One", "Two"])
    del rig.fake.videos[rig.video_id("Two")]
    assert await told(rig) == [("One", None), ("Two", "One"), (None, "One")]
    assert rig.status("Two") == "review"


async def test_at_the_end_of_the_day_no_song_moves(rig: Rig) -> None:
    """The next one has found its limit, and the searches that are left are for later days."""
    rig.library(["One", "Two", "Three"])
    rig.use(limits(writes=1))
    searched_ahead: list[tuple[str | None, str | None]] = []
    rig.on_sleep = lambda _: searched_ahead.append(titles(rig.runner.latest))
    assert await rig.runner.run_once() == "allowance"
    assert len(rig.fake.requests_to(RATE)) == 1
    assert titles(rig.runner.latest) == (None, "One")
    assert searched_ahead[-1] == (None, "One")  # the gap before the search for "Three"


async def test_a_pause_ends_it(rig: Rig) -> None:
    rig.library(["One", "Two"])
    rig.on_sleep = lambda _: rig.set_state("paused")  # before the search for "Two"
    assert await rig.runner.run_once() == "paused"
    assert titles(rig.runner.latest) == (None, "One")
