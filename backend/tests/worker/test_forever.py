"""The loop around the passes: waiting, waking, pausing and surviving surprises."""

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import Listener, Rig, limits, open_rig, running, tunes, until

from segue.config import Settings
from segue.errors import ErrorKind, ServiceError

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


@pytest.fixture
async def forever(rig: Rig) -> AsyncIterator[None]:
    """The loop, already running with nothing to do. Tests set a state and wake it."""
    async with running(rig):
        yield


def go(rig: Rig, state: str) -> None:
    rig.set_state(state)
    rig.runner.wake()


async def test_the_song_test_moves_five_songs(rig: Rig, forever: None) -> None:
    rig.library(tunes(8), state="choosing")
    listener = Listener(rig.events)
    go(rig, "testing")
    await until(lambda: rig.migration()[0] != "testing")
    await asyncio.sleep(0.03)
    assert rig.migration() == ("test_check", None)
    assert rig.liked() == tunes(5)
    changes = [e for e in await listener.stop() if e["type"] == "state"]
    assert changes == [{"type": "state", "state": "test_check", "reason": None}]


async def test_the_song_test_looks_at_fifteen_songs(rig: Rig, forever: None) -> None:
    rig.library(tunes(17), state="choosing", videos=False)
    go(rig, "testing")
    await until(lambda: rig.migration()[0] == "test_check")
    assert [rig.status(t) for t in tunes(17)] == ["review"] * 15 + ["waiting"] * 2


async def test_the_song_test_goes_on_after_the_reset(rig: Rig) -> None:
    rig.use(limits(searches=1))
    rig.library(["One", "Two"], state="testing")
    states: list[str] = []
    rig.on_sleep = lambda seconds: states.append(rig.migration()[0]) if seconds == 60 else None
    async with running(rig):
        await until(lambda: rig.migration()[0] == "test_check")
    assert set(states) == {"testing"}
    # From 12:00 to the reset at 08:05 UTC, a minute at a time.
    assert len(states) == pytest.approx(20 * 60 + 5, abs=1)
    assert rig.handled_on("Two") == date(2026, 12, 24)


@pytest.mark.parametrize(
    "status,reason,kind", [(401, "authError", "signed_out"), (401, "youtubeSignupRequired", None)]
)
async def test_a_sign_in_problem_pauses_with_its_own_reason(
    rig: Rig, forever: None, status: int, reason: str, kind: str | None
) -> None:
    rig.library(["One"], state="choosing")
    rig.fake.fail_next_call("videos.rate", status, reason, times=2)
    listener = Listener(rig.events)
    go(rig, "running")
    await until(lambda: rig.migration()[0] == "paused")
    kind = kind or "no_channel"
    assert rig.migration() == ("paused", kind)
    assert rig.write("One", "like").state == "waiting"
    assert {"type": "state", "state": "paused", "reason": kind} in await listener.stop()


async def test_repeated_failures_pause_with_the_kind(rig: Rig, forever: None) -> None:
    rig.library(tunes(11), state="choosing")
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=11)
    go(rig, "running")
    await until(lambda: rig.migration()[0] == "paused")
    assert rig.migration() == ("paused", "rating_disabled")
    # After the user resumes, the count starts again.
    rig.fake.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=9)
    go(rig, "running")
    await until(lambda: rig.migration()[0] not in ("running", "checking"))
    assert rig.migration()[0] == "finished"


@pytest.mark.parametrize("kind", ["signed_out", "unknown"])
async def test_a_pause_from_the_user_is_never_overwritten(
    rig: Rig, forever: None, monkeypatch: pytest.MonkeyPatch, kind: ErrorKind
) -> None:
    rig.library(["One"], state="choosing")

    async def fail_while_the_user_pauses(_: str) -> None:
        rig.set_state("paused")
        if kind == "unknown":
            raise RuntimeError
        raise ServiceError(kind, "")

    monkeypatch.setattr(rig.youtube, "like", fail_while_the_user_pauses)
    go(rig, "running")
    await until(lambda: rig.migration()[0] == "paused")
    await asyncio.sleep(0.03)
    assert rig.migration() == ("paused", None)


