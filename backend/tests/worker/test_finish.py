"""The end of a move: the final check, keeping YouTube's data fresh, and removing it all."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from conftest import GOOGLE_CLIENT_ID, SPOTIFY_CLIENT_ID, StepClock, connect_spotify
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.spotify import song as spotify_song
from fakes.youtube import FakePlaylist, FakeYouTube, SimulatedCrash
from helpers import (
    ARTIST,
    ITEMS,
    RATINGS,
    Listener,
    Rig,
    a_library,
    around,
    limits,
    open_rig,
    running,
    tunes,
    until,
)
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError

from segue.config import Settings
from segue.errors import ServiceError
from segue.library import export_json, save_library
from segue.models import (
    AllowanceDay,
    ByHandItem,
    Candidate,
    Connection,
    Entry,
    Match,
    Migration,
    SourceList,
    Track,
    Write,
)
from segue.sources.spotify import Spotify
from segue.targets.youtube import YOUTUBE_LIMITS
from segue.worker import finish, runner
from segue.worker.context import Context, PassEnded
from segue.worker.finish import MoveUnderWay, Report, clean_up, final_check, refresh_old_matches

pytestmark = pytest.mark.anyio

ALL_BUSY = [2, 4, 8, 16, 32]
ADDED_LATER = "Added on Spotify after you chose what to move"
VIDEOS = "/youtube/v3/videos"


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


def context(rig: Rig) -> Context:
    return Context(rig.sessions, rig.youtube, rig.allowance, rig.clock, rig.sleep, rig.events)


async def check(rig: Rig) -> Report | None:
    return await final_check(context(rig), rig.source)


async def moved(rig: Rig, *args: Any, **kwargs: Any) -> None:
    """A library that was moved completely and is about to be checked."""
    rig.library(*args, **kwargs)
    assert await rig.runner.run_once() == "done"
    rig.set_state("checking")


async def to_the_end(rig: Rig, state: str = "running") -> list[str]:
    """Let the loop run until the move is finished; returns the states it went through."""
    listener = Listener(rig.events)
    rig.set_state(state)
    async with running(rig):
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "finished")
    return [event["state"] for event in await listener.stop() if event["type"] == "state"]


def playlist(rig: Rig, name: str) -> FakePlaylist:
    (found,) = [p for p in rig.fake.playlists.values() if p.title == name]
    return found


def remove(rig: Rig, name: str, *titles: str) -> None:
    """The user removes one copy of each of these songs from a YouTube playlist."""
    items = playlist(rig, name).items
    for title in titles:
        items.remove(next(item for item in items if item.video_id == rig.video_id(title)))


def unselect(rig: Rig, name: str) -> None:
    with rig.sessions.begin() as session:
        session.execute(update(SourceList).where(SourceList.name == name).values(selected=False))


def selected(rig: Rig) -> dict[str, bool]:
    with rig.sessions() as session:
        return {row.name: row.selected for row in session.scalars(select(SourceList))}


def by_hand(rig: Rig) -> list[tuple[str, str, str, bool]]:
    with rig.sessions() as session:
        return [(i.kind, i.name, i.detail, i.done) for i in session.scalars(select(ByHandItem))]


def ends(rig: Rig, title: str, kind: str) -> list[tuple[str, str | None]]:
    return [(w.state, w.error_kind) for w in rig.writes(title, kind)]


# ---- the final check: Spotify --------------------------------------------------------------------


async def test_new_spotify_songs_are_added_to_the_plan(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    rig.on_spotify(["One", "Two"], {"Mix": ["One", "Three"]})
    states = await to_the_end(rig)
    assert states == ["checking", "running", "checking", "finished"]
    assert rig.liked() == ["One", "Two"]
    assert rig.on_youtube("Mix") == ["One", "Three"]
    assert rig.report() == {
        "songs_moved": 3,
        "songs_total": 3,
        "new_from_spotify": 2,
        "spotify_checked": True,
        "missing": 0,
        "repeats_refused": 0,
    }
    with rig.sessions() as session:
        assert session.scalars(select(Migration.finished_at)).one() == rig.clock()


async def test_new_songs_are_summed_over_all_rounds(rig: Rig) -> None:
    await moved(rig, ["One"], {"Mix": ["One"]})
    source = rig.on_spotify(["One", "Two", "Three"], {"Mix": ["One", "Two"]})

    def add_more(read: int) -> None:
        if read == 2:
            rig.on_spotify(["One", "Two", "Three", "Four"], {"Mix": ["One", "Two"]})

    source.on_read = add_more
    await to_the_end(rig, "checking")
    assert source.reads == 3
    assert rig.report()["new_from_spotify"] == 3  # Two has two new writes, but is one song


async def test_the_sum_between_two_rounds_is_part_of_a_whole_report(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.on_spotify(["One", "Two"])
    assert await check(rig) is None
    assert Report(**rig.report()) == Report(1, 2, 1, True, 0, 0)


async def test_a_saved_song_that_nobody_planned_is_not_called_moved(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.library(["One", "Two"], state="checking")
    assert await check(rig) is None
    await to_the_end(rig)
    assert rig.liked() == ["One", "Two"]


async def test_songs_removed_from_spotify_are_ignored(rig: Rig) -> None:
    await moved(rig, ["One", "Two"], {"Mix": ["One"]})
    rig.on_spotify(["Two"])
    assert await check(rig) == Report(2, 2, 0, True, 0, 0)


async def test_a_new_copy_of_a_song_in_review_does_not_go_round_forever(rig: Rig) -> None:
    rig.library(["One"], {"Mix": []}, videos=False)
    source = rig.on_spotify(["One"], {"Mix": ["One"]})
    rig.fake.videos.clear()
    assert await to_the_end(rig) == ["checking", "running", "checking", "finished"]
    assert source.reads == 2
    assert rig.report()["songs_moved"] == 0
    assert rig.status("One") == "review"


async def test_a_new_playlist_is_moved_if_every_playlist_was_chosen(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    unselect(rig, "Liked songs")  # likes do not count for this
    rig.on_spotify(["One", "Two"], {"Mix": ["One"], "Late": ["Three", "One"]})
    await to_the_end(rig)
    assert rig.on_youtube("Late") == ["Three", "One"]
    assert rig.fake.likes == set()
    assert selected(rig) == {"Liked songs": False, "Mix": True, "Late": True}
    assert by_hand(rig) == []


async def test_the_first_playlist_of_all_is_moved(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.on_spotify(["One"], {"Late": ["Two"]})
    await to_the_end(rig, "checking")
    assert rig.on_youtube("Late") == ["Two"]


async def test_a_new_playlist_goes_on_the_by_hand_list_if_one_was_left_out(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One"], "Old": ["Two"]})
    unselect(rig, "Old")
    library = a_library(["One", "Four"], {"Mix": ["One"], "Old": ["Two"], "Late": ["Three"]})
    foreign = replace(
        library.lists[-1], spotify_id="x", name="Foreign", movable="made_by_other", songs=()
    )
    rig.on_spotify(["Four"]).library = replace(library, lists=(*library.lists, foreign))
    await to_the_end(rig)
    assert [p.title for p in rig.fake.playlists.values()] == ["Mix"]
    assert rig.liked() == ["One", "Four"]  # the list the user chose goes on growing
    assert selected(rig) == {
        "Liked songs": True,
        "Mix": True,
        "Old": False,
        "Late": False,
        "Foreign": False,  # its by-hand item comes from the source
    }
    assert by_hand(rig) == [("playlist", "Late", ADDED_LATER, False)]
    assert [one["name"] for one in export_json(rig.sessions)["lists"] if one["songs"]][-1] == "Late"
    # Checking again adds nothing twice and keeps the mark.
    with rig.sessions.begin() as session:
        session.execute(update(ByHandItem).values(done=True))
    await to_the_end(rig, "checking")
    assert by_hand(rig) == [("playlist", "Late", ADDED_LATER, True)]


async def test_a_crash_while_saving_never_chooses_a_new_playlist(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await moved(rig, ["One"], {"Mix": ["One"], "Old": ["Two"]})
    unselect(rig, "Old")
    rig.on_spotify(["One"], {"Mix": ["One"], "Old": ["Two"], "Late": ["Three"]})

    def crash(_: Any) -> int:
        raise SimulatedCrash

    with monkeypatch.context() as patch:
        patch.setattr(finish, "sync_writes", crash)
        with pytest.raises(SimulatedCrash):
            await check(rig)
    assert not selected(rig).get("Late", False)
    assert await rig.runner.run_once() == "done"
    assert await check(rig) is not None
    assert by_hand(rig) == [("playlist", "Late", ADDED_LATER, False)]
    assert "Late" not in [p.title for p in rig.fake.playlists.values()]


@pytest.mark.parametrize(
    "error",
    [
        ServiceError("busy", ""),
        ServiceError("signed_out", ""),
        ServiceError("allowance", ""),
        ServiceError("unknown", ""),
        KeyError("Dreams by Fleetwood Mac"),
        None,
    ],
)
async def test_check_works_without_spotify(
    rig: Rig, error: Exception | None, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="segue")
    rig.library(["One"])
    if error is not None:
        rig.on_spotify(["One", "Two"]).error = error
    assert await to_the_end(rig) == ["checking", "finished"]
    assert Report(**rig.report()) == Report(1, 1, 0, False, 0, 0)
    assert "Dreams" not in caplog.text


async def test_what_spotify_sends_cannot_stop_the_move(rig: Rig) -> None:
    rig.library(["One"])
    source = rig.on_spotify(["One"])
    source.library = a_library(["One", "Half a \ud83c"])  # cannot be stored as text
    await to_the_end(rig)
    assert Report(**rig.report()) == Report(1, 1, 0, False, 0, 0)


async def test_a_locked_database_is_not_a_problem_of_spotify(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await moved(rig, ["One"])
    rig.on_spotify(["One", "Two"])

    def locked(*_: Any) -> int:
        raise OperationalError("", {}, Exception("database is locked"))

    with monkeypatch.context() as patch:
        patch.setattr(finish, "save_library", locked)
        with pytest.raises(OperationalError):
            await check(rig)
    await to_the_end(rig, "checking")
    assert rig.status("Two") == "moved"


async def test_a_pause_while_spotify_is_read_stops_the_check(rig: Rig) -> None:
    await moved(rig, ["One"])
    source = rig.on_spotify(["One", "Two"])
    source.on_read = lambda _: rig.set_state("paused")
    with pytest.raises(PassEnded) as ended:
        await check(rig)
    assert ended.value.reason == "paused"
    with rig.sessions() as session:
        assert session.scalar(select(func.count()).select_from(Track)) == 1


async def test_the_real_spotify_source(rig: Rig, fake_spotify: FakeSpotify) -> None:
    await connect_spotify(rig.sign_ins, rig.internet)
    fake_spotify.add_like(spotify_song("s1", "One", (ARTIST,), duration_ms=210_000))
    fake_spotify.add_playlist("p1", "Mix", [spotify_song("s1", "One", (ARTIST,))])
    rig.source = Spotify(rig.settings, rig.sign_ins, rig.http, rig.sleep)
    rig.use(YOUTUBE_LIMITS)
    save_library(rig.sessions, await rig.source.read(lambda _: None))
    for title in ("One", "Two", "Three"):
        rig.topic_video(title)
    fake_spotify.add_like(spotify_song("s2", "Two", (ARTIST,), duration_ms=210_000))
    fake_spotify.add_playlist(
        "p2", "Late", [spotify_song("s3", "Three", (ARTIST,), duration_ms=210_000)]
    )
    await to_the_end(rig)
    assert rig.fake.like_order == ["v-One", "v-Two"]
    assert (rig.on_youtube("Mix"), rig.on_youtube("Late")) == (["One"], ["Three"])
    assert Report(**rig.report()) == Report(3, 3, 2, True, 0, 0)
    # The user has cancelled Spotify's access: the check still works.
    fake_spotify.revoke_all_refresh_tokens()
    fake_spotify.access_tokens.clear()
    await to_the_end(rig, "checking")
    assert Report(**rig.report()) == Report(3, 3, 2, False, 0, 0)


# ---- the final check: YouTube --------------------------------------------------------------------


async def test_song_missing_on_youtube_becomes_a_failure(rig: Rig) -> None:
    await moved(rig, ["One", "Two", "Three"], {"Mix": ["One", "Two"]})
    rig.fake.likes -= {"v-One", "v-Two"}
    remove(rig, "Mix", "One")
    listener = Listener(rig.events)
    assert await check(rig) == Report(1, 3, 0, False, 2, 0)  # One counts once
    assert ends(rig, "One", "like") == [("failed", "not_found_at_check")]
    assert ends(rig, "One", "entry") == [("failed", "not_found_at_check")]
    assert ends(rig, "Two", "like") == [("failed", "not_found_at_check")]
    assert ends(rig, "Two", "entry") == [("done", None)]
    assert rig.status("Three") == "moved"
    failed = [e["id"] for e in await listener.stop() if e.get("status") == "failed"]
    assert set(failed) == {rig.track_id("One"), rig.track_id("Two")}
    # Each of them can be tried again.
    rig.retry_failures()
    await to_the_end(rig)
    assert rig.fake.likes == {"v-One", "v-Two", "v-Three"}
    assert sorted(rig.on_youtube("Mix")) == ["One", "Two"]
    assert Report(**rig.report()) == Report(3, 3, 0, False, 0, 0)


async def test_songs_found_missing_before_still_count_the_next_time(rig: Rig) -> None:
    await moved(rig, ["One", "Two"])
    rig.fake.likes.clear()
    assert await check(rig) == Report(0, 2, 0, False, 2, 0)
    assert await check(rig) == Report(0, 2, 0, False, 2, 0)


async def test_shared_video_is_not_reported_missing(rig: Rig) -> None:
    rig.library(["One", "Uno"], {"Mix": ["One", "Uno"]}, videos=False)
    rig.topic_video("One")
    await rig.runner.run_once()
    rig.approve("Uno", "v-One")
    await to_the_end(rig)
    assert Report(**rig.report()) == Report(2, 2, 0, False, 0, 0)
    # With one copy left, it is the later song that has none.
    remove(rig, "Mix", "One")
    rig.set_state("checking")
    assert await check(rig) == Report(1, 2, 0, False, 1, 0)
    assert ends(rig, "One", "entry") == [("done", None)]
    assert ends(rig, "Uno", "entry") == [("failed", "not_found_at_check")]


async def test_the_last_copies_of_a_repeated_song_are_the_missing_ones(rig: Rig) -> None:
    await moved(rig, playlists={"Mix": ["One", "Two", "One", "One"]})
    remove(rig, "Mix", "One", "One")
    assert await check(rig) == Report(1, 2, 0, False, 1, 0)
    assert ends(rig, "One", "entry") == [
        ("done", None),
        ("failed", "not_found_at_check"),
        ("failed", "not_found_at_check"),
    ]


async def test_other_videos_and_another_order_are_not_reported(rig: Rig) -> None:
    await moved(rig, playlists={"Mix": ["One", "Two"]})
    rig.topic_video("Own")
    items = playlist(rig, "Mix").items
    items.reverse()
    items.append(replace(items[0], id="own", video_id="v-Own"))
    items.append(replace(items[0], id="twice"))
    assert await check(rig) == Report(2, 2, 0, False, 0, 0)


async def refused_repeat(rig: Rig) -> None:
    """Mix holds One once; YouTube refused the copies for its repeat and for Uno."""
    rig.library(playlists={"Mix": ["One", "One", "Uno"]}, videos=False)
    rig.topic_video("One")
    with rig.sessions.begin() as session:
        for title in ("One", "Uno"):
            session.add(Match(track_id=rig.track_id(title), state="matched", video_id="v-One"))
    add = rig.youtube.add_to_playlist

    async def once(playlist_id: str, video_id: str, position: int | None) -> None:
        if rig.fake.playlists[playlist_id].items:
            raise ServiceError("already_there", "")
        await add(playlist_id, video_id, position)

    rig.youtube.add_to_playlist = once  # type: ignore[method-assign]
    assert await rig.runner.run_once() == "done"
    rig.set_state("checking")


async def test_a_repeat_that_youtube_refused_is_counted_but_not_missing(rig: Rig) -> None:
    await refused_repeat(rig)
    assert rig.on_youtube("Mix") == ["One"]
    assert await check(rig) == Report(2, 2, 0, False, 0, 2)


async def test_a_refused_repeat_takes_no_copy_from_a_later_song(rig: Rig) -> None:
    await refused_repeat(rig)
    first, second = rig.writes("One", "entry")
    with rig.sessions.begin() as session:  # as if the later one of the two had been added
        session.get_one(Write, first.id).state = "already_there"
        session.get_one(Write, first.id).error_kind = "already_there"
        session.get_one(Write, second.id).state = "done"
        session.get_one(Write, second.id).error_kind = None
    assert await check(rig) == Report(2, 2, 0, False, 0, 2)


async def test_a_refused_repeat_is_missing_when_no_copy_is_left_at_all(rig: Rig) -> None:
    await refused_repeat(rig)
    remove(rig, "Mix", "One")
    assert await check(rig) == Report(0, 2, 0, False, 2, 0)


async def test_songs_that_were_there_before_the_move_are_checked_too(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One", "Two"]})
    rig.append_to("Mix", "One")
    rig.fake.likes.add("v-One")
    await rig.runner.run_once()
    assert ends(rig, "One", "like") + ends(rig, "One", "entry") == [("already_there", None)] * 2
    rig.fake.likes.clear()
    remove(rig, "Mix", "One")
    rig.set_state("checking")
    assert await check(rig) == Report(1, 2, 0, False, 1, 0)
    assert rig.status("One") == "failed"


async def test_a_playlist_that_is_gone_fails_all_its_songs(rig: Rig) -> None:
    await moved(rig, ["Three"], {"Mix": ["One", "Two", "One"], "More": ["One"]})
    del rig.fake.playlists[playlist(rig, "Mix").id]
    assert await check(rig) == Report(1, 3, 0, False, 2, 0)
    assert ends(rig, "Two", "entry") == [("failed", "playlist_gone")]
    assert ends(rig, "One", "entry") == [("failed", "playlist_gone")] * 2 + [("done", None)]


async def test_a_refused_repeat_goes_with_its_playlist(rig: Rig) -> None:
    await refused_repeat(rig)
    rig.fake.playlists.clear()
    assert await check(rig) == Report(0, 2, 0, False, 2, 0)
    assert {w.error_kind for w in rig.writes(kind="entry")} == {"playlist_gone"}


async def test_songs_that_never_got_into_a_deleted_playlist_are_not_missing_ones(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    await rig.runner.run_once(max_songs=1)
    rig.fake.playlists.clear()
    await rig.runner.run_once()
    rig.set_state("checking")
    assert await check(rig) == Report(0, 2, 0, False, 1, 0)  # both failed, One was there once


async def test_lists_that_are_no_longer_chosen_are_not_checked(rig: Rig) -> None:
    await moved(rig, ["One"], {"Mix": ["One"], "Old": ["One"]})
    unselect(rig, "Liked songs")
    unselect(rig, "Old")
    rig.fake.likes.clear()
    del rig.fake.playlists[playlist(rig, "Old").id]
    assert await check(rig) == Report(1, 1, 0, False, 0, 0)
    assert rig.reads_of(ITEMS) == 1


async def test_the_video_that_was_sent_is_compared_not_the_present_one(rig: Rig) -> None:
    await moved(rig, ["One"], {"Mix": ["One"]})
    rig.topic_video("Other")
    rig.approve("One", "v-Other")
    assert await check(rig) == Report(1, 1, 0, False, 0, 0)


async def test_review_and_failed_songs_do_not_block_finishing(rig: Rig) -> None:
    rig.library(["One", "Two", "Three", "Four"], {"Mix": ["Five"]}, videos=False)
    for title in ("One", "Two", "Three", "Five"):
        rig.topic_video(title)
    rig.skip("Three")
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    rig.fake.fail_next_call("playlists.insert", 400, "somethingOdd")  # this write waits for good
    assert await to_the_end(rig) == ["checking", "finished"]
    assert [rig.status(t) for t in ("One", "Two", "Three", "Four", "Five")] == [
        "failed",
        "moved",
        "skipped",
        "review",
        "failed",
    ]
    assert [w.state for w in rig.writes(kind="playlist")] == ["waiting"]
    assert Report(**rig.report()) == Report(1, 5, 0, False, 0, 0)


async def test_approving_after_finish_moves_the_song(rig: Rig) -> None:
    rig.library(["One", "Two"], videos=False)
    rig.topic_video("One")
    listener = Listener(rig.events)
    async with running(rig):
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "finished")
        assert Report(**rig.report()) == Report(1, 2, 0, False, 0, 0)
        rig.topic_video("Two")
        rig.approve("Two")
        rig.set_state("running")
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "finished")
    assert rig.liked() == ["One", "Two"]
    assert Report(**rig.report()) == Report(2, 2, 0, False, 0, 0)
    states = [e["state"] for e in await listener.stop() if e["type"] == "state"]
    assert states == ["checking", "finished"] * 2


async def test_a_song_approved_during_the_check_is_moved(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One", "Two"], videos=False)
    rig.topic_video("One")
    rig.topic_video("Two", "v-Two", description="", channel="Somebody")  # goes to review

    async def approve(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.approve("Two")
        return await send()

    around(rig, monkeypatch, "liked_among", 2, approve)  # the first is before the like of One
    assert await to_the_end(rig) == ["checking", "running", "checking", "finished"]
    assert rig.liked() == ["One", "Two"]


async def test_what_the_user_changes_during_the_check_is_respected(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await moved(rig, ["One"])
    rig.fake.likes.clear()

    async def send_again(send: Callable[[], Awaitable[Any]]) -> Any:
        with rig.sessions.begin() as session:
            session.execute(update(Write).values(state="waiting"))
        return await send()

    around(rig, monkeypatch, "liked_among", 1, send_again)
    assert await check(rig) is None
    assert ends(rig, "One", "like") == [("waiting", None)]  # and not failed


async def test_a_song_approved_just_after_the_check_is_moved(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One", "Two"], videos=False)
    rig.topic_video("One")
    rounds: list[Report | None] = []

    async def approve_after(*args: Any) -> Report | None:
        rounds.append(await final_check(*args))
        if len(rounds) == 1:
            rig.topic_video("Two")
            rig.approve("Two")
        return rounds[-1]

    monkeypatch.setattr(runner, "final_check", approve_after)
    assert await to_the_end(rig) == ["checking", "running", "checking", "finished"]
    assert rounds[0] is not None
    assert rig.liked() == ["One", "Two"]
    assert Report(**rig.report()) == Report(2, 2, 0, False, 0, 0)


# ---- what interrupts the check -------------------------------------------------------------------


async def test_a_check_without_allowance_goes_on_the_next_day(rig: Rig) -> None:
    await moved(rig, ["One", "Two"], {"Mix": ["One"]})
    rig.fake.likes.discard("v-Two")
    rig.fake.fail_next_call("playlistItems.list", 403, "quotaExceeded")
    seen: set[str] = set()
    rig.on_sleep = lambda _: seen.add(rig.migration()[0])
    day = rig.allowance.today()
    assert await to_the_end(rig, "checking") == ["finished"]
    assert seen == {"checking"}
    assert rig.allowance.today() == day + timedelta(days=1)
    # Two was found missing on the first day.
    assert Report(**rig.report()) == Report(1, 2, 0, False, 1, 0)


@pytest.mark.parametrize(
    "reason,times,kind",
    [("authError", 2, "signed_out"), ("youtubeSignupRequired", 1, "no_channel")],
)
async def test_a_check_pauses_when_youtube_needs_the_user(
    rig: Rig, reason: str, times: int, kind: str
) -> None:
    await moved(rig, ["One"])
    rig.fake.fail_next_call("videos.getRating", 401, reason, times=times)
    async with running(rig):
        await until(lambda: rig.migration()[0] == "paused")
    assert rig.migration() == ("paused", kind)
    assert rig.status("One") == "moved"
    assert await to_the_end(rig) == ["checking", "finished"]


async def test_a_busy_check_waits_like_the_worker_and_then_a_minute(rig: Rig) -> None:
    await moved(rig, ["One"], {"Mix": ["One"]})
    rig.sleeps.clear()
    rig.fake.fail_next_call("videos.getRating", 503, "backendError", times=2)
    rig.fake.fail_next_call("playlistItems.list", 503, "backendError", times=6)
    assert await to_the_end(rig, "checking") == ["finished"]
    assert rig.sleeps == [2, 4, *ALL_BUSY, 60]
    assert Report(**rig.report()) == Report(1, 1, 0, False, 0, 0)


async def test_a_pause_is_seen_between_two_requests_of_the_check(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    titles = tunes(120)
    rig.library(titles)
    with rig.sessions.begin() as session:
        finish.sync_writes(session)
        for write in session.scalars(select(Write)):
            write.state, write.video_id = "done", f"v-{write.track_id}"
            rig.fake.likes.add(write.video_id)
    rig.set_state("checking")
    assert await check(rig) == Report(120, 120, 0, False, 0, 0)
    asked = [r.query["id"].count(",") + 1 for r in rig.fake.requests_to(RATINGS)]
    assert asked == [50, 50, 20]

    async def pause(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.set_state("paused")
        return await send()

    around(rig, monkeypatch, "liked_among", 2, pause)
    with pytest.raises(PassEnded):
        await check(rig)
    assert len(rig.fake.requests_to(RATINGS)) == 3 + 2


async def test_a_pause_during_the_check_is_not_overwritten(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await moved(rig, ["One"])

    async def pause_meanwhile(send: Callable[[], Awaitable[Any]]) -> Any:
        found = await send()
        rig.set_state("paused")
        return found

    around(rig, monkeypatch, "liked_among", 1, pause_meanwhile)
    async with running(rig):
        await until(lambda: rig.migration()[0] == "paused")
        await asyncio.sleep(0.03)
    assert rig.migration() == ("paused", None)
    with rig.sessions() as session:
        assert session.execute(select(Migration.report, Migration.finished_at)).one() == (
            None,
            None,
        )


# ---- the whole move ------------------------------------------------------------------------------


async def test_a_whole_move_over_several_days(rig: Rig) -> None:
    titles = tunes(9)
    likes, songs = titles[:6], titles[4:]
    rig.use(limits(searches=5, writes=5))
    rig.library(likes, {"Mix": songs})
    source = rig.on_spotify(likes, {"Mix": songs})
    first = rig.allowance.today()
    days: list[tuple[int, str]] = []

    def on_sleep(_: float) -> None:
        now = ((rig.allowance.today() - first).days + 1, rig.migration()[0])
        if not days or days[-1] != now:
            days.append(now)
        if now[0] == 2:
            rig.topic_video("Late")
            source.library = a_library([*likes, "Late"], {"Mix": songs})

    rig.on_sleep = on_sleep
    states = await to_the_end(rig)
    assert states == ["checking", "running", "checking", "finished"]
    # 6 likes, a playlist and 5 entries take three days; the late song still fits into the third.
    assert days == [(1, "running"), (2, "running"), (3, "running")]
    assert rig.fake.like_order == [rig.video_id(t) for t in [*likes, "Late"]]
    assert rig.on_youtube("Mix") == songs
    assert rig.fake.writes_applied == 13
    assert Report(**rig.report()) == Report(10, 10, 1, True, 0, 0)


# ---- old data ------------------------------------------------------------------------------------


def seen_at(rig: Rig, title: str, when: datetime) -> None:
    """Pretend that what is known about this song's videos was read then."""
    track_id = rig.track_id(title)
    with rig.sessions.begin() as session:
        session.execute(update(Match).where(Match.track_id == track_id).values(checked_at=when))
        session.execute(
            update(Candidate).where(Candidate.track_id == track_id).values(fetched_at=when)
        )


