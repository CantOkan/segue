"""The final check: what is new on Spotify, and what is not on YouTube any more."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from conftest import StepClock, connect_spotify
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.spotify import song as spotify_song
from fakes.youtube import FakeYouTube, SimulatedCrash
from helpers import (
    ARTIST,
    ITEMS,
    PLAYLISTS,
    RATINGS,
    VIDEOS,
    Listener,
    Rig,
    a_library,
    around,
    asked_for,
    by_hand,
    check,
    ends,
    limits,
    moved,
    open_rig,
    playlist,
    running,
    to_the_end,
    tunes,
    unselect,
    until,
)
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError

from segue.config import Settings
from segue.errors import ServiceError
from segue.library import export_json, save_library
from segue.models import ByHandItem, Match, Migration, SourceList, Track, Write
from segue.move.state import start
from segue.planner.writes import sync_writes
from segue.sources.base import ByHand
from segue.sources.spotify import Spotify
from segue.targets.youtube import YOUTUBE_LIMITS
from segue.worker import runner
from segue.worker.clean_up import clean_up
from segue.worker.context import PassEnded
from segue.worker.final_check import Report, final_check

pytestmark = pytest.mark.anyio

ALL_BUSY = [2, 4, 8, 16, 32]
LOST = ("failed", "not_found_at_check")
ADDED_LATER = "Added on Spotify after you chose what to move"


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


def remove(rig: Rig, name: str, *titles: str) -> None:
    """The user removes one copy of each of these songs from a YouTube playlist."""
    items = playlist(rig, name).items
    for title in titles:
        items.remove(next(item for item in items if item.video_id == rig.video_id(title)))


def selected(rig: Rig) -> dict[str, bool]:
    with rig.sessions() as session:
        return {row.name: row.selected for row in session.scalars(select(SourceList))}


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
        "youtube_checked": True,
        "missing": 0,
        "repeats_refused": 0,
        "access_revoked": None,
        "songs_skipped": 0,
        "new_by_hand": 0,
        "read_in_part": [],
        "spotify_read_at": rig.clock().isoformat(),
        "spotify_not_read_at": None,
        "lists_checked_by_user": 0,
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
    now = rig.clock().isoformat()
    assert Report(**rig.report()) == Report(1, 2, 1, True, False, 0, 0, spotify_read_at=now)


async def test_a_saved_song_that_nobody_planned_is_not_called_moved(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.library(["One", "Two"], state="checking")
    assert await check(rig) is None
    await to_the_end(rig)
    assert rig.liked() == ["One", "Two"]


async def test_songs_removed_from_spotify_are_ignored(rig: Rig) -> None:
    await moved(rig, ["One", "Two"], {"Mix": ["One"]})
    rig.on_spotify(["Two"])
    now = rig.clock().isoformat()
    assert await check(rig) == Report(2, 2, 0, True, True, 0, 0, spotify_read_at=now)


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
        patch.setattr("segue.worker.final_check.sync_writes", crash)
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
    assert Report(**rig.report()) == Report(1, 1, 0, False, True, 0, 0)
    assert "Dreams" not in caplog.text


async def test_what_spotify_sends_cannot_stop_the_move(rig: Rig) -> None:
    rig.library(["One"])
    source = rig.on_spotify(["One"])
    source.library = a_library(["One", "Half a \ud83c"])  # cannot be stored as text
    await to_the_end(rig)
    assert Report(**rig.report()) == Report(1, 1, 0, False, True, 0, 0)


async def test_an_incomplete_read_is_saved_but_not_called_checked(rig: Rig) -> None:
    await moved(rig, ["One"])
    source = rig.on_spotify(["One", "Two"])
    source.library = replace(source.library, complete=False)
    assert await check(rig) is None
    in_part = ["playlist"]
    assert Report(**rig.report()) == Report(1, 2, 1, False, False, 0, 0, read_in_part=in_part)
    await to_the_end(rig)
    assert rig.liked() == ["One", "Two"]
    assert Report(**rig.report()) == Report(2, 2, 1, False, True, 0, 0, read_in_part=in_part)


async def test_a_note_about_an_unread_list_shows_again(rig: Rig) -> None:
    await moved(rig, ["One"])
    closed = ByHand("playlist", "Mix", "This playlist could not be opened", "p:1", is_problem=True)
    source = rig.on_spotify(["One"])
    source.library = replace(
        source.library, by_hand=(closed, ByHand("album", "Rumours", "", "album:1")), complete=False
    )
    await check(rig)
    with rig.sessions.begin() as session:
        session.execute(update(ByHandItem).values(done=True))
    await check(rig)
    assert [(name, done) for _, name, _, done in by_hand(rig)] == [
        ("Mix", False),
        ("Rumours", True),
    ]


async def test_a_playlist_that_spotify_refuses_was_not_checked(
    rig: Rig, fake_spotify: FakeSpotify
) -> None:
    await connect_spotify(rig.sign_ins, rig.internet)
    mix = fake_spotify.add_playlist("p1", "Mix", [spotify_song("s1", "One", (ARTIST,))])
    rig.source = Spotify(rig.settings, rig.sign_ins, rig.http, rig.sleep)
    rig.use(YOUTUBE_LIMITS)
    save_library(rig.sessions, await rig.source.read(lambda _: None))
    rig.topic_video("One")
    mix.items.append(spotify_song("s2", "Two", (ARTIST,)))
    mix.items_status = 403
    await to_the_end(rig)
    in_part = ["playlist"]
    assert Report(**rig.report()) == Report(1, 1, 0, False, True, 0, 0, read_in_part=in_part)
    assert by_hand(rig) == [("playlist", "Mix", "This playlist could not be opened", False)]


# ---- what a check finds that only the user can add


RUMOURS = ByHand("album", "Rumours", "Fleetwood Mac", "album:1")
TUSK = ByHand("album", "Tusk", "Fleetwood Mac", "album:2")


def news(rig: Rig) -> tuple[int, int]:
    """New songs, and new things for the by-hand list."""
    return rig.report()["new_from_spotify"], rig.report()["new_by_hand"]


async def check_again(rig: Rig) -> None:
    """The user presses the button of a finished move."""
    start(rig.sessions, rig.clock(), None)
    await to_the_end(rig, "checking")


@pytest.mark.parametrize("has_new_song", [False, True])
@pytest.mark.parametrize(
    "late,albums,found",
    [({"Late": ["Three"]}, (), 1), ({}, (RUMOURS,), 1), ({"Late": ["Three"]}, (RUMOURS, TUSK), 3)],
)
async def test_a_check_counts_what_it_puts_on_the_by_hand_list(
    rig: Rig,
    late: dict[str, list[str]],
    albums: tuple[ByHand, ...],
    found: int,
    has_new_song: bool,
) -> None:
    playlists = {"Mix": ["One"], "Old": ["Two"]}
    rig.library(["One"], playlists)
    unselect(rig, "Old")
    source = rig.on_spotify(["One", "Four"] if has_new_song else ["One"], {**playlists, **late})
    source.library = replace(source.library, by_hand=albums)
    await to_the_end(rig)
    assert news(rig) == (int(has_new_song), found)
    assert len(by_hand(rig)) == found
    # A second check finds the same things, which are no news any more.
    await check_again(rig)
    assert news(rig) == (0, 0)
    assert len(by_hand(rig)) == found


@pytest.mark.parametrize("done", [False, True])
async def test_what_was_on_the_by_hand_list_before_is_no_news(rig: Rig, done: bool) -> None:
    save_library(rig.sessions, replace(a_library(["One"]), by_hand=(RUMOURS,)))
    with rig.sessions.begin() as session:
        session.execute(update(ByHandItem).values(done=done))
    source = rig.on_spotify(["One"])
    source.library = replace(source.library, by_hand=(RUMOURS, TUSK))
    await to_the_end(rig)
    assert news(rig) == (0, 1)
    assert [is_done for *_, is_done in by_hand(rig)] == [done, False]


async def test_each_check_counts_its_own_news_over_all_its_rounds(rig: Rig) -> None:
    rig.library(["One"])
    source = rig.on_spotify(["One", "Two"])
    source.library = replace(source.library, by_hand=(RUMOURS,))
    await to_the_end(rig)
    assert news(rig) == (1, 1)

    source = rig.on_spotify(["One", "Two", "Three"])
    source.library = replace(source.library, by_hand=(RUMOURS,))
    reads = source.reads

    def add_more(read: int) -> None:
        if read == reads + 2:
            rig.on_spotify(["One", "Two", "Three", "Four"])
            source.library = replace(source.library, by_hand=(RUMOURS, TUSK))

    source.on_read = add_more
    await check_again(rig)
    assert source.reads == reads + 3
    assert news(rig) == (2, 1)
    await check_again(rig)
    assert news(rig) == (0, 0)


async def test_what_a_check_found_before_a_pause_stays_its_news(rig: Rig) -> None:
    await moved(rig, ["One"])
    source = rig.on_spotify(["One"])
    source.library = replace(source.library, by_hand=(RUMOURS,))
    rig.fake.fail_next_call("videos.list", 401, "authError", times=2)
    with pytest.raises(PassEnded):
        await check(rig)
    await to_the_end(rig, "checking")
    assert news(rig) == (0, 1)


async def test_albums_that_were_read_only_in_part_are_named(rig: Rig) -> None:
    short = ByHand("album", "Saved albums: some may be missing", "", "short:a", is_problem=True)
    await moved(rig, ["One"])
    source = rig.on_spotify(["One"])
    source.library = replace(source.library, by_hand=(RUMOURS, short))
    report = await check(rig)
    assert report is not None
    assert (report.spotify_checked, report.read_in_part) == (True, ["album"])
    assert report.new_by_hand == 1  # the note is nothing that the user could add
    source.library = replace(source.library, by_hand=(RUMOURS,))
    report = await check(rig)
    assert report is not None and report.read_in_part == []


async def test_a_locked_database_is_not_a_problem_of_spotify(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await moved(rig, ["One"])
    rig.on_spotify(["One", "Two"])

    def locked(*_: Any) -> int:
        raise OperationalError("", {}, Exception("database is locked"))

    with monkeypatch.context() as patch:
        patch.setattr("segue.worker.final_check.save_library", locked)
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
    read_at = rig.clock().isoformat()
    assert Report(**rig.report()) == Report(3, 3, 2, True, True, 0, 0, spotify_read_at=read_at)
    # The user has cancelled Spotify's access: the check still works, and what was read stays read.
    fake_spotify.revoke_all_refresh_tokens()
    fake_spotify.access_tokens.clear()
    rig.clock.advance(24 * 3600)
    now = rig.clock().isoformat()
    await check_again(rig)
    after = Report(3, 3, 0, True, True, 0, 0, spotify_read_at=read_at, spotify_not_read_at=now)
    assert Report(**rig.report()) == after


# ---- the final check: YouTube --------------------------------------------------------------------


async def test_song_missing_on_youtube_becomes_a_failure(rig: Rig) -> None:
    await moved(rig, ["One", "Two", "Three"], {"Mix": ["One", "Two"]})
    rig.fake.likes -= {"v-One", "v-Two"}
    remove(rig, "Mix", "One")
    listener = Listener(rig.events)
    assert await check(rig) == Report(1, 3, 0, False, True, 2, 0)  # One counts once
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
    assert Report(**rig.report()) == Report(3, 3, 0, False, True, 0, 0)


async def test_songs_found_missing_before_still_count_the_next_time(rig: Rig) -> None:
    await moved(rig, ["One", "Two"])
    rig.fake.likes.clear()
    assert await check(rig) == Report(0, 2, 0, False, True, 2, 0)
    assert await check(rig) == Report(0, 2, 0, False, True, 2, 0)


async def test_shared_video_is_not_reported_missing(rig: Rig) -> None:
    rig.library(["One", "Uno"], {"Mix": ["One", "Uno"]}, videos=False)
    rig.topic_video("One")
    await rig.runner.run_once()
    rig.approve("Uno", "v-One")
    await to_the_end(rig)
    assert Report(**rig.report()) == Report(2, 2, 0, False, True, 0, 0)
    # With one copy left, it is the later song that has none.
    remove(rig, "Mix", "One")
    rig.set_state("checking")
    assert await check(rig) == Report(1, 2, 0, False, True, 1, 0)
    assert ends(rig, "One", "entry") == [("done", None)]
    assert ends(rig, "Uno", "entry") == [("failed", "not_found_at_check")]


async def test_the_last_copies_of_a_repeated_song_are_the_missing_ones(rig: Rig) -> None:
    await moved(rig, playlists={"Mix": ["One", "Two", "One", "One"]})
    remove(rig, "Mix", "One", "One")
    assert await check(rig) == Report(1, 2, 0, False, True, 1, 0)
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
    assert await check(rig) == Report(2, 2, 0, False, True, 0, 0)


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
    assert await check(rig) == Report(2, 2, 0, False, True, 0, 2)


async def test_a_refused_repeat_takes_no_copy_from_a_later_song(rig: Rig) -> None:
    await refused_repeat(rig)
    first, second = rig.writes("One", "entry")
    with rig.sessions.begin() as session:  # as if the later one of the two had been added
        session.get_one(Write, first.id).state = "already_there"
        session.get_one(Write, first.id).error_kind = "already_there"
        session.get_one(Write, second.id).state = "done"
        session.get_one(Write, second.id).error_kind = None
    assert await check(rig) == Report(2, 2, 0, False, True, 0, 2)


async def test_a_refused_repeat_is_missing_when_no_copy_is_left_at_all(rig: Rig) -> None:
    await refused_repeat(rig)
    remove(rig, "Mix", "One")
    assert await check(rig) == Report(0, 2, 0, False, True, 2, 0)


async def test_songs_that_were_there_before_the_move_are_checked_too(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One", "Two"]})
    rig.append_to("Mix", "One")
    rig.fake.likes.add("v-One")
    await rig.runner.run_once()
    assert ends(rig, "One", "like") + ends(rig, "One", "entry") == [("already_there", None)] * 2
    rig.fake.likes.clear()
    remove(rig, "Mix", "One")
    rig.set_state("checking")
    assert await check(rig) == Report(1, 2, 0, False, True, 1, 0)
    assert rig.status("One") == "failed"


async def test_a_playlist_that_is_gone_fails_all_its_songs(rig: Rig) -> None:
    await moved(rig, ["Three"], {"Mix": ["One", "Two", "One"], "More": ["One"]})
    del rig.fake.playlists[playlist(rig, "Mix").id]
    assert await check(rig) == Report(1, 3, 0, False, True, 2, 0)
    assert ends(rig, "Two", "entry") == [("failed", "playlist_gone")]
    assert ends(rig, "One", "entry") == [("failed", "playlist_gone")] * 2 + [("done", None)]
    assert await check(rig) == Report(1, 3, 0, False, True, 2, 0)
    assert asked_for(rig)[-1] == {"v-One", "v-Three"}  # a deleted playlist does not come back


async def test_a_refused_repeat_goes_with_its_playlist(rig: Rig) -> None:
    await refused_repeat(rig)
    rig.fake.playlists.clear()
    assert await check(rig) == Report(0, 2, 0, False, True, 2, 0)
    assert {w.error_kind for w in rig.writes(kind="entry")} == {"playlist_gone"}


async def test_a_playlist_that_is_still_listed_is_not_gone(rig: Rig) -> None:
    await moved(rig, playlists={"Mix": ["One"]})
    rig.sleeps.clear()
    listed = rig.reads_of(PLAYLISTS)
    rig.fake.fail_next_call("playlistItems.list", 404, "playlistNotFound", times=2)
    assert await check(rig) == Report(1, 1, 0, False, True, 0, 0)
    assert rig.sleeps == [2, 4]
    assert rig.reads_of(PLAYLISTS) == listed + 2
    await check(rig)
    assert rig.reads_of(PLAYLISTS) == listed + 2  # only after such an answer


async def test_songs_that_never_got_into_a_deleted_playlist_are_not_missing_ones(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    await rig.runner.run_once(max_songs=1)
    rig.fake.playlists.clear()
    await rig.runner.run_once()
    rig.set_state("checking")
    assert await check(rig) == Report(0, 2, 0, False, True, 1, 0)  # both failed, One was there once


async def test_lists_that_are_no_longer_chosen_are_not_checked(rig: Rig) -> None:
    await moved(rig, ["One"], {"Mix": ["One"], "Old": ["One"]})
    unselect(rig, "Liked songs")
    unselect(rig, "Old")
    rig.fake.likes.clear()
    del rig.fake.playlists[playlist(rig, "Old").id]
    assert await check(rig) == Report(1, 1, 0, False, True, 0, 0)
    assert rig.reads_of(ITEMS) == 1


async def test_the_video_that_was_sent_is_compared_not_the_present_one(rig: Rig) -> None:
    await moved(rig, ["One"], {"Mix": ["One"]})
    rig.topic_video("Other")
    rig.approve("One", "v-Other")
    assert await check(rig) == Report(1, 1, 0, False, True, 0, 0)


@pytest.mark.parametrize("is_private", [True, False])
async def test_a_removed_video_is_missing_although_it_is_still_listed(
    rig: Rig, is_private: bool
) -> None:
    songs = ["One", "Uno", "Two"]
    rig.library(songs, {"Mix": songs}, videos=False)
    rig.topic_video("One")
    rig.topic_video("Two")
    await rig.runner.run_once()
    rig.approve("Uno", "v-One")  # the same video
    await rig.runner.run_once()
    if is_private:
        rig.fake.videos["v-One"].privacy = "private"
    else:
        del rig.fake.videos["v-One"]
        rig.fake.likes.discard("v-One")  # it is the removal that is reported
    rig.set_state("checking")
    before = len(rig.fake.requests)
    assert await check(rig) == Report(1, 3, 0, False, True, 2, 0)
    # The videos come first: a pause after the likes would leave the wrong reason.
    assert [r.path for r in rig.fake.requests[before:]] == [VIDEOS, VIDEOS, RATINGS, ITEMS]
    assert asked_for(rig)[-2:] == [{"v-One", "v-Two"}, {"v-One"}]
    assert asked_for(rig, RATINGS)[-1] == {"v-Two"}
    for title in ("One", "Uno"):
        assert [(w.state, w.error_kind) for w in rig.writes(title)] == [
            ("failed", "video_removed")
        ] * 2
    assert rig.status("Two") == "moved"
    assert await check(rig) == Report(1, 3, 0, False, True, 2, 0)
    assert asked_for(rig, RATINGS)[-1] == {"v-Two"}


async def test_a_false_alarm_is_taken_back(rig: Rig) -> None:
    await moved(rig, ["One", "Two"], {"Mix": ["One", "Two", "One"]})
    mix = playlist(rig, "Mix")
    items = list(mix.items)
    rig.fake.likes.clear()
    mix.items.clear()
    assert await check(rig) == Report(0, 2, 0, False, True, 2, 0)
    rig.fake.likes.add("v-One")
    mix.items = items[:2]
    assert await check(rig) == Report(0, 2, 0, False, True, 2, 0)
    lost = ("failed", "not_found_at_check")
    assert ends(rig, "One", "like") + ends(rig, "Two", "like") == [("done", None), lost]
    assert ends(rig, "One", "entry") + ends(rig, "Two", "entry") == [
        ("done", None),
        lost,  # only one copy is back, and the first entry takes it
        ("done", None),
    ]
    rig.fake.likes.add("v-Two")
    mix.items = items
    listener = Listener(rig.events)
    assert await check(rig) == Report(2, 2, 0, False, True, 0, 0)
    songs = {e["id"]: e["status"] for e in await listener.stop() if e["type"] == "song"}
    assert songs == {rig.track_id("One"): "moved", rig.track_id("Two"): "moved"}


async def test_a_removed_video_does_not_count_as_found_again(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.fake.likes.clear()
    await check(rig)
    rig.fake.likes.add("v-One")
    del rig.fake.videos["v-One"]
    assert await check(rig) == Report(0, 1, 0, False, True, 1, 0)
    assert ends(rig, "One", "like") == [("failed", "video_removed")]


async def test_an_incomplete_answer_about_videos_costs_no_song(rig: Rig) -> None:
    titles = tunes(40)
    await moved(rig, titles)
    before = len(asked_for(rig))
    rig.fake.answer_next_call("videos.list", {"items": []})
    assert await check(rig) == Report(40, 40, 0, False, True, 0, 0)
    assert [len(ids) for ids in asked_for(rig)[before:]] == [40, 40]


async def test_the_second_look_at_the_videos_comes_five_seconds_later(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.sleeps.clear()
    assert await check(rig) == Report(1, 1, 0, False, True, 0, 0)
    assert rig.sleeps == []  # there was nothing to look at again
    asked: list[int] = []
    rig.on_sleep = lambda _: asked.append(len(asked_for(rig)))
    before = len(asked_for(rig))
    rig.fake.answer_next_call("videos.list", {"items": []})
    assert await check(rig) == Report(1, 1, 0, False, True, 0, 0)
    assert rig.sleeps == [5]
    assert asked == [before + 1]
    assert len(asked_for(rig)) == before + 2


async def test_a_pause_before_the_second_look_leaves_the_videos_alone(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.on_sleep = lambda _: rig.set_state("paused")
    before = len(asked_for(rig))
    rig.fake.answer_next_call("videos.list", {"items": []})
    with pytest.raises(PassEnded):
        await check(rig)
    assert len(asked_for(rig)) == before + 1
    assert ends(rig, "One", "like") == [("done", None)]


async def test_a_video_is_not_removed_while_nobody_can_confirm_it(rig: Rig) -> None:
    await moved(rig, ["One"])
    rig.fake.answer_next_call("videos.list", {"items": []})
    rig.fake.answer_next_call("videos.list", {"error": "odd"}, status=400)
    with pytest.raises(ServiceError):
        await check(rig)
    assert ends(rig, "One", "like") == [("done", None)]


def rated(rig: Rig, *titles: str) -> dict[str, Any]:
    """YouTube's answer when it knows only of the likes of these songs."""
    return {"items": [{"videoId": rig.video_id(title), "rating": "like"} for title in titles]}


