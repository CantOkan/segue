"""Refreshing what YouTube said about videos before it is 30 days old."""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import ARTIST, VIDEOS, Rig, around, asked_for, check, context, limits, open_rig
from sqlalchemy import update

from segue.config import Settings
from segue.models import Candidate, Match
from segue.targets.youtube import YOUTUBE_LIMITS
from segue.worker import runner
from segue.worker.context import Context
from segue.worker.final_check import Report
from segue.worker.old_data import refresh_old_matches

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


def seen_at(rig: Rig, title: str, when: datetime) -> None:
    """Pretend that what is known about this song's videos was read then."""
    track_id = rig.track_id(title)
    with rig.sessions.begin() as session:
        session.execute(update(Match).where(Match.track_id == track_id).values(checked_at=when))
        session.execute(
            update(Candidate).where(Candidate.track_id == track_id).values(fetched_at=when)
        )


async def test_matches_older_than_29_days_are_refreshed(rig: Rig) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three", "Four"])
    assert await rig.runner.run_once() == "allowance"  # One is liked, all have a match
    rig.clock.advance(31 * 86_400)
    for title in ("One", "Two", "Three"):
        seen_at(rig, title, rig.clock() - timedelta(days=29, seconds=1))
    seen_at(rig, "Four", rig.clock() - timedelta(days=29))
    del rig.fake.videos["v-Two"]
    rig.topic_video("Two", "v-Two-again")
    before, searches = len(rig.fake.requests_to(VIDEOS)), len(rig.searches())
    await refresh_old_matches(context(rig))
    assert asked_for(rig)[before:] == [{"v-One", "v-Two", "v-Three"}]
    two = rig.match("Two")
    assert (two.state, two.video_id, two.score, two.searches_done) == ("waiting", None, None, 0)
    assert (two.decided_by, two.checked_at) == (None, None)
    assert rig.match("One").checked_at == rig.match("Three").checked_at == rig.clock()
    assert rig.match("Four").checked_at == rig.clock() - timedelta(days=29)
    # The song goes through a new search.
    rig.use(YOUTUBE_LIMITS)
    assert await rig.runner.run_once() == "done"
    assert len(rig.searches()) == searches + 1
    assert rig.fake.likes == {"v-One", "v-Two-again", "v-Three", "v-Four"}


