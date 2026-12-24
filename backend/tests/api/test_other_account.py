"""Signing in with another account while choosing: nothing of the first one may count for it."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
from app_rig import SEARCH, AppRig, open_app, tunes, video_id
from conftest import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakePlaylist, FakeYouTube
from sqlalchemy import select
from sqlalchemy.orm import Session

from segue.config import Settings
from segue.models import Connection, LeftCopy, SourceList, Track

pytestmark = pytest.mark.anyio

NOT_READ = "Read your Spotify library first."
SIGNED_IN_MEANWHILE = (
    "You signed in to Spotify again while the library was being read, so nothing was saved. "
    "Read it once more."
)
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


async def test_a_list_that_left_its_playlist_in_the_first_channel(rig: AppRig) -> None:
    rig.playlist("Mix", tunes(6))
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    await rig.choose("Mix", Mix="append")
    with rig.sessions() as session:
        assert len(session.scalars(select(LeftCopy)).all()) == 5
    use_second_channel(rig)
    await rig.connect("youtube")
    with rig.sessions() as session:
        assert session.scalars(select(LeftCopy)).all() == []
    await to_the_end(rig)
    assert held(rig) == ([], [("Mix", videos(tunes(6)))])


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


async def _use_second_listener(rig: AppRig) -> Callable[[], Awaitable[None]]:
    """Sign in with another account, which has nothing yet. Returns the way back."""
    spotify = rig.spotify
    first = spotify.account, spotify.likes, spotify.playlists, spotify.followed_artists

    async def back() -> None:
        spotify.account, spotify.likes, spotify.playlists, spotify.followed_artists = first
        await rig.connect("spotify")

    spotify.account = OTHER_SPOTIFY
    spotify.likes, spotify.playlists, spotify.followed_artists = [], [], []
    await rig.connect("spotify")
    return back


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
    assert library["problem"] == SIGNED_IN_MEANWHILE
    assert rig.migration().state == before.state
    assert (await rig.read_library())["lists"][0]["songs"] == 120


async def test_two_other_sign_ins_during_a_read(rig: AppRig) -> None:
    """At the end it is the first account again, but some pages came from the second one."""
    rig.likes(tunes(120), videos=False)
    await rig.connect("spotify")

    async def there_and_back() -> None:
        first = rig.spotify.account
        rig.spotify.account = OTHER_SPOTIFY
        await rig.connect("spotify")
        rig.spotify.account = first
        await rig.connect("spotify")

    rig.at_next("/v1/me/tracks", there_and_back)
    await rig.post("/library/read", status=202)
    while (library := await rig.get("/library"))["reading"] is not None:
        await rig.sleep(0)
    assert library["lists"] == []
    assert library["problem"] == SIGNED_IN_MEANWHILE
    assert (await rig.read_library())["lists"][0]["songs"] == 120


async def names_of_the_lists(rig: AppRig) -> list[str]:
    exported = await rig.get("/library/export", format="json")
    lists = [one["name"] for one in exported["lists"]]
    assert [one["name"] for one in (await rig.get("/library"))["lists"]] == lists
    csv = (await rig.client.get("/api/library/export", params={"format": "csv"})).text
    assert {row.split(",")[0] for row in csv.splitlines()[1:]} <= set(lists)
    return lists


def saved(rig: AppRig) -> tuple[set[str], set[str]]:
    """The names of all lists and songs in the database, also those that nobody can see."""
    with rig.sessions() as session:
        return set(session.scalars(select(SourceList.name))), set(
            session.scalars(select(Track.title))
        )


async def test_the_first_listener_again_after_a_test(rig: AppRig) -> None:
    """The move made a playlist for the first one. It is still the one for that list."""
    titles = [*tunes(7), "Tune 1"]
    rig.likes(["Tune 1"])
    rig.playlist("Mix", titles)
    rig.playlist("Quiet", ["Quiet 1"])
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix")
    await say_no_after_the_test(rig)
    list_id = rig.list_id("Mix")
    searches = rig.calls(SEARCH)
    back = await _use_second_listener(rig)
    rig.likes(["Other 1"])
    await rig.read_library()
    assert await names_of_the_lists(rig) == ["Liked Songs"]
    assert (await rig.get("/migration/shelf"))["total"] == 1
    assert saved(rig) == ({"Mix", "Liked Songs"}, {*tunes(7), "Other 1"})
    lists = [{"id": list_id, "mode": "new"}]
    assert "library" in await rig.refusal("/plan", {"lists": lists, "first": []}, 422)

    await back()
    assert (await rig.get("/library"))["lists"] == []
    await rig.read_library()
    assert sorted(await names_of_the_lists(rig)) == ["Liked Songs", "Mix", "Quiet"]
    library = await rig.get("/library")
    assert [one["selected"] for one in library["lists"]] == [True] * 3
    assert {one["name"]: one["songs"] for one in library["lists"]}["Mix"] == 8
    assert {one["same_name"] for one in library["lists"]} == {False}
    await rig.choose("likes", "Mix")
    await to_the_end(rig)
    assert held(rig) == (videos(["Tune 1"]), [("Mix", videos(titles))])
    assert rig.calls(SEARCH) == searches + 2  # Tune 6 and Tune 7


async def test_the_first_listener_again_after_a_lost_creation(rig: AppRig) -> None:
    rig.playlist("Mix", tunes(7))
    await rig.ready_to_choose()
    rig.youtube.lose_next_answer()
    rig.youtube.fail_next_call("playlists.list", 500, "backendError", times=10_000)
    await say_no_after_the_test(rig)
    rig.youtube._queued.clear()
    assert held(rig) == ([], [("Mix", [])])
    back = await _use_second_listener(rig)
    await rig.read_library()
    await back()
    await rig.read_library()
    await rig.choose("Mix")
    await rig.post("/failures/retry", {"track_ids": []})
    await to_the_end(rig)
    assert held(rig) == ([], [("Mix", videos(tunes(7)))])


async def test_a_playlist_made_for_the_first_listener_is_not_offered(rig: AppRig) -> None:
    """The second one has lists with the same names, and there is a playlist of the user's own for
    one of them."""
    rig.playlist("Mix", tunes(6))
    rig.playlist("Road trip", ["Tune 1"])
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    rig.youtube_playlist("Mix").description = "Written by the user"
    rig.youtube.add_playlist("Road trip")  # after Segue read the playlists
    await _use_second_listener(rig)
    rig.spotify.add_playlist("sp-other-mix", "Mix", [rig.a_song("Other 1")])
    rig.spotify.add_playlist("sp-other-trip", "Road trip", [rig.a_song("Other 2")])
    rig.videos("Other 1", "Other 2")
    lists = (await rig.read_library())["lists"]
    assert {one["name"]: one["same_name"] for one in lists} == {
        "Liked Songs": False,
        "Mix": False,
        "Road trip": True,
    }
    append = {"lists": [{"id": rig.list_id("Mix"), "mode": "append"}], "first": []}
    await rig.refusal("/plan", append, 422)
    await rig.choose("Mix", "Road trip", **{"Road trip": "append"})
    await to_the_end(rig)
    assert held(rig)[1] == [
        ("Mix", videos(tunes(5))),
        ("Road trip", [video_id("Tune 1")]),
        ("Road trip", [video_id("Other 2")]),
        ("Mix", [video_id("Other 1")]),
    ]


async def test_a_lost_creation_for_the_first_listener_is_not_offered(rig: AppRig) -> None:
    """Segue does not know the ID of that playlist, only its mark."""
    rig.playlist("Mix", tunes(6))
    await rig.ready_to_choose()
    rig.youtube.lose_next_answer()
    rig.youtube.fail_next_call("playlists.list", 500, "backendError", times=10_000)
    await say_no_after_the_test(rig)
    rig.youtube._queued.clear()
    assert (rig.source_list("Mix").made_id, held(rig)[1]) == (None, [("Mix", [])])
    await _use_second_listener(rig)
    rig.spotify.add_playlist("sp-other-mix", "Mix", [rig.a_song("Other 1")])
    lists = (await rig.read_library())["lists"]
    assert [one["same_name"] for one in lists] == [False, False]


async def test_a_song_that_the_first_listener_skipped(rig: AppRig) -> None:
    """The second one did not decide anything about it yet."""
    rig.unsure_video("Unsure")
    rig.playlist("Mix", ["Unsure", "Tune 1"])
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    await rig.post(f"/review/{rig.track_id('Unsure')}", {"skip": True})
    assert await rig.statuses() == {"Unsure": "skipped", "Tune 1": "moved"}
    await _use_second_listener(rig)
    rig.likes(["Unsure", "Tune 1"])
    await rig.read_library()
    assert await rig.statuses() == {"Unsure": "waiting", "Tune 1": "waiting"}
    assert (rig.handled_on("Unsure"), rig.handled_on("Tune 1")) == (None, None)
    await run_the_test(rig)
    assert await rig.statuses() == {"Unsure": "review", "Tune 1": "moved"}


async def test_a_playlist_that_both_listeners_have(rig: AppRig) -> None:
    rig.playlist("Mix", tunes(6))
    (mix,) = rig.spotify.playlists
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    back = await _use_second_listener(rig)
    rig.spotify.playlists.append(mix)
    library = await rig.read_library()
    assert [(one["movable"], one["selected"]) for one in library["lists"]] == [
        ("made_by_other", False),
        ("yes", True),
    ]
    await back()
    library = await rig.read_library()
    assert {(one["movable"], one["selected"]) for one in library["lists"]} == {("yes", True)}
    await to_the_end(rig)
    assert held(rig) == ([], [("Mix", videos(tunes(6)))])


async def test_what_was_added_to_an_existing_playlist_is_remembered(rig: AppRig) -> None:
    """The list has left that playlist, and nothing was sent since. Only Segue's note tells."""
    rig.likes(["Tune 1"])
    rig.playlist("Mix", tunes(6))
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix", Mix="append")
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await run_the_test(rig)
    rig.video("Another", "other-video")
    link = {"link": "https://youtu.be/other-video"}
    await rig.post(f"/review/{rig.track_id('Tune 1')}", link)
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix")
    back = await _use_second_listener(rig)
    await rig.read_library()
    await back()
    await rig.read_library()
    await rig.choose("likes", "Mix", Mix="append")
    await to_the_end(rig)
    assert held(rig) == (["other-video"], [("Mix", videos(tunes(6)))])