def asked_for(rig: Rig) -> list[set[str]]:
    """The videos of each request for details."""
    return [set(r.query["id"].split(",")) for r in rig.fake.requests_to(VIDEOS)]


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
    assert await check(rig) == Report(0, 1, 0, False, 1, 0)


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


# ---- cleaning up ---------------------------------------------------------------------------------


def rows(rig: Rig, *models: type) -> list[int]:
    with rig.sessions() as session:
        return [session.scalar(select(func.count()).select_from(m)) or 0 for m in models]


def stored_bytes(rig: Rig) -> bytes:
    """Everything in the folder of the app: the database and the files next to it."""
    return b"".join(p.read_bytes() for p in rig.settings.data_dir.iterdir() if p.is_file())


async def test_clean_up(rig: Rig) -> None:
    await connect_spotify(rig.sign_ins, rig.internet)
    # Enough songs that the deleted rows fill whole pages of the file.
    titles = tunes(60)
    rig.library([*titles, "Unknown"], {"Mix": titles[:3]}, videos=False)
    for title in titles:
        rig.topic_video(title, f"video-{title.replace(' ', '-')}")
    rig.plain_video("Unknown", "a-candidate", channel=f"{ARTIST} on file", duration="PT9M")
    with rig.sessions.begin() as session:
        session.add(ByHandItem(key="album:1", kind="album", name="Rumours", done=True))
    await to_the_end(rig)
    report, library = rig.report(), export_json(rig.sessions)
    readable = [playlist(rig, "Mix").id, "video-Tune-1", "video-Tune-60", "a-candidate"]
    readable += [GOOGLE_CLIENT_ID, SPOTIFY_CLIENT_ID, "Test Channel", "on file"]
    assert [name for name in readable if name.encode() not in stored_bytes(rig)] == []

    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True
    assert rig.fake.refresh_tokens == {}  # Google no longer accepts it
    assert rows(rig, Connection, Match, Candidate, Write, AllowanceDay) == [0] * 5
    assert rows(rig, Track, SourceList, Entry, ByHandItem) == [61, 2, 64, 1]
    with rig.sessions() as session:
        assert set(session.scalars(select(SourceList.target_id))) == {None}
    assert export_json(rig.sessions) == library
    assert by_hand(rig) == [("album", "Rumours", "", True)]
    assert rig.report() == report
    assert rig.migration() == ("finished", None)
    left = stored_bytes(rig)
    assert [name for name in readable if name.encode() in left] == []
    assert b"Tune 60" in left  # the library itself is still there
    # Nothing is left to do a second time.
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True
    assert rig.report() == report


