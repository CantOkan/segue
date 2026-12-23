"""One playlist that always fails must not use up the allowance of everything else."""

from collections.abc import AsyncIterator
from datetime import date

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import ITEMS, PLAYLISTS, Rig, open_rig, tunes

from segue.config import Settings

pytestmark = pytest.mark.anyio

REFUSED = (400, "somethingOdd")
BUSY = (503, "backendError")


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


@pytest.mark.parametrize("answer,kind,sent", [(REFUSED, "unknown", 3), (BUSY, "busy", 18)])
async def test_a_playlist_that_cannot_be_created_fails_after_three_songs(
    rig: Rig, answer: tuple[int, str], kind: str, sent: int
) -> None:
    titles = tunes(90)
    rig.library(titles, {"Mix": titles[::2]})  # the songs in between always move
    rig.fake.fail_next_call("playlists.insert", *answer, times=1_000)
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == titles
    assert rig.writes_to(PLAYLISTS) == sent
    entries = rig.writes(kind="entry")
    assert len(entries) == 45
    assert {(w.state, w.error_kind) for w in entries} == {("failed", kind)}
    assert [rig.status(t) for t in titles[:4]] == ["failed", "moved", "failed", "moved"]
    (creation,) = rig.writes(kind="playlist")
    assert creation.state == "waiting"
    # The songs that were never tried have their day too.
    assert rig.handled_on(titles[88]) == date(2026, 12, 23)

    rig.fake._queued.clear()  # YouTube works again, and the user presses "Retry all"
    rig.next_day()
    rig.retry_failures()
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == titles[::2]
    assert {rig.status(t) for t in titles} == {"moved"}


async def test_ten_equal_entry_failures_in_a_row_fail_the_rest_of_the_list(rig: Rig) -> None:
    titles = tunes(40)
    rig.library(titles, {"Mix": titles[::2], "More": titles[1::2]})
    rig.append_to("Mix")
    rig.append_to("More")
    add = rig.youtube.add_to_playlist
    mix = next(p.id for p in rig.fake.playlists.values() if p.title == "Mix")

    async def refuse_mix(playlist_id: str, video_id: str, position: int | None) -> None:
        if playlist_id == mix:
            rig.fake.fail_next_call("playlistItems.insert", *REFUSED)
        await add(playlist_id, video_id, position)

    rig.youtube.add_to_playlist = refuse_mix  # type: ignore[method-assign]
    assert await rig.runner.run_once() == "done"
    assert rig.liked() == titles
    assert rig.on_youtube("More") == titles[1::2]
    assert {(w.state, w.error_kind) for t in titles[::2] for w in rig.writes(t, "entry")} == {
        ("failed", "unknown")
    }
    assert rig.writes_to(ITEMS) == 10 + 20


@pytest.mark.parametrize("tenth", [None, (404, "videoNotFound")], ids=["works", "other error"])
async def test_only_equal_failures_in_a_row_count(rig: Rig, tenth: tuple[int, str] | None) -> None:
    titles = tunes(40)
    rig.library(titles, {"Mix": titles[::2]})
    add, calls = rig.youtube.add_to_playlist, 0

    async def refuse_most(playlist_id: str, video_id: str, position: int | None) -> None:
        nonlocal calls
        calls += 1
        answer = tenth if calls == 10 else REFUSED
        if answer is not None:
            rig.fake.fail_next_call("playlistItems.insert", *answer)
        await add(playlist_id, video_id, position)

    rig.youtube.add_to_playlist = refuse_most  # type: ignore[method-assign]
    assert await rig.runner.run_once() == "done"
    # 9 failures, one that works or fails in another way, and 10 more: each was tried.
    assert calls == 20
    assert rig.on_youtube("Mix") == ([titles[18]] if tenth is None else [])


async def test_two_failed_creations_do_not_give_up_the_list(rig: Rig) -> None:
    titles = tunes(8)
    rig.library(titles, {"Mix": titles})
    rig.fake.fail_next_call("playlists.insert", *REFUSED, times=2)
    assert await rig.runner.run_once() == "done"
    assert rig.on_youtube("Mix") == titles[2:]


async def test_retry_gives_a_list_three_new_creations_in_the_same_pass(rig: Rig) -> None:
    titles = tunes(20)
    rig.library(titles, {"Mix": titles[::2]})
    rig.fake.fail_next_call("playlists.insert", *REFUSED, times=5)

    def retry(_: float) -> None:
        if rig.writes_to(PLAYLISTS) == 3:
            rig.retry_failures()

    rig.on_sleep = retry
    assert await rig.runner.run_once() == "done"
    assert rig.writes_to(PLAYLISTS) == 6
    failed = [t for t in titles[::2] if rig.write(t, "entry").state == "failed"]
    assert len(failed) == 2
    assert rig.on_youtube("Mix") == [t for t in titles[::2] if t not in failed]
