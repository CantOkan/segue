"""Without a way to the internet nothing is lost, nothing fails, nothing is paused and nothing is
charged, however long it lasts."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

import httpx
import pytest
from conftest import StepClock, connect_spotify
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.spotify import song as spotify_song
from fakes.youtube import FakeYouTube, SimulatedCrash
from helpers import (
    ARTIST,
    PLAYLISTS,
    RATE,
    VIDEOS,
    Listener,
    Rig,
    around,
    ends,
    limits,
    moved,
    open_rig,
    running,
    tunes,
    until,
)
from sqlalchemy import select, update

from segue.config import Settings
from segue.library import save_library
from segue.models import AllowanceDay, Connection, Match, Track, Write
from segue.planner.writes import sync_writes
from segue.sources.spotify import Spotify
from segue.targets.youtube import YOUTUBE_LIMITS

pytestmark = pytest.mark.anyio

MINUTE = 60
SOON = 60  # real seconds; three days without a connection are 4,320 rounds
OUTAGES = [6 * MINUTE, 11 * MINUTE, 3 * 24 * 60 * MINUTE]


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


def hosts(rig: Rig) -> list[str]:
    addresses = (rig.settings.youtube_api_url, rig.settings.google_oauth_url)
    return [urlparse(address).hostname or "" for address in addresses]


def go_offline(
    rig: Rig, seconds: float, error: type[httpx.TransportError] = httpx.ConnectError
) -> list[float]:
    """No way to Google for so long. Returns when each try was made, in minutes from now."""
    begin, tries = rig.clock(), list[float]()
    handle = rig.internet.handle_async_request

    async def cut(request: httpx.Request) -> httpx.Response:
        passed = (rig.clock() - begin).total_seconds()
        if request.url.host in hosts(rig) and passed < seconds:
            tries.append(passed / MINUTE)
            raise error("no way", request=request)
        return await handle(request)

    rig.internet.handle_async_request = cut  # type: ignore[method-assign]
    return tries


def is_charged_for_what_arrived(rig: Rig) -> bool:
    with rig.sessions() as session:
        days = session.scalars(select(AllowanceDay)).all()
    charged = [(day.searches, day.read_units, day.write_units) for day in days]
    received = [(rig.fake.searches, rig.fake.read_units, rig.fake.write_units)]
    return [sum(kind) for kind in zip(*charged, strict=True)] == [*received[0]]


async def goes_on_by_itself(rig: Rig, state: str, until_state: str) -> list[str | None]:
    """Run the loop to the end without anybody's help. Returns what it waited for on the way."""
    listener, waited = Listener(rig.events), list[str | None]()
    asleep = rig.on_sleep

    def note(seconds: float) -> None:
        if seconds == 60:
            waited.append(rig.runner.waiting_for)
        if asleep is not None:
            asleep(seconds)

    rig.on_sleep = note
    rig.set_state(state)
    async with running(rig):
        await until(lambda: rig.migration()[0] == until_state, seconds=SOON)
    states = [event["state"] for event in await listener.stop() if event["type"] == "state"]
    assert "paused" not in states
    assert is_charged_for_what_arrived(rig)
    return waited


# ---- for a while, in each state


