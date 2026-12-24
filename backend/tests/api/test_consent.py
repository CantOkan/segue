"""A move or its test starts only as it was described: another window may have changed it."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
from app_rig import AppRig, open_app, tunes, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings

pytestmark = pytest.mark.anyio

CHANGED = "What will be moved has changed. Read it again, then decide."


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


async def test_a_second_window_changes_the_choice_before_the_test(rig: AppRig) -> None:
    rig.likes(tunes(8))
    rig.playlist("Mix", ["Other"])
    await rig.ready_to_choose()
    await rig.choose("likes")
    first = await rig.get("/migration/test")
    await rig.choose("Mix")
    before = len(rig.youtube.requests)
    assert await rig.refusal("/migration/test", {"version": first["version"]}) == CHANGED
    assert (await rig.state(), len(rig.youtube.requests)) == ("choosing", before)
    second = await rig.get("/migration/test")
    assert [place["name"] for place in second["places"]] == ["Mix"]
    await rig.post("/migration/test", {"version": second["version"]})
    await rig.until_state("test_check")
    assert (rig.sent_likes(), rig.on_youtube("Mix")) == ([], [video_id("Other")])


async def test_a_second_window_changes_the_choice_before_the_start(rig: AppRig) -> None:
    rig.likes(tunes(8))
    rig.playlist("Mix", ["Other"])
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    first = await rig.choose("likes", "Mix")
    await rig.choose("Mix")
    assert await rig.refusal("/migration/start", {"version": first["version"]}) == CHANGED
    assert (await rig.state(), rig.migration().started_at) == ("ready", None)
    again = await rig.choose("likes", "Mix")
    assert again == first
    await rig.post("/migration/start", {"version": again["version"]})
    await rig.until_state("finished")
    assert rig.youtube.likes == {video_id(title) for title in tunes(8)}


Change = Callable[[AppRig], Awaitable[object]]


async def _more_likes(rig: AppRig) -> None:
    rig.likes(["New"])
    await rig.read_library()


async def _another_account(rig: AppRig) -> None:
    rig.youtube.channel = {"id": "UC-someone-else", "title": "Someone else"}
    await rig.connect("youtube")


@pytest.mark.parametrize(
    "change",
    [
        lambda rig: rig.choose("likes", "Gym", "Mix", Gym="append"),
        lambda rig: rig.choose("likes", "Gym"),
        lambda rig: rig.choose("likes", "Gym", Gym="append", first=["Gym"]),
        lambda rig: rig.post(
            "/plan", {"lists": [{"id": rig.list_id("likes"), "mode": "new"}], "country": "TR"}
        ),
        _more_likes,
        _another_account,
    ],
    ids=["a list", "a mode", "the order", "the country", "a new song", "the account"],
)
async def test_what_counts_as_a_change(rig: AppRig, change: Change) -> None:
    rig.likes(tunes(8))
    rig.playlist("Gym", ["Tune 1"])
    rig.playlist("Mix", ["Tune 2"])
    rig.youtube.add_playlist("Gym")
    await rig.ready_to_choose()
    await rig.choose("likes", "Gym", Gym="append")
    seen = (await rig.get("/migration/test"))["version"]
    await change(rig)
    assert await rig.refusal("/migration/test", {"version": seen}) == CHANGED


async def test_what_does_not(rig: AppRig) -> None:
    """The same choice once more, the same library, another day, or a new start of the app."""
    rig.likes(tunes(8))
    rig.playlist("Mix", ["Tune 2"])
    await rig.ready_to_choose()
    plan = await rig.choose("likes", "Mix")
    await rig.choose("likes", "Mix")
    await rig.read_library()
    await rig.connect("youtube")
    rig.next_day()
    await rig.restart()
    assert (await rig.get("/migration/test"))["version"] == plan["version"]
    await rig.post("/migration/test", {"version": plan["version"]})


@pytest.mark.parametrize("body", [None, {}, {"version": None}])
async def test_a_test_needs_a_version(rig: AppRig, body: Any) -> None:
    rig.likes(tunes(8))
    await rig.ready_to_choose()
    await rig.choose("likes")
    response = await rig.client.post("/api/migration/test", json=body)
    assert response.status_code == 422
    assert await rig.state() == "choosing"


async def test_a_start_needs_a_version_only_before_the_move(rig: AppRig) -> None:
    rig.likes(tunes(8))
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    plan = await rig.choose("likes")

    async def start(body: Any = None) -> tuple[int, Any]:
        response = await rig.client.post("/api/migration/start", json=body)
        return response.status_code, response.json()

    assert await start() == (409, {"detail": CHANGED})
    assert (await start({"version": plan["version"]}))[0] == 200
    for body in ({"version": plan["version"]}, {"version": "another"}, None):  # is on already
        status, move = await start(body)
        assert (status, move["state"] in ("running", "checking")) == (200, True)
    await rig.until_state("finished")
    status, move = await start()  # check again
    assert (status, move["state"]) == (200, "checking")
    await rig.until_state("finished")


@pytest.mark.parametrize(
    ("chosen", "made"),
    [(["likes"], []), (["likes", "Mix"], ["Mix", "Later, too"])],
    ids=["some lists", "every list"],
)
async def test_checking_again_moves_what_is_new_on_spotify(
    rig: AppRig, chosen: list[str], made: list[str]
) -> None:
    """Without a version, although it can add something: what the user has put into the chosen
    lists since and, if every playlist was chosen, new playlists too."""
    rig.likes(tunes(6))
    rig.playlist("Mix", ["Other"])
    await rig.ready_to_choose()
    await rig.choose(*chosen)
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    rig.likes(["Later"])
    rig.playlist("Later, too", ["Tune 1"])
    response = await rig.client.post("/api/migration/start")
    assert (response.status_code, response.json()["state"]) == (200, "checking")
    await rig.until_state("finished")
    assert rig.youtube.likes == {video_id(title) for title in [*tunes(6), "Later"]}
    assert [one.title for one in rig.youtube.playlists.values()] == made