async def test_unfinished_writes_of_a_removed_video_start_from_nothing(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    rig.append_to("Mix")
    rig.fake.fail_next_call("playlistItems.insert", 403, "quotaExceeded")
    assert await rig.runner.run_once() == "allowance"
    assert (rig.write("One", "entry").attempts, rig.write("One", "entry").video_id) == (1, "v-One")
    seen_at(rig, "One", rig.clock() - timedelta(days=30))
    rig.fake.videos.clear()
    rig.next_day()
    await refresh_old_matches(context(rig))
    entry, like = rig.write("One", "entry"), rig.write("One", "like")
    assert (entry.state, entry.attempts, entry.video_id) == ("waiting", 0, None)
    assert (like.state, like.attempts, like.video_id) == ("done", 1, "v-One")
    assert rig.match("One").state == "waiting"


async def test_a_moved_song_keeps_the_id_of_a_removed_video(rig: Rig) -> None:
    rig.library(["One"])
    await rig.runner.run_once()
    seen_at(rig, "One", rig.clock() - timedelta(days=30))
    del rig.fake.videos["v-One"]
    rig.fake.likes.clear()
    await refresh_old_matches(context(rig))
    match = rig.match("One")
    assert (match.state, match.video_id, match.checked_at) == ("matched", "v-One", rig.clock())
    assert rig.status("One") == "moved"
    rig.set_state("checking")
    assert await check(rig) == Report(0, 1, 0, False, True, 1, 0)


async def test_old_candidates_are_refreshed_or_deleted(rig: Rig) -> None:
    rig.library(["One"], videos=False)
    for number in (1, 2, 3):
        # Found, but too long to be taken without asking.
        length = f"PT{4 + number}M"
        rig.plain_video("One", f"v-{number}", channel=f"{ARTIST} fan {number}", duration=length)
    await rig.runner.run_once()
    assert [c.video_id for c in rig.candidates("One")] == ["v-1", "v-2", "v-3"]
    seen_at(rig, "One", rig.clock() - timedelta(days=30))
    rig.fake.videos["v-1"].privacy = "private"
    rig.fake.videos["v-2"].title = "One (new name)"
    rig.fake.videos["v-2"].channel = "New channel"
    rig.fake.videos["v-2"].duration = "PT4M"
    scores = [c.score for c in rig.candidates("One")]
    await refresh_old_matches(context(rig))
    second, third = rig.candidates("One")
    assert (second.video_id, second.title, second.channel, second.duration_s) == (
        "v-2",
        "One (new name)",
        "New channel",
        240,
    )
    assert (second.fetched_at, third.fetched_at) == (rig.clock(), rig.clock())
    assert [second.score, third.score] == scores[1:]
    rig.fake.videos.clear()
    seen_at(rig, "One", rig.clock() - timedelta(days=30))
    await refresh_old_matches(context(rig))
    assert rig.candidates("One") == []
    assert rig.status("One") == "review"


async def test_a_video_chosen_during_the_refresh_is_kept(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"])
    rig.fake.fail_next_call("videos.rate", 403, "quotaExceeded")
    await rig.runner.run_once()
    seen_at(rig, "One", rig.clock() - timedelta(days=30))
    rig.topic_video("Other")
    del rig.fake.videos["v-One"]
    rig.next_day()

    async def choose(send: Callable[[], Awaitable[Any]]) -> Any:
        found = await send()
        rig.approve("One", "v-Other")
        return found

    around(rig, monkeypatch, "videos", 1, choose)
    await refresh_old_matches(context(rig))
    assert (rig.match("One").state, rig.match("One").video_id) == ("matched", "v-Other")


async def test_nothing_is_asked_while_nothing_is_old(rig: Rig) -> None:
    rig.library(["One"])
    await rig.runner.run_once()
    asked = len(rig.fake.requests)
    await refresh_old_matches(context(rig))
    assert len(rig.fake.requests) == asked


async def test_old_data_is_refreshed_once_a_day(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    days: list[Any] = []

    async def note(seen: Context) -> None:
        days.append(seen.allowance.today())

    monkeypatch.setattr(runner, "refresh_old_matches", note)
    rig.library(["One"])
    today = rig.allowance.today()
    await rig.runner.run_once()
    await rig.runner.run_once()
    assert days == [today]
    rig.next_day()
    await rig.runner.run_once()
    assert days == [today, today + timedelta(days=1)]


@pytest.mark.parametrize("status,reason", [(503, "backendError"), (400, "somethingOdd")])
async def test_a_failed_refresh_does_not_stop_the_day(rig: Rig, status: int, reason: str) -> None:
    rig.library(["One"])
    await rig.runner.run_once()
    old = rig.clock() - timedelta(days=30)
    seen_at(rig, "One", old)
    rig.library(["One", "Two", "Three"])
    rig.next_day()
    rig.fake.fail_next_call("videos.list", status, reason)
    assert await rig.runner.run_once(max_songs=1) == "done"
    assert rig.status("Two") == "moved"
    assert await rig.runner.run_once() == "done"
    assert rig.match("One").checked_at == old  # not again on the same day
    rig.next_day()
    await rig.runner.run_once()
    assert rig.match("One").checked_at == rig.clock()


@pytest.mark.parametrize(
    "status,reason,end",
    [(403, "quotaExceeded", "allowance"), (401, "authError", "signed_out")],
)
async def test_a_refresh_that_cannot_go_on_ends_the_pass(
    rig: Rig, status: int, reason: str, end: str
) -> None:
    rig.library(["One"])
    await rig.runner.run_once()
    seen_at(rig, "One", rig.clock() - timedelta(days=30))
    rig.next_day()
    rig.fake.fail_next_call("videos.list", status, reason, times=2 if status == 401 else 1)
    assert await rig.runner.run_once() == end
    if end == "allowance":
        rig.next_day()
    # It is not done for the day, so the next pass does it.
    assert await rig.runner.run_once() == "done"
    assert rig.match("One").checked_at == rig.clock()
