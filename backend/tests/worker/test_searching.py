"""Searching: what is asked, how often, and what is kept for review."""

import threading
from collections.abc import AsyncIterator
from datetime import date

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import ARTIST, PHRASE, Rig, limits, open_rig, tunes

from segue.config import Settings
from segue.matching.score import Scored, Song, Video
from segue.models import Match
from segue.worker import searching

pytestmark = pytest.mark.anyio

SOMEBODY = "Somebody - Topic"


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


async def test_a_busy_search_is_tried_again_and_then_fails_the_song(rig: Rig) -> None:
    rig.library(["One", "Two"])
    rig.fake.fail_next_call("search.list", 429, "rateLimitExceeded", times=6)
    assert await rig.runner.run_once() == "done"
    # No extra gap before a retry; one second before the next song's search.
    assert rig.sleeps == [2, 4, 8, 16, 32, 1]
    match = rig.match("One")
    assert (match.state, match.error_kind, match.searches_done) == ("failed", "busy", 0)
    assert (rig.status("One"), rig.status("Two")) == ("failed", "moved")
    assert rig.handled_on("One") == date(2026, 12, 23)
    assert [w.state for w in rig.writes("One")] == ["waiting"]


async def test_a_search_works_at_the_last_try(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.fail_next_call("search.list", 503, "backendError", times=5)
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "moved"


async def test_other_search_failures_are_not_tried_again(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.fail_next_call("search.list", 400, "somethingOdd")
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == []
    assert (rig.match("One").state, rig.match("One").error_kind) == ("failed", "unknown")


async def test_a_failed_second_search_does_not_repeat_the_first(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], videos=False)
    rig.topic_video("One", "wrong", channel=SOMEBODY, duration="PT9M")
    rig.plain_video("One")
    search = rig.youtube.search

    async def fail_the_plain_one(query: str) -> list[Video]:
        if PHRASE not in query:
            rig.fake.fail_next_call("search.list", 400, "somethingOdd")
        return await search(query)

    with monkeypatch.context() as patch:
        patch.setattr(rig.youtube, "search", fail_the_plain_one)
        await rig.runner.run_once()
    match = rig.match("One")
    assert (match.state, match.searches_done) == ("failed", 1)
    assert [c.video_id for c in rig.candidates("One")] == ["wrong"]
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    assert [PHRASE in q for q in rig.searches()] == [True, False, False]
    match = rig.match("One")
    assert (match.state, match.searches_done, match.error_kind) == ("matched", 2, None)
    assert match.video_id == rig.video_id("One")
    # What was accepted is kept with the best of both searches.
    assert [c.video_id for c in rig.candidates("One")] == [rig.video_id("One"), "wrong"]


async def test_the_accepted_video_is_always_among_the_candidates(rig: Rig) -> None:
    rig.library(["One"], videos=False)
    for number in range(6):  # 11 seconds too long, and 0.867 is not enough for this channel
        rig.topic_video("One", f"close{number}", channel=SOMEBODY, duration="PT3M41S")
    rig.plain_video("One", duration="PT3M43S")  # 0.833 is enough for the artist's own
    assert await rig.runner.run_once() == "done"
    assert rig.match("One").video_id == rig.video_id("One")
    kept = [c.video_id for c in rig.candidates("One")]
    assert len(kept) == 5
    assert kept[-1] == rig.video_id("One")


async def test_a_retried_search_that_finds_nothing_clears_the_failure(rig: Rig) -> None:
    rig.library(["One"], videos=False)
    rig.fake.fail_next_call("search.list", 400, "somethingOdd")
    await rig.runner.run_once()
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    match = rig.match("One")
    assert (match.state, match.error_kind) == ("review", None)


async def test_the_gap_is_never_longer_than_a_second(rig: Rig) -> None:
    rig.library(["One", "Two"])
    await rig.runner.run_once(max_songs=1)
    rig.clock.advance(-3600)  # somebody set the clock back
    await rig.runner.run_once()
    assert rig.sleeps == [1]


async def test_a_decision_made_during_the_search_is_kept(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"])
    search = rig.youtube.search

    async def search_while_the_user_skips(query: str) -> list[Video]:
        found = await search(query)
        rig.skip("One")
        return found

    monkeypatch.setattr(rig.youtube, "search", search_while_the_user_skips)
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "skipped"
    assert rig.match("One").video_id is None
    assert rig.liked() == []


async def test_results_are_compared_in_a_thread_and_a_decision_made_meanwhile_is_kept(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["Echo Harbour", "Silver Echo", "Golden Echo"])
    for title in ("Silver Echo", "Golden Echo"):
        rig.fake.videos[rig.video_id(title)].description += "Album with Echo Harbour"
    compare = searching._fitting
    threads: list[threading.Thread] = []

    def compare_while_the_user_skips(
        songs: dict[int, Song], videos: list[Video]
    ) -> dict[int, Scored]:
        threads.append(threading.current_thread())
        found = compare(songs, videos)
        if rig.track_id("Silver Echo") in found:
            rig.skip("Silver Echo")
        return found

    monkeypatch.setattr(searching, "_fitting", compare_while_the_user_skips)
    assert await rig.runner.run_once() == "done"
    assert threading.main_thread() not in threads
    assert rig.status("Silver Echo") == "skipped"
    assert rig.liked() == ["Echo Harbour", "Golden Echo"]
    assert len(rig.searches()) == 1


async def test_the_best_of_several_fitting_videos_is_chosen(rig: Rig) -> None:
    rig.library(["Echo Harbour", "Silver Echo"], videos=False)
    rig.topic_video("Echo Harbour")
    also = "Provided to YouTube by Test Label\n\nAlbum with Echo Harbour"
    rig.plain_video("Silver Echo", "own-channel", description=also)
    rig.topic_video("Silver Echo", "topic", description=f"{also}\n\nSilver Echo · {ARTIST}")
    rig.topic_video("Silver Echo", "stranger", description=also, channel=SOMEBODY)
    assert await rig.runner.run_once() == "done"
    assert rig.match("Silver Echo").video_id == "topic"
    assert rig.match("Silver Echo").searches_done == 0


async def test_a_match_from_another_search_clears_an_old_failure(rig: Rig) -> None:
    rig.library(["Echo Harbour", "Silver Echo"])
    rig.fake.videos[rig.video_id("Silver Echo")].description += "Album with Echo Harbour"
    with rig.sessions.begin() as session:
        # As after Retry on a song whose search had failed.
        track_id = rig.track_id("Silver Echo")
        session.add(Match(track_id=track_id, state="waiting", searches_done=0, error_kind="busy"))
    assert await rig.runner.run_once() == "done"
    match = rig.match("Silver Echo")
    assert (match.state, match.error_kind, match.searches_done) == ("matched", None, 0)


async def test_order_is_kept_when_searches_run_out(rig: Rig) -> None:
    rig.use(limits(searches=1))
    rig.library(["Echo Harbour", "Lonely", "Silver Echo"])
    rig.fake.videos[rig.video_id("Silver Echo")].description += "Album with Echo Harbour"
    assert await rig.runner.run_once() == "allowance"
    assert rig.match("Silver Echo").state == "matched"
    assert rig.liked() == ["Echo Harbour"]  # Silver Echo waits behind Lonely
    rig.next_day()
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == ["Echo Harbour", "Lonely", "Silver Echo"]


async def test_songs_searched_ahead_can_go_to_review_or_fail(rig: Rig) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three", "Four"], videos=False)
    for title in ("One", "Two", "Four"):
        rig.topic_video(title)
    assert await rig.runner.run_once() == "allowance"
    states = {title: rig.status(title) for title in ("One", "Two", "Three", "Four")}
    assert states == {"One": "moved", "Two": "waiting", "Three": "review", "Four": "waiting"}
    assert rig.handled_on("Three") == date(2026, 12, 23)
    assert rig.handled_on("Two") is None
    assert rig.match("Four").state == "matched"


@pytest.mark.parametrize("limit", [{"max_songs": 9}, {"stop_after_moved": 9}])
async def test_no_searching_ahead_in_the_song_test(rig: Rig, limit: dict[str, int]) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three"])
    assert await rig.runner.run_once(**limit) == "allowance"
    assert len(rig.searches()) == 2


async def test_failed_searches_ahead_count_as_failures_in_a_row(rig: Rig) -> None:
    rig.use(limits(writes=1))
    rig.library(tunes(14))
    await rig.runner.run_once(max_songs=1)
    assert await rig.runner.run_once(max_songs=1) == "allowance"  # Tune 2 has a match now
    rig.fake.fail_next_call("search.list", 400, "somethingOdd", times=11)
    assert await rig.runner.run_once() == "repeated_failures"
    assert [rig.status(t) for t in tunes(14)[2:]] == ["failed"] * 10 + ["waiting"] * 2


async def test_signed_out_while_searching_ahead(rig: Rig) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three"])
    assert await rig.runner.run_once(stop_after_moved=5) == "allowance"
    rig.fake.fail_next_call("search.list", 401, "authError", times=2)
    assert await rig.runner.run_once() == "signed_out"
    assert rig.status("Three") == "waiting"
