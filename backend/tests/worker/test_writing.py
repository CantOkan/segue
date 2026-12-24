"""Writing: nothing twice and nothing lost, whatever happens to an answer."""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date
from typing import Any

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import ITEMS, PLAYLISTS, RATE, RATINGS, Listener, Rig, around, limits, open_rig, tunes
from sqlalchemy import update

from segue.config import Settings
from segue.errors import ServiceError
from segue.models import SourceList, Track, Write
from segue.planner.writes import sync_writes

pytestmark = pytest.mark.anyio

ALL_BUSY = [2, 4, 8, 16, 32]
# For each kind of write: the method that sends it, its endpoint, and the one that looks for it.
KINDS = {
    "like": ("like", "videos.rate", "videos.getRating"),
    "playlist": ("create_playlist", "playlists.insert", "playlists.list"),
    "entry": ("add_to_playlist", "playlistItems.insert", "playlistItems.list"),
}
SENT_TO = {"like": RATE, "playlist": PLAYLISTS, "entry": ITEMS}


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


def all_there_once(rig: Rig) -> None:
    assert rig.fake.likes == {rig.video_id("One"), rig.video_id("Two")}
    assert rig.on_youtube("Mix") == ["One", "Two", "One"]
    assert {w.state for w in rig.writes()} == {"done"}
    assert {rig.status(t) for t in ("One", "Two")} == {"moved"}