@pytest.mark.parametrize(
    "seconds,error",
    [*((seconds, httpx.ConnectError) for seconds in OUTAGES), (OUTAGES[0], httpx.ConnectTimeout)],
)
async def test_the_song_test_waits(rig: Rig, seconds: float, error: Any) -> None:
    rig.library(tunes(12))
    tries = go_offline(rig, seconds, error)
    waited = await goes_on_by_itself(rig, "testing", "test_check")
    assert set(waited) == {"connection"}
    assert rig.liked() == tunes(5)
    every_five = range(7, int(seconds // MINUTE), 5)
    assert tries == [m for m in (0, 1, 3, *every_five) if m * MINUTE < seconds]


@pytest.mark.parametrize("seconds", OUTAGES)
async def test_the_move_waits(rig: Rig, seconds: float) -> None:
    rig.library(tunes(30), {"Mix": tunes(3)})
    go_offline(rig, seconds)
    waited = await goes_on_by_itself(rig, "running", "finished")
    assert set(waited) == {"connection"}
    assert rig.liked() == tunes(30)
    assert rig.on_youtube("Mix") == tunes(3)
    assert {(w.state, w.attempts) for w in rig.writes()} == {("done", 1)}


@pytest.mark.parametrize("seconds", OUTAGES)
async def test_searching_ahead_waits(rig: Rig, seconds: float) -> None:
    """Today's writes are used up, and songs further down are searched for."""
    rig.use(limits(searches=20, writes=3))
    rig.library(tunes(12))

    async def then_offline(send: Callable[[], Awaitable[Any]]) -> Any:
        go_offline(rig, seconds)
        return await send()

    with pytest.MonkeyPatch.context() as patch:
        around(rig, patch, "search", 6, then_offline)
        waited = await goes_on_by_itself(rig, "running", "finished")
    assert waited[0] == "connection"
    assert rig.liked() == tunes(12)


@pytest.mark.parametrize("seconds", OUTAGES)
async def test_the_refresh_of_old_matches_waits(rig: Rig, seconds: float) -> None:
    rig.library(["One"], videos=False)
    rig.plain_video("One", duration="PT9M")
    assert await rig.runner.run_once() == "done"
    rig.clock.advance(40 * 24 * 3600)
    asked = len(rig.fake.requests_to(VIDEOS))
    rig.set_state("running")
    go_offline(rig, seconds)
    assert set(await goes_on_by_itself(rig, "running", "finished")) == {"connection"}
    assert len(rig.fake.requests_to(VIDEOS)) == asked + 2  # the last is the final check's
    assert all(rig.clock() - c.fetched_at < timedelta(hours=1) for c in rig.candidates("One"))


@pytest.mark.parametrize(
    "seconds,call", [*((seconds, 1) for seconds in OUTAGES), *((OUTAGES[0], n) for n in (2, 3, 4))]
)
async def test_the_final_check_waits(rig: Rig, seconds: float, call: int) -> None:
    """It is cut off before its first request to YouTube, or before one of the next."""
    await moved(rig, ["One", "Two"], {"Mix": ["One"], "Gym": ["Two"]})
    rig.on_spotify(["One", "Two"], {"Mix": ["One"], "Gym": ["Two"]})
    handle, asked = rig.internet.handle_async_request, 0

    async def cut_later(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        if asked == call:
            rig.internet.handle_async_request = handle  # type: ignore[method-assign]
            go_offline(rig, seconds)
            return await rig.internet.handle_async_request(request)
        return await handle(request)

    rig.internet.handle_async_request = cut_later  # type: ignore[method-assign]
    assert set(await goes_on_by_itself(rig, "checking", "finished")) == {"connection"}
    report = rig.report()
    assert (report["youtube_checked"], report["spotify_checked"], report["missing"]) == (
        True,
        True,
        0,
    )


async def test_offline_over_a_reset(rig: Rig) -> None:
    rig.use(limits(searches=3))
    rig.library(tunes(5))
    rig.clock.now = rig.allowance.next_reset() - timedelta(minutes=4)
    await rig.sign_ins.token("youtube")  # a new one, so that the search is what cannot be sent
    go_offline(rig, 10 * MINUTE)
    waited = await goes_on_by_itself(rig, "running", "finished")
    assert waited[:10] == ["connection"] * 10
    with rig.sessions() as session:
        days = {day.day: day.searches for day in session.scalars(select(AllowanceDay))}
    assert sorted(days.values()) == [0, 2, 3]  # nothing on the day that ended meanwhile


async def test_what_is_given_back_goes_to_the_day_it_was_taken_from(rig: Rig) -> None:
    """The reset comes while the computer looks for a way."""
    rig.library(["One"])
    rig.clock.now = rig.allowance.next_reset() - timedelta(seconds=1)
    await rig.sign_ins.token("youtube")
    before = rig.allowance.today()

    async def slowly(request: httpx.Request) -> httpx.Response:
        rig.clock.advance(30)
        raise httpx.ConnectTimeout("no way", request=request)

    rig.internet.handle_async_request = slowly  # type: ignore[method-assign]
    assert await rig.runner.run_once() == "connection"
    assert rig.allowance.today() != before
    with rig.sessions() as session:
        days = {day.day: day.searches for day in session.scalars(select(AllowanceDay))}
    assert days == {before: 0}


# ---- the sign-in


async def test_a_token_that_cannot_be_renewed_is_no_end_of_the_sign_in(rig: Rig) -> None:
    rig.library(["One"])
    rig.clock.advance(2 * 3600)  # the token has run out
    rig.internet.break_host(hosts(rig)[1])
    tries = 0

    def mend(_: float) -> None:
        nonlocal tries
        tries += 1
        if tries == 11:
            rig.internet.mend_host(hosts(rig)[1])

    rig.on_sleep = mend
    assert set(await goes_on_by_itself(rig, "running", "finished")) == {"connection"}
    assert rig.liked() == ["One"]
    with rig.sessions() as session:
        assert session.scalars(select(Connection.status)).one() == "connected"


# ---- between two calls of one song


CALLS_OF_ONE_SONG = 9  # a search, its details, a playlist, the rating, the like, entries ...


@pytest.mark.parametrize("call", range(1, CALLS_OF_ONE_SONG + 1))
@pytest.mark.parametrize("times", [1, 3])
async def test_a_connection_that_comes_and_goes(rig: Rig, call: int, times: int) -> None:
    rig.library(["One"], {"Mix": ["One"], "Old": ["Two", "One"]})
    rig.append_to("Old", "Three")
    handle, asked = rig.internet.handle_async_request, 0

    async def fail_some(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        if call <= asked < call + times:
            raise httpx.ConnectError("no way", request=request)
        return await handle(request)

    rig.internet.handle_async_request = fail_some  # type: ignore[method-assign]
    assert set(await goes_on_by_itself(rig, "running", "finished")) == {"connection"}
    assert rig.liked() == ["One"]
    assert rig.on_youtube("Mix") == ["One"]
    assert Counter(rig.on_youtube("Old")) == Counter(["Three", "One", "Two"])
    assert {(w.state, w.attempts) for w in rig.writes()} == {("done", 1)}


async def test_each_answer_starts_the_waits_again(rig: Rig) -> None:
    rig.library(["One"])
    handle = rig.internet.handle_async_request
    tries: list[float] = []

    async def cut(request: httpx.Request) -> httpx.Response:
        tries.append(rig.clock.now.timestamp())
        if len(tries) < 9 and len(tries) not in (4, 5):  # a search and its details
            raise httpx.ConnectError("no way", request=request)
        return await handle(request)

    rig.internet.handle_async_request = cut  # type: ignore[method-assign]
    await goes_on_by_itself(rig, "running", "finished")
    pauses = [round((b - a) / MINUTE) for a, b in zip(tries, tries[1:], strict=False)]
    assert pauses[:8] == [1, 2, 4, 0, 0, 1, 2, 4]


# ---- writes that may have landed


@pytest.mark.parametrize("method,kind", [("like", "like"), ("add_to_playlist", "entry")])
@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ReadError, httpx.WriteError])
async def test_what_may_have_landed_is_looked_for_after_the_wait(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, method: str, kind: str, error: Any
) -> None:
    """The answer to a write gets lost, and then the connection."""
    rig.library(["One"] if kind == "like" else [], {} if kind == "like" else {"Mix": ["One"]})
    handle = rig.internet.handle_async_request

    async def lose(send: Callable[[], Awaitable[Any]]) -> Any:
        async def answer(request: httpx.Request) -> httpx.Response:
            await handle(request)
            rig.internet.handle_async_request = handle  # type: ignore[method-assign]
            go_offline(rig, 20 * MINUTE)
            raise error("lost", request=request)

        rig.internet.handle_async_request = answer  # type: ignore[method-assign]
        return await send()

    around(rig, monkeypatch, method, 1, lose)
    assert set(await goes_on_by_itself(rig, "running", "finished")) == {"connection"}
    assert ends(rig, "One", kind) == [("done", None)]
    assert rig.write("One", kind).attempts == 1
    if kind == "like":
        assert rig.writes_to(RATE) == 1
    else:
        assert rig.on_youtube("Mix") == ["One"]


async def test_a_playlist_that_may_have_been_made_is_looked_for(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One"]})
    rig.fake.lose_next_answer()
    handle = rig.internet.handle_async_request

    async def then_offline(request: httpx.Request) -> httpx.Response:
        try:
            return await handle(request)
        except httpx.ReadTimeout:
            rig.internet.handle_async_request = handle  # type: ignore[method-assign]
            go_offline(rig, 20 * MINUTE)
            raise

    rig.internet.handle_async_request = then_offline  # type: ignore[method-assign]
    assert set(await goes_on_by_itself(rig, "running", "finished")) == {"connection"}
    assert rig.writes_to(PLAYLISTS) == 1
    assert rig.on_youtube("Mix") == ["One"]


@pytest.mark.parametrize("number", [1, 2, 3])  # the playlist, the like, the entry
async def test_what_was_sent_in_a_crash_is_looked_for_after_the_wait(rig: Rig, number: int) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    rig.fake.crash_on(number, "after")
    with pytest.raises(SimulatedCrash):
        await rig.runner.run_once()
    rig.restart()
    go_offline(rig, 8 * MINUTE)
    assert await rig.runner.run_once() == "connection"
    (sending,) = [w for w in rig.writes() if w.attempts and w.state != "done"]
    assert sending.state == ("waiting" if sending.kind == "like" else "sending")
    assert set(await goes_on_by_itself(rig, "running", "finished")) == {"connection"}
    assert rig.on_youtube("Mix") == ["One"]
    assert (rig.writes_to(RATE), rig.writes_to(PLAYLISTS)) == (1, 1)


async def test_the_try_without_a_connection_leaves_an_earlier_one_as_it_was(rig: Rig) -> None:
    """Sent once with another video, without an answer. Then the user chose this one."""
    rig.library(["One"])
    with rig.sessions.begin() as session:
        sync_writes(session)
        track = session.scalars(select(Track.id)).one()
        session.add(Match(track_id=track, state="matched", video_id="v-One"))
        session.execute(update(Write).values(attempts=2, video_id="v-Old"))

    async def no_way(request: httpx.Request) -> httpx.Response:
        if request.url.path == RATE:
            raise httpx.ConnectError("no way", request=request)
        return await handle(request)

    handle = rig.internet.handle_async_request
    rig.internet.handle_async_request = no_way  # type: ignore[method-assign]
    assert await rig.runner.run_once() == "connection"
    like = rig.write("One", "like")
    assert (like.state, like.attempts, like.video_id) == ("waiting", 2, "v-Old")


async def test_the_users_new_start_during_the_try_stays(rig: Rig) -> None:
    """While Segue looks for a way, the user retries the song from the beginning."""
    rig.library(["One"])

    async def no_way(request: httpx.Request) -> httpx.Response:
        if request.url.path == RATE:
            with rig.sessions.begin() as session:
                session.execute(update(Write).values(state="waiting", attempts=0, video_id=None))
            raise httpx.ConnectError("no way", request=request)
        return await handle(request)

    handle = rig.internet.handle_async_request
    rig.internet.handle_async_request = no_way  # type: ignore[method-assign]
    assert await rig.runner.run_once() == "connection"
    like = rig.write("One", "like")
    assert (like.state, like.attempts, like.video_id) == ("waiting", 0, None)


# ---- waiting


async def test_waking_the_worker_ends_the_wait(rig: Rig) -> None:
    rig.library(["One"])
    tries = go_offline(rig, 10**9)

    async def sleep(seconds: float) -> None:
        if seconds == 60:
            await asyncio.Event().wait()

    rig.runner._context.sleep = sleep
    async with running(rig):
        await until(lambda: len(tries) == 1 and rig.runner.waiting_for == "connection")
        rig.runner.wake()
        await until(lambda: len(tries) == 2)


async def test_a_pause_ends_the_wait(rig: Rig) -> None:
    rig.library(["One"])
    go_offline(rig, 10**9)

    def pause(_: float) -> None:
        rig.on_sleep = None
        rig.set_state("paused")
        rig.runner.wake()

    rig.on_sleep = pause
    rig.set_state("running")
    async with running(rig):
        await until(lambda: rig.runner.waiting_for == "connection")
        await until(lambda: rig.runner.waiting_for is None)
    assert rig.migration() == ("paused", None)


async def test_a_computer_that_was_asleep_tries_at_once(rig: Rig) -> None:
    rig.library(["One"])
    tries = go_offline(rig, 10**9)

    def closed_lid(_: float) -> None:
        if len(tries) == 4:  # now it would wait for five minutes
            rig.clock.advance(8 * 3600)

    rig.on_sleep = closed_lid
    async with running(rig):
        await until(lambda: len(tries) == 5)
    assert tries[4] == tries[3] + 1 + 8 * 60


async def test_it_still_says_so_while_it_tries_again(rig: Rig) -> None:
    rig.library(["One"])
    go_offline(rig, 10 * MINUTE)
    listener = Listener(rig.events)
    waited: list[str | None] = []
    cut = rig.internet.handle_async_request

    async def look(request: httpx.Request) -> httpx.Response:
        waited.append(rig.runner.waiting_for)
        return await cut(request)

    rig.internet.handle_async_request = look  # type: ignore[method-assign]
    await goes_on_by_itself(rig, "running", "finished")
    # The fifth try gets through: a search and its details.
    assert waited[:7] == [None, *["connection"] * 5, None]
    changes = [e for e in await listener.stop() if e["type"] == "state" and e["state"] == "running"]
    assert len(changes) == 2  # when the wait begins and when it ends


# ---- Spotify at the final check


@pytest.fixture
async def with_spotify(rig: Rig, fake_spotify: FakeSpotify) -> FakeSpotify:
    """The real source, and one song that was moved."""
    await connect_spotify(rig.sign_ins, rig.internet)
    fake_spotify.add_like(spotify_song("s1", "One", (ARTIST,), duration_ms=210_000))
    rig.source = Spotify(rig.settings, rig.sign_ins, rig.http, rig.sleep)
    rig.use(YOUTUBE_LIMITS)
    save_library(rig.sessions, await rig.source.read(lambda _: None))
    rig.topic_video("One")
    return fake_spotify


@pytest.mark.parametrize("host", ["api.spotify.com", "accounts.spotify.com"])
@pytest.mark.parametrize("minutes,is_read", [(5, True), (600, False)])
async def test_the_check_goes_on_without_spotify_only_after_some_tries(
    rig: Rig, with_spotify: FakeSpotify, host: str, minutes: int, is_read: bool
) -> None:
    begin = rig.clock()
    if host.startswith("accounts"):
        rig.clock.advance(2 * 3600)  # the token has run out
    rig.internet.break_host(host)

    def mend(_: float) -> None:
        if rig.clock() - begin >= timedelta(minutes=minutes, hours=2):
            rig.internet.mend_host(host)

    rig.clock.now = begin + timedelta(hours=2)
    rig.on_sleep = mend
    assert await goes_on_by_itself(rig, "running", "finished") == []
    assert (rig.report()["spotify_checked"], rig.report()["youtube_checked"]) == (is_read, True)
    if not is_read:
        waited = (rig.clock() - begin).total_seconds() - 2 * 3600
        assert 7 * MINUTE <= waited <= 15 * MINUTE


async def test_without_any_connection_the_check_waits_for_spotify_too(
    rig: Rig, with_spotify: FakeSpotify
) -> None:
    rig.set_state("running")
    assert await rig.runner.run_once() == "done"
    with_spotify.add_like(spotify_song("s2", "Two", (ARTIST,), duration_ms=210_000))
    rig.topic_video("Two")
    everything = [*hosts(rig), "api.spotify.com", "accounts.spotify.com"]
    end = rig.clock() + timedelta(days=3)
    for host in everything:
        rig.internet.break_host(host)

    def mend(_: float) -> None:
        if rig.clock() >= end:
            for host in everything:
                rig.internet.mend_host(host)

    rig.on_sleep = mend
    assert set(await goes_on_by_itself(rig, "checking", "finished")) == {"connection"}
    assert rig.liked() == ["One", "Two"]
    assert rig.report()["spotify_checked"] is True
