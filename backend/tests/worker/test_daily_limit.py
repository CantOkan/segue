"""The end of a day's searches, which YouTube refuses one by one before it refuses them all."""

import asyncio
import logging
from collections import Counter
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import PROJECT_NUMBER, FakeYouTube, daily_limit_error
from helpers import PHRASE, Listener, Rig, limits, open_rig, running, to_the_end, tunes, until

from segue.config import Settings
from segue.matching.score import Video
from segue.models import Match

pytestmark = pytest.mark.anyio

NAP = 60  # the loop's sleep between two days; the waits here go in shorter steps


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


@pytest.fixture
def sent_at(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """When each search was sent, by the worker's clock."""
    search, found = rig.youtube.search, []

    async def timed(query: str) -> list[Video]:
        found.append(rig.clock.now.timestamp())
        return await search(query)

    monkeypatch.setattr(rig.youtube, "search", timed)
    return found


def gaps(moments: list[float]) -> list[float]:
    return [later - earlier for earlier, later in zip(moments, moments[1:], strict=False)]


def has_match_row(rig: Rig, title: str) -> bool:
    with rig.sessions() as session:
        return session.get(Match, rig.track_id(title)) is not None


def days(rig: Rig, titles: list[str]) -> list[int]:
    """How many of the songs were moved on each day."""
    moved = Counter(rig.handled_on(title) for title in titles if rig.status(title) == "moved")
    return [moved[day] for day in sorted(day for day in moved if day is not None)]


async def test_searches_refused_near_the_end_of_the_day_fail_no_song(
    rig: Rig, sent_at: list[float]
) -> None:
    titles = tunes(90)
    rig.library(titles)
    rig.fake.limit_searches(79, [True, False, True, True, *[False] * 20])  # 80, 82 and 83
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == titles
    assert {rig.status(title) for title in titles} == {"moved"}
    assert len(rig.searches()) == 93
    # Each refused search is sent again, and one that gets through starts the waits anew.
    assert rig.searches()[79] == rig.searches()[80]
    assert rig.searches()[81] == rig.searches()[82] == rig.searches()[83]
    assert gaps(sent_at)[79:83] == [60, 1, 60, 120]
    assert set(gaps(sent_at)[:79] + gaps(sent_at)[83:]) == {1}


async def test_five_refusals_in_a_row_end_the_day(rig: Rig, sent_at: list[float]) -> None:
    titles = tunes(5)
    rig.library(titles)
    rig.fake.limit_searches(3)
    assert await rig.runner.run_once() == "allowance"
    assert gaps(sent_at) == [1, 1, 1, 60, 120, 240, 480]
    assert max(rig.sleeps) <= 10
    assert rig.allowance.searches_left() == 0
    assert rig.allowance.writes_left() > 0
    assert [rig.status(title) for title in titles] == ["moved"] * 3 + ["waiting"] * 2
    assert not has_match_row(rig, titles[3])
    assert rig.handled_on(titles[3]) is None

    rig.next_day()
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == titles
    assert set(rig.searches()[3:9]) == {rig.searches()[3]}  # five refusals, then an answer


async def test_a_move_over_several_such_days_never_pauses(rig: Rig) -> None:
    titles = tunes(14)  # more than 10 are left on the first evening
    rig.library(titles)
    rig.fake.limit_searches(4)
    assert await to_the_end(rig) == ["checking", "finished"]
    assert rig.liked() == titles
    assert days(rig, titles) == [4, 4, 4, 2]
    assert {rig.match(title).searches_done for title in titles} == {1}
    assert rig.fake.searches == 14 + 3 * 5


async def test_the_day_can_end_between_a_songs_two_searches(rig: Rig) -> None:
    rig.library(["One"], videos=False)
    rig.topic_video("One", "wrong", channel="Somebody - Topic", duration="PT9M")
    rig.plain_video("One")
    rig.fake.limit_searches(1)
    assert await rig.runner.run_once() == "allowance"
    match = rig.match("One")
    assert (match.state, match.searches_done, match.error_kind) == ("waiting", 1, None)
    assert [c.video_id for c in rig.candidates("One")] == ["wrong"]
    rig.next_day()
    assert await rig.runner.run_once() == "done"
    assert [PHRASE in query for query in rig.searches()] == [True, *[False] * 6]
    assert (rig.status("One"), rig.match("One").searches_done) == ("moved", 2)


@pytest.mark.parametrize("step", [1, 6, 7, 50, 90])  # 6 and 90: the last of a wait
async def test_a_pause_during_the_wait_takes_effect_within_ten_seconds(rig: Rig, step: int) -> None:
    rig.library(["One"])
    rig.fake.limit_searches(0)
    paused: list[tuple[float, int]] = []

    def pause(seconds: float) -> None:
        if len(rig.sleeps) == step:  # at the start of this step, as far as the user can tell
            rig.set_state("paused")
            paused.append((rig.clock.now.timestamp() - seconds, len(rig.fake.requests)))

    rig.on_sleep = pause
    assert await rig.runner.run_once() == "paused"
    ((moment, requests),) = paused
    assert rig.clock.now.timestamp() - moment <= 10
    assert len(rig.fake.requests) == requests
    assert len(rig.sleeps) == step
    assert rig.status("One") == "waiting"
    assert rig.allowance.searches_left() > 0

    rig.on_sleep = None
    rig.fake.limit_searches(1)
    rig.set_state("running")
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "moved"


async def test_the_app_can_stop_during_the_wait(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.limit_searches(0)
    asleep = asyncio.Event()

    async def real_sleep(_: float) -> None:
        asleep.set()
        await asyncio.sleep(3600)

    rig.runner._context.sleep = real_sleep
    async with asyncio.timeout(5):
        async with running(rig):  # cancels the loop at the end
            await asleep.wait()
    assert (rig.status("One"), rig.migration()) == ("waiting", ("running", None))


async def test_searching_ahead_waits_too(rig: Rig) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three", "Four"])
    rig.fake.limit_searches(2, [True, False])
    assert await rig.runner.run_once() == "allowance"
    assert sum(rig.sleeps) == 1 + 1 + 60 + 1 + 900
    assert max(rig.sleeps) <= 10
    assert [rig.status(t) for t in ("One", "Two", "Three", "Four")] == ["moved"] + ["waiting"] * 3
    assert rig.match("Three").state == "matched"
    assert not has_match_row(rig, "Four")
    assert (rig.allowance.searches_left(), rig.allowance.writes_left()) == (0, 0)


async def test_the_song_test_waits_too(rig: Rig) -> None:
    titles = tunes(8)
    rig.library(titles, state="testing")
    rig.fake.limit_searches(2, [True])
    async with running(rig):
        await until(lambda: rig.migration()[0] != "testing")
    assert rig.migration() == ("test_check", None)
    assert rig.liked() == titles[:5]
    assert days(rig, titles[:5]) == [2, 2, 1]


async def test_other_busy_answers_keep_the_short_waits(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.limit_searches(0, [True, True, False])

    def fail_after_the_first_wait(_: float) -> None:
        if len(rig.sleeps) == 6:
            rig.fake.fail_next_call("search.list", 503, "backendError", times=2)

    rig.on_sleep = fail_after_the_first_wait
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == [10] * 6 + [2, 4] + [10] * 12
    assert rig.status("One") == "moved"


def late_in_the_day(rig: Rig, refusals: int) -> date:
    """14 minutes before the next allowance day, with so many refusals to come. Returns that day.

    The four waits take 15 minutes, so the fifth try of a search falls on the new day.
    """
    rig.fake.answer_next_call("search.list", daily_limit_error(), status=429, times=refusals)
    rig.next_day()
    day = rig.allowance.today()
    rig.clock.advance(-14 * 60)
    assert rig.allowance.today() < day
    return day


async def test_yesterdays_refusals_do_not_close_the_new_day(rig: Rig, sent_at: list[float]) -> None:
    rig.library(["One", "Two"])
    day = late_in_the_day(rig, refusals=5)
    assert await rig.runner.run_once() == "done"
    assert gaps(sent_at) == [60, 120, 240, 480, 1, 1]
    assert [rig.handled_on(title) for title in ("One", "Two")] == [day, day]
    assert rig.allowance.today() == day
    assert rig.allowance.searches_left() == 100 - 3  # the last refusal and one for each song


async def test_a_new_day_that_refuses_every_try_is_over_too(rig: Rig, sent_at: list[float]) -> None:
    rig.library(["One"])
    day = late_in_the_day(rig, refusals=10)
    assert await rig.runner.run_once() == "allowance"
    assert gaps(sent_at) == [60, 120, 240, 480, 1, 60, 120, 240, 480]
    assert (rig.allowance.today(), rig.allowance.searches_left()) == (day, 0)
    assert not has_match_row(rig, "One")


async def test_waking_the_worker_sends_no_search_once_the_day_is_over(rig: Rig) -> None:
    rig.library(["One", "Two"])
    rig.fake.limit_searches(1)
    naps: list[float] = []

    async def sleep(seconds: float) -> None:
        if seconds < NAP:
            await rig.sleep(seconds)
        else:
            naps.append(seconds)
            await asyncio.sleep(3600)

    rig.runner._context.sleep = sleep
    async with running(rig):
        await until(lambda: len(naps) == 1)
        assert len(rig.searches()) == 1 + 5
        sent = len(rig.fake.requests)
        rig.runner.wake()
        await until(lambda: len(naps) == 2)
        assert len(rig.fake.requests) == sent
    assert rig.status("Two") == "waiting"


async def test_the_waits_say_what_they_are_for(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.library(tunes(3))
    rig.fake.limit_searches(1, [True, False])  # one short wait, and then the end of the day
    during: list[tuple[float, str | None]] = []  # how long each sleep was, and what for

    def note(seconds: float) -> None:
        if not during or during[-1] != (seconds, rig.runner.waiting_for):
            during.append((seconds, rig.runner.waiting_for))

    rig.on_sleep = note
    told: list[str | None] = []  # what the page finds when it hears of a change
    publish = rig.events.publish

    def noted(event: dict[str, Any]) -> None:
        if event["type"] == "state":
            told.append(rig.runner.waiting_for)
        publish(event)

    monkeypatch.setattr(rig.events, "publish", noted)
    await to_the_end(rig)
    #   gap of a second, the short wait, gap, all four waits, the night, and the next day
    wait, night = (10.0, "youtube"), (60.0, "tomorrow")
    assert [one for one in during if one[0] >= 10] == [wait, wait, night]
    assert {what for seconds, what in during if seconds < 10} == {None}
    waits = ["youtube", None, "youtube", None, "tomorrow", None]
    assert told == [*waits, None, None]  # and then: checking, finished
    assert rig.runner.waiting_for is None


async def test_a_pause_during_a_wait_ends_it(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.limit_searches(0)
    rig.on_sleep = lambda _: rig.set_state("paused") if len(rig.sleeps) == 3 else None
    assert await rig.runner.run_once() == "paused"
    assert rig.runner.waiting_for is None


async def test_the_end_of_the_searches_is_announced(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"])
    rig.fake.limit_searches(0)
    left: list[int] = []
    publish = rig.events.publish

    def noted(event: dict[str, Any]) -> None:
        if event["type"] == "allowance":
            left.append(rig.allowance.searches_left())
        publish(event)

    monkeypatch.setattr(rig.events, "publish", noted)
    await rig.runner.run_once()
    assert left == [99, 98, 97, 96, 95, 0]


async def test_nothing_tells_the_number_of_the_google_project(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig.library(["One", "Two"])
    rig.fake.limit_searches(1)
    listener = Listener(rig.events)
    await to_the_end(rig)
    seen = await listener.stop()
    assert rig.handled_on("Two") == date(2026, 12, 24)
    assert "429 rateLimitExceeded" in caplog.text
    assert PROJECT_NUMBER not in caplog.text
    assert PROJECT_NUMBER not in repr(seen)
    assert PROJECT_NUMBER.encode() not in (rig.settings.data_dir / "segue.db").read_bytes()