async def test_clean_up_when_google_is_unreachable(rig: Rig) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    rig.internet.break_host("oauth2.googleapis.com")
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is False
    assert rows(rig, Connection, Match, Candidate, Write, AllowanceDay) == [0] * 5
    assert b"v-One" not in stored_bytes(rig)


@pytest.mark.parametrize("state", ["testing", "running", "checking"])
async def test_clean_up_is_refused_while_the_worker_may_run(rig: Rig, state: str) -> None:
    rig.library(["One"])
    await rig.runner.run_once()
    rig.set_state(state)
    with pytest.raises(MoveUnderWay):
        await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert rig.migration() == (state, None)
    assert rig.fake.requests_to("/revoke") == []
    assert rows(rig, Connection, Match, Write) == [1, 1, 1]


async def test_clean_up_half_way_saves_what_was_reached(rig: Rig) -> None:
    rig.use(limits(writes=2))
    rig.library(["One", "Two", "Three"])
    assert await rig.runner.run_once() == "allowance"
    rig.set_state("paused")
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(2, 3, 0, False, 0, 0)
    assert rig.migration() == ("finished", None)
    with rig.sessions() as session:
        assert session.scalars(select(Migration.finished_at)).one() == rig.clock()


async def test_clean_up_before_the_start_does_not_call_the_songs_moved(rig: Rig) -> None:
    rig.library(["One", "Two"], state="ready")  # nothing is planned yet
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(0, 2, 0, False, 0, 0)