# ---- a write that landed although its answer was lost --------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
async def test_a_lost_answer_is_looked_up_before_sending_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    rig.library(["One", "Two"], {"Mix": ["One", "Two", "One"]})

    async def lose(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.fake.lose_next_answer()
        return await send()

    around(rig, monkeypatch, KINDS[kind][0], 1, lose)
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == [2]
    all_there_once(rig)
    assert rig.writes_to(SENT_TO[kind]) == {"like": 2, "playlist": 1, "entry": 3}[kind]
    assert {w.attempts for w in rig.writes()} == {1}


@pytest.mark.parametrize("kind", KINDS)
async def test_the_last_busy_answer_is_checked_too(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    rig.library(["One", "Two"], {"Mix": ["One", "Two", "One"]})

    async def lose(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.fake.lose_next_answer()
        return await send()

    method, endpoint, _ = KINDS[kind]
    rig.fake.fail_next_call(endpoint, 503, "backendError", times=5)
    around(rig, monkeypatch, method, 6, lose)
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == ALL_BUSY
    all_there_once(rig)


@pytest.mark.parametrize("kind", KINDS)
async def test_a_busy_check_uses_up_a_retry(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    rig.library(["One", "Two"], {"Mix": ["One", "Two", "One"]})
    method, _, check = KINDS[kind]

    async def lose(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.fake.lose_next_answer()
        try:
            return await send()
        finally:
            rig.fake.fail_next_call(check, 503, "backendError", times=2)

    around(rig, monkeypatch, method, 1, lose)
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == [2, 4, 8]
    all_there_once(rig)


@pytest.mark.parametrize("kind", KINDS)
async def test_an_unreadable_answer_is_looked_up_at_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    rig.library(["One", "Two"], {"Mix": ["One", "Two", "One"]})

    async def garble(send: Callable[[], Awaitable[Any]]) -> Any:
        await send()
        raise ServiceError("unknown", "an answer that could not be read")

    around(rig, monkeypatch, KINDS[kind][0], 1, garble)
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == [1]  # only the gap between the two searches
    all_there_once(rig)
    assert rig.writes_to(SENT_TO[kind]) == {"like": 2, "playlist": 1, "entry": 3}[kind]


@pytest.mark.parametrize("answer", ["busy", "unknown"])
@pytest.mark.parametrize("kind", KINDS)
async def test_a_failed_write_that_had_landed_is_not_sent_again_after_retry(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, kind: str, answer: str
) -> None:
    rig.library(["One", "Two"], {"Mix": ["One", "Two", "One"]})
    method, _, check = KINDS[kind]

    async def land_unseen(send: Callable[[], Awaitable[Any]]) -> Any:
        await send()
        # Every lookup of this pass fails too.
        rig.fake.fail_next_call(check, 503, "backendError", times=6 if answer == "busy" else 1)
        raise ServiceError(answer, "")  # type: ignore[arg-type]

    around(rig, monkeypatch, method, 1, land_unseen)
    # The song fails; for a playlist, the next song of the list finds it.
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "failed"
    failed = [w for w in rig.writes() if w.state == "failed"]
    assert {w.error_kind for w in failed} == {answer}
    assert {w.kind for w in failed} == {"entry" if kind == "playlist" else kind}
    rig.next_day()
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    assert rig.fake.likes == {rig.video_id("One"), rig.video_id("Two")}
    # While a failed entry is not known to be there, the later ones cannot count it.
    assert sorted(rig.on_youtube("Mix")) == ["One", "One", "Two"]
    assert {w.state for w in rig.writes()} == {"done"}
    assert rig.writes_to(SENT_TO[kind]) == {"like": 2, "playlist": 1, "entry": 3}[kind]


async def test_a_lost_entry_does_not_move_the_ones_after_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["Three"], {"Mix": ["One", "Two", "Three", "Four"]})

    async def lose(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.fake.lose_next_answer()
        return await send()

    around(rig, monkeypatch, "add_to_playlist", 2, lose)
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "Two", "Three", "Four"]


async def test_two_songs_sharing_a_video_with_a_lost_answer(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One", "Uno", "Two"]}, videos=False)
    rig.topic_video("One")
    rig.topic_video("Two")
    rig.append_to("Mix")
    await rig.runner.run_once()
    rig.approve("Uno", rig.video_id("One"))
    rig.fake.lose_next_answer()
    assert await rig.runner.run_once() == "done"
    # One copy for each song, although the first one was there when the answer got lost.
    assert rig.on_youtube("Mix") == ["One", "Two", "One"]
    assert rig.write("Uno", "entry").state == "done"
    assert rig.write("Uno", "entry").attempts == 1


async def test_a_repeat_that_did_not_land_is_sent_again(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One", "One"]})
    rig.fake.fail_next_call("playlistItems.insert", 503, "backendError")
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "One"]
    assert [w.attempts for w in rig.writes("One")] == [2, 1]
    rig.library(playlists={"Mix": ["One", "One", "One"]})
    rig.fake.fail_next_call("playlistItems.insert", 503, "backendError")
    assert await rig.runner.run_once() == "done"
    # The two copies that were there belong to the first two entries.
    assert rig.on_youtube("Mix") == ["One", "One", "One"]


async def test_a_copy_that_landed_unseen_is_not_counted_twice(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["Zero", "One", "Uno"]}, videos=False)
    rig.topic_video("One")
    rig.append_to("Mix")

    async def land_unseen(send: Callable[[], Awaitable[Any]]) -> Any:
        await send()
        rig.fake.fail_next_call("playlistItems.list", 400, "somethingOdd")  # the lookup
        raise ServiceError("unknown", "an answer that could not be read")

    around(rig, monkeypatch, "add_to_playlist", 1, land_unseen)
    await rig.runner.run_once()
    assert (rig.status("One"), rig.on_youtube("Mix")) == ("failed", ["One"])
    rig.topic_video("Zero")
    rig.approve("Zero")
    rig.approve("Uno", rig.video_id("One"))
    rig.retry_failures()
    # Zero reads the contents, copy included; One finds its copy; Uno still needs its own.
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "Zero", "One"]
    assert [rig.write(t, "entry").state for t in ("Zero", "One", "Uno")] == ["done"] * 3


async def test_a_write_interrupted_while_sending_is_looked_up_first(rig: Rig) -> None:
    rig.library(["One", "Two"], {"Mix": ["One", "Two", "One"]})
    await rig.runner.run_once()
    # As if the app had stopped right after each of the calls.
    with rig.sessions.begin() as session:
        session.execute(update(Write).values(state="sending", done_on=None))
        session.execute(update(SourceList).values(target_id=None))
    units = rig.fake.write_units
    assert await rig.runner.run_once() == "done"
    assert rig.fake.write_units == units
    all_there_once(rig)


async def test_an_interrupted_write_of_a_list_no_longer_chosen_is_dropped(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    with rig.sessions.begin() as session:
        sync_writes(session)
        session.execute(update(Write).where(Write.kind == "entry").values(state="sending"))
        session.execute(update(SourceList).where(SourceList.name == "Mix").values(selected=False))
    assert await rig.runner.run_once() == "done"
    assert rig.fake.playlists == {}
    assert [w.kind for w in rig.writes()] == ["like"]
    assert rig.status("One") == "moved"


async def test_a_song_finished_just_before_the_app_stopped_gets_its_day(rig: Rig) -> None:
    rig.library(["One"])
    await rig.runner.run_once()
    with rig.sessions.begin() as session:
        session.execute(update(Track).values(handled_on=None))
    listener = Listener(rig.events)
    assert await rig.runner.run_once() == "done"
    assert rig.handled_on("One") == date(2026, 12, 23)
    assert await listener.stop() == [{"type": "song", "id": rig.track_id("One"), "status": "moved"}]


# ---- playlists -----------------------------------------------------------------------------------


async def test_a_playlist_that_cannot_be_created_is_tried_again_by_the_next_song(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One", "Two", "One", "Three"]})
    rig.fake.fail_next_call("playlists.insert", 400, "somethingOdd")
    assert await rig.runner.run_once() == "done"
    assert [(w.kind, w.state, w.error_kind) for w in rig.writes("One")] == [
        ("like", "done", None),
        ("entry", "failed", "unknown"),
        ("entry", "failed", "unknown"),
    ]
    assert rig.on_youtube("Mix") == ["Two", "Three"]
    (creation,) = rig.writes(kind="playlist")
    assert (creation.state, creation.attempts, creation.error_kind) == ("done", 2, None)
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "Two", "One", "Three"]


async def test_a_playlist_still_missing_at_the_end_does_not_keep_the_pass_going(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One"]})
    rig.fake.fail_next_call("playlists.insert", 400, "somethingOdd")
    assert await rig.runner.run_once() == "done"
    assert rig.writes(kind="playlist")[0].state == "waiting"
    assert rig.status("One") == "failed"
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One"]


async def test_a_deleted_playlist_fails_its_entries_only(rig: Rig) -> None:
    rig.library(["One", "Two"], {"Mix": ["One", "Two"], "More": ["Two"]})
    await rig.runner.run_once(max_songs=1)
    gone = next(p for p in rig.fake.playlists.values() if p.title == "Mix")
    del rig.fake.playlists[gone.id]
    assert await rig.runner.run_once() == "done"
    assert [(w.kind, w.state, w.error_kind) for w in rig.writes("Two")] == [
        ("like", "done", None),
        ("entry", "failed", "playlist_gone"),
        ("entry", "done", None),
    ]
    assert rig.status("One") == "moved"
    assert rig.on_youtube("More") == ["Two"]


def not_found_yet(rig: Rig, patch: pytest.MonkeyPatch, method: str, times: int) -> list[str]:
    """For a moment YouTube does not know the playlist it has just created."""
    original, asked = getattr(rig.youtube, method), []

    async def answer(*args: Any) -> Any:
        asked.append(method)
        if len(asked) <= times:
            raise ServiceError("playlist_gone", "")
        return await original(*args)

    patch.setattr(rig.youtube, method, answer)
    return asked


async def test_a_new_playlist_may_not_be_found_for_a_moment(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    sent = not_found_yet(rig, monkeypatch, "add_to_playlist", 2)
    looked_up = not_found_yet(rig, monkeypatch, "count_in_playlist", 1)
    assert await rig.runner.run_once() == "done"
    assert (len(sent), len(looked_up)) == (4, 3)  # the first lookup used up a retry
    assert rig.sleeps[:3] == [2, 4, 8]
    assert rig.on_youtube("Mix") == ["One", "Two"]


async def test_a_new_playlist_that_is_never_found_fails_the_entry_as_busy(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    not_found_yet(rig, monkeypatch, "add_to_playlist", 1)
    not_found_yet(rig, monkeypatch, "count_in_playlist", 6)
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps[:5] == ALL_BUSY
    assert [rig.write(t, "entry").error_kind for t in ("One", "Two")] == ["busy", None]
    assert rig.on_youtube("Mix") == ["Two"]  # the list itself goes on


async def test_a_new_playlist_may_not_be_listed_yet_either(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    not_found_yet(rig, monkeypatch, "add_to_playlist", 2)

    async def nothing(_: Callable[[], Awaitable[Any]]) -> list[Any]:
        return []

    around(rig, monkeypatch, "playlists", 1, nothing)
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "Two"]


@pytest.mark.parametrize("method", ["playlist_video_ids", "add_to_playlist", "count_in_playlist"])
async def test_an_existing_playlist_may_not_be_found_for_a_moment(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    rig.append_to("Mix", "Zero")
    if method == "count_in_playlist":
        rig.fake.lose_next_answer()  # so that the worker looks whether One is there
    not_found_yet(rig, monkeypatch, method, 1)
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["Zero", "One", "Two"]
    assert [rig.status(t) for t in ("One", "Two")] == ["moved"] * 2
    assert rig.reads_of(PLAYLISTS) == 1  # asked only after such an answer


async def test_a_playlist_that_is_listed_but_never_found_does_not_fail_its_list(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    rig.append_to("Mix")
    not_found_yet(rig, monkeypatch, "add_to_playlist", 1)
    not_found_yet(rig, monkeypatch, "count_in_playlist", 6)
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps[:5] == ALL_BUSY
    assert [rig.write(t, "entry").error_kind for t in ("One", "Two")] == ["busy", None]


async def test_a_playlist_is_not_given_up_while_nobody_can_say_whether_it_is_there(
    rig: Rig,
) -> None:
    rig.library(playlists={"Mix": ["One"]})
    rig.append_to("Mix")
    rig.fake.fail_next_call("playlistItems.insert", 404, "playlistNotFound")
    rig.fake.fail_next_call("playlists.list", 403, "quotaExceeded")
    assert await rig.runner.run_once() == "allowance"
    assert (rig.write("One", "entry").state, rig.write("One", "entry").error_kind) == (
        "waiting",
        None,
    )
    rig.next_day()
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One"]


async def test_a_new_playlist_found_by_its_reference_is_not_read_either(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One"]})
    rig.fake.lose_next_answer()  # of the creation
    assert await rig.runner.run_once() == "done"
    assert rig.reads_of(ITEMS) == 0
    assert rig.on_youtube("Mix") == ["One"]


async def test_after_its_first_entry_a_new_playlist_can_be_gone(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["One", "Two", "Three"]})

    async def delete_it(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.fake.playlists.clear()
        return await send()

    around(rig, monkeypatch, "add_to_playlist", 2, delete_it)
    assert await rig.runner.run_once() == "done"
    assert 2 not in rig.sleeps
    assert [rig.write(t, "entry").error_kind for t in ("Two", "Three")] == ["playlist_gone"] * 2


async def test_position_is_never_beyond_the_end(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One", "Two", "Three", "Four"]})
    await rig.runner.run_once(max_songs=2)
    (playlist,) = rig.fake.playlists.values()
    playlist.items.clear()  # the user removed both songs by hand
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["Three", "Four"]
    assert rig.status("Three") == "moved"


async def test_songs_removed_during_a_pass_fail_one_entry_at_most(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    titles = ["One", "Two", "Three", "Four", "Five"]
    rig.library(playlists={"Mix": titles})

    async def after_the_user_removed_all(send: Callable[[], Awaitable[Any]]) -> Any:
        (playlist,) = rig.fake.playlists.values()
        playlist.items.clear()
        return await send()

    around(rig, monkeypatch, "add_to_playlist", 3, after_the_user_removed_all)
    assert await rig.runner.run_once() == "done"
    assert [rig.status(t) for t in titles] == ["moved", "moved", "failed", "moved", "moved"]
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    assert set(rig.on_youtube("Mix")) == {"Three", "Four", "Five"}


async def test_contents_are_loaded_once_a_pass(rig: Rig) -> None:
    titles = ["One", "Two", "Three", "Four"]
    rig.library(playlists={"New": titles, "Old": titles})
    rig.append_to("Old", "Two")
    await rig.runner.run_once(max_songs=2)
    assert rig.reads_of(ITEMS) == 1  # New was just created, so it is empty
    await rig.runner.run_once()
    assert rig.reads_of(ITEMS) == 3
    assert rig.on_youtube("New") == titles
    assert rig.on_youtube("Old") == ["Two", "One", "Three", "Four"]


async def test_a_long_playlist_is_filled_in_order(rig: Rig) -> None:
    titles = tunes(60)
    rig.library(playlists={"Mix": titles})
    rig.fake.page_size = 7
    await rig.runner.run_once(max_songs=30)
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == titles


# ---- failures and pauses -------------------------------------------------------------------------


async def test_a_failed_like_does_not_stop_the_entries(rig: Rig) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps == []
    assert rig.on_youtube("Mix") == ["One"]
    like = rig.write("One", "like")
    assert (like.state, like.error_kind, like.done_on) == ("failed", "rating_disabled", None)
    assert rig.status("One") == "failed"


async def test_allowance_ends_in_the_middle_of_a_song(rig: Rig) -> None:
    rig.use(limits(writes=2))
    rig.library(["One"], {"Mix": ["One"]})
    assert await rig.runner.run_once() == "allowance"
    assert [w.state for w in rig.writes("One")] == ["done", "waiting"]
    assert rig.status("One") == "waiting"
    assert rig.handled_on("One") is None
    rig.next_day()
    assert await rig.runner.run_once() == "done"
    assert (rig.writes_to(RATE), rig.writes_to(PLAYLISTS), rig.writes_to(ITEMS)) == (1, 1, 1)
    assert rig.write("One", "entry").done_on == date(2026, 12, 24)
    assert rig.handled_on("One") == date(2026, 12, 24)


async def test_the_last_lookup_can_find_the_playlist_gone(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(playlists={"Mix": ["One", "Two"]})
    rig.append_to("Mix")
    rig.fake.fail_next_call("playlistItems.insert", 503, "backendError", times=6)

    async def delete_it(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.fake.playlists.clear()
        return await send()

    around(rig, monkeypatch, "count_in_playlist", 6, delete_it)  # one before each retry, and this
    assert await rig.runner.run_once() == "done"
    assert [rig.write(t, "entry").error_kind for t in ("One", "Two")] == ["playlist_gone"] * 2


async def test_nothing_is_looked_up_after_the_last_write_of_the_day(rig: Rig) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three"])
    assert await rig.runner.run_once() == "allowance"
    assert len(rig.searches()) == 3  # searching ahead still happens
    units = rig.fake.read_units
    for _ in range(3):  # as after three wake-up calls
        assert await rig.runner.run_once() == "allowance"
    assert rig.fake.read_units == units
    assert rig.write("Two", "like").attempts == 0
    rig.next_day()
    assert await rig.runner.run_once() == "allowance"
    assert rig.liked() == ["One", "Two"]


async def test_a_pause_is_seen_before_the_next_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One", "Two"], {"Mix": ["One"]})

    async def pause_meanwhile(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.set_state("paused")
        return await send()

    around(rig, monkeypatch, "like", 1, pause_meanwhile)
    assert await rig.runner.run_once() == "paused"
    assert rig.write("One", "like").state == "done"  # the answer that was on its way is saved
    entry = rig.write("One", "entry")
    assert (entry.state, entry.attempts) == ("waiting", 0)
    assert rig.reads_of(ITEMS) == 0
    rig.set_state("running")
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == ["One", "Two"]


async def test_a_pause_during_a_retry_is_seen(rig: Rig) -> None:
    rig.library(["One"])
    rig.fake.fail_next_call("videos.rate", 503, "backendError")
    rig.on_sleep = lambda _: rig.set_state("paused")
    ratings = 1  # asked before the first try
    assert await rig.runner.run_once() == "paused"
    assert len(rig.fake.requests_to(RATINGS)) == ratings
    assert rig.write("One", "like").state == "waiting"


async def test_a_song_skipped_during_a_retry_is_left_alone(rig: Rig) -> None:
    rig.library(["One", "Two"])
    rig.fake.fail_next_call("videos.rate", 503, "backendError")
    rig.on_sleep = lambda _: rig.skip("One")
    assert await rig.runner.run_once() == "done"
    assert rig.status("One") == "skipped"
    assert rig.fake.likes == {rig.video_id("Two")}


async def test_songs_already_decided_are_passed_over(rig: Rig) -> None:
    rig.library(["One", "Two", "Three"])
    rig.skip("One")
    assert await rig.runner.run_once() == "done"
    assert len(rig.searches()) == 2
    assert rig.liked() == ["Two", "Three"]


async def test_a_song_approved_behind_the_current_place_is_taken_up(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One", "Two", "Three"], videos=False)
    rig.topic_video("Two")
    rig.topic_video("Three")

    async def approve_meanwhile(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.topic_video("One")
        rig.approve("One")
        return await send()

    around(rig, monkeypatch, "like", 1, approve_meanwhile)
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == ["Two", "Three", "One"]


async def test_the_song_test_stops_after_enough_songs(rig: Rig) -> None:
    rig.library(["One", "Two", "Three", "Four", "Five"], videos=False)
    for title in ("Two", "Three", "Four", "Five"):
        rig.topic_video(title)
    assert await rig.runner.run_once(stop_after_moved=2) == "done"
    assert rig.liked() == ["Two", "Three"]
    assert await rig.runner.run_once(max_songs=1) == "done"
    assert rig.liked() == ["Two", "Three", "Four"]  # One is in review and not looked at again


async def test_another_kind_of_failure_starts_the_count_again(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles)
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=9)
    rig.fake.fail_next_call("videos.rate", 404, "videoNotFound", times=9)
    assert await rig.runner.run_once() == "done"
    assert [rig.status(t) for t in titles] == ["failed"] * 18 + ["moved"] * 2


async def test_a_song_sent_to_review_starts_the_count_again(rig: Rig) -> None:
    titles = tunes(19)
    rig.library(titles, videos=False)
    for title in titles[:9] + titles[10:]:
        rig.topic_video(title)
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=18)
    assert await rig.runner.run_once() == "done"
    assert rig.status(titles[9]) == "review"
