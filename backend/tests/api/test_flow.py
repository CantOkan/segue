"""A whole move over HTTP, and the states it goes through."""

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import ANY

import httpx
import pytest
from app_rig import (
    ARTIST,
    PLAYLISTS,
    RATE,
    SEARCH,
    AppRig,
    open_app,
    tunes,
    until,
    video_id,
)
from conftest import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    SPOTIFY_CLIENT_ID,
    StepClock,
)
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings

pytestmark = pytest.mark.anyio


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


def counts(shelf: dict[str, Any]) -> list[tuple[str, int]]:
    return [(board["kind"], len(board["songs"])) for board in shelf["boards"]]


async def test_full_move_over_three_days(rig: AppRig) -> None:
    titles = tunes(250)
    rig.likes(titles)
    rig.playlist("Road trip", ["Tune 3", "Tune 250", "Far away", "Tune 3"])
    rig.playlist("Gym", ["Tune 2", "Tune 200", "Tune 1"])
    rig.spotify.add_playlist("daily", "Daily Mix", owner_id="spotify")
    rig.youtube.add_playlist("Something else")
    gym = rig.youtube.add_playlist("gym ", video_ids=(video_id("Tune 1"), video_id("Tune 9")))

    await rig.connect("spotify")
    await rig.connect("youtube")
    connected = {"status": "connected", "has_keys": True}
    assert await rig.get("/connections") == [
        {"service": "spotify", "account_name": "Test Listener", **connected},
        {"service": "youtube", "account_name": "Test Channel", **connected},
    ]
    library = await rig.read_library()
    assert [(one["name"], one["songs"], one["same_name"]) for one in library["lists"]] == [
        ("Liked Songs", 250, False),
        ("Road trip", 4, False),
        ("Gym", 3, True),
        ("Daily Mix", 0, False),
    ]

    plan = await rig.choose("likes", "Road trip", "Gym", Gym="append")
    assert plan == {
        "days": 3,
        "finishes_at": "2026-12-25T08:05:00Z",
        "limited_by": "searches",
        "songs": 251,
        "likes": 250,
        "new_playlists": 1,
        "existing_playlists": 1,
        "test_songs": 0,
        "version": ANY,
    }
    assert await rig.state() == "choosing"

    assert (await rig.post("/migration/test"))["state"] == "testing"
    await rig.until_state("test_check")
    assert rig.youtube.like_order == videos(titles[:5])
    answer = await rig.post("/migration/test/answer", {"appeared": True})
    assert (answer["state"], answer["test_passed"]) == ("ready", True)
    assert (await rig.post("/migration/start"))["state"] == "running"

    await rig.asleep()  # 100 searches are used up
    move = await rig.get("/migration")
    assert move["waiting_for"] == "tomorrow"
    assert move["latest"]["moving"] is None
    assert move["latest"]["moved"]["title"] == titles[99]
    assert counts(await rig.get("/migration/shelf")) == [
        ("today", 100),
        ("planned", 84),
        ("planned", 67),
    ]
    rig.next_day()
    await until(lambda: len(rig.youtube.like_order) == 200)
    await rig.asleep()
    shelf = await rig.get("/migration/shelf")
    assert counts(shelf) == [("past", 100), ("today", 100), ("planned", 51)]
    assert (shelf["moved"], shelf["total"]) == (200, 251)
    assert shelf["finishes_at"] == "2026-12-25T08:05:00Z"
    rig.next_day()
    await rig.until_state("finished")

    # What YouTube really holds: every like once and in order, every playlist complete.
    assert rig.youtube.like_order == rig.sent_likes() == videos(titles)
    assert rig.on_youtube("Road trip") == videos(["Tune 3", "Tune 250", "Far away", "Tune 3"])
    assert rig.on_youtube("gym ") == videos(["Tune 1", "Tune 9", "Tune 2", "Tune 200"])
    assert gym.id in rig.youtube.playlists
    assert len(rig.youtube.playlists) == 3
    assert rig.calls(SEARCH) == 251

    move = await rig.get("/migration")
    assert move == {
        "state": "finished",
        "pause_reason": None,
        "waiting_for": None,
        "latest": {"moving": None, "moved": {"title": "Far away", "artist": ARTIST, "at": ANY}},
        "account_name": "Test Channel",
        "test_passed": True,
        "cleaned_up": False,
        "restart_needed": False,
        "report": {
            "songs_moved": 251,
            "songs_total": 251,
            "new_from_spotify": 0,
            "spotify_checked": True,
            "youtube_checked": True,
            "missing": 0,
            "repeats_refused": 0,
            "access_revoked": None,
            "songs_skipped": 0,
            "new_by_hand": 0,
            "read_in_part": [],
            "spotify_read_at": rig.clock().isoformat().replace("+00:00", "Z"),
            "spotify_not_read_at": None,
            "lists_checked_by_user": 0,
        },
        "finished_at": rig.clock().isoformat().replace("+00:00", "Z"),
    }
    shelf = await rig.get("/migration/shelf")
    assert counts(shelf) == [("past", 100), ("past", 100), ("today", 51)]
    assert (shelf["moved"], shelf["total"], shelf["finishes_at"]) == (251, 251, None)

    assert await rig.post("/finish") == {"google_access_revoked": True, "restart_needed": False}
    assert rig.youtube.refresh_tokens == {}
    assert (await rig.get("/migration"))["latest"] == {"moving": None, "moved": None}