def listed(rig: Rig, *titles: str) -> dict[str, Any]:
    """YouTube's answer when it shows only these entries of a playlist."""
    videos = [{"videoId": rig.video_id(title)} for title in titles]
    return {"items": [{"snippet": {"resourceId": video}} for video in videos]}


@pytest.mark.parametrize("found", [["One", "Two"], ["One"], []])
async def test_likes_that_one_answer_leaves_out_are_looked_for_again(
    rig: Rig, found: list[str]
) -> None:
    await moved(rig, ["One", "Two"])
    rig.sleeps.clear()
    before = len(asked_for(rig, RATINGS))
    rig.fake.answer_next_call("videos.getRating", rated(rig, *found))
    assert await check(rig) == Report(2, 2, 0, False, True, 0, 0)
    left_out = {rig.video_id(title) for title in {"One", "Two"} - set(found)}
    assert asked_for(rig, RATINGS)[before:] == [{"v-One", "v-Two"}, left_out][: 1 + bool(left_out)]
    assert rig.sleeps == [5] * bool(left_out)


@pytest.mark.parametrize(
    "first", [["One", "Two", "One"], ["One", "Two"], ["Two", "One"], ["One"], ["Two"], []]
)
async def test_entries_that_one_answer_leaves_out_are_looked_for_again(
    rig: Rig, first: list[str]
) -> None:
    await moved(rig, [], {"Mix": ["One", "Two", "One"]})
    rig.sleeps.clear()
    before = len(rig.fake.requests_to(ITEMS))
    rig.fake.answer_next_call("playlistItems.list", listed(rig, *first))
    assert await check(rig) == Report(2, 2, 0, False, True, 0, 0)
    looks = 1 if len(first) == 3 else 2
    assert len(rig.fake.requests_to(ITEMS)) == before + looks
    assert rig.sleeps == [5] * (looks - 1)


