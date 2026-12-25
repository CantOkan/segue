"""Choosing what to move: the limits, the plan, and playlists that exist already."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import ANY

import httpx
import pytest
from app_rig import PLAYLISTS, AppRig, open_app, tunes, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube
from sqlalchemy import select

from segue.config import Settings
from segue.models import Connection, SourceList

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


async def same_names(rig: AppRig) -> dict[str, bool | None]:
    return {one["name"]: one["same_name"] for one in (await rig.get("/library"))["lists"]}


def choices(rig: AppRig) -> list[tuple[str, bool, str, str | None]]:
    """What is saved for each list."""
    with rig.sessions() as session:
        rows = session.scalars(select(SourceList).order_by(SourceList.id))
        return [(row.name, row.selected, row.mode, row.target_id) for row in rows]


# ---- limits


async def test_limits(rig: AppRig) -> None:
    rig.likes(tunes(6))
    expected = {
        "searches_per_day": 100,
        "writes_per_day": 196,
        "songs_per_day": 84,
        "searches_left": 100,
        "writes_left": 196,
        "next_reset": "2026-12-24T08:05:00Z",
        "list_size": 5000,
    }
    assert await rig.get("/limits") == expected
    await rig.tested()
    assert await rig.get("/limits") == expected | {"searches_left": 95, "writes_left": 191}


# ---- saving a plan


async def test_a_plan_is_saved_and_survives_a_restart(rig: AppRig) -> None:
    rig.likes(["One", "Two"])
    rig.playlist("Mix", ["Three", "Two"])
    rig.playlist("Gym", ["Four"])
    await rig.ready_to_choose()
    ids = {name: rig.list_id(name) for name in ("likes", "Mix", "Gym")}
    body = {
        "lists": [{"id": ids["Mix"], "mode": "new"}, {"id": ids["likes"], "mode": "new"}],
        "first": [ids["Mix"]],
        "country": "TR",
    }
    plan = await rig.post("/plan", body)
    assert plan == {
        "days": 1,
        "finishes_at": "2026-12-23T12:00:00Z",  # one day: now
        "limited_by": "searches",
        "songs": 3,
        "likes": 2,
        "new_playlists": 1,
        "existing_playlists": 0,
        "test_songs": 0,
        "version": ANY,
    }
    assert rig.app.state.youtube.country == "TR"
    await rig.restart()
    assert rig.app.state.youtube.country == "TR"
    assert choices(rig) == [
        ("Liked Songs", True, "new", None),
        ("Mix", True, "new", None),
        ("Gym", False, "new", None),
    ]
    (today,) = (await rig.get("/migration/shelf"))["boards"]
    assert [one["title"] for one in today["songs"]] == ["Three", "Two", "One"]
    lists = (await rig.get("/library"))["lists"]
    assert [one["selected"] for one in lists] == [True, True, False]

    body |= {"first": [], "country": None}
    await rig.post("/plan", body)
    assert rig.app.state.youtube.country is None
    (today,) = (await rig.get("/migration/shelf"))["boards"]
    assert [one["title"] for one in today["songs"]] == ["One", "Two", "Three"]


async def test_the_choice_can_be_shown_again(rig: AppRig) -> None:
    rig.likes(["One"])
    rig.playlist("Mix", ["Two"])
    rig.playlist("Gym", ["Three"])
    await rig.ready_to_choose()

    async def choice() -> tuple[bool, list[int], str | None]:
        library = await rig.get("/library")
        return library["chosen"], library["first"], library["country"]

    assert await choice() == (False, [], None)
    mix, gym = rig.list_id("Mix"), rig.list_id("Gym")
    body = {
        "lists": [{"id": mix, "mode": "new"}, {"id": gym, "mode": "new"}],
        "first": [gym, mix],
        "country": "TR",
    }
    await rig.post("/plan", body)
    assert await choice() == (True, [gym, mix], "TR")
    await rig.restart()
    await rig.read_library()
    assert await choice() == (True, [gym, mix], "TR")
    await rig.post("/plan", {"lists": [], "first": [], "country": None})
    assert await choice() == (True, [], None)


async def test_a_plan_that_cannot_be_used_saves_nothing(rig: AppRig) -> None:
    rig.likes(["One"])
    rig.playlist("Mix", ["Two"])
    rig.spotify.add_playlist("daily", "Daily Mix", owner_id="spotify")
    await rig.ready_to_choose()
    likes, mix, daily = (rig.list_id(name) for name in ("likes", "Mix", "Daily Mix"))
    good: dict[str, Any] = {"lists": [{"id": mix, "mode": "new"}], "first": [], "country": None}
    before = choices(rig)
    bad: list[dict[str, Any]] = [
        good | {"lists": [{"id": 99, "mode": "new"}]},
        good | {"lists": [{"id": 2**70, "mode": "new"}]},
        good | {"lists": [{"id": daily, "mode": "new"}]},
        good | {"lists": good["lists"] * 2},
        good | {"lists": [{"id": likes, "mode": "append"}]},
        good | {"lists": [{"id": mix, "mode": "append"}]},  # YouTube has no such playlist
        good | {"lists": [{"id": mix, "mode": "replace"}]},
        good | {"lists": [{"id": str(mix), "mode": "new"}]},
        good | {"first": [likes]},  # is not moved
        good | {"country": "tr"},
        good | {"country": "TUR"},
        good | {"country": ""},
        good | {"extra": 1},
        {"first": []},
    ]
    for body in bad:
        await rig.refusal("/plan", body, 422)
    assert choices(rig) == before
    assert rig.app.state.youtube.country is None
    await rig.post("/plan", good)
    assert [one[:2] for one in choices(rig)] == [
        ("Liked Songs", False),
        ("Mix", True),
        ("Daily Mix", False),
    ]


async def test_nothing_chosen_means_nothing_to_do(rig: AppRig) -> None:
    rig.likes(["One"])
    await rig.ready_to_choose()
    plan = await rig.post("/plan", {"lists": [], "first": [], "country": None})
    assert (plan["days"], plan["finishes_at"], plan["songs"], plan["likes"]) == (0, None, 0, 0)
    assert "nothing to move" in await rig.refusal("/migration/test")
    assert await rig.state() == "choosing"


async def test_the_plan_counts_the_songs_that_the_tests_have_added(rig: AppRig) -> None:
    rig.likes(tunes(8), videos=False)
    rig.videos(*[title for title in tunes(8) if title != "Tune 2"])  # that one goes to review
    rig.playlist("Mix", ["Tune 1", "Other"])
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    assert (await rig.choose("likes", "Mix"))["test_songs"] == 5
    # They are on YouTube, also if the user moves something else from now on.
    assert (await rig.choose("Mix"))["test_songs"] == 5
    assert (await rig.choose())["test_songs"] == 5


async def test_a_move_that_starts_during_a_read_that_fails(rig: AppRig) -> None:
    rig.likes(tunes(2))
    await rig.ready_to_choose()

    async def start_and_lose_the_sign_in() -> None:
        rig.change_migration(state="ready")
        rig.spotify.revoke_all_refresh_tokens()
        rig.spotify.access_tokens.clear()

    rig.at_next("/v1/me/tracks", start_and_lose_the_sign_in)
    await rig.post("/library/read", status=202)
    while (library := await rig.get("/library"))["reading"] is not None:
        await asyncio.sleep(0.001)
    assert library["problem"] == (
        "A move started while the library was being read, so nothing was saved."
    )
    assert len(library["lists"]) == 1


async def test_plans_at_the_same_time_do_not_mix(rig: AppRig) -> None:
    rig.likes(["One"])
    rig.playlist("Mix", ["Two"])
    await rig.ready_to_choose()
    likes, mix = rig.list_id("likes"), rig.list_id("Mix")
    one: dict[str, Any] = {"lists": [{"id": likes, "mode": "new"}], "first": [], "country": "TR"}
    two: dict[str, Any] = {"lists": [{"id": mix, "mode": "new"}], "first": [mix], "country": "DE"}
    answers = await rig.at_once(*[("/plan", body) for body in (one, two) * 5])
    assert {status for status, _ in answers} == {200}
    chosen = [selected for _, selected, _, _ in choices(rig)]
    saved = rig.migration()
    assert (chosen, saved.first_lists, saved.country) in [
        ([True, False], [], "TR"),
        ([False, True], [mix], "DE"),
    ]
    assert rig.app.state.youtube.country == saved.country


async def test_a_plan_and_a_start_at_the_same_time(rig: AppRig) -> None:
    rig.likes(tunes(8))
    rig.playlist("Mix", ["Other"])
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    body = {"lists": [{"id": rig.list_id("Mix"), "mode": "new"}], "first": [], "country": None}
    (started, _), (planned, _) = await rig.at_once(("/migration/start", None), ("/plan", body))
    # Whichever came first holds, and the other was refused: nobody agreed to start the new plan.
    assert (started, planned) in [(200, 409), (409, 200)]
    if started == 409:
        await rig.post("/migration/start")
    await rig.until_state("finished")
    assert [one[1] for one in choices(rig)] == ([False, True] if planned == 200 else [True, True])
    assert len(rig.youtube.likes) == (5 if planned == 200 else 8)
    assert rig.on_youtube("Mix") == [video_id("Other")]


# ---- playlists that exist already


async def test_same_name_is_unknown_until_youtube_answers(rig: AppRig) -> None:
    rig.playlist("Mix", ["One"])
    rig.youtube.add_playlist("Mix")
    await rig.connect("spotify")
    await rig.read_library()
    assert await same_names(rig) == {"Liked Songs": None, "Mix": None}
    append = {"lists": [{"id": rig.list_id("Mix"), "mode": "append"}], "first": []}
    assert await rig.refusal("/plan", append) == "Sign in to YouTube again."

    await rig.connect("youtube")
    rig.youtube.fail_next_call("playlists.list", 500, "backendError", times=50)
    assert await same_names(rig) == {"Liked Songs": None, "Mix": None}
    asked = rig.calls(PLAYLISTS)
    assert asked > 0
    assert "YouTube" in await rig.refusal("/plan", append, 503)
    assert await same_names(rig) == {"Liked Songs": None, "Mix": None}
    assert rig.calls(PLAYLISTS) == asked  # not more than once a minute
    assert rig.source_list("Mix").mode == "new"

    rig.youtube._queued.clear()
    rig.clock.advance(61)
    assert await same_names(rig) == {"Liked Songs": False, "Mix": True}
    assert (await rig.post("/plan", append))["existing_playlists"] == 1


async def test_a_choice_when_the_day_is_used_up_says_when_the_next_one_begins(rig: AppRig) -> None:
    rig.playlist("Drive", ["One"])
    await rig.connect("spotify")
    await rig.connect("youtube")
    rig.youtube.fail_next_call("playlists.list", 403, "quotaExceeded")
    await rig.read_library()
    body = {"lists": [{"id": rig.list_id("Drive"), "mode": "append"}], "first": [], "country": None}
    assert await rig.post("/plan", body, 503) == {
        "detail": "YouTube says today's allowance is used up.",
        "starts_again_at": "2026-12-24T08:05:00Z",
    }
    assert rig.calls(PLAYLISTS) == 1  # the page has asked already, and the answer is remembered


async def test_existing_playlists_are_read_once_for_each_account(rig: AppRig) -> None:
    rig.playlist("Mix", ["One"])
    there = rig.youtube.add_playlist("Mix")
    await rig.connect("spotify")
    await rig.read_library()
    await rig.connect("youtube")
    asked = rig.calls(PLAYLISTS)
    libraries = await asyncio.gather(*(rig.get("/library") for _ in range(5)))
    assert all(one["lists"][1]["same_name"] is True for one in libraries)
    await rig.choose("Mix", Mix="append")
    await rig.get("/library")
    assert rig.calls(PLAYLISTS) == asked + 1

    del rig.youtube.playlists[there.id]
    rig.youtube.channel = {"id": "UC-other", "title": "Other Channel"}
    await rig.connect("youtube")
    assert await same_names(rig) == {"Liked Songs": False, "Mix": False}
    assert rig.calls(PLAYLISTS) == asked + 2

    with rig.sessions.begin() as session:
        session.get_one(Connection, "youtube").status = "expired"
    assert await same_names(rig) == {"Liked Songs": None, "Mix": None}
    assert rig.calls(PLAYLISTS) == asked + 2


async def test_append_saves_the_playlist_and_new_clears_it(rig: AppRig) -> None:
    rig.playlist("Mix", ["One"])
    there = rig.youtube.add_playlist("  MIX ")
    await rig.ready_to_choose()
    plan = await rig.choose("Mix", Mix="append")
    assert (plan["new_playlists"], plan["existing_playlists"]) == (0, 1)
    assert choices(rig)[1] == ("Mix", True, "append", there.id)
    plan = await rig.choose("Mix")
    assert (plan["new_playlists"], plan["existing_playlists"]) == (1, 0)
    assert choices(rig)[1] == ("Mix", True, "new", None)


async def test_a_playlist_made_in_the_test_is_used_again(rig: AppRig) -> None:
    titles = tunes(8)
    rig.playlist("Mix", titles)
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.restart()  # so that the playlists are read once more
    assert await same_names(rig) == {"Liked Songs": False, "Mix": False}  # it is Segue's own
    made = rig.youtube_playlist("Mix").id
    plan = await rig.choose("Mix")
    assert (plan["songs"], plan["new_playlists"], plan["existing_playlists"]) == (3, 0, 1)
    assert rig.source_list("Mix").target_id == made


async def test_another_playlist_after_the_test_gets_all_songs(rig: AppRig) -> None:
    titles = tunes(8)
    rig.playlist("Mix", titles)
    there = rig.youtube.add_playlist("Mix", video_ids=(video_id("Tune 2"),))
    await rig.tested()  # makes a new one with five songs
    await rig.post("/migration/test/answer", {"appeared": True})
    plan = await rig.choose("Mix", Mix="append")
    assert (plan["songs"], plan["existing_playlists"]) == (8, 1)
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert [item.video_id for item in there.items] == [
        video_id(f"Tune {n}") for n in (2, 1, 3, 4, 5, 6, 7, 8)
    ]


async def test_a_new_playlist_after_the_test_gets_all_songs(rig: AppRig) -> None:
    titles = tunes(8)
    rig.playlist("Mix", titles)
    there = rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix", Mix="append")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert len(there.items) == 5
    await rig.post("/migration/test/answer", {"appeared": True})
    plan = await rig.choose("Mix")
    assert (plan["songs"], plan["new_playlists"]) == (8, 1)
    await rig.post("/migration/start")
    await rig.until_state("finished")
    (made,) = [one for one in rig.youtube.playlists.values() if one.id != there.id]
    assert [item.video_id for item in made.items] == [video_id(title) for title in titles]
    assert len(there.items) == 5


async def test_a_plan_without_append_does_not_ask_youtube(rig: AppRig) -> None:
    rig.likes(["One"])
    await rig.connect("spotify")
    await rig.read_library()
    assert (await rig.choose("likes"))["songs"] == 1
    assert rig.youtube.requests == []
