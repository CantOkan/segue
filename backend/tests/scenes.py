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
import sys
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
import uvicorn

_HERE = Path(__file__).parent
sys.path[:0] = [str(_HERE), str(_HERE / "api")]

from app_rig import SEARCH, AppRig  # noqa: E402
from conftest import (  # noqa: E402
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    SPOTIFY_CLIENT_ID,
    StepClock,
)
from fakes import FakeService, Internet  # noqa: E402
from fakes.spotify import FakeSpotify  # noqa: E402
from fakes.youtube import FakeYouTube  # noqa: E402
from made_up import LIBRARIES  # noqa: E402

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
        self.seconds_per_search = 0.0
        self.searches_until_stop: int | None = None  # after so many, YouTube never answers again

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "127.0.0.1" and request.url.port in self._pages:
            return await self._pages[request.url.port].handle_async_request(request)
        if request.url.path == SEARCH:
            if self.searches_until_stop is not None:
                if self.searches_until_stop == 0:
                    await asyncio.Event().wait()
                self.searches_until_stop -= 1
            await asyncio.sleep(self.seconds_per_search)
        return await super().handle_async_request(request)


# ---- how far the move is


async def choosing(rig: AppRig) -> None:
    """Nothing is chosen yet, as after the first read."""
    await rig.ready_to_choose()


async def _all_chosen(rig: AppRig) -> None:
    """What the interface proposes: everything, and into the playlists that are there already."""
    await rig.ready_to_choose()
    lists = [
        {"id": one["id"], "mode": "append" if one["same_name"] else "new"}
        for one in (await rig.get("/library"))["lists"]
        if one["movable"] == "yes"
    ]
    await rig.post("/plan", {"lists": lists, "first": [], "country": "TR"})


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


SCENES: dict[str, Callable[[AppRig], Awaitable[None]]] = {
    one.__name__: one for one in (choosing, testing, paused_test, test_check, ready)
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
            print(f"{chosen.scene}, {chosen.library}: {LOCAL}:{rig.settings.port}", flush=True)
            await _serve(rig)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
