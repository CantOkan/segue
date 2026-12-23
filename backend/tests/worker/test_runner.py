"""What the worker promises: every song moved once, in order, whatever YouTube answers."""

import asyncio
from collections.abc import AsyncIterator
from datetime import date

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import (
    ARTIST,
    ITEMS,
    PHRASE,
    PLAYLISTS,
    RATE,
    Listener,
    Rig,
    limits,
    open_rig,
    running,
    tunes,
    until,
)

from segue.config import Settings
from segue.models import AllowanceDay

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


# ---- the tests the brief names -----------------------------------------------------------------


async def test_moves_a_small_library(rig: Rig) -> None:
    rig.library(["One", "Two", "Three"], {"Mix": ["Two", "Four"]}, description="Summer <3")
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == ["One", "Two", "Three"]
    assert rig.on_youtube("Mix") == ["Two", "Four"]
    (playlist,) = rig.fake.playlists.values()
    assert playlist.privacy == "private"
    lines = playlist.description.split("\n")
    assert lines[:2] == ["Summer 3", ""]
    assert lines[2].startswith("Moved with Segue (ref ") and lines[2].endswith(")")
    assert len(lines) == 3
    for title in ("One", "Two", "Three", "Four"):
        assert rig.status(title) == "moved"
        assert rig.handled_on(title) == date(2026, 12, 23)
    assert {(w.state, w.attempts, w.done_on) for w in rig.writes()} == {
        ("done", 1, date(2026, 12, 23))
    }
    assert rig.fake.write_units == 6 * 50
    assert await rig.runner.run_once() == "done"
    assert rig.fake.write_units == 6 * 50


