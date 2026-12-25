"""Lists that Spotify does not show in full: when their notes come and go, and what a tick means."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from app_rig import AppRig, open_app, tunes
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings

pytestmark = pytest.mark.anyio

LIKES = "Liked Songs: some entries may be missing"
MIX = "Mix: some entries may be missing"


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


def total_is_wrong(rig: AppRig, by: int, path: str = "/v1/me/tracks") -> None:
    """For good, for this list, whatever is in it."""

    def count_wrongly(asked: str, _offset: int) -> None:
        rig.spotify.total_error = by if asked == path else 0

    rig.spotify.on_page = count_wrongly


async def notes(rig: AppRig) -> dict[str, bool]:
    """What the list says about what could not be read, and whether it is ticked off."""
    items = await rig.get("/by-hand")
    return {one["name"]: one["done"] for one in items if one["cause"] == "problem"}


async def tick(rig: AppRig, name: str, done: bool = True) -> None:
    (item,) = [one for one in await rig.get("/by-hand") if one["name"] == name]
    await rig.post(f"/by-hand/{item['id']}", {"done": done})


async def check_again(rig: AppRig) -> dict[str, Any]:
    rig.clock.advance(3600)
    await rig.post("/migration/start")
    return await report_at_the_end(rig)


async def report_at_the_end(rig: AppRig) -> dict[str, Any]:
    await rig.until_state("finished")
    return (await rig.get("/migration"))["report"]  # type: ignore[no-any-return]


def of(report: dict[str, Any]) -> tuple[bool, int, list[str]]:
    return report["spotify_checked"], report["lists_checked_by_user"], report["read_in_part"]


async def test_a_total_that_never_fits_is_settled_by_a_tick(rig: AppRig) -> None:
    rig.likes(tunes(6))
    total_is_wrong(rig, 1)
    await rig.started()
    assert of(await report_at_the_end(rig)) == (False, 0, ["playlist"])
    assert await notes(rig) == {LIKES: False}
    assert of(await check_again(rig)) == (False, 0, ["playlist"])  # nobody has looked yet

    await tick(rig, LIKES)
    report = await check_again(rig)
    assert of(report) == (True, 1, [])
    assert report["spotify_read_at"] is not None and report["spotify_not_read_at"] is None
    assert await notes(rig) == {LIKES: True}
    assert of(await check_again(rig)) == (True, 1, [])


@pytest.mark.parametrize("change", ["another total", "another song"])
async def test_other_numbers_are_a_new_note(rig: AppRig, change: str) -> None:
    rig.likes(tunes(6))
    total_is_wrong(rig, 1)
    await rig.finished()
    await tick(rig, LIKES)
    assert of(await check_again(rig)) == (True, 1, [])
    if change == "another total":
        total_is_wrong(rig, 2)
    else:
        rig.likes(["Tune 7"])
    report = await check_again(rig)
    assert of(report) == (False, 0, ["playlist"])
    assert await notes(rig) == {LIKES: False}  # the old one is gone
    await tick(rig, LIKES)
    assert of(await check_again(rig)) == (True, 1, [])


async def test_a_tick_settles_only_its_own_list(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(2))
    rig.playlist("Gym", tunes(2))
    total_is_wrong(rig, 1)
    await rig.finished()
    await tick(rig, LIKES)
    rig.spotify.playlists[1].items_status = 403
    assert of(await check_again(rig)) == (False, 0, ["playlist"])
    assert await notes(rig) == {LIKES: True, "Gym": False}
    # Nobody knows whether another try opens that one, so a tick does not count for it.
    await tick(rig, "Gym")
    assert of(await check_again(rig)) == (False, 0, ["playlist"])
    assert await notes(rig) == {LIKES: True, "Gym": False}


async def test_what_the_user_has_checked_outlives_spotify(rig: AppRig) -> None:
    rig.likes(tunes(6))
    total_is_wrong(rig, 1)
    await rig.finished()
    await tick(rig, LIKES)
    await check_again(rig)
    rig.spotify.refuses_everything = True
    report = await check_again(rig)
    assert of(report) == (True, 1, [])
    assert report["spotify_not_read_at"] is not None


async def test_only_a_tick_for_a_total_settles_something(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(2))
    rig.spotify.add_album("al1", "Example Album", "Somebody")
    rig.spotify.playlists[0].items_status = 404
    total_is_wrong(rig, 1)
    await rig.connect("spotify")
    await rig.read_library()
    entries = await rig.get("/by-hand")
    assert {one["name"]: one["tick_settles"] for one in entries} == {
        LIKES: True,
        "Mix": False,
        "Example Album": False,
    }


# ---- notes that are not true any more


async def test_a_note_goes_when_the_list_is_read_in_full(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(2))
    rig.playlist("Gym", tunes(2))
    rig.spotify.add_album("al1", "Example Album", "Somebody")
    total_is_wrong(rig, 1, "/v1/playlists/sp-Mix/items")
    rig.spotify.playlists[1].items_status = 403
    await rig.connect("spotify")
    await rig.connect("youtube")
    await rig.read_library()
    assert await notes(rig) == {MIX: False, "Gym": False}
    rig.spotify.on_page, rig.spotify.total_error = None, 0
    await rig.read_library()
    assert await notes(rig) == {"Gym": False}
    rig.spotify.playlists[1].items_status = 200
    await rig.read_library()
    assert await notes(rig) == {}
    assert [one["name"] for one in await rig.get("/by-hand")] == ["Example Album"]


async def test_the_final_check_removes_them_too(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(2))
    total_is_wrong(rig, 1)
    await rig.finished()
    assert await notes(rig) == {LIKES: False}
    rig.spotify.on_page, rig.spotify.total_error = None, 0
    assert of(await check_again(rig)) == (True, 0, [])
    assert await notes(rig) == {}


async def test_they_stay_when_spotify_cannot_be_read_at_all(rig: AppRig) -> None:
    rig.likes(tunes(6))
    total_is_wrong(rig, 1)
    await rig.finished()
    rig.spotify.refuses_everything = True
    assert of(await check_again(rig)) == (False, 0, [])
    assert await notes(rig) == {LIKES: False}