# ---- waiting and waking --------------------------------------------------------------------------


async def test_a_finished_move_waits_without_polling(rig: Rig, forever: None) -> None:
    rig.library(["One"], state="choosing")
    go(rig, "running")
    await until(lambda: rig.migration()[0] == "finished")
    asked = len(rig.fake.requests)
    await asyncio.sleep(0.05)
    assert rig.sleeps == []
    assert len(rig.fake.requests) == asked
    rig.library(["One", "Two"])  # something new
    rig.runner.wake()
    await until(lambda: rig.handled_on("Two") is not None)


async def test_a_wake_up_during_a_pass_is_not_lost(
    rig: Rig, forever: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], state="choosing")
    like = rig.youtube.like

    async def like_while_something_is_added(video_id: str) -> None:
        await like(video_id)
        if video_id == rig.video_id("One"):
            rig.library(["One", "Two"])  # not in the plan of this pass
            rig.runner.wake()

    monkeypatch.setattr(rig.youtube, "like", like_while_something_is_added)
    go(rig, "running")
    await until(lambda: rig.handled_on("Two") is not None)
    assert rig.liked() == ["One", "Two"]


async def test_waking_before_the_loop_runs_is_safe(rig: Rig) -> None:
    rig.library(["One"])
    rig.runner.wake()
    async with running(rig):
        rig.runner.wake()
        await until(lambda: rig.handled_on("One") is not None)


async def test_waking_from_another_thread(rig: Rig, forever: None) -> None:
    asyncio.get_running_loop().set_debug(True)  # refuses calls that are not safe from a thread
    try:
        rig.library(["One"], state="running")
        await asyncio.to_thread(rig.runner.wake)
        await until(lambda: rig.handled_on("One") is not None)
    finally:
        asyncio.get_running_loop().set_debug(False)


async def test_waking_ends_the_wait_for_the_reset(rig: Rig) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two"])
    asleep = asyncio.Event()

    async def real_sleep(seconds: float) -> None:
        if seconds == 60:
            asleep.set()
            await asyncio.sleep(3600)

    rig.runner._context.sleep = real_sleep
    async with running(rig), asyncio.timeout(5):
        await asleep.wait()
        rig.next_day()
        await asyncio.sleep(0.03)
        assert rig.liked() == ["One"]
        rig.runner.wake()
        await until(lambda: rig.handled_on("Two") is not None)


async def test_a_pass_that_ends_after_midnight_uses_the_new_day_at_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.use(limits(writes=1))
    rig.library(["One", "Two", "Three"])
    search = rig.youtube.search

    async def search_past_midnight(query: str) -> Any:
        if query.startswith("Three"):  # searched ahead, after the writes ran out
            rig.next_day()
        return await search(query)

    naps: list[date | None] = []
    rig.on_sleep = lambda seconds: naps.append(rig.handled_on("Two")) if seconds == 60 else None
    monkeypatch.setattr(rig.youtube, "search", search_past_midnight)
    async with running(rig):
        await until(lambda: rig.handled_on("Two") is not None)
    assert rig.handled_on("Two") == date(2026, 12, 24)
    assert None not in naps  # no nap before Two was moved


# ---- surprises -----------------------------------------------------------------------------------


def broken_likes(rig: Rig, patch: pytest.MonkeyPatch, times: int) -> list[int]:
    """The next likes end with an error that no part of the worker expects."""
    like, left = rig.youtube.like, [times]

    async def broken(video_id: str) -> None:
        if left[0] > 0:
            left[0] -= 1
            raise RuntimeError("Dreams by Fleetwood Mac")
        await like(video_id)

    patch.setattr(rig.youtube, "like", broken)
    return left


async def test_a_clock_that_ran_ahead_does_not_make_the_move_wait_for_its_time(rig: Rig) -> None:
    """It is put right while the worker waits for the next day of its wrong time."""
    rig.use(limits(searches=2))
    rig.library(["One", "Two", "Three"])
    right = rig.clock.now
    rig.clock.now = right + timedelta(days=40)
    naps = 0

    def on_sleep(seconds: float) -> None:
        nonlocal naps
        if seconds == 60:
            naps += 1
            if naps == 3:
                rig.clock.now = right

    rig.on_sleep = on_sleep
    async with running(rig):
        await until(lambda: rig.migration()[0] == "finished")
    assert rig.liked() == ["One", "Two", "Three"]
    # At once: on the right day, nothing was used yet.
    assert rig.clock() - right < timedelta(minutes=10)


