"""The scenes for the browser reach the state they are named after."""

from pathlib import Path

import pytest
from scenes import LIBRARIES, SCENES, open_scene

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("name", SCENES)
async def test_every_scene_is_in_its_state(name: str, tmp_path: Path) -> None:
    async with open_scene(name, "small", tmp_path) as rig:
        move = await rig.get("/migration")
        assert move["state"] == {"paused_test": "paused"}.get(name, name)
        assert move["account_name"] == "Jane Doe"
        assert move["test_passed"] == (name == "ready")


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
