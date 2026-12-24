"""Ending the move, and what the server does when it stops."""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from app_rig import RATE, AppRig, open_app, tunes, until, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube
from sqlalchemy import Engine

from segue.api import migration
from segue.config import Settings
from segue.db import erase_deleted

pytestmark = pytest.mark.anyio

STILL_BUSY = "The worker is still finishing its last step. Try again in a minute."


@pytest.fixture
async def rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake_spotify: FakeSpotify,
    fake_youtube: FakeYouTube,
) -> AsyncIterator[AppRig]:
    async with open_app(settings, clock, http, internet, fake_spotify, fake_youtube) as made:
        yield made


async def pause_in_a_request(rig: AppRig) -> asyncio.Event:
    """Paused by the user, but the worker still waits for YouTube's answer until this is set."""
    rig.likes(tunes(12))
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    paused, answered = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        await rig.post("/migration/pause")
        paused.set()
        await answered.wait()

    rig.at_next(RATE, hold, "POST")
    await rig.post("/migration/start")
    await paused.wait()
    return answered


async def test_the_end_waits_for_the_last_step(rig: AppRig) -> None:
    answered = await pause_in_a_request(rig)
    ending = asyncio.create_task(rig.post("/finish"))
    await asyncio.sleep(0.02)
    assert not ending.done()
    answered.set()
    assert await ending == {"google_access_revoked": True, "restart_needed": False}
    move = await rig.get("/migration")
    assert (move["cleaned_up"], move["report"]["songs_moved"]) == (True, 6)  # the last one too
    by_hand = await rig.get("/by-hand")
    assert [one["name"] for one in by_hand] == tunes(12)[6:]


async def test_the_end_does_not_wait_for_ever(rig: AppRig) -> None:
    answered = await pause_in_a_request(rig)
    with patch.object(migration, "IDLE_WITHIN", 0.02):
        assert await rig.refusal("/finish") == STILL_BUSY
    assert not (await rig.get("/migration"))["cleaned_up"]
    assert rig.youtube.refresh_tokens
    answered.set()
    await rig.app.state.runner.idle()
    await rig.post("/finish")


async def test_ending_and_going_on_at_the_same_time(rig: AppRig) -> None:
    titles = tunes(12)
    rig.likes(titles)
    await rig.started()
    await until(lambda: len(rig.sent_likes()) == 7)
    await rig.post("/migration/pause")
    (ended, ending), (resumed, _), (again, repeated) = await rig.at_once(
        ("/finish", None), ("/migration/resume", None), ("/finish", None)
    )
    if resumed == 200:
        assert (ended, again) == (409, 409)
        assert ending["detail"] == repeated["detail"] == "Pause the move first."
        await rig.until_state("finished")
        assert rig.youtube.like_order == [video_id(title) for title in titles]
    else:
        assert (resumed, ended, again) == (409, 200, 200)
        sent = len(rig.sent_likes())
        await asyncio.sleep(0.02)
        assert len(rig.sent_likes()) == sent


async def test_a_start_while_google_is_asked(rig: AppRig) -> None:
    """The user goes on in another window: then nothing is deleted."""
    rig.likes(tunes(12))
    await rig.started()
    await until(lambda: len(rig.sent_likes()) == 7)
    await rig.post("/migration/pause")
    answers: list[Any] = []

    async def go_on() -> None:
        answers.append(await rig.client.post("/api/migration/start"))

    rig.at_next("/revoke", go_on, "POST")
    response = await rig.client.post("/api/finish")
    move = await rig.get("/migration")
    assert (answers[0].status_code, response.status_code) in [(200, 409), (409, 200)]
    assert move["cleaned_up"] == (response.status_code == 200)


async def test_deleted_data_that_stays_until_the_next_start(rig: AppRig) -> None:
    rig.likes(tunes(6))
    await rig.finished()
    expected = {"google_access_revoked": True, "restart_needed": True}
    with patch("segue.worker.clean_up.erase_deleted", return_value=False):  # the file is in use
        assert await rig.post("/finish") == expected
    assert await rig.post("/finish") == expected
    move = await rig.get("/migration")
    assert (move["cleaned_up"], move["restart_needed"]) == (True, True)
    await rig.restart()
    assert (await rig.get("/migration"))["restart_needed"] is False
    assert await rig.post("/finish") == expected | {"restart_needed": False}


async def test_ending_twice_at_once(rig: AppRig) -> None:
    """Both would write the database file anew, and one of them would find it in use."""
    rig.likes(tunes(6))
    await rig.finished()

    def slowly(engine: Engine) -> bool:
        time.sleep(0.05)  # in a thread of its own
        return erase_deleted(engine)

    with patch("segue.worker.clean_up.erase_deleted", side_effect=slowly) as erase:
        answers = await rig.at_once(("/finish", None), ("/finish", None))
    assert answers == [(200, {"google_access_revoked": True, "restart_needed": False})] * 2
    assert erase.call_count == 1


async def test_ending_before_anything_was_moved(rig: AppRig) -> None:
    rig.likes(["One"])
    await rig.connect("spotify")
    await rig.read_library()
    answer = await rig.post("/finish")
    assert answer == {"google_access_revoked": False, "restart_needed": False}
    assert [one["name"] for one in await rig.get("/by-hand")] == ["One"]


async def test_ending_while_the_library_is_read(rig: AppRig) -> None:
    """The read loses its sign-in. The user must not be asked for a new one."""
    rig.likes(tunes(120), videos=False)
    await rig.connect("spotify")
    rig.at_next("/v1/me/tracks", lambda: rig.post("/finish"))
    await rig.post("/library/read", status=202)
    while (library := await rig.get("/library"))["reading"] is not None:
        await asyncio.sleep(0.001)
    assert library["lists"] == []
    assert library["problem"] == (
        "The move was ended while the library was being read, so nothing was saved."
    )


async def test_ending_after_the_last_page_was_read(rig: AppRig) -> None:
    rig.likes(tunes(3), videos=False)
    await rig.connect("spotify")
    rig.at_next("/v1/me/following", lambda: rig.post("/finish"))  # the last thing that is read
    await rig.post("/library/read", status=202)
    while (library := await rig.get("/library"))["reading"] is not None:
        await asyncio.sleep(0.001)
    assert (library["lists"], "ended" in library["problem"]) == ([], True)


async def test_open_pages_hear_about_the_end(rig: AppRig) -> None:
    rig.likes(tunes(12))
    await rig.started()
    await until(lambda: len(rig.sent_likes()) == 7)
    await rig.post("/migration/pause")
    await rig.app.state.runner.idle()
    stream = rig.app.state.events.subscribe()
    await rig.post("/finish")
    async with asyncio.timeout(5):
        event = await anext(stream)
    assert event == {"type": "state", "state": "finished", "reason": None}