async def test_a_clock_that_is_put_back_a_little_still_waits_for_the_next_day(rig: Rig) -> None:
    rig.use(limits(searches=2))
    rig.library(["One", "Two", "Three"])
    reset = rig.allowance.next_reset()
    has_moved_back = False

    def on_sleep(seconds: float) -> None:
        nonlocal has_moved_back
        if seconds == 60 and not has_moved_back:
            has_moved_back = True
            rig.clock.advance(-3600)

    rig.on_sleep = on_sleep
    async with running(rig):
        await until(lambda: rig.migration()[0] == "finished")
    assert timedelta(0) <= rig.clock() - reset < timedelta(minutes=10)


async def test_an_unexpected_error_is_tried_again_after_a_minute(
    rig: Rig,
    forever: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="segue")
    rig.library(["One"], state="choosing")
    broken_likes(rig, monkeypatch, 9)
    go(rig, "running")
    await until(lambda: rig.migration()[0] == "finished")
    assert rig.handled_on("One") is not None
    assert rig.sleeps == [60] * 9
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("segue")]
    assert any("RuntimeError" in message for message in logged)
    assert not any("Dreams" in message for message in logged)
    assert all(r.exc_info is None for r in caplog.records if r.name.startswith("segue"))


async def test_ten_unexpected_errors_in_a_row_pause(
    rig: Rig, forever: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], state="choosing")
    left = broken_likes(rig, monkeypatch, 11)
    go(rig, "running")
    await until(lambda: rig.migration()[0] == "paused")
    assert rig.migration() == ("paused", "unknown")
    assert left == [1]
    go(rig, "running")  # the count starts again
    await until(lambda: rig.handled_on("One") is not None)


async def test_unexpected_errors_are_only_counted_in_a_row(
    rig: Rig, forever: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], state="choosing")
    left = broken_likes(rig, monkeypatch, 9)
    go(rig, "running")
    await until(lambda: rig.migration()[0] == "finished")
    left[0] = 9
    rig.library(["One", "Two"])
    rig.runner.wake()
    await until(lambda: rig.migration()[0] == "finished")
    assert rig.handled_on("Two") is not None


async def test_a_database_that_fails_for_a_while(
    rig: Rig, forever: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], state="running")

    def locked() -> None:
        raise OSError("locked")

    with monkeypatch.context() as patch:
        # Not even the state can be read or changed.
        patch.setattr(rig.runner._context, "sessions", locked)
        rig.runner.wake()
        await until(lambda: len(rig.sleeps) >= 15)
    await until(lambda: rig.migration()[0] == "finished")
    assert rig.handled_on("One") is not None


async def test_errors_without_a_move_do_not_pause_anything(
    rig: Rig, forever: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise RuntimeError

    monkeypatch.setattr(rig.runner._context, "migration_state", broken)
    rig.runner.wake()
    await until(lambda: len(rig.sleeps) >= 12)
    assert rig.migration() == ("choosing", None)


async def test_cancelling_and_other_base_exceptions_end_the_loop(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Crash(BaseException):
        pass

    async def crash(_: str) -> None:
        raise Crash

    rig.library(["One"])
    monkeypatch.setattr(rig.youtube, "like", crash)
    with pytest.raises(Crash):
        await rig.runner.run_forever()
    assert rig.write("One", "like").state == "sending"  # for the next start to look up
    assert rig.write("One", "like").attempts == 1


async def test_the_allowance_is_announced(rig: Rig) -> None:
    rig.library(["One"])
    listener = Listener(rig.events)
    await rig.runner.run_once()
    seen = await listener.stop()
    assert {"type": "allowance"} in seen
    songs = [one for one in seen if one["type"] == "song"]
    assert songs == [{"type": "song", "id": rig.track_id("One"), "status": "moved"}]
