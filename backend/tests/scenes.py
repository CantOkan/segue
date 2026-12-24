"""The real app in the middle of a made-up move, to look at in a browser.

    uv run python tests/scenes.py test_check --library many

serves http://127.0.0.1:8321 with a new data directory until Ctrl+C. Spotify and Google are the
fakes of the tests, for the browser as well: their sign-in pages are on two more ports. Any other
host is an error, so nothing here can reach the real ones.

The move gets into its state through the API, as a person would bring it there.
"""

import argparse
import asyncio
import contextlib
import random
import sys
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from urllib.parse import urlparse

import fakes.base
import httpx
import uvicorn

_HERE = Path(__file__).parent
sys.path[:0] = [str(_HERE), str(_HERE / "api")]

from app_rig import RATE, SEARCH, AppRig, until  # noqa: E402
from conftest import (  # noqa: E402
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    SPOTIFY_CLIENT_ID,
    StepClock,
)
from fakes import FakeService, Internet  # noqa: E402
from fakes.spotify import FakeSpotify  # noqa: E402
from fakes.youtube import FakeYouTube  # noqa: E402
from made_up import LIBRARIES, complete  # noqa: E402

from segue.__main__ import Server  # noqa: E402
from segue.config import Settings  # noqa: E402

SPOTIFY_PAGES = 8322
GOOGLE_PAGES = 8323
LOCAL = "http://127.0.0.1"


class LiveClock(StepClock):
    """Goes on by itself, from wherever a scene has put it."""

    def __init__(self) -> None:
        self._ahead = timedelta(0)

    @property
    def now(self) -> datetime:
        return datetime.now(UTC) + self._ahead

    @now.setter
    def now(self, moment: datetime) -> None:
        self._ahead = moment - datetime.now(UTC)


class SlowInternet(Internet):
    """Also knows the local sign-in pages, and lets songs take as long as one likes."""

    def __init__(self, settings: Settings, spotify: FakeSpotify, youtube: FakeYouTube) -> None:
        addresses: dict[str, FakeService] = {
            settings.spotify_api_url: spotify,
            settings.google_oauth_url: youtube,
            settings.youtube_api_url: youtube,
        }
        super().__init__({urlparse(url).hostname or "": one for url, one in addresses.items()})
        self._pages = {
            SPOTIFY_PAGES: httpx.ASGITransport(app=spotify),
            GOOGLE_PAGES: httpx.ASGITransport(app=youtube),
        }
        self._spotify_host = urlparse(settings.spotify_api_url).hostname
        self._youtube = youtube
        self.seconds_per_search = 0.0
        self.searches_until_stop: int | None = None  # after so many, YouTube stops to answer
        self.go_on = asyncio.Event()  # until this is set
        self.is_spotify_silent = False
        self.without_likes: set[str] = set()  # videos that cannot be liked

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "127.0.0.1" and request.url.port in self._pages:
            return await self._pages[request.url.port].handle_async_request(request)
        if request.url.path == SEARCH:
            if self.searches_until_stop is not None:
                if self.searches_until_stop == 0:
                    await self.go_on.wait()
                else:
                    self.searches_until_stop -= 1
            await asyncio.sleep(self.seconds_per_search)
        if request.url.path == RATE and request.url.params["id"] in self.without_likes:
            self._youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
        if self.is_spotify_silent and request.url.host == self._spotify_host:
            await asyncio.Event().wait()
        return await super().handle_async_request(request)


# ---- how far the move is


async def choosing(rig: AppRig) -> None:
    """Nothing is chosen yet, as after the first read."""
    await rig.ready_to_choose()


async def _all_chosen(rig: AppRig) -> dict[str, Any]:
    """What the interface proposes: everything, and into the playlists that are there already.
    Returns the plan."""
    await rig.ready_to_choose()
    lists = [
        {"id": one["id"], "mode": "append" if one["same_name"] else "new"}
        for one in (await rig.get("/library"))["lists"]
        if one["movable"] == "yes"
    ]
    plan = await rig.post("/plan", {"lists": lists, "first": [], "country": "TR"})
    return plan  # type: ignore[no-any-return]


async def testing(rig: AppRig) -> None:
    """Three songs in, and there it stays."""
    await _all_chosen(rig)
    assert isinstance(rig.internet, SlowInternet)
    rig.internet.searches_until_stop = 4  # the third song takes two
    await rig.post("/migration/test")
    handled = {"moved", "review", "failed"}
    async with asyncio.timeout(10):
        while sum(one in handled for one in (await rig.statuses()).values()) < 3:
            await asyncio.sleep(0.01)