async def test_start_needs_a_yes_after_the_test(rig: AppRig) -> None:
    rig.likes(tunes(12))
    await rig.ready_to_choose()
    await rig.refusal("/migration/start")
    await rig.post("/migration/test")
    await rig.refusal("/migration/start")
    await rig.until_state("test_check")
    await rig.refusal("/migration/start")
    assert len(rig.sent_likes()) == 5

    answer = await rig.post("/migration/test/answer", {"appeared": False})
    assert (answer["state"], answer["test_passed"]) == ("choosing", False)
    await rig.refusal("/migration/start")
    await rig.refusal("/migration/test/answer", {"appeared": True})

    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert rig.sent_likes() == videos(tunes(10))
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert rig.sent_likes() == videos(tunes(12))
    assert rig.migration().started_at is not None


async def test_test_moves_five_songs_even_if_some_need_review(rig: AppRig) -> None:
    titles = tunes(20)
    rig.likes(titles, videos=False)
    rig.videos(*titles[7:])  # the first seven are not on YouTube
    await rig.tested()
    assert rig.sent_likes() == videos(titles[7:12])
    assert len(await rig.get("/review")) == 7


async def test_the_test_looks_at_fifteen_songs_at_most(rig: AppRig) -> None:
    titles = tunes(20)
    rig.likes(titles, videos=False)
    rig.videos(*titles[13:])
    await rig.tested()
    assert rig.sent_likes() == videos(titles[13:15])
    assert len(await rig.get("/review")) == 13


async def test_test_with_playlists_only_creates_first_playlist(rig: AppRig) -> None:
    rig.likes(["Liked"])
    rig.playlist("First", tunes(8))
    rig.playlist("Second", tunes(8)[::-1])
    await rig.ready_to_choose()
    await rig.choose("First", "Second")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert rig.on_youtube("First") == videos(tunes(5))
    assert rig.sent_likes() == []
    await rig.post("/migration/test/answer", {"appeared": True})
    plan = await rig.choose("First", "Second")
    assert (plan["songs"], plan["likes"]) == (3, 0)


