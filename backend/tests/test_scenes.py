"""The scenes for the browser reach the state they are named after."""

from pathlib import Path
from typing import Any

import pytest
from scenes import LIBRARIES, SCENES, open_scene

pytestmark = pytest.mark.anyio


STATES = {
    "paused_test": "paused",
    "test_in_vain": "test_check",
    "first_day": "running",
    "tenth_day": "running",
    "waiting": "running",
    "signed_out": "paused",
    "no_connection": "running",
    "needs_you": "finished",
    "finished_unchecked": "finished",
    "one_left": "finished",
    "finished_with_rest": "finished",
    "cleaned_up": "finished",
}
AFTER_THE_TEST = (
    "ready",
    "first_day",
    "running",
    "tenth_day",
    "waiting",
    "paused",
    "signed_out",
    "no_connection",
    "needs_you",
    "checking",
    "finished",
    "finished_unchecked",
    "one_left",
    "finished_with_rest",
    "cleaned_up",
)


@pytest.mark.parametrize("name", [name for name in SCENES if name != "waiting"])
async def test_every_scene_is_in_its_state(name: str, tmp_path: Path) -> None:
    async with open_scene(name, "few", tmp_path) as rig:
        move = await rig.get("/migration")
        assert move["state"] == STATES.get(name, name)
        assert move["account_name"] == (None if name == "cleaned_up" else "Jane Doe")
        assert move["cleaned_up"] == (name == "cleaned_up")
        assert move["test_passed"] == (name in AFTER_THE_TEST)
        assert (move["waiting_for"] == "connection") == (name == "no_connection")
        assert (move["pause_reason"] == "signed_out") == (name in ("paused_test", "signed_out"))


def _what_boards_hold(shelf: dict[str, Any]) -> list[tuple[str, set[str]]]:
    return [
        (board["kind"], {song["status"] for song in board["songs"]}) for board in shelf["boards"]
    ]


async def test_the_move_is_in_the_middle_of_the_third_day(tmp_path: Path) -> None:
    async with open_scene("running", "typical", tmp_path) as rig:
        boards = _what_boards_hold(await rig.get("/migration/shelf"))
        assert [kind for kind, _ in boards[:4]] == ["past", "past", "today", "planned"]
        assert boards[2][1] == {"moved", "review", "failed", "waiting"}


async def test_the_songs_of_the_third_day_are_done(tmp_path: Path) -> None:
    async with open_scene("waiting", "typical", tmp_path) as rig:
        assert (await rig.get("/migration"))["waiting_for"] == "tomorrow"
        boards = _what_boards_hold(await rig.get("/migration/shelf"))
        assert [kind for kind, _ in boards[:4]] == ["past", "past", "today", "planned"]
        assert "waiting" not in boards[2][1]


async def test_the_move_is_in_the_middle_of_the_first_day(tmp_path: Path) -> None:
    async with open_scene("first_day", "whole", tmp_path) as rig:
        boards = _what_boards_hold(await rig.get("/migration/shelf"))
        assert boards[0] == ("today", {"moved", "waiting"})
        assert {kind for kind, _ in boards[1:]} == {"planned"}


async def test_songs_need_the_user_in_every_way(tmp_path: Path) -> None:
    async with open_scene("needs_you", "unsure", tmp_path) as rig:
        assert (await rig.get("/migration"))["waiting_for"] == "tomorrow"
        review = await rig.get("/review")
        assert len(review) > 10
        assert {len(song["candidates"]) for song in review} == {0, 1, 2, 3, 4, 5}
        kinds = {one["kind"] for song in await rig.get("/failures") for one in song["reasons"]}
        assert kinds == {"rating_disabled", "video_removed", "unknown"}


async def test_a_finished_move_with_and_without_a_rest(tmp_path: Path) -> None:
    async with open_scene("finished", "unsure", tmp_path / "all") as rig:
        report = (await rig.get("/migration"))["report"]
        assert (report["songs_moved"], report["songs_total"]) == (120, 120)
        assert report["spotify_checked"] and report["youtube_checked"]
    async with open_scene("finished_unchecked", "few", tmp_path / "unchecked") as rig:
        report = (await rig.get("/migration"))["report"]
        assert not report["spotify_checked"] and report["youtube_checked"]
    async with open_scene("one_left", "small", tmp_path / "one") as rig:
        assert sorted((await rig.statuses()).values()) == ["moved", "moved", "moved", "review"]
    async with open_scene("finished_with_rest", "unsure", tmp_path / "rest") as rig:
        assert set((await rig.statuses()).values()) == {"moved", "review", "failed", "skipped"}


@pytest.mark.parametrize("library", LIBRARIES)
async def test_every_library_can_be_chosen_from(library: str, tmp_path: Path) -> None:
    async with open_scene("choosing", library, tmp_path) as rig:
        lists = (await rig.get("/library"))["lists"]
        assert lists[0]["name"] == "Liked Songs"
        assert lists[0]["songs"] > 0


async def test_nothing_real_can_be_reached(tmp_path: Path) -> None:
    async with open_scene("choosing", "small", tmp_path) as rig:
        for address in ("https://www.youtube.com/", "http://127.0.0.1:9/"):
            with pytest.raises(AssertionError, match="real host"):
                await rig.http.get(address)


async def test_in_the_test_some_songs_are_done_and_some_wait(tmp_path: Path) -> None:
    async with open_scene("testing", "typical", tmp_path) as rig:
        statuses = [status for status in (await rig.statuses()).values() if status != "waiting"]
        assert sorted(statuses) == ["moved", "moved", "review"]
        assert len((await rig.get("/migration/test"))["songs"]) == 3
        added = {one.title: len(one.items) for one in rig.youtube.playlists.values()}
        assert added == {"Road trip": 2, "Workout": 0, "Old favourites": 1}
