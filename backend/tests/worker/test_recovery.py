"""A crash or a power cut at any moment loses no song and adds none twice."""

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeItem, FakeYouTube, SimulatedCrash
from helpers import Rig, around, open_rig, running, until
from sqlalchemy import select, update

from segue.config import Settings
from segue.errors import ServiceError
from segue.models import SourceList, Write
from segue.worker.context import Context
from segue.worker.recovery import find_landed, recover

pytestmark = pytest.mark.anyio

# 4 likes + 1 playlist + 4 entries + 2 entries
WRITES = 11
LIKES = ["v-One", "v-Two", "v-Three", "v-Four"]
PLAYLISTS = [
    ("Old", ["v-Zero", "v-Three", "v-Four"], ""),
    ("Mix", ["v-One", "v-Two", "v-One", "v-Five"], "Moved with Segue (ref X)"),
]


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


def library(rig: Rig) -> None:
    """Songs 1-4 are liked; a new playlist holds [1, 2, 1, 5]; an old one gains 3 and 4."""
    rig.library(
        ["One", "Two", "Three", "Four"],
        {"Mix": ["One", "Two", "One", "Five"], "Old": ["Three", "Four"]},
    )
    rig.append_to("Old", "Zero")


def playlists(rig: Rig) -> list[tuple[str, list[str], str]]:
    """Title, video IDs in order and description of every playlist, in the order they exist."""
    return [
        (p.title, [i.video_id for i in p.items], re.sub(r"\(ref [^)]*\)", "(ref X)", p.description))
        for p in rig.fake.playlists.values()
    ]


def states(rig: Rig) -> list[str]:
    return [w.state for w in rig.writes()]


async def crash(rig: Rig) -> None:
    with pytest.raises(SimulatedCrash):
        await rig.runner.run_once()
    rig.restart()


def all_there_once(rig: Rig) -> None:
    assert rig.fake.like_order == LIKES
    assert playlists(rig) == PLAYLISTS
    assert rig.fake.writes_applied == WRITES  # nothing was sent twice
    assert set(states(rig)) == {"done"}
    for title in ("One", "Two", "Three", "Four", "Five"):
        assert rig.status(title) == "moved"


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("n", range(1, WRITES + 1))
async def test_crash_at_any_write(rig: Rig, n: int, when: Literal["before", "after"]) -> None:
    library(rig)
    rig.fake.crash_on(n, when)
    await crash(rig)
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_a_run_without_a_crash_makes_as_many_writes(rig: Rig) -> None:
    library(rig)
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_two_crashes_at_two_writes(rig: Rig) -> None:
    library(rig)
    rig.fake.crash_on(3, "after")
    await crash(rig)
    rig.fake.crash_on(8, "before")
    await crash(rig)
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_a_crash_between_the_two_searches_does_not_repeat_the_first(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], videos=False)
    rig.plain_video("One")  # only the second search finds it

    async def die(send: Callable[[], Awaitable[Any]]) -> Any:
        raise SimulatedCrash

    around(rig, monkeypatch, "search", 2, die)
    await crash(rig)
    assert rig.match("One").searches_done == 1
    assert len(rig.searches()) == 1
    assert await rig.runner.run_once() == "done"
    assert len(rig.searches()) == 2
    assert rig.fake.likes == {"v-One"}


# ---- what recover does with each kind ------------------------------------------------------------


def context(rig: Rig) -> Context:
    return Context(rig.sessions, rig.youtube, rig.allowance, rig.clock, rig.sleep, rig.events)


def sending(rig: Rig) -> list[Write]:
    return [w for w in rig.writes() if w.state == "sending"]


def get(rig: Rig, write_id: int) -> Write:
    with rig.sessions() as session:
        return session.get_one(Write, write_id)


async def crash_at(rig: Rig, n: int, when: Literal["before", "after"], kind: str) -> Write:
    """Crash at write n and return the one write that was being sent."""
    library(rig)
    rig.fake.crash_on(n, when)
    await crash(rig)
    (write,) = sending(rig)
    assert write.kind == kind
    return write