async def test_a_new_playlist_of_the_second_listener_is_moved(rig: AppRig) -> None:
    """The second one chose everything there was. What the first one had does not count."""
    rig.playlist("Mix", tunes(6))
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    await _use_second_listener(rig)
    rig.playlist("Gym", ["Other 1"])
    await rig.read_library()
    await rig.choose("likes", "Gym")
    rig.playlist("Late", ["Other 2"])
    await to_the_end(rig)
    assert held(rig)[1][1:] == [
        ("Gym", [video_id("Other 1")]),
        ("Late", [video_id("Other 2")]),
    ]


async def test_nothing_of_the_first_listener_is_left_in_the_end(rig: AppRig) -> None:
    rig.playlist("Mix", tunes(6))
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    await _use_second_listener(rig)
    rig.likes(["Other 1"])
    await rig.read_library()
    await rig.post("/finish")
    assert saved(rig) == ({"Liked Songs"}, {"Other 1"})


async def test_another_channel_after_another_listener(rig: AppRig) -> None:
    """What was made is in the first channel, so it means nothing to the first listener now."""
    rig.playlist("Mix", tunes(6))
    await rig.ready_to_choose()
    await say_no_after_the_test(rig)
    back = await _use_second_listener(rig)
    await rig.read_library()
    use_second_channel(rig)
    await rig.connect("youtube")
    await back()
    await rig.read_library()
    await rig.choose("Mix")
    await to_the_end(rig)
    assert held(rig) == ([], [("Mix", videos(tunes(6)))])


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
