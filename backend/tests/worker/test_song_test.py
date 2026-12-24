"""The 5-song test: the consent button says 5 songs, so nothing may make it 6."""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import RATE, Rig, limits, open_rig, running, tunes, until
from sqlalchemy import update

from segue.config import Settings
from segue.models import Migration, SourceList, Write
from segue.planner.writes import sync_writes
from segue.targets.youtube import YOUTUBE_LIMITS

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


async def finish_test(rig: Rig) -> None:
    async with running(rig):
        await until(lambda: rig.migration()[0] == "test_check")
        await asyncio.sleep(0.01)


async def test_songs_that_fail_in_a_playlist_count(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, {"Mix": titles}, state="testing")
    rig.fake.fail_next_call("playlists.insert", 400, "somethingOdd", times=100)
    await finish_test(rig)
    assert rig.liked() == titles[:5]
    assert rig.test_goal() is None


async def test_likes_that_fail_count(rig: Rig) -> None:
    rig.library(tunes(20), state="testing")
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=2)
    await finish_test(rig)
    assert rig.writes_to(RATE) == 5
    assert len(rig.fake.likes) == 3


async def test_songs_that_were_there_already_count(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, state="testing")
    rig.fake.likes |= {rig.video_id(t) for t in titles[:2]}
    await finish_test(rig)
    assert rig.liked() == titles[2:5]


async def test_songs_in_review_do_not_count(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, state="testing", videos=False)
    for title in titles[3:]:
        rig.topic_video(title)
    await finish_test(rig)
    assert rig.liked() == titles[3:8]


async def test_the_goal_is_kept_when_the_allowance_ends(rig: Rig) -> None:
    titles = tunes(20)
    rig.use(limits(writes=3))
    rig.library(titles, state="testing")
    goals: list[int | None] = []
    rig.on_sleep = lambda seconds: goals.append(rig.test_goal()) if seconds == 60 else None
    await finish_test(rig)
    assert rig.liked() == titles[:5]
    assert set(goals) == {5}
    assert rig.test_goal() is None


async def test_a_song_cut_off_by_the_allowance_is_finished_and_counted_once(rig: Rig) -> None:
    titles = tunes(20)
    rig.use(limits(writes=10))  # the playlist, four songs, and the like of the fifth
    rig.library(titles, {"Mix": titles}, state="testing")
    await finish_test(rig)
    assert rig.liked() == titles[:5]
    assert rig.on_youtube("Mix") == titles[:5]


async def test_a_restart_after_the_last_song_likes_nothing_more(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, state="testing")
    changed: list[str] = []

    def stop(*args: object) -> None:
        changed.append(str(args[1]))
        raise SystemExit  # the app ends before test_check is saved

    rig.runner._change_state = stop  # type: ignore[method-assign, assignment]
    with pytest.raises(SystemExit):
        await rig.runner.run_forever()
    assert changed == ["test_check"]
    assert (rig.migration()[0], rig.test_goal()) == ("testing", 5)
    assert rig.liked() == titles[:5]
    rig.use(YOUTUBE_LIMITS)  # a new Runner
    await finish_test(rig)
    assert rig.liked() == titles[:5]
    assert rig.test_goal() is None


async def test_a_song_of_a_list_that_was_left_out_since_does_not_count(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, {"Mix": ["Elsewhere"]}, state="testing")
    with rig.sessions.begin() as session:
        sync_writes(session)
        session.execute(update(Write).where(Write.kind == "entry").values(attempts=1))
        session.execute(update(SourceList).where(SourceList.name == "Mix").values(selected=False))
    await finish_test(rig)
    assert rig.liked() == titles[:5]


async def test_a_pause_keeps_the_goal(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, state="testing")
    rig.on_sleep = lambda _: rig.set_state("paused") if len(rig.liked()) == 2 else None
    async with running(rig):
        await until(lambda: rig.migration()[0] == "paused")
        await asyncio.sleep(0.01)
        assert (rig.liked(), rig.test_goal()) == (titles[:2], 5)
        rig.on_sleep = None
        rig.set_state("testing")
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "test_check")
    assert rig.liked() == titles[:5]


async def test_a_goal_that_is_lowered_during_the_test_counts_at_once(rig: Rig) -> None:
    """As when the user chooses another match for a song that the test had begun."""
    rig.library(tunes(20), state="testing")

    def lower(_: float) -> None:
        if len(rig.liked()) == 2:
            with rig.sessions.begin() as session:
                session.execute(update(Migration).values(test_goal=3))

    rig.on_sleep = lower
    await finish_test(rig)
    assert rig.liked() == tunes(3)


async def test_a_goal_that_was_lowered_to_nothing_is_kept_after_a_restart(rig: Rig) -> None:
    rig.library(tunes(20), state="testing")
    with rig.sessions.begin() as session:
        session.execute(update(Migration).values(test_goal=0))
    await finish_test(rig)
    assert rig.liked() == []


async def test_a_second_test_moves_five_further_songs(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, state="testing")
    await finish_test(rig)
    rig.set_state("testing")  # the user said no, and tests again
    await finish_test(rig)
    assert rig.liked() == titles[:10]


async def test_a_pass_with_a_limit_goes_by_songs_begun(rig: Rig) -> None:
    titles = tunes(9)
    rig.library(titles)
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=1)
    assert await rig.runner.run_once(stop_after_moved=2) == "done"
    assert rig.liked() == titles[:2]
    assert await rig.runner.run_once(stop_after_moved=2) == "done"
    assert rig.liked() == titles[:4]
    assert rig.test_goal() is None  # only the real test keeps a goal