async def test_double_start_runs_one_worker(rig: AppRig) -> None:
    titles = tunes(30)
    rig.likes(titles)
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    asked = []
    overlap: list[int] = []
    handle = rig.internet.handle_async_request

    async def watched(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        overlap.append(len(asked))
        try:
            return await handle(request)
        finally:
            asked.remove(request)

    rig.internet.handle_async_request = watched  # type: ignore[method-assign]
    answers = await rig.at_once(*[("/migration/start", None)] * 10)
    assert {(status, move["state"]) for status, move in answers} == {(200, "running")}
    await rig.until_state("finished")
    assert rig.sent_likes() == videos(titles)
    assert max(overlap) == 1  # never two requests to YouTube at a time


async def test_plan_cannot_change_while_running(rig: AppRig) -> None:
    rig.likes(tunes(120))
    rig.playlist("Mix", tunes(3))
    await rig.started()
    await rig.asleep()
    body = {"lists": [{"id": rig.list_id("Mix"), "mode": "new"}], "first": [], "country": "TR"}
    for state in ("running", "paused"):
        assert await rig.state() == state
        await rig.refusal("/plan", body)
        if state == "running":
            await rig.post("/migration/pause")
    assert rig.source_list("likes").selected
    assert rig.migration().country is None


async def test_shelf_keeps_past_boards(rig: AppRig) -> None:
    titles = tunes(230)
    rig.likes(titles, videos=False)
    rig.videos(*[title for title in titles if title != "Tune 7"])
    rig.unsure_video("Tune 7")
    await rig.started()
    await rig.asleep()
    rig.next_day()
    await until(lambda: len(rig.sent_likes()) > 150)
    await rig.asleep()
    rig.next_day()  # the third day
    await rig.until_state("finished")
    first_day = [one["title"] for one in (await rig.get("/migration/shelf"))["boards"][0]["songs"]]
    assert "Tune 7" in first_day
    assert (await rig.statuses())["Tune 7"] == "review"

    await rig.post(f"/review/{rig.track_id('Tune 7')}", {"video_id": video_id("Tune 7")})
    await rig.until_state("finished")
    boards = (await rig.get("/migration/shelf"))["boards"]
    assert [board["kind"] for board in boards] == ["past", "past", "today"]
    assert boards[0]["starts_at"] == "2026-12-23T08:05:00Z"
    song = next(one for one in boards[0]["songs"] if one["title"] == "Tune 7")
    assert song == {
        "id": rig.track_id("Tune 7"),
        "title": "Tune 7",
        "artist": ARTIST,
        "duration_s": 210,
        "status": "moved",
        "reason": None,
    }
    assert [one["title"] for one in boards[0]["songs"]] == first_day
    assert rig.sent_likes()[-1] == video_id("Tune 7")


async def test_restart_continues_a_running_move(rig: AppRig) -> None:
    titles = tunes(130)
    rig.likes(titles)
    rig.playlist("Mix", titles[:40])
    await rig.started()
    await until(lambda: len(rig.sent_likes()) == 20)
    await rig.restart()  # in the middle of a song
    assert await rig.state() == "running"
    await rig.asleep()
    await rig.restart()  # while it waits for the next day
    await rig.asleep()
    assert (await rig.get("/migration"))["waiting_for"] == "tomorrow"
    rig.next_day()
    await rig.until_state("finished")
    assert rig.youtube.like_order == videos(titles)
    assert rig.on_youtube("Mix") == videos(titles[:40])
    assert rig.calls(PLAYLISTS, "POST") == 1


async def test_responses_contain_no_credentials(rig: AppRig) -> None:
    titles = tunes(20)
    rig.likes(titles, videos=False)
    rig.playlist("Mix", titles[:4], videos=False)
    rig.videos(*titles[1:])
    rig.unsure_video("Tune 1")
    rig.youtube.expires_in = rig.spotify.expires_in = 61  # so that tokens are renewed meanwhile
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await rig.finished()
    await rig.get("/connections")
    await rig.get("/limits")
    await rig.get("/library")
    await rig.client.get("/api/library/export?format=json")
    await rig.client.get("/api/library/export?format=csv")
    await rig.get("/migration/shelf")
    await rig.get("/review")
    await rig.get("/failures")
    await rig.get("/by-hand")
    await rig.post(f"/review/{rig.track_id('Tune 1')}", {"link": video_id("Tune 1")})
    await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("finished")
    await rig.post("/connect/youtube", {"client_id": GOOGLE_CLIENT_ID, "client_secret": ""}, 422)
    await rig.post("/finish")

    everything = "\n".join(rig.answers)
    # The sign-in address is opened by the browser, so it has to name the client.
    without_sign_in = "\n".join(a for a in rig.answers if '"open"' not in a)
    issued = [*rig.youtube.issued, *rig.spotify.issued]
    assert len(issued) > 6
    assert [one for one in issued if one in everything] == []
    assert GOOGLE_CLIENT_SECRET not in everything
    assert GOOGLE_CLIENT_ID not in without_sign_in
    assert SPOTIFY_CLIENT_ID not in without_sign_in
    assert len(rig.answers) > 20
    assert rig.calls(RATE, "POST") >= 20
