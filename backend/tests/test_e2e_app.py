"""What the browser tests do to the app from outside. The move itself is tested in the browser."""

from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from e2e_app import START, Stage
from fakes.youtube import FakeVideo

import segue
from segue.config import Settings
from segue.main import create_app

pytestmark = pytest.mark.anyio


@pytest.fixture
async def stage() -> AsyncIterator[Stage]:
    stage = Stage()
    await stage.reset(library="few")
    yield stage
    await stage.close()


@pytest.fixture
def browser(stage: Stage) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=stage), base_url="http://127.0.0.1:8321"
    )


async def _do(browser: httpx.AsyncClient, what: str, **options: Any) -> dict[str, Any]:
    answer = await browser.post(f"/__test__/{what}", json=options)
    assert answer.status_code == 200, answer.text
    return answer.json()  # type: ignore[no-any-return]


async def _state(browser: httpx.AsyncClient) -> str:
    return (await browser.get("/api/migration")).json()["state"]  # type: ignore[no-any-return]


async def test_each_reset_opens_a_new_app(stage: Stage, browser: httpx.AsyncClient) -> None:
    said = await _do(browser, "reset", library="few", scene="finished")
    assert await _state(browser) == "finished"
    youtube = (await browser.get("/__test__/youtube")).json()
    assert youtube["likes"] == said["spotify"]["likes"]
    assert len(youtube["likes"]) == 6
    old = stage.rig.settings.data_dir
    said = await _do(browser, "reset", library="whole")
    assert await _state(browser) == "choosing"
    assert not old.exists()
    assert len(said["spotify"]["likes"]) == 250
    playlists = said["spotify"]["playlists"]
    assert [(one["title"], len(one["songs"])) for one in playlists] == [
        ("Road trip", 33),
        ("Kitchen", 17),
    ]
    assert (await browser.get("/__test__/youtube")).json() == {
        "likes": [],
        "likes_sent": [],
        "playlists": [],
    }


async def test_two_playlists_of_one_name_are_both_shown(
    stage: Stage, browser: httpx.AsyncClient
) -> None:
    youtube = stage.rig.youtube
    youtube.add_video(FakeVideo("one", "Tune", channel="Kuzey - Topic"))
    youtube.add_playlist("Kitchen", video_ids=("one", "one"))
    youtube.add_playlist("Kitchen")
    assert (await browser.get("/__test__/youtube")).json()["playlists"] == [
        {"title": "Kitchen", "songs": ["Tune by Kuzey", "Tune by Kuzey"]},
        {"title": "Kitchen", "songs": []},
    ]


async def test_the_clock_starts_at_the_same_moment_and_goes_to_the_next_day(
    browser: httpx.AsyncClient,
) -> None:
    said = await _do(browser, "reset")
    assert timedelta(0) <= datetime.fromisoformat(said["now"]) - START < timedelta(seconds=10)
    reset = datetime.fromisoformat(said["next_reset"])
    assert reset.isoformat() == "2027-01-12T08:05:00+00:00"
    said = await _do(browser, "next-day")
    assert timedelta(0) <= datetime.fromisoformat(said["now"]) - reset < timedelta(seconds=10)
    said = await _do(browser, "next-day", days=2, was_closed=True)
    later = datetime.fromisoformat(said["now"]) - reset
    assert timedelta(days=2) <= later < timedelta(days=2, seconds=10)
    assert (await browser.get("/__test__/clock")).json()["next_reset"].startswith("2027-01-15")
    assert await _state(browser) == "choosing"  # it is open again


async def test_a_scene_ends_at_the_present(browser: httpx.AsyncClient) -> None:
    said = await _do(browser, "reset", library="modest", scene="running")
    assert timedelta(0) <= datetime.fromisoformat(said["now"]) - START < timedelta(seconds=60)
    assert await _state(browser) == "running"


async def test_every_other_host_is_refused(stage: Stage) -> None:
    for address in ("https://accounts.google.com/", "https://api.spotify.com.example/"):
        with pytest.raises(AssertionError, match="real host"):
            await stage.rig.http.get(address)


async def test_the_real_app_has_none_of_this(settings: Settings) -> None:
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8321") as client:
        for address in ("reset", "next-day", "fail-next", "youtube"):
            assert (await client.post(f"/__test__/{address}", json={})).status_code == 404
            assert (await client.get(f"/__test__/{address}")).status_code == 404
    package = Path(segue.__file__).parent
    assert not [file for file in package.rglob("*.py") if "__test__" in file.read_text()]