async def test_two_answers_that_each_leave_out_something_else_cost_no_song(rig: Rig) -> None:
    await moved(rig, ["Three", "Four"], {"Mix": ["One", "Two"]})
    rig.fake.answer_next_call("videos.getRating", rated(rig, "Three"))
    rig.fake.answer_next_call("videos.getRating", rated(rig, "Four"))
    rig.fake.answer_next_call("playlistItems.list", listed(rig, "One"))
    rig.fake.answer_next_call("playlistItems.list", listed(rig, "Two"))
    assert await check(rig) == Report(4, 4, 0, False, True, 0, 0)


async def test_what_two_answers_leave_out_is_missing(rig: Rig) -> None:
    await moved(rig, ["Three", "Four"], {"Mix": ["One", "Two"]})
    remove(rig, "Mix", "Two")
    rig.fake.likes.remove("v-Four")
    rig.sleeps.clear()
    assert await check(rig) == Report(2, 4, 0, False, True, 2, 0)
    assert rig.sleeps == [5, 5]
    assert ends(rig, "Two", "entry") + ends(rig, "Four", "like") == [LOST, LOST]


@pytest.mark.parametrize("endpoint", ["videos.getRating", "playlistItems.list"])
async def test_nothing_is_missing_while_nobody_can_confirm_it(rig: Rig, endpoint: str) -> None:
    await moved(rig, ["One"], {"Mix": ["Two"]})
    rig.fake.answer_next_call(endpoint, {"items": []})
    rig.fake.answer_next_call(endpoint, {"error": "odd"}, status=400)
    with pytest.raises(ServiceError):
        await check(rig)
    assert rig.status("One") == rig.status("Two") == "moved"

    rig.on_sleep = lambda _: rig.set_state("paused")
    rig.fake.answer_next_call(endpoint, {"items": []})
    with pytest.raises(PassEnded):
        await check(rig)
    assert rig.status("One") == rig.status("Two") == "moved"


