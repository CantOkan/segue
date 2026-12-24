"""Signing in with another account while choosing: nothing of the first one may count for it."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from app_rig import SEARCH, AppRig, open_app, tunes, video_id
from conftest import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakePlaylist, FakeYouTube
from sqlalchemy.orm import Session

from segue.config import Settings
from segue.models import Connection

pytestmark = pytest.mark.anyio

NOT_READ = "Read your Spotify library first."
OTHER_SPOTIFY = {"id": "listener-2", "display_name": "Second Listener"}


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


def held(rig: AppRig) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """The likes and the playlists of the YouTube account that the browser is signed in to."""
    playlists = [
        (one.title, [item.video_id for item in one.items]) for one in rig.youtube.playlists.values()
    ]
    return list(rig.youtube.like_order), playlists


def use_second_channel(rig: AppRig) -> dict[str, FakePlaylist]:
    """In the browser. Segue learns of it when the user signs in. Returns the first one's
    playlists."""
    first = rig.youtube.playlists
    rig.youtube.channel = {"id": "UC-second", "title": "Second Channel"}
    rig.youtube.likes, rig.youtube.like_order, rig.youtube.playlists = set(), [], {}
    return first


async def run_the_test(rig: AppRig) -> None:
    await rig.post("/migration/test")
    await rig.until_state("test_check")


async def say_no_after_the_test(rig: AppRig) -> None:
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})


async def to_the_end(rig: AppRig) -> dict[str, Any]:
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    return (await rig.get("/migration"))["report"]  # type: ignore[no-any-return]


# ---- YouTube


async def test_the_test_finds_the_wrong_account(rig: AppRig) -> None:
    titles = tunes(8)
    rig.likes(titles)
    rig.playlist("Mix", [*titles, "Tune 2"])
    rig.playlist("Old", titles[:7])
    old = rig.youtube.add_playlist("Old", video_ids=(video_id("Tune 1"),))
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix", "Old", first=["Old"], Old="append")
    await say_no_after_the_test(rig)
    assert len(rig.youtube.likes) == 5
    assert len(old.items) == 5
    searches = rig.calls(SEARCH)
    rig.change_migration(test_passed=True, test_goal=5)  # whatever a test left behind

    first = use_second_channel(rig)
    before = {id: list(one.items) for id, one in first.items()}
    await rig.connect("youtube")
    move = await rig.get("/migration")
    assert (move["account_name"], move["state"], move["test_passed"]) == (
        "Second Channel",
        "choosing",
        False,
    )
    assert rig.migration().test_goal is None
    lists = (await rig.get("/library"))["lists"]
    assert [(one["name"], one["mode"], one["same_name"]) for one in lists] == [
        ("Liked Songs", "new", False),
        ("Mix", "new", False),
        ("Old", "new", False),
    ]
    assert set((await rig.statuses()).values()) == {"waiting"}
    assert {(w.state, w.attempts, w.video_id, w.done_on) for w in rig.writes()} == {
        ("waiting", 0, None, None)
    }
    plan = await rig.choose("likes", "Mix", "Old", first=["Old"])
    assert (plan["songs"], plan["likes"], plan["new_playlists"]) == (8, 8, 2)

    await run_the_test(rig)
    assert held(rig) == (
        videos(titles[:5]),
        [("Mix", videos([*titles[:5], "Tune 2"])), ("Old", videos(titles[:5]))],
    )
    assert rig.calls(SEARCH) == searches  # what was found stays found
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    report = (await rig.get("/migration"))["report"]
    assert (report["songs_moved"], report["songs_total"], report["missing"]) == (8, 8, 0)
    assert held(rig) == (
        videos(titles),
        [("Mix", videos([*titles, "Tune 2"])), ("Old", videos(titles[:7]))],
    )
    assert {id: list(one.items) for id, one in first.items()} == before


async def test_failed_and_lost_writes_start_from_nothing(rig: AppRig) -> None:
    """A like that failed, an entry whose answer was lost and a song that went to review."""
    titles = [*tunes(4), "Unsure", "Tune 5", "Tune 6"]
    rig.likes(titles, videos=False)
    rig.playlist("Mix", titles, videos=False)
    rig.videos(*[title for title in titles if title != "Unsure"])
    rig.unsure_video("Unsure")
    await rig.ready_to_choose()
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    rig.youtube.fail_next_call("playlistItems.insert", 400, "somethingNew")
    await say_no_after_the_test(rig)
    assert len(await rig.get("/failures")) == 1
    use_second_channel(rig)
    await rig.connect("youtube")
    assert await rig.get("/failures") == []
    statuses = await rig.statuses()
    assert (statuses.pop("Unsure"), set(statuses.values())) == ("review", {"waiting"})
    assert rig.handled_on("Unsure") is not None
    assert rig.handled_on("Tune 1") is None
    report = await to_the_end(rig)
    assert (report["songs_moved"], report["songs_total"]) == (6, 7)
    assert held(rig) == (videos(tunes(6)), [("Mix", videos(tunes(6)))])


async def test_a_creation_without_an_answer_is_not_looked_for_in_the_other_account(
    rig: AppRig,
) -> None:
    rig.playlist("Mix", tunes(6))
    await rig.ready_to_choose()
    rig.youtube.lose_next_answer()
    rig.youtube.fail_next_call("playlists.list", 500, "backendError", times=10_000)
    await say_no_after_the_test(rig)
    rig.youtube._queued.clear()
    code = rig.source_list("Mix").ref_code
    use_second_channel(rig)
    await rig.connect("youtube")
    assert rig.source_list("Mix").ref_code != code
    await to_the_end(rig)
    assert held(rig) == ([], [("Mix", videos(tunes(6)))])


async def test_a_playlist_of_the_second_account_can_be_used(rig: AppRig) -> None:
    rig.playlist("Mix", tunes(6))
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    use_second_channel(rig)
    rig.youtube.add_playlist("Mix", video_ids=(video_id("Tune 3"),))
    await rig.connect("youtube")
    assert [one["same_name"] for one in (await rig.get("/library"))["lists"]] == [False, True]
    await rig.choose("Mix", Mix="append")
    await to_the_end(rig)
    ((name, items),) = held(rig)[1]
    assert (name, sorted(items)) == ("Mix", sorted(videos(tunes(6))))


async def test_back_to_the_first_account(rig: AppRig) -> None:
    """What the first test sent is there. It is found and not sent again."""
    titles = tunes(7)
    rig.likes(titles)
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    likes = set(rig.youtube.likes)
    playlists = use_second_channel(rig)
    await rig.connect("youtube")
    rig.youtube.channel = {"id": "UC-test-channel", "title": "Test Channel"}
    rig.youtube.likes, rig.youtube.playlists = likes, playlists
    rig.youtube.add_playlist("New here")
    await rig.connect("youtube")
    await to_the_end(rig)
    assert len(rig.sent_likes()) == len(set(rig.sent_likes())) == 7


async def test_existing_playlists_are_read_again(rig: AppRig) -> None:
    rig.playlist("Mix", tunes(2))
    await rig.ready_to_choose()
    first = rig.youtube.playlists
    use_second_channel(rig)
    await rig.connect("youtube")
    rig.youtube.channel = {"id": "UC-test-channel", "title": "Test Channel"}
    rig.youtube.playlists = first
    rig.youtube.add_playlist("Mix")
    await rig.connect("youtube")  # nobody asked for the playlists of the second one
    assert [one["same_name"] for one in (await rig.get("/library"))["lists"]] == [False, True]


async def test_the_same_account_again_changes_nothing(rig: AppRig) -> None:
    titles = tunes(7)
    rig.likes(titles)
    rig.playlist("Mix", titles)
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    before = [(w.id, w.state, w.attempts, w.video_id) for w in rig.writes()]
    await rig.connect("youtube")
    assert [(w.id, w.state, w.attempts, w.video_id) for w in rig.writes()] == before
    await to_the_end(rig)
    assert held(rig) == (videos(titles), [("Mix", videos(titles))])


async def test_the_new_account_and_the_new_plan_are_saved_together(
    rig: AppRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.likes(tunes(7))
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    before = [(w.id, w.state, w.attempts, w.video_id) for w in rig.writes()]
    use_second_channel(rig)

    def full(_session: Session) -> int:
        raise OSError("no space left on the disk")

    monkeypatch.setattr("segue.move.new_account.sync_writes", full)
    assert await _come_back(rig, "youtube") == "/setup?problem=failed"
    assert (await rig.get("/migration"))["account_name"] == "Test Channel"
    assert [(w.id, w.state, w.attempts, w.video_id) for w in rig.writes()] == before


async def _come_back(rig: AppRig, service: str) -> str:
    """Sign in like a browser, and tell where Segue sends it in the end."""
    body = {"client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET}
    address = (await rig.post(f"/connect/{service}", body))["open"]
    there = await rig.internet.handle_async_request(httpx.Request("GET", address))
    return (await rig.client.get(there.headers["location"])).headers["location"]


async def test_no_other_account_after_the_test(rig: AppRig) -> None:
    rig.likes(tunes(6))
    await rig.finished()
    use_second_channel(rig)
    for state in ("test_check", "ready", "paused", "finished"):
        rig.change_migration(state=state)
        assert await _come_back(rig, "youtube") == "/setup?problem=other_account"
    assert (await rig.get("/migration"))["account_name"] == "Test Channel"


# ---- Spotify


async def _use_second_listener(rig: AppRig) -> None:
    rig.spotify.account = OTHER_SPOTIFY
    rig.spotify.likes, rig.spotify.playlists, rig.spotify.followed_artists = [], [], []
    await rig.connect("spotify")


async def test_the_library_of_another_spotify_account_is_not_moved(rig: AppRig) -> None:
    rig.likes([*tunes(3), "Shared"])
    rig.playlist("Mix", tunes(6))
    rig.spotify.add_followed_artist("ar1", "The Example Band")
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix", first=["Mix"])
    await _use_second_listener(rig)
    library = await rig.get("/library")
    assert (library["lists"], library["problem"]) == ([], None)
    assert (library["first"], library["chosen"]) == ([], False)
    assert await rig.refusal("/plan", {"lists": [], "first": []}) == NOT_READ
    assert await rig.refusal("/migration/test") == NOT_READ
    assert rig.youtube.playlists == {} and rig.sent_likes() == []

    rig.likes(["Other 1", "Shared", "Other 2"])
    rig.playlist("Road trip", ["Other 3"])
    lists = (await rig.read_library())["lists"]
    assert [(one["name"], one["songs"]) for one in lists] == [("Liked Songs", 3), ("Road trip", 1)]
    assert await rig.get("/by-hand") == []
    plan = await rig.choose("likes", "Road trip")
    assert (plan["songs"], plan["likes"], plan["new_playlists"]) == (4, 3, 1)
    await to_the_end(rig)
    others = videos(["Other 1", "Shared", "Other 2"])
    assert held(rig) == (others, [("Road trip", [video_id("Other 3")])])


async def test_back_to_the_first_spotify_account(rig: AppRig) -> None:
    """The library that was read is still there, with everything the user chose."""
    rig.likes(tunes(3))
    rig.playlist("Mix", tunes(6))
    await rig.ready_to_choose()
    await rig.choose("Mix")
    before = await rig.get("/library")
    first = rig.spotify.account
    await _use_second_listener(rig)
    rig.spotify.account = first
    await rig.connect("spotify")
    assert await rig.get("/library") == before
    await rig.post("/migration/test")


async def test_a_failed_read_of_the_new_account_keeps_the_old_library(rig: AppRig) -> None:
    rig.likes(tunes(3))
    await rig.ready_to_choose()
    first = rig.spotify.account
    await _use_second_listener(rig)
    rig.spotify.fail_next(400, path="/v1/me/tracks")
    await rig.post("/library/read", status=202)
    while (library := await rig.get("/library"))["reading"] is not None:
        await rig.sleep(0)
    assert library["problem"] and library["lists"] == []
    assert await rig.refusal("/migration/test") == NOT_READ
    rig.spotify.account = first
    await rig.connect("spotify")
    assert (await rig.get("/library"))["lists"][0]["songs"] == 3


async def test_another_spotify_account_during_a_read(rig: AppRig) -> None:
    """The read got songs of both, so nothing of it is saved."""
    rig.likes(tunes(120), videos=False)
    await rig.connect("spotify")
    await rig.connect("youtube")
    before = rig.migration()

    async def sign_in() -> None:
        rig.spotify.account = OTHER_SPOTIFY
        await rig.connect("spotify")

    rig.at_next("/v1/me/tracks", sign_in)
    await rig.post("/library/read", status=202)
    while (library := await rig.get("/library"))["reading"] is not None:
        await rig.sleep(0)
    assert library["lists"] == []
    assert library["problem"] == (
        "Another Spotify account signed in while the library was being read, so nothing was "
        "saved. Read it again."
    )
    assert rig.migration().state == before.state
    assert (await rig.read_library())["lists"][0]["songs"] == 120


async def test_a_library_that_was_never_read(rig: AppRig) -> None:
    await rig.connect("spotify")
    await rig.connect("youtube")
    assert await rig.refusal("/plan", {"lists": [], "first": []}) == NOT_READ
    assert await rig.refusal("/migration/test") == NOT_READ


async def test_a_lost_spotify_sign_in_keeps_the_library(rig: AppRig) -> None:
    rig.likes(tunes(3))
    await rig.ready_to_choose()
    with rig.sessions.begin() as session:
        session.get_one(Connection, "spotify").status = "expired"
    assert (await rig.get("/library"))["lists"][0]["songs"] == 3
    assert (await rig.choose("likes"))["songs"] == 3