async def test_a_playlist_without_a_description_gets_only_the_reference(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One"]})
    await rig.runner.run_once()
    (playlist,) = rig.fake.playlists.values()
    assert playlist.description.startswith("Moved with Segue (ref ")
    assert "\n" not in playlist.description


async def test_song_already_liked_uses_no_write(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.likes.add(rig.video_id("One"))
    assert await rig.runner.run_once() == "done"
    assert rig.fake.write_units == 0
    like = rig.write("One", "like")
    assert (like.state, like.error_kind, like.attempts) == ("already_there", None, 0)
    assert like.done_on == date(2026, 12, 23)
    assert rig.status("One") == "moved"


async def test_append_adds_only_missing_songs_at_the_end(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One", "Two", "Three", "Two"]})
    rig.append_to("Mix", "Old", "Two", "Older")
    assert await rig.runner.run_once() == "done"
    # one copy of Two was there, and the Spotify playlist has it twice
    assert rig.on_youtube("Mix") == ["Old", "Two", "Older", "One", "Two", "Three"]
    assert [w.state for w in rig.writes("Two")] == ["already_there", "done"]
    assert all("position" not in r.json["snippet"] for r in rig.fake.requests_to(ITEMS) if r.json)
    assert rig.writes_to(PLAYLISTS) == 0


async def test_late_song_goes_to_its_place_in_new_playlist(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One", "Two", "Three"]}, videos=False)
    rig.topic_video("One")
    rig.topic_video("Three")
    assert await rig.runner.run_once() == "done"
    assert rig.status("Two") == "review"
    assert rig.on_youtube("Mix") == ["One", "Three"]
    rig.next_day()
    rig.topic_video("Two")
    rig.approve("Two")
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "Two", "Three"]
    assert rig.status("Two") == "moved"
    assert rig.handled_on("Two") == date(2026, 12, 23)  # the day it went to review
    assert rig.write("Two", "entry").done_on == date(2026, 12, 24)


async def test_second_search_only_when_first_finds_nothing(rig: Rig) -> None:
    rig.library(["One", "Two"], videos=False)
    rig.topic_video("One")
    rig.plain_video("Two")
    assert await rig.runner.run_once() == "done"
    assert rig.searches() == [
        f"One {ARTIST} {PHRASE}",
        f"Two {ARTIST} {PHRASE}",
        f"Two {ARTIST}",
    ]
    assert (rig.match("One").searches_done, rig.match("Two").searches_done) == (1, 2)
    assert rig.liked() == ["One", "Two"]


async def test_allowance_ends_between_the_two_searches(rig: Rig) -> None:
    rig.use(limits(searches=1))
    rig.library(["One"], videos=False)
    # Three videos of the wrong length for each search, from channels of somebody else.
    for number, duration in enumerate(["PT9M", "PT3M41S", "PT3M42S"]):
        rig.topic_video("One", f"first{number}", duration=duration, channel="Somebody - Topic")
    for number, duration in enumerate(["PT8M", "PT3M43S", "PT3M41S"]):
        rig.plain_video("One", f"second{number}", duration=duration, channel="Somebody Else")
        rig.fake.videos[f"second{number}"].description = ARTIST
    assert await rig.runner.run_once() == "allowance"
    match = rig.match("One")
    assert (match.state, match.searches_done) == ("waiting", 1)
    first = [c.video_id for c in rig.candidates("One")]
    assert first == ["first1", "first2", "first0"]

    assert await rig.runner.run_once() == "allowance"  # the same day: nothing is sent
    assert len(rig.searches()) == 1
    rig.next_day()
    del rig.fake.videos["first1"]  # so only the first search has found this one
    assert await rig.runner.run_once() == "done"
    assert rig.searches() == [f"One {ARTIST} {PHRASE}", f"One {ARTIST}"]
    match = rig.match("One")
    assert (match.state, match.searches_done, match.video_id) == ("review", 2, None)
    best = rig.candidates("One")
    assert [c.rank for c in best] == [1, 2, 3, 4, 5]
    assert len({c.video_id for c in best}) == 5
    scores = [c.score for c in best]
    assert scores == sorted(scores, reverse=True)
    assert best[0].video_id == "first1"
    assert {c.video_id[:-1] for c in best} == {"first", "second"}
    assert rig.status("One") == "review"
    assert rig.handled_on("One") == date(2026, 12, 24)


async def test_one_search_can_settle_several_songs(rig: Rig) -> None:
    rig.library(["Echo Harbour", "Silver Echo", "Lonely"])
    # The search for the first song also returns the video of the second.
    rig.fake.videos[rig.video_id("Silver Echo")].description += "Album with Echo Harbour"
    assert await rig.runner.run_once() == "done"
    assert rig.searches() == [f"Echo Harbour {ARTIST} {PHRASE}", f"Lonely {ARTIST} {PHRASE}"]
    match = rig.match("Silver Echo")
    assert (match.state, match.video_id) == ("matched", rig.video_id("Silver Echo"))
    assert (match.decided_by, match.searches_done) == ("app", 0)
    assert match.score is not None and match.score >= 0.9
    assert rig.liked() == ["Echo Harbour", "Silver Echo", "Lonely"]


async def test_searches_ahead_when_writes_run_out(rig: Rig) -> None:
    titles = tunes(110)
    rig.library(titles, {"Mix": titles, "More": titles})
    assert await rig.runner.run_once() == "allowance"
    with rig.sessions() as session:
        day = session.get(AllowanceDay, date(2026, 12, 23))
        assert day is not None
        assert (day.searches, day.write_units) == (100, 196 * 50)
    assert (rig.fake.searches, rig.fake.write_units) == (100, 196 * 50)
    moved = [t for t in titles if rig.status(t) == "moved"]
    assert moved == titles[: len(moved)] and len(moved) == 64  # 2 playlists + 64 * 3 + 2
    assert rig.match(titles[99]).state == "matched"
    assert rig.match(titles[99]).searches_done == 1


async def test_review_does_not_block(rig: Rig) -> None:
    rig.library(["One", "Two", "Three"], videos=False)
    rig.topic_video("Two")
    rig.topic_video("Three")
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "review"
    assert rig.candidates("One") == []
    assert rig.liked() == ["Two", "Three"]


async def test_retries_then_fails_and_carries_on(rig: Rig) -> None:
    rig.library(["One", "Two"])
    rig.fake.fail_next_call("videos.rate", 503, "backendError", times=6)
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == [2, 4, 8, 16, 32]
    like = rig.write("One", "like")
    assert (like.state, like.error_kind, like.attempts) == ("failed", "busy", 6)
    assert (rig.status("One"), rig.status("Two")) == ("failed", "moved")
    assert rig.handled_on("One") == date(2026, 12, 23)


async def test_failed_playlist_entry_keeps_the_like(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    rig.fake.fail_next_call("playlistItems.insert", 400, "somethingOdd")
    assert await rig.runner.run_once() == "done"
    assert rig.write("One", "like").state == "done"
    entry = rig.write("One", "entry")
    assert (entry.state, entry.error_kind) == ("failed", "unknown")
    assert rig.status("One") == "failed"
    sent = rig.writes_to(RATE)
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One"]
    assert (rig.writes_to(RATE), rig.writes_to(PLAYLISTS), rig.writes_to(ITEMS)) == (sent, 1, 2)
    assert rig.status("One") == "moved"


async def test_playlist_full_fails_the_rest_of_that_list(rig: Rig) -> None:
    rig.library(["One", "Three"], {"Mix": ["One", "Two", "Three", "Four"], "More": ["Two"]})
    rig.fake.playlist_limit = 1
    listener = Listener(rig.events)
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One"]
    assert rig.on_youtube("More") == ["Two"]
    assert rig.liked() == ["One", "Three"]
    mix = [w for w in rig.writes(kind="entry") if w.list_id == rig.writes("Four")[0].list_id]
    assert [(w.state, w.error_kind) for w in mix] == [
        ("done", None),
        ("failed", "playlist_full"),
        ("failed", "playlist_full"),
        ("failed", "playlist_full"),
    ]
    assert [rig.status(t) for t in ("One", "Two", "Three", "Four")] == [
        "moved",
        "failed",
        "failed",
        "failed",
    ]
    # Four was never looked at, but it failed too: it has its day and its event.
    assert rig.handled_on("Four") == date(2026, 12, 23)
    assert f"Four {ARTIST} {PHRASE}" not in rig.searches()
    seen = await listener.stop()
    assert {"type": "song", "id": rig.track_id("Four"), "status": "failed"} in seen
    assert {"type": "song", "id": rig.track_id("Two"), "status": "failed"} in seen


async def test_ten_equal_failures_in_a_row_pause(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles)
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=9)
    assert await rig.runner.run_once(max_songs=10) == "done"
    assert [rig.status(t) for t in titles[:10]] == ["failed"] * 9 + ["moved"]
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=11)
    assert await rig.runner.run_once() == "repeated_failures"
    assert [rig.status(t) for t in titles[10:]] == ["failed"] * 10


async def test_searches_are_a_second_apart(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three", "Four"], videos=False)
    for title in ("One", "Three", "Four"):
        rig.topic_video(title)
    rig.plain_video("Two")
    started: list[float] = []
    search, like = rig.youtube.search, rig.youtube.like

    async def timed_search(query: str) -> object:
        started.append(rig.clock.now.timestamp())
        return await search(query)

    async def slow_like(video_id: str) -> None:
        await like(video_id)
        rig.clock.advance(0.25)

    monkeypatch.setattr(rig.youtube, "search", timed_search)
    monkeypatch.setattr(rig.youtube, "like", slow_like)
    # One is liked; the like of Two finds no allowance; Three and Four are searched ahead.
    assert await rig.runner.run_once() == "allowance"
    assert len(started) == 5
    assert all(later - earlier >= 1 for earlier, later in zip(started, started[1:], strict=False))
    assert rig.sleeps == pytest.approx([0.75, 1, 1, 1])


async def test_early_quota_error_waits(rig: Rig) -> None:
    rig.library(["One", "Two"], {"Mix": ["One"]})
    rig.fake.fail_next_call("videos.rate", 403, "quotaExceeded")
    assert await rig.runner.run_once() == "allowance"
    assert {w.state for w in rig.writes()} <= {"waiting", "done"}
    assert (rig.status("One"), rig.status("Two")) == ("waiting", "waiting")
    rig.next_day()
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == ["One", "One", "Two"]  # the first was refused


async def test_early_quota_error_on_a_search_waits(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.fail_next_call("search.list", 403, "quotaExceeded")
    assert await rig.runner.run_once() == "allowance"
    assert rig.status("One") == "waiting"
    rig.next_day()
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "moved"


async def test_signed_out_pauses_with_write_still_waiting(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.fail_next_call("videos.rate", 401, "authError", times=2)
    assert await rig.runner.run_once() == "signed_out"
    like = rig.write("One", "like")
    assert (like.state, like.error_kind) == ("waiting", None)
    assert rig.status("One") == "waiting"
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "moved"


async def test_two_songs_with_the_same_video(rig: Rig) -> None:
    rig.library(["One", "Uno"], {"Mix": ["One", "Uno"]}, videos=False)
    rig.topic_video("One")
    await rig.runner.run_once()
    rig.approve("Uno", rig.video_id("One"))
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == ["One"]
    like = rig.write("Uno", "like")
    assert (like.state, like.error_kind) == ("already_there", None)
    assert rig.on_youtube("Mix") == ["One", "One"]
    assert (rig.status("One"), rig.status("Uno")) == ("moved", "moved")


async def test_refused_repeat_counts_as_already_there(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["One", "Two", "One", "Three", "Four"], "Old": ["Two"]})
    rig.append_to("Old", "Two")
    del rig.fake.videos[rig.video_id("Three")]  # goes to review first
    add, calls = rig.youtube.add_to_playlist, 0

    async def refuse_the_second(playlist_id: str, video_id: str, position: int | None) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:  # the repeat of One
            rig.fake.fail_next_call("playlistItems.insert", 409, "videoAlreadyInPlaylist")
        await add(playlist_id, video_id, position)

    monkeypatch.setattr(rig.youtube, "add_to_playlist", refuse_the_second)
    assert await rig.runner.run_once() == "done"
    refused = rig.writes("One")[1]
    assert (refused.state, refused.error_kind) == ("already_there", "already_there")
    assert refused.done_on == date(2026, 12, 23)
    assert rig.status("One") == "moved"
    found = next(w for w in rig.writes("Two") if w.state == "already_there")
    assert found.error_kind is None
    # The refused repeat added nothing, so it does not count for the place of a later song.
    rig.topic_video("Three")
    rig.approve("Three")
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "Two", "Three", "Four"]


async def test_wakes_after_sleeping_through_reset(rig: Rig) -> None:
    rig.use(limits(searches=1))
    rig.library(["One", "Two"])

    def computer_sleeps(seconds: float) -> None:
        if seconds == 60:
            rig.clock.advance(3 * 24 * 3600)

    rig.on_sleep = computer_sleeps
    async with running(rig):
        await until(lambda: rig.handled_on("Two") is not None)
    assert rig.sleeps.count(60) == 1
    assert rig.handled_on("One") == date(2026, 12, 23)
    assert rig.handled_on("Two") == date(2026, 12, 26)


async def test_run_forever_stops_when_paused_and_resumes_on_wake(rig: Rig) -> None:
    rig.library(["One", "Two"], state="paused")
    async with running(rig):
        await asyncio.sleep(0.03)
        assert rig.searches() == []
        rig.set_state("running")
        await asyncio.sleep(0.03)
        assert rig.searches() == []  # it waits for the wake-up call
        rig.on_sleep = lambda _: rig.set_state("paused")  # just before the search for Two
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "paused")
        await asyncio.sleep(0.03)
        assert (rig.status("One"), len(rig.searches())) == ("moved", 1)
        assert rig.sleeps == [1]
        rig.on_sleep = None
        rig.set_state("running")
        rig.runner.wake()
        await until(lambda: rig.handled_on("Two") is not None)