async def test_a_video_that_came_back_is_compared_again(rig: Rig) -> None:
    await moved(rig, ["One", "Two"], {"Mix": ["One", "Two"]})
    for title in ("One", "Two"):
        rig.fake.videos[f"v-{title}"].privacy = "private"
    assert await check(rig) == Report(0, 2, 0, False, True, 2, 0)
    for title in ("One", "Two"):
        rig.fake.videos[f"v-{title}"].privacy = "public"
    rig.fake.likes.discard("v-Two")
    assert await check(rig) == Report(1, 2, 0, False, True, 1, 0)
    assert ends(rig, "One", "like") + ends(rig, "One", "entry") == [("done", None)] * 2
    assert ends(rig, "Two", "like") == [("failed", "not_found_at_check")]
    assert ends(rig, "Two", "entry") == [("done", None)]


async def test_a_video_that_came_back_is_not_there_until_it_was_compared(rig: Rig) -> None:
    await moved(rig, ["One"])
    video = rig.fake.videos.pop("v-One")
    await check(rig)
    rig.fake.videos["v-One"] = video
    rig.fake.answer_next_call("videos.getRating", {"error": "odd"}, status=400)
    with pytest.raises(ServiceError):
        await check(rig)
    assert ends(rig, "One", "like") == [("failed", "not_found_at_check")]
    assert await check(rig) == Report(1, 1, 0, False, True, 0, 0)


