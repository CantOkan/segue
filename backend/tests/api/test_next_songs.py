"""What the 5-song test will add, which the consent button says, and what it has added."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Any
from unittest.mock import ANY

import httpx
import pytest
from app_rig import RATE, AppRig, open_app, tunes, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings

pytestmark = pytest.mark.anyio

LIKED = "Liked Songs"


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


def place(rig: AppRig, name: str, titles: Sequence[str], on_youtube: str | None = None) -> Any:
    return {
        "kind": "liked" if name == LIKED else "playlist",
        "name": name,
        "playlist_id": on_youtube,
        "songs": [rig.track_id(title) for title in titles],
    }


def answer(rig: AppRig, titles: Sequence[str], *places: Any) -> dict[str, Any]:
    songs = [rig.track_id(title) for title in titles]
    return {"songs": songs, "places": list(places), "version": ANY}


async def test_the_next_songs_with_every_place_they_go_to(rig: AppRig) -> None:
    rig.likes(tunes(8))
    rig.playlist("Road trip", ["Tune 7", "Tune 4", "Tune 2", "Tune 4"])
    rig.playlist("Gym", ["Tune 1"])
    rig.playlist("Later", ["Tune 6", "Other"])
    rig.playlist("Not chosen", ["Tune 1"])
    gym = rig.youtube.add_playlist("Gym")
    await rig.ready_to_choose()
    await rig.choose("likes", "Road trip", "Gym", "Later", Gym="append")
    assert await rig.get("/migration/test") == answer(
        rig,
        tunes(5),
        place(rig, LIKED, tunes(5)),
        place(rig, "Road trip", ["Tune 2", "Tune 4"]),
        place(rig, "Gym", ["Tune 1"], gym.id),
    )


async def test_a_playlist_that_goes_first(rig: AppRig) -> None:
    rig.likes(tunes(8))
    rig.playlist("Road trip", ["A", "Tune 8", "B", "C", "D", "E"])
    await rig.ready_to_choose()
    await rig.choose("likes", "Road trip", first=["Road trip"])
    songs = ["A", "Tune 8", "B", "C", "D"]
    assert await rig.get("/migration/test") == answer(
        rig, songs, place(rig, LIKED, ["Tune 8"]), place(rig, "Road trip", songs)
    )


@pytest.mark.parametrize(
    ("chosen", "first", "modes"),
    [
        (["likes", "Mix", "Gym"], [], {}),
        (["likes", "Mix", "Gym"], ["Gym"], {"Gym": "append"}),
        (["Mix", "Gym"], [], {}),
        (["Gym"], [], {"Gym": "append"}),
    ],
)
async def test_the_test_adds_what_was_announced(
    rig: AppRig, chosen: list[str], first: list[str], modes: dict[str, str]
) -> None:
    rig.likes(tunes(9))
    rig.playlist("Mix", ["Tune 5", "Tune 3", "New 1", "New 2", "New 3", "Tune 1"])
    rig.playlist("Gym", ["Tune 9", "New 3", "Tune 2"])
    rig.youtube.add_playlist("Gym")
    await rig.ready_to_choose()
    await rig.choose(*chosen, first=first, **modes)

    for _ in range(2):  # the second test finds a playlist that the first one made
        announced = await rig.get("/migration/test")
        likes = list(rig.youtube.likes)
        lists = {key: len(one.items) for key, one in rig.youtube.playlists.items()}
        await rig.post("/migration/test")
        await rig.until_state("test_check")
        added = {
            playlist.title: len(playlist.items) - lists.get(key, 0)
            for key, playlist in rig.youtube.playlists.items()
        }
        for one in announced["places"]:
            is_like = one["kind"] == "liked"
            now = len(rig.youtube.likes) - len(likes) if is_like else added.pop(one["name"])
            assert now == len(one["songs"]), one["name"]
        assert set(added.values()) <= {0}
        if not any(one["kind"] == "liked" for one in announced["places"]):
            assert len(rig.youtube.likes) == len(likes)
        await rig.post("/migration/test/answer", {"appeared": False})


async def test_while_it_runs_it_is_what_is_left(rig: AppRig) -> None:
    rig.likes(tunes(9), videos=False)
    rig.videos(*[title for title in tunes(9) if title != "Tune 2"])  # that one goes to review
    await rig.ready_to_choose()
    seen: list[Any] = []

    async def look() -> None:
        seen.append(await rig.get("/migration/test"))
        if len(seen) < 5:
            rig.at_next(RATE, look, "POST")

    rig.at_next(RATE, look, "POST")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    titles = [["Tune 1", *tunes(5)[1:]], ["Tune 3", "Tune 4", "Tune 5", "Tune 6"]]
    assert [one["songs"] for one in seen[:2]] == [
        [rig.track_id(title) for title in some] for some in titles
    ]
    assert seen[4]["songs"] == [rig.track_id("Tune 6")]


async def test_afterwards_it_is_what_was_added(rig: AppRig) -> None:
    rig.likes(tunes(9), videos=False)
    rig.videos(*[title for title in tunes(9) if title != "Tune 2"])
    rig.playlist("Road trip", ["Tune 3", "Tune 8"], videos=False)
    rig.youtube.likes.add(video_id("Tune 1"))  # the user liked it long ago
    await rig.tested()
    made = rig.youtube_playlist("Road trip")
    added = ["Tune 1", *tunes(6)[2:]]
    assert await rig.get("/migration/test") == answer(
        rig, added, place(rig, LIKED, added), place(rig, "Road trip", ["Tune 3"], made.id)
    )
    await rig.post("/migration/test/answer", {"appeared": False})
    following = ["Tune 7", "Tune 8", "Tune 9"]
    assert await rig.get("/migration/test") == answer(
        rig, following, place(rig, LIKED, following), place(rig, "Road trip", ["Tune 8"], made.id)
    )


async def test_songs_that_were_begun_are_finished_too(rig: AppRig) -> None:
    """After a "no" the user also ticks a playlist with songs of the first test."""
    rig.likes(tunes(20))
    rig.playlist("Mix", ["Tune 1", "Tune 2"])
    await rig.ready_to_choose()
    await rig.choose("likes")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix")
    following = tunes(10)[5:]
    assert await rig.get("/migration/test") == answer(
        rig,
        ["Tune 1", "Tune 2", *following],
        place(rig, LIKED, following),
        place(rig, "Mix", ["Tune 1", "Tune 2"]),
    )
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert len(rig.youtube.likes) == 10
    assert len(rig.on_youtube("Mix")) == 2


async def test_nothing_to_add(rig: AppRig) -> None:
    nothing = answer(rig, [])
    assert await rig.get("/migration/test") == nothing
    rig.likes(tunes(3))
    await rig.ready_to_choose()
    await rig.choose()
    assert await rig.get("/migration/test") == nothing
    await rig.choose("likes")
    assert len((await rig.get("/migration/test"))["songs"]) == 3
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": False})
    assert await rig.get("/migration/test") == nothing


async def test_songs_read_after_the_plan_count(rig: AppRig) -> None:
    rig.likes(["One"])
    await rig.ready_to_choose()
    await rig.choose("likes")
    rig.likes(["Two"])
    await rig.read_library()
    asked = await asyncio.gather(*(rig.get("/migration/test") for _ in range(5)))
    assert all(one["songs"] == [rig.track_id("One"), rig.track_id("Two")] for one in asked)