async def test_a_playlist_found_by_its_code_is_done_and_its_id_saved(rig: Rig) -> None:
    write = await crash_at(rig, 1, "after", "playlist")
    await recover(context(rig))
    with rig.sessions() as session:
        target_id = session.scalars(
            select(SourceList.target_id).where(SourceList.name == "Mix")
        ).one()
    assert get(rig, write.id).state == "done"
    assert get(rig, write.id).done_on == rig.allowance.today()
    assert [p.id for p in rig.fake.playlists.values() if p.title == "Mix"] == [target_id]


async def test_a_playlist_that_never_arrived_waits(rig: Rig) -> None:
    write = await crash_at(rig, 1, "before", "playlist")
    await recover(context(rig))
    assert get(rig, write.id).state == "waiting"


async def test_a_like_goes_back_to_waiting_without_asking_youtube(rig: Rig) -> None:
    write = await crash_at(rig, 2, "after", "like")
    asked = len(rig.fake.requests)
    await recover(context(rig))
    assert len(rig.fake.requests) == asked
    assert get(rig, write.id).state == "waiting"


async def test_an_entry_is_done_if_it_landed_and_waits_if_not(rig: Rig) -> None:
    landed = await crash_at(rig, 3, "after", "entry")
    await recover(context(rig))
    assert get(rig, landed.id).state == "done"
    assert get(rig, landed.id).video_id == "v-One"


async def test_an_entry_that_did_not_land_waits(rig: Rig) -> None:
    lost = await crash_at(rig, 3, "before", "entry")
    await recover(context(rig))
    assert get(rig, lost.id).state == "waiting"
    assert get(rig, lost.id).video_id == "v-One"


async def test_an_entry_of_a_list_that_is_not_selected_is_settled_too(rig: Rig) -> None:
    landed = await crash_at(rig, 3, "after", "entry")
    with rig.sessions.begin() as session:
        session.execute(update(SourceList).values(selected=False))
    await recover(context(rig))
    assert get(rig, landed.id).state == "done"


async def test_an_entry_of_a_playlist_that_is_gone_goes_back_to_waiting_then_fails(
    rig: Rig,
) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    del rig.fake.playlists[next(p.id for p in rig.fake.playlists.values() if p.title == "Mix")]
    await recover(context(rig))
    assert get(rig, write.id).state == "waiting"
    assert await rig.runner.run_once() == "done"
    assert get(rig, write.id).state == "failed"
    assert get(rig, write.id).error_kind == "playlist_gone"


async def test_a_song_that_got_another_video_is_sent_again(rig: Rig) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.topic_video("Other", "v-Other")
    rig.approve("One", "v-Other")
    await recover(context(rig))
    assert get(rig, write.id).state == "waiting"
    assert get(rig, write.id).video_id is None
    assert await rig.runner.run_once() == "done"
    assert get(rig, write.id).state == "done"
    assert get(rig, write.id).video_id == "v-Other"
    mix = next(p for p in rig.fake.playlists.values() if p.title == "Mix")
    # The new video is added for each of the song's two entries, in Spotify's order. The copy of the
    # old video stays, and the new songs push it to the end.
    assert [i.video_id for i in mix.items] == ["v-Other", "v-Two", "v-Other", "v-Five", "v-One"]


async def test_a_second_pass_after_recovery_has_nothing_to_recover(rig: Rig) -> None:
    await crash_at(rig, 3, "after", "entry")
    await recover(context(rig))
    asked = len(rig.fake.requests)
    await recover(context(rig))
    assert len(rig.fake.requests) == asked


# ---- what ends recovery --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("n", "kind", "endpoint"),
    [(1, "playlist", "playlists.list"), (3, "entry", "playlistItems.list")],
)
async def test_recovery_without_allowance_waits(rig: Rig, n: int, kind: str, endpoint: str) -> None:
    write = await crash_at(rig, n, "after", kind)
    rig.fake.fail_next_call(endpoint, 403, "quotaExceeded")
    assert await rig.runner.run_once() == "allowance"
    assert get(rig, write.id).state == "sending"
    rig.next_day()
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_recovery_when_signed_out_leaves_the_rows(rig: Rig) -> None:
    write = await crash_at(rig, 1, "after", "playlist")
    rig.fake.fail_next_call("playlists.list", 401, "authError", times=2)
    assert await rig.runner.run_once() == "signed_out"
    assert get(rig, write.id).state == "sending"
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_recovery_retries_when_busy_with_the_workers_waits(rig: Rig) -> None:
    await crash_at(rig, 1, "after", "playlist")
    rig.fake.fail_next_call("playlists.list", 503, "backendError", times=3)
    rig.sleeps.clear()
    assert await rig.runner.run_once() == "done"
    assert rig.sleeps[:3] == [2, 4, 8]
    all_there_once(rig)