async def test_a_video_that_was_gone_before_it_was_sent_is_not_found_later(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.fail_next_call("videos.rate", 404, "videoNotFound")
    await rig.runner.run_once()
    rig.fake.likes.add("v-One")  # by the user
    rig.set_state("checking")
    assert await check(rig) == Report(0, 1, 0, False, True, 0, 0)
    assert ends(rig, "One", "like") == [("failed", "video_removed")]


async def test_a_retried_song_without_a_video_is_not_compared(rig: Rig) -> None:
    await moved(rig, ["One"])
    del rig.fake.videos["v-One"]
    await check(rig)
    with rig.sessions.begin() as session:  # a retry failed before anything was sent
        session.execute(update(Write).values(video_id=None))
    before = len(asked_for(rig))
    assert await check(rig) == Report(0, 1, 0, False, True, 1, 0)
    assert len(asked_for(rig)) == before


async def test_a_song_that_was_retried_is_not_taken_back(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await moved(rig, ["One"])
    rig.fake.likes.clear()
    await check(rig)

    async def retry(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.retry_failures()
        rig.fake.likes.add("v-One")
        return await send()

    around(rig, monkeypatch, "liked_among", 1, retry)
    assert await check(rig) is None
    assert rig.write("One", "like").state == "waiting"


async def test_a_song_that_the_user_skipped_is_not_missing(rig: Rig) -> None:
    await moved(rig, ["One", "Two"])
    rig.fake.likes.clear()
    rig.skip("One")
    assert await check(rig) == Report(0, 2, 0, False, True, 1, 0, songs_skipped=1)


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
    assert Report(**rig.report()) == Report(1, 5, 0, False, True, 0, 0, songs_skipped=1)


async def test_approving_after_finish_moves_the_song(rig: Rig) -> None:
    rig.library(["One", "Two"], videos=False)
    rig.topic_video("One")
    listener = Listener(rig.events)
    async with running(rig):
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "finished")
        assert Report(**rig.report()) == Report(1, 2, 0, False, True, 0, 0)
        rig.topic_video("Two")
        rig.approve("Two")
        rig.set_state("running")
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "finished")
    assert rig.liked() == ["One", "Two"]
    assert Report(**rig.report()) == Report(2, 2, 0, False, True, 0, 0)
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
    assert Report(**rig.report()) == Report(2, 2, 0, False, True, 0, 0)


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
    assert Report(**rig.report()) == Report(1, 2, 0, False, True, 1, 0)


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
    assert Report(**rig.report()) == Report(1, 1, 0, False, True, 0, 0)


@pytest.mark.parametrize("endpoint", ["videos.list", "videos.getRating", "playlistItems.list"])
async def test_what_cannot_be_read_does_not_hide_other_losses(rig: Rig, endpoint: str) -> None:
    await moved(rig, ["One"], {"Mix": ["Two"], "More": ["Three"], "Last": ["Four"]})
    rig.fake.likes.clear()
    remove(rig, "Last", "Four")
    del rig.fake.playlists[playlist(rig, "More").id]
    rig.sleeps.clear()
    rig.fake.fail_next_call(endpoint, 400, "somethingOdd")
    with pytest.raises(ServiceError) as raised:
        await check(rig)
    assert raised.value.kind == "unknown"
    likes_failed = [] if endpoint == "videos.getRating" else ["One"]
    failed = [t for t in ("One", "Two", "Three", "Four") if rig.status(t) == "failed"]
    assert failed == [*likes_failed, "Three", "Four"]
    assert set(rig.sleeps) == {5}  # the second looks, and no wait for the odd answer
    assert await check(rig) == Report(1, 4, 0, False, True, 3, 0)


@pytest.mark.parametrize("endpoint", ["videos.list", "videos.getRating"])
async def test_a_busy_target_ends_the_check_at_once(rig: Rig, endpoint: str) -> None:
    await moved(rig, ["One"], {"Mix": ["One"]})
    read = rig.reads_of(ITEMS)
    rig.fake.fail_next_call(endpoint, 503, "backendError", times=6)
    with pytest.raises(ServiceError) as raised:
        await check(rig)
    assert raised.value.kind == "busy"
    assert rig.reads_of(ITEMS) == read


@pytest.mark.parametrize(
    "busy,compared",
    [("A", "BCD"), ("AC", "BD"), ("AB", ""), ("BC", "A"), ("D", "ABC"), ("AbC", "D")],
)
async def test_one_busy_playlist_is_not_an_outage_but_two_in_a_row_are(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, busy: str, compared: str
) -> None:
    names = "ABCD"
    await moved(rig, playlists={name: [f"Song {name}"] for name in names})
    read = rig.youtube.playlist_video_ids

    async def answer(playlist_id: str) -> list[str]:
        name = rig.fake.playlists[playlist_id].title
        if name in busy:
            raise ServiceError("busy", "")
        if name.lower() in busy:
            raise ServiceError("unknown", "")
        return await read(playlist_id)

    monkeypatch.setattr(rig.youtube, "playlist_video_ids", answer)
    for name in names:
        playlist(rig, name).items.clear()
    with pytest.raises(ServiceError) as raised:
        await check(rig)
    assert raised.value.kind == "busy"  # so the check has not finished
    assert "".join(n for n in names if rig.status(f"Song {n}") == "failed") == compared


async def test_a_playlist_that_is_listed_but_never_found_hides_no_other_loss(rig: Rig) -> None:
    await moved(rig, playlists={"Mix": ["One"], "More": ["Two"]})
    remove(rig, "More", "Two")
    rig.fake.fail_next_call("playlistItems.list", 404, "playlistNotFound", times=6)
    with pytest.raises(ServiceError) as raised:
        await check(rig)
    assert raised.value.kind == "busy"
    assert [rig.status(t) for t in ("One", "Two")] == ["moved", "failed"]


async def test_a_comparison_that_never_finished_is_not_called_checked(rig: Rig) -> None:
    await moved(rig, ["One"], {"Mix": ["One"]})
    rig.fake.fail_next_call("playlistItems.list", 400, "somethingOdd", times=1_000)
    async with running(rig):
        await until(lambda: rig.migration()[0] == "paused")
    assert rig.migration() == ("paused", "unknown")
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(1, 1, 0, False, False, 0, 0, True)


async def test_a_pause_is_seen_between_two_requests_of_the_check(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    titles = tunes(120)
    rig.library(titles)
    with rig.sessions.begin() as session:
        sync_writes(session)
        for write in session.scalars(select(Write)):
            write.state, write.video_id = "done", f"v-{write.track_id}"
            rig.fake.likes.add(write.video_id)
            rig.topic_video(f"Song {write.track_id}", write.video_id)
    rig.set_state("checking")
    assert await check(rig) == Report(120, 120, 0, False, True, 0, 0)
    for endpoint in (VIDEOS, RATINGS):
        asked = [r.query["id"].count(",") + 1 for r in rig.fake.requests_to(endpoint)]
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
    now = rig.clock().isoformat()
    assert Report(**rig.report()) == Report(10, 10, 1, True, True, 0, 0, spotify_read_at=now)
