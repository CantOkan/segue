"""What is possible in which state, requests that come at the same time, and restarts."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from app_rig import (
    ARTIST,
    NOTHING_CONNECTED,
    PLAYLISTS,
    RATE,
    SEARCH,
    VIDEOS,
    AppRig,
    open_app,
    tunes,
    until,
    video_id,
)
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings
from segue.models import Connection, MigrationState

pytestmark = pytest.mark.anyio

STATES: tuple[MigrationState, ...] = (
    "choosing",
    "testing",
    "test_check",
    "ready",
    "running",
    "paused",
    "checking",
    "finished",
)
OVER = "This move is finished and its data was removed."


@pytest.fixture
async def rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake_spotify: FakeSpotify,
    fake_youtube: FakeYouTube,
) -> AsyncIterator[AppRig]:
    async with open_app(settings, clock, http, internet, fake_spotify, fake_youtube) as made:
        yield made


def videos(titles: list[str]) -> list[str]:
    return [video_id(title) for title in titles]


async def ready(rig: AppRig) -> None:
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})


# ---- what is refused


@pytest.mark.parametrize(
    ("path", "body", "allowed"),
    [
        ("/plan", {"lists": [], "first": []}, ("choosing", "ready")),
        ("/library/read", None, ("choosing",)),
        ("/migration/test", None, ("choosing",)),
        ("/migration/test/answer", {"appeared": True}, ("test_check",)),
        ("/migration/start", None, ("ready", "running", "checking", "finished")),
        ("/migration/pause", None, ("testing", "running", "checking")),
        ("/migration/resume", None, ("paused",)),
        ("/finish", None, ("choosing", "test_check", "ready", "paused", "finished")),
    ],
)
async def test_refused_in_every_other_state(
    rig: AppRig, path: str, body: Any, allowed: tuple[str, ...]
) -> None:
    rig.likes(["One"])
    await rig.ready_to_choose()
    before = len(rig.youtube.requests)
    for state in STATES:
        if state in allowed:
            continue
        rig.change_migration(state=state)  # the worker sleeps, and nobody wakes it
        sentence = await rig.refusal(path, body)
        assert sentence.endswith(".")
        if path == "/finish":
            assert sentence == "Pause the move first."
        assert rig.migration().state == state
    await asyncio.sleep(0.01)
    assert len(rig.youtube.requests) == before


async def test_both_services_must_be_connected(rig: AppRig) -> None:
    rig.likes(tunes(7))
    await rig.connect("spotify")
    await rig.read_library()
    again = "Sign in to YouTube again."
    assert await rig.refusal("/migration/test") == again
    await rig.connect("youtube")

    def expire(service: str, status: str = "expired") -> None:
        with rig.sessions.begin() as session:
            session.get_one(Connection, service).status = status  # type: ignore[assignment]

    expire("spotify")
    assert await rig.refusal("/migration/test") == "Sign in to Spotify again."
    expire("spotify", "connected")
    expire("youtube")
    assert await rig.refusal("/migration/test") == again
    rig.change_migration(state="ready", test_passed=True)
    assert await rig.refusal("/migration/start") == again
    rig.change_migration(state="paused", pause_reason="signed_out")
    assert await rig.refusal("/migration/resume") == again
    assert (await rig.get("/migration"))["pause_reason"] == "signed_out"

    await rig.connect("youtube")
    move = await rig.post("/migration/resume")
    assert (move["state"], move["pause_reason"]) == ("running", None)
    await rig.until_state("finished")


async def test_a_lost_sign_in_pauses_and_resuming_goes_on(rig: AppRig) -> None:
    titles = tunes(9)
    rig.likes(titles)
    await ready(rig)
    rig.youtube.revoke_all_refresh_tokens()
    rig.youtube.access_tokens.clear()
    await rig.post("/migration/start")
    await rig.until_state("paused")
    move = await rig.get("/migration")
    assert (move["state"], move["pause_reason"]) == ("paused", "signed_out")
    assert await rig.refusal("/migration/resume") == "Sign in to YouTube again."
    await rig.connect("youtube")
    await rig.post("/migration/resume")
    await rig.until_state("finished")
    assert rig.sent_likes() == videos(titles)


async def test_a_new_test_forgets_the_goal_of_the_last(rig: AppRig) -> None:
    rig.likes(tunes(12))
    await rig.ready_to_choose()
    rig.change_migration(test_goal=1)
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert len(rig.sent_likes()) == 5


async def test_a_small_library_can_be_tested_again_and_finished(rig: AppRig) -> None:
    """The user says no, and then sees the songs after all."""
    rig.likes(tunes(3))
    rig.playlist("Mix", ["Tune 1", "Tune 3"])
    await rig.tested()
    before = len(rig.youtube.requests)
    for _ in range(2):
        await rig.post("/migration/test/answer", {"appeared": False})
        assert (await rig.post("/migration/test"))["state"] == "test_check"
    await rig.app.state.runner.idle()
    assert len(rig.youtube.requests) == before  # there was nothing left to send
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    report = (await rig.get("/migration"))["report"]
    assert (report["songs_moved"], report["songs_total"], report["missing"]) == (3, 3, 0)
    assert rig.sent_likes() == videos(tunes(3))


async def test_a_second_test_sends_what_is_left(rig: AppRig) -> None:
    titles = tunes(7)
    rig.likes(titles)
    await rig.tested()
    for sent in (7, 7):
        await rig.post("/migration/test/answer", {"appeared": False})
        await rig.post("/migration/test")
        await rig.until_state("test_check")
        assert rig.sent_likes() == videos(titles[:sent])
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert rig.sent_likes() == videos(titles)


async def test_a_test_of_other_lists_sends_five_songs(rig: AppRig) -> None:
    """The songs of the first test do not count for a list that was not in it."""
    rig.playlist("Mix", tunes(5))
    rig.likes(tunes(14))
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert rig.on_youtube("Mix") == videos(tunes(5))
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert rig.sent_likes() == videos(tunes(5))


async def test_nothing_starts_without_a_song(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Empty", [])
    await rig.ready_to_choose()
    nothing = "There is nothing to move. Choose at least one song first."
    await rig.choose("Empty")
    assert await rig.refusal("/migration/test") == nothing
    await rig.choose("likes")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose()
    assert await rig.refusal("/migration/test") == nothing
    await rig.choose("likes")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": True})
    for names in ((), ("Empty",)):
        await rig.choose(*names)
        assert await rig.refusal("/migration/start") == nothing
        assert await rig.state() == "ready"
        assert rig.migration().started_at is None
    await rig.choose("likes")  # all of it is done already
    assert (await rig.post("/migration/start"))["state"] == "running"
    await rig.until_state("finished")
    assert (await rig.get("/migration"))["report"]["songs_moved"] == 6


# ---- at the same time


async def test_equal_requests_change_the_state_once(rig: AppRig) -> None:
    titles = tunes(30)
    rig.likes(titles)
    await rig.ready_to_choose()

    async def once(path: str, body: Any = None) -> None:
        answers = await rig.at_once(*[(path, body)] * 6)
        assert sorted(status for status, _ in answers) == [200] + [409] * 5

    await once("/migration/test")
    await rig.until_state("test_check")
    assert rig.sent_likes() == videos(titles[:5])
    await once("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await until(lambda: len(rig.sent_likes()) == 10)
    await once("/migration/pause")
    await once("/migration/resume")
    await rig.until_state("finished")
    assert rig.sent_likes() == videos(titles)


async def test_a_yes_and_a_no_at_the_same_time(rig: AppRig) -> None:
    rig.likes(tunes(6))
    await rig.tested()
    answers = await rig.at_once(
        ("/migration/test/answer", {"appeared": False}),
        ("/migration/test/answer", {"appeared": True}),
    )
    assert sorted(status for status, _ in answers) == [200, 409]
    (won,) = [answer for status, answer in answers if status == 200]
    move = await rig.get("/migration")
    assert (move["state"], move["test_passed"]) == (won["state"], won["test_passed"])
    assert (move["state"] == "ready") == move["test_passed"]


async def test_a_pause_while_youtube_is_answering(rig: AppRig) -> None:
    """The answer is still saved, so nothing is sent a second time."""
    titles = tunes(12)
    rig.likes(titles)
    await ready(rig)
    rig.at_next(RATE, lambda: rig.post("/migration/pause"), "POST")
    await rig.post("/migration/start")
    await rig.until_state("paused")
    await asyncio.sleep(0.02)
    assert rig.sent_likes() == videos(titles[:6])
    assert (await rig.statuses())["Tune 6"] == "moved"
    assert (await rig.get("/migration"))["waiting_for"] is None
    await rig.post("/migration/resume")
    await rig.until_state("finished")
    assert rig.sent_likes() == videos(titles)


async def test_a_pause_and_a_resume_while_youtube_is_answering(rig: AppRig) -> None:
    titles = tunes(12)
    rig.likes(titles)
    await ready(rig)

    async def back_and_forth() -> None:
        for _ in range(3):
            await rig.post("/migration/pause")
            await rig.post("/migration/resume")
            await rig.post("/migration/start")  # is on: changes nothing

    rig.at_next(RATE, back_and_forth, "POST")
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert rig.sent_likes() == videos(titles)


async def test_start_changes_nothing_while_the_move_is_on(rig: AppRig) -> None:
    rig.likes(tunes(110))
    await rig.started()
    await rig.asleep()
    before = rig.migration()
    rig.clock.advance(100)
    assert (await rig.post("/migration/start"))["state"] == "running"
    assert rig.migration().started_at == before.started_at


async def test_a_pause_ends_the_wait_for_tomorrow(rig: AppRig) -> None:
    rig.likes(tunes(110))
    await rig.started()
    await rig.asleep()
    assert (await rig.get("/migration"))["waiting_for"] == "tomorrow"
    assert (await rig.post("/migration/pause"))["waiting_for"] is None
    await until(lambda: rig.app.state.runner.waiting_for is None)  # not at once: it wakes up first
    await rig.post("/migration/resume")
    await rig.asleep()
    move = await rig.get("/migration")
    assert (move["state"], move["waiting_for"]) == ("running", "tomorrow")


async def test_waiting_for_youtube_is_shown(rig: AppRig) -> None:
    rig.likes(tunes(12))
    await ready(rig)
    rig.youtube.limit_searches(after=0)
    seen: set[str | None] = set()
    rig.on_sleep = lambda _seconds: seen.add(rig.app.state.runner.waiting_for)
    await rig.post("/migration/start")
    await rig.asleep()
    assert seen == {None, "youtube", "tomorrow"}


# ---- restarts


async def test_restart_in_the_test(rig: AppRig) -> None:
    titles = tunes(12)
    rig.likes(titles)
    rig.playlist("Mix", titles)
    await rig.ready_to_choose()
    await rig.post("/migration/test")
    await until(lambda: len(rig.sent_likes()) == 3)
    await rig.restart()
    await rig.until_state("test_check")
    assert rig.youtube.like_order == videos(titles[:5])
    assert rig.on_youtube("Mix") == videos(titles[:5])


async def test_restart_while_paused(rig: AppRig) -> None:
    titles = tunes(12)
    rig.likes(titles)
    await rig.started()
    await until(lambda: len(rig.sent_likes()) == 8)
    await rig.post("/migration/pause")
    await rig.restart()
    sent = len(rig.sent_likes())
    await asyncio.sleep(0.02)
    assert await rig.state() == "paused"
    assert len(rig.sent_likes()) == sent
    await rig.post("/migration/resume")
    await rig.until_state("finished")
    assert rig.youtube.like_order == videos(titles)


async def test_restart_in_a_paused_test(rig: AppRig) -> None:
    titles = tunes(12)
    rig.likes(titles)
    await rig.ready_to_choose()
    await rig.post("/migration/test")
    await until(lambda: len(rig.sent_likes()) == 2)
    await rig.post("/migration/pause")
    await rig.restart()
    assert (await rig.post("/migration/resume"))["state"] == "testing"
    await rig.until_state("test_check")
    assert rig.youtube.like_order == videos(titles[:5])


async def test_restart_in_the_final_check(rig: AppRig) -> None:
    titles = tunes(8)
    rig.likes(titles)
    rig.playlist("Mix", titles)
    await ready(rig)
    entered = asyncio.Event()

    async def stay() -> None:
        entered.set()
        await asyncio.Event().wait()

    await rig.post("/migration/start")
    await until(lambda: len(rig.on_youtube("Mix")) == 8)
    rig.at_next(VIDEOS, stay)
    async with asyncio.timeout(5):
        await entered.wait()
    assert await rig.state() == "checking"
    await rig.restart()
    await rig.until_state("finished")
    move = await rig.get("/migration")
    assert (move["report"]["songs_moved"], move["report"]["missing"]) == (8, 0)
    assert rig.youtube.like_order == videos(titles)
    assert rig.on_youtube("Mix") == videos(titles)


# ---- after the end


async def test_start_when_finished_checks_again(rig: AppRig) -> None:
    titles = tunes(8)
    rig.likes(titles)
    await rig.finished()
    started_at = rig.migration().started_at
    searches = rig.calls(SEARCH)
    rig.youtube.likes.discard(video_id("Tune 3"))  # the user took it back, or YouTube lost it
    again = await rig.post("/migration/start")
    assert (again["state"], again["report"], again["finished_at"]) == ("checking", None, None)
    await rig.until_state("finished")
    assert (await rig.get("/migration"))["report"]["missing"] == 1
    (failed,) = await rig.get("/failures")
    assert (failed["title"], failed["reasons"][0]["kind"]) == ("Tune 3", "not_found_at_check")
    assert rig.migration().started_at == started_at

    await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("finished")
    assert set(videos(titles)) == rig.youtube.likes
    assert (await rig.get("/migration"))["report"]["missing"] == 0
    assert rig.calls(SEARCH) == searches


async def test_each_check_of_a_finished_move_counts_its_own_news(rig: AppRig) -> None:
    def news(move: dict[str, Any]) -> tuple[int, int]:
        return move["report"]["new_from_spotify"], move["report"]["new_by_hand"]

    rig.likes(tunes(6))
    await rig.finished()
    assert news(await rig.get("/migration")) == (0, 0)
    rig.likes(["Unknown"], videos=False)
    rig.unsure_video("Unknown")
    rig.spotify.add_album("al1", "Example Album", ARTIST)
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert news(await rig.get("/migration")) == (1, 1)

    # The user chooses its video, so the move goes on, and another check follows.
    (unsure,) = await rig.get("/review")
    choice = {"video_id": unsure["candidates"][0]["video_id"]}
    await rig.post(f"/review/{unsure['track_id']}", choice)
    await rig.until_state("finished")
    assert news(await rig.get("/migration")) == (0, 0)

    rig.likes(["Tune 7"])
    rig.youtube.likes.discard(video_id("Tune 3"))
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert news(await rig.get("/migration")) == (1, 0)
    await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("finished")
    assert news(await rig.get("/migration")) == (0, 0)


async def test_the_library_tells_which_lists_stay_behind(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Old", tunes(2))
    await rig.ready_to_choose()
    await rig.choose("likes")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    rig.playlist("Late", tunes(3))
    await rig.post("/migration/start")
    await rig.until_state("finished")

    async def lists() -> dict[str, tuple[bool, bool, int]]:
        library = await rig.get("/library")
        assert library["chosen"] is True
        return {
            one["name"]: (one["selected"], one["added_later"], one["songs"])
            for one in library["lists"]
        }

    expected = {
        "Liked Songs": (True, False, 6),
        "Old": (False, False, 2),
        "Late": (False, True, 3),  # it is on the by-hand list
    }
    await rig.restart()  # it remembers no answer of YouTube
    asked = rig.calls(PLAYLISTS)
    assert await lists() == expected
    assert rig.calls(PLAYLISTS) == asked  # nobody can choose any more, so YouTube is not asked
    await rig.post("/finish")
    assert await lists() == expected


async def test_nothing_starts_after_the_clean_up(rig: AppRig) -> None:
    rig.likes([*tunes(6), "Unknown"], videos=False)
    rig.videos(*tunes(6))
    rig.spotify.add_followed_artist("ar1", "The Example Band")
    await rig.finished()
    track = rig.track_id("Unknown")
    await rig.post("/finish")
    google = {"client_id": "x.apps.example", "client_secret": "y"}
    everything: list[tuple[str, Any]] = [
        ("/connect/spotify", {"client_id": "x"}),
        ("/connect/youtube", google),
        ("/library/read", None),
        ("/plan", {"lists": [], "first": []}),
        ("/migration/test", None),
        ("/migration/test/answer", {"appeared": True}),
        ("/migration/start", None),
        ("/migration/pause", None),
        ("/migration/resume", None),
        (f"/review/{track}", {"skip": True}),
        (f"/review/{track}", {"video_id": "x"}),
        (f"/review/{track}", {"link": "https://youtu.be/abcdefghijk"}),
        ("/failures/retry", {"track_ids": []}),
        ("/failures/retry", {"track_ids": [track]}),
    ]
    for _ in range(2):
        for path, body in everything:
            assert await rig.refusal(path, body) == OVER, path
        move = await rig.get("/migration")
        assert (move["state"], move["cleaned_up"], move["account_name"]) == ("finished", True, None)
        assert (move["report"]["songs_moved"], move["report"]["access_revoked"]) == (6, True)
        shelf = await rig.get("/migration/shelf")
        assert (shelf["moved"], shelf["total"], shelf["boards"]) == (6, 7, [])
        by_hand = await rig.get("/by-hand")
        assert {(one["kind"], one["name"]) for one in by_hand} == {
            ("artist", "The Example Band"),
            ("song", "Unknown"),
        }
        assert (await rig.client.get("/api/library/export?format=json")).status_code == 200
        assert await rig.get("/connections") == NOTHING_CONNECTED
        assert await rig.get("/review") == []
        assert await rig.get("/failures") == []
        assert (await rig.get("/library"))["lists"][0]["same_name"] is None
        await rig.restart()
    # Asking for it again tells the same again.
    assert await rig.post("/finish") == {"google_access_revoked": True, "restart_needed": False}