async def test_recovery_that_stays_busy_raises_and_leaves_the_rows(rig: Rig) -> None:
    write = await crash_at(rig, 1, "after", "playlist")
    rig.fake.fail_next_call("playlists.list", 503, "backendError", times=6)
    rig.sleeps.clear()
    with pytest.raises(ServiceError) as raised:
        await rig.runner.run_once()
    assert raised.value.kind == "busy"
    assert rig.sleeps == [2, 4, 8, 16, 32]
    assert get(rig, write.id).state == "sending"
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


@pytest.mark.parametrize("answer", [(503, "backendError"), (404, "playlistNotFound")])
async def test_one_playlist_that_stays_unreadable_does_not_hold_up_recovery(
    rig: Rig, answer: tuple[int, str]
) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.fake.fail_next_call("playlistItems.list", *answer, times=6)
    rig.sleeps.clear()
    assert await recover(context(rig)) == set()
    assert rig.sleeps == [2, 4, 8, 16, 32]
    assert get(rig, write.id).state == "waiting"
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_an_unreadable_playlist_fails_only_its_own_songs_after_a_crash(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await crash_at(rig, 3, "after", "entry")
    mix = next(p.id for p in rig.fake.playlists.values() if p.title == "Mix")
    for method in ("count_in_playlist", "playlist_video_ids", "add_to_playlist"):
        monkeypatch.setattr(rig.youtube, method, never_found(getattr(rig.youtube, method), mix))
    assert await rig.runner.run_once() == "done"
    assert rig.fake.like_order == LIKES
    assert [i.video_id for p in rig.fake.playlists.values() for i in p.items if p.id != mix] == [
        "v-Zero",
        "v-Three",
        "v-Four",
    ]
    assert {w.error_kind for w in rig.writes() if w.state == "failed"} == {"busy"}


def never_found(original: Callable[..., Awaitable[Any]], playlist_id: str) -> Any:
    """YouTube goes on listing this playlist but does not find it."""

    async def answer(asked: str, *args: Any) -> Any:
        if asked == playlist_id:
            raise ServiceError("playlist_gone", "")
        return await original(asked, *args)

    return answer


async def test_an_outage_during_the_lookup_of_an_entry_leaves_the_rows(rig: Rig) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.fake.fail_next_call("playlistItems.list", 503, "backendError", times=6)
    rig.fake.fail_next_call("playlists.list", 503, "backendError")
    with pytest.raises(ServiceError) as raised:
        await recover(context(rig))
    assert raised.value.kind == "busy"
    assert get(rig, write.id).state == "sending"


async def test_an_odd_answer_is_not_an_outage(rig: Rig) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.fake.fail_next_call("playlistItems.list", 503, "backendError", times=6)
    rig.fake.answer_next_call("playlists.list", {"error": "odd"}, status=400)
    assert await recover(context(rig)) == set()
    assert get(rig, write.id).state == "waiting"


async def test_recovery_does_not_run_while_paused(rig: Rig) -> None:
    write = await crash_at(rig, 1, "after", "playlist")
    rig.set_state("paused")
    assert await rig.runner.run_once() == "paused"
    assert get(rig, write.id).state == "sending"


# ---- remembering which video a write used --------------------------------------------------------


async def test_finished_writes_keep_their_video(rig: Rig) -> None:
    library(rig)
    assert await rig.runner.run_once() == "done"
    for write in rig.writes():
        if write.kind != "playlist":
            assert write.video_id is not None
    assert {w.video_id for w in rig.writes("Two")} == {"v-Two"}


async def test_the_old_video_of_a_finished_song_does_not_hide_a_missing_copy(rig: Rig) -> None:
    # Songs One and Uno share video A in a new playlist. One is finished; the user then gives
    # One video B; Uno is sent after a crash and must be added exactly once.
    rig.library(playlists={"Mix": ["One", "Uno"]}, videos=False)
    rig.topic_video("One")
    rig.topic_video("Other")
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One"]  # nothing was found for Uno
    rig.approve("Uno", "v-One")
    rig.fake.crash_on(3, "before")
    await crash(rig)
    rig.approve("One", "v-Other")
    assert await rig.runner.run_once() == "done"
    assert rig.fake.writes_applied == 3
    assert [i.video_id for p in rig.fake.playlists.values() for i in p.items] == ["v-One"] * 2
    assert rig.status("Uno") == "moved"


# ---- the user chooses again while a write is unsure ----------------------------------------------


async def test_a_new_choice_that_is_there_already_is_not_added_twice(rig: Rig) -> None:
    rig.library(playlists={"Mix": ["One"]})
    rig.topic_video("Other", "v-Other")
    rig.append_to("Mix", "Other")
    rig.fake.crash_on(1, "before")  # the entry of One, with its video
    await crash(rig)
    rig.approve("One", "v-Other")
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["Other"]
    assert rig.fake.writes_applied == 0
    assert rig.write("One", "entry").state == "already_there"


async def test_a_new_choice_during_a_busy_wait_is_looked_up_first(rig: Rig) -> None:
    rig.library(["One"])
    rig.topic_video("Other", "v-Other")
    rig.fake.likes.add("v-Other")
    rig.fake.fail_next_call("videos.rate", 503, "backendError")
    rig.on_sleep = lambda _: rig.approve("One", "v-Other")
    assert await rig.runner.run_once() == "done"
    assert rig.fake.writes_applied == 0
    assert rig.write("One", "like").state == "already_there"


@pytest.mark.parametrize("kind", ["like", "entry"])
async def test_a_new_choice_is_sent_although_the_old_video_landed(rig: Rig, kind: str) -> None:
    if kind == "like":
        rig.library(["One"])
    else:
        rig.library(playlists={"Mix": ["One"]})
        rig.append_to("Mix")
    rig.topic_video("Other", "v-Other")
    rig.fake.lose_next_answer()  # the old video lands, but nobody hears of it
    rig.on_sleep = lambda _: rig.approve("One", "v-Other")
    assert await rig.runner.run_once() == "done"
    if kind == "like":
        assert rig.fake.like_order == ["v-One", "v-Other"]
    else:
        assert rig.on_youtube("Mix") == ["One", "Other"]
    write = rig.write("One", kind)
    assert (write.state, write.video_id) == ("done", "v-Other")


async def test_a_skipped_song_that_landed_is_done_once(rig: Rig) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.skip("One")
    await recover(context(rig))
    assert get(rig, write.id).state == "done"
    rig.approve("One")  # the same video again
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_a_lookup_that_fails_for_one_song_does_not_stop_the_move(rig: Rig) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.fake.fail_next_call("playlistItems.list", 404, "videoNotFound")
    await recover(context(rig))
    assert get(rig, write.id).state == "waiting"
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_a_choice_made_while_recovery_waits_is_not_lost(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.topic_video("Other", "v-Other")

    async def choose(send: Callable[[], Awaitable[Any]]) -> Any:
        found = await send()
        rig.approve("One", "v-Other")
        return found

    around(rig, monkeypatch, "count_in_playlist", 1, choose)
    await recover(context(rig))
    assert get(rig, write.id).state == "waiting"
    assert get(rig, write.id).video_id is None


async def test_a_playlist_found_by_recovery_is_known_to_be_new(rig: Rig) -> None:
    await crash_at(rig, 1, "after", "playlist")
    # YouTube can say "not found" for a moment after it made the playlist.
    rig.fake.fail_next_call("playlistItems.insert", 404, "playlistNotFound")
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


@pytest.mark.parametrize("when", ["before", "after"])
async def test_a_crash_at_the_first_entry_does_not_give_up_a_new_playlist(
    rig: Rig, when: Literal["before", "after"]
) -> None:
    await crash_at(rig, 3, when, "entry")
    rig.fake.fail_next_call("playlistItems.list", 404, "playlistNotFound", times=2)
    rig.fake.fail_next_call("playlistItems.insert", 404, "playlistNotFound")
    assert await rig.runner.run_once() == "done"
    all_there_once(rig)


async def test_recover_names_the_playlists_it_found(rig: Rig) -> None:
    await crash_at(rig, 1, "after", "playlist")
    (playlist_id,) = await recover(context(rig))
    assert rig.fake.playlists[playlist_id].title == "Mix"
    with rig.sessions() as session:
        source = session.scalars(select(SourceList).where(SourceList.name == "Mix")).one()
        assert (source.target_id, source.made_id) == (playlist_id, playlist_id)


@pytest.mark.parametrize("is_found_at_once", [True, False])
async def test_a_crash_is_settled_before_positions_are_counted(
    rig: Rig, is_found_at_once: bool
) -> None:
    # Two comes first and is added after One, which landed just before the crash.
    rig.library(["Two", "One"], {"Mix": ["One", "Two"]}, videos=False)
    rig.topic_video("One")
    rig.fake.crash_on(3, "after")  # the playlist, the like of One, the entry of One
    await crash(rig)
    rig.topic_video("Two")
    rig.approve("Two")
    if not is_found_at_once:
        rig.fake.fail_next_call("playlistItems.list", 404, "playlistNotFound")
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == ["One", "Two"]


# ---- what the code is built on -------------------------------------------------------------------


async def test_a_write_is_looked_up_by_the_video_it_used(rig: Rig) -> None:
    write = await crash_at(rig, 3, "after", "entry")
    rig.topic_video("Other", "v-Other")
    rig.approve("One", "v-Other")
    assert await find_landed(rig.sessions, rig.youtube, write.id) is not None


async def test_playlist_writes_remember_no_video(rig: Rig) -> None:
    library(rig)
    assert await rig.runner.run_once() == "done"
    assert {w.video_id for w in rig.writes(kind="playlist")} == {None}
    assert None not in {w.video_id for w in rig.writes(kind="entry")}


async def test_recovery_settles_playlists_before_entries(rig: Rig) -> None:
    write = await crash_at(rig, 1, "after", "playlist")
    entry = next(w for w in rig.writes("One") if w.kind == "entry")
    mix = next(p for p in rig.fake.playlists.values() if p.title == "Mix")
    mix.items.append(FakeItem("PI-by-hand", "v-One"))
    with rig.sessions.begin() as session:
        # as if this entry, with a lower ID than its playlist, was being sent
        session.execute(update(Write).where(Write.id == write.id).values(id=entry.id + 1000))
        session.execute(
            update(Write)
            .where(Write.id == entry.id)
            .values(state="sending", attempts=1, video_id="v-One")
        )
    await recover(context(rig))
    assert get(rig, entry.id).state == "done"


@pytest.mark.parametrize("fail", ["done", "failed"])
async def test_a_song_that_got_another_video_forgets_the_old_one(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, fail: str
) -> None:
    rig.library(["One"])
    rig.topic_video("Other", "v-Other")
    seen: list[str | None] = []

    async def choose(send: Callable[[], Awaitable[Any]]) -> Any:
        rig.approve("One", "v-Other")
        if fail == "failed":
            raise ServiceError("rating_disabled", "no")
        return await send()

    around(rig, monkeypatch, "like", 1, choose)
    check = rig.youtube.liked_among

    async def look(ids: Any) -> Any:
        seen.append(rig.write("One", "like").video_id)
        return await check(ids)

    monkeypatch.setattr(rig.youtube, "liked_among", look)
    assert await rig.runner.run_once() == "done"
    assert len(seen) == 2
    assert seen[1] is None  # asked about the new video, with nothing remembered of the old
    assert rig.write("One", "like").video_id == "v-Other"


async def test_a_target_that_stays_busy_during_recovery_pauses_with_that_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await crash_at(rig, 1, "after", "playlist")

    async def busy() -> Any:
        raise ServiceError("busy", "later")

    monkeypatch.setattr(rig.youtube, "playlists", busy)
    async with running(rig):
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "paused")
    assert rig.migration() == ("paused", "busy")