async def test_clean_up_does_not_keep_the_report_of_an_earlier_check(rig: Rig) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    rig.on_spotify(["One", "Two", "Three"])
    rig.set_state("checking")
    assert await check(rig) is None  # Two and Three are new
    rig.set_state("paused")
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(1, 3, 2, False, 0, 0)


async def test_idle_waits_for_the_request_that_is_under_way(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], state="choosing")
    asked, answer = asyncio.Event(), asyncio.Event()

    async def slowly(send: Callable[[], Awaitable[Any]]) -> Any:
        asked.set()
        await answer.wait()
        return await send()

    around(rig, monkeypatch, "search", 1, slowly)
    async with running(rig), asyncio.timeout(5):
        await rig.runner.idle()  # nothing to do yet
        rig.set_state("running")
        rig.runner.wake()
        await asked.wait()
        rig.set_state("paused")
        idle = asyncio.create_task(rig.runner.idle())
        await asyncio.sleep(0.02)
        assert not idle.done()
        answer.set()
        await idle
        await clean_up(rig.sessions, rig.sign_ins, rig.clock)
        await asyncio.sleep(0.02)
    assert rows(rig, Match, Candidate, Write, AllowanceDay) == [0] * 4


async def test_an_unexpected_failure_leaves_the_worker_idle(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(runner, "final_check", broken)
    rig.library(["One"], state="checking")
    async with running(rig), asyncio.timeout(5):
        await until(lambda: rig.migration()[0] == "paused")
        await rig.runner.idle()