async def paused_test(rig: AppRig) -> None:
    """Google has ended the access."""
    await _all_chosen(rig)
    rig.youtube.revoke_all_refresh_tokens()
    rig.youtube.access_tokens.clear()
    await rig.post("/migration/test")
    await rig.until_state("paused")


async def test_check(rig: AppRig) -> None:
    await _all_chosen(rig)
    await rig.post("/migration/test")
    await rig.until_state("test_check")


async def ready(rig: AppRig) -> None:
    await test_check(rig)
    await rig.post("/migration/test/answer", {"appeared": True})


async def _started(rig: AppRig, days_ago: int, *, is_smooth: bool = False) -> int:
    """The move began on an earlier day, if it is long enough for that. Returns how
    many days ago that was. Some videos of a large library cannot be liked, unless all is smooth."""
    assert isinstance(rig.internet, SlowInternet)
    videos = sorted(rig.youtube.videos)
    if not is_smooth:
        rig.internet.without_likes = set(random.Random(1).sample(videos, len(videos) // 90))
    days_ago = min(days_ago, (await _all_chosen(rig))["days"] - 1)
    rig.clock.now = datetime.now(UTC) - timedelta(days=days_ago)
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": True})
    return days_ago


async def _day_is_over(rig: AppRig) -> bool:
    """Until the worker waits for the next day. False if all songs are handled before that."""

    def is_waiting() -> bool:
        return rig.app.state.runner.waiting_for == "tomorrow"

    def is_last() -> bool:
        return rig.migration().state in ("checking", "finished")

    await until(lambda: is_waiting() or is_last(), seconds=300)
    if is_waiting():
        await rig.asleep()
    return is_waiting()


async def _next_day(rig: AppRig) -> None:
    rig.next_day()
    await until(lambda: rig.app.state.runner.waiting_for is None)


async def _in_the_middle_of_day(rig: AppRig, day: int) -> None:
    """Or of the last day, if there are not so many. In the browser it goes on from there."""
    assert isinstance(rig.internet, SlowInternet)
    past_days = await _started(rig, days_ago=day - 1)
    if past_days == 0:
        rig.internet.searches_until_stop = 0
    await rig.post("/migration/start")
    for left in reversed(range(past_days)):
        await _day_is_over(rig)
        if left == 0:
            rig.internet.searches_until_stop = 45
        await _next_day(rig)
    await until(lambda: rig.internet.searches_until_stop == 0, seconds=60)
    await asyncio.sleep(0.1)  # what that search has found is saved
    rig.clock.now = datetime.now(UTC)


async def running(rig: AppRig) -> None:
    await _in_the_middle_of_day(rig, 3)


async def tenth_day(rig: AppRig) -> None:
    """With enough past days for low boards."""
    await _in_the_middle_of_day(rig, 10)


async def waiting(rig: AppRig) -> None:
    """The songs of day 3 are done."""
    await _started(rig, days_ago=2)
    await rig.post("/migration/start")
    for _ in range(2):
        await _day_is_over(rig)
        await _next_day(rig)
    assert await _day_is_over(rig), "this library is too small for this scene"
    rig.clock.now = datetime.now(UTC)


async def paused(rig: AppRig) -> None:
    """By the user, in the middle of day 3."""
    await running(rig)
    await rig.post("/migration/pause")


async def signed_out(rig: AppRig) -> None:
    """In the middle of day 3, Google ends the access."""
    await running(rig)
    assert isinstance(rig.internet, SlowInternet)
    rig.youtube.revoke_all_refresh_tokens()
    rig.youtube.access_tokens.clear()
    rig.internet.go_on.set()
    await rig.until_state("paused")


async def needs_you(rig: AppRig) -> None:
    """The songs of the first day are done. YouTube was not sure about some and refused three, so
    this fits best with the library `unsure`."""
    await _started(rig, days_ago=0)
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    rig.youtube.fail_next_call("videos.rate", 404, "videoNotFound")
    rig.youtube.fail_next_call("videos.rate", 400, "somethingOdd")
    await rig.post("/migration/start")
    if not await _day_is_over(rig):
        await rig.until_state("finished")


async def _to_the_end(rig: AppRig, *, is_smooth: bool = False) -> None:
    """The move ends today, or later if it takes more than a month."""
    await _started(rig, days_ago=30, is_smooth=is_smooth)
    if not is_smooth:  # one more, for the small libraries
        rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await rig.post("/migration/start")
    while await _day_is_over(rig):
        await _next_day(rig)
    await rig.until_state("finished")
    rig.clock.now = max(rig.clock.now, datetime.now(UTC))


async def finished(rig: AppRig) -> None:
    """Every song was moved, whatever the library."""
    complete(rig)
    await _to_the_end(rig, is_smooth=True)


async def finished_with_rest(rig: AppRig) -> None:
    """Some songs were not moved, and the user has skipped one of them."""
    await _to_the_end(rig)
    unsure = await rig.get("/review")
    if unsure:
        await rig.post(f"/review/{unsure[0]['track_id']}", {"skip": True})


async def cleaned_up(rig: AppRig) -> None:
    """The same, and then the user has removed the access and the data."""
    await finished_with_rest(rig)
    await rig.post("/finish")


async def checking(rig: AppRig) -> None:
    """All songs are handled. Spotify does not answer the final check, so it stays on."""
    assert isinstance(rig.internet, SlowInternet)
    await _started(rig, days_ago=30)
    rig.internet.is_spotify_silent = True
    await rig.post("/migration/start")
    while await _day_is_over(rig):
        await _next_day(rig)
    rig.clock.now = max(rig.clock.now, datetime.now(UTC))


SCENES: dict[str, Callable[[AppRig], Awaitable[None]]] = {
    one.__name__: one
    for one in (
        choosing,
        testing,
        paused_test,
        test_check,
        ready,
        running,
        tenth_day,
        waiting,
        paused,
        signed_out,
        needs_you,
        checking,
        finished,
        finished_with_rest,
        cleaned_up,
    )
}


# ---- the app


@asynccontextmanager
async def open_scene(name: str, library: str, data_dir: Path) -> AsyncIterator[AppRig]:
    settings = Settings(
        data_dir=data_dir / "data",
        app_secret_key=None,
        spotify_accounts_url=f"{LOCAL}:{SPOTIFY_PAGES}",
        google_authorize_url=f"{LOCAL}:{GOOGLE_PAGES}/o/oauth2/v2/auth",
    )
    clock = LiveClock()
    back = f"{LOCAL}:{settings.port}/api/connect"
    spotify = FakeSpotify(f"{back}/spotify/callback")
    spotify.account["display_name"] = "Jane Doe"
    spotify.add_client(SPOTIFY_CLIENT_ID)
    youtube = FakeYouTube(f"{back}/youtube/callback", clock)
    youtube.channel = {"id": "UC-jane-doe", "title": "Jane Doe"}
    youtube.add_client(GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET)
    internet = SlowInternet(settings, spotify, youtube)
    async with httpx.AsyncClient(transport=internet) as http:
        rig = AppRig(settings, clock, http, internet, spotify, youtube)
        LIBRARIES[library](rig)
        await rig.start()
        try:
            # Each answer of the fakes takes 10 ms, which adds up over several days.
            quick = SimpleNamespace(sleep=lambda _: asyncio.sleep(0))
            with patch.object(fakes.base, "asyncio", quick):
                await SCENES[name](rig)
            yield rig
        finally:
            await rig.stop()


class _Pages(uvicorn.Server):
    """Leaves Ctrl+C to the app."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


async def _serve(rig: AppRig) -> None:
    app = Server(rig.app, rig.settings.port)
    app.config.lifespan = "off"  # the rig has started it
    app.config.log_level = "warning"
    app.config.configure_logging()
    pages = [
        _Pages(uvicorn.Config(fake, port=port, lifespan="off", log_level="warning"))
        for fake, port in ((rig.spotify, SPOTIFY_PAGES), (rig.youtube, GOOGLE_PAGES))
    ]
    running = [asyncio.create_task(one.serve()) for one in pages]
    try:
        await app.serve()
    finally:
        for one in pages:
            one.should_exit = True
        await asyncio.gather(*running)


async def main() -> None:
    options = argparse.ArgumentParser(description="Serves the app in the middle of a move.")
    options.add_argument("scene", choices=SCENES)
    options.add_argument("--library", choices=LIBRARIES, default="typical")
    options.add_argument("--seconds", type=float, default=1, help="for each song from now on")
    chosen = options.parse_args()
    with tempfile.TemporaryDirectory(prefix="segue-scene-") as folder:
        async with open_scene(chosen.scene, chosen.library, Path(folder)) as rig:
            assert isinstance(rig.internet, SlowInternet)
            rig.internet.seconds_per_search = chosen.seconds
            if chosen.scene in ("running", "tenth_day"):
                rig.internet.go_on.set()
            print(f"{chosen.scene}, {chosen.library}: {LOCAL}:{rig.settings.port}", flush=True)
            await _serve(rig)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
