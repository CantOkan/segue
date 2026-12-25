"""The real app over the fakes, served to a real browser. For `scenes` and `e2e_app`.

Spotify and Google are the fakes of the tests, for the browser as well: their sign-in pages are on
two more ports of this computer. Any other host is an error, so nothing here can reach the real
ones.
"""

import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
import uvicorn
from starlette.types import ASGIApp

# So that this works from any folder, and with "python -m" too.
_HERE = Path(__file__).parent
sys.path[:0] = [str(_HERE), str(_HERE / "api")]

from app_rig import NAP, RATE, SEARCH, AppRig  # noqa: E402
from app_rig import until as until  # noqa: E402
from conftest import (  # noqa: E402
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    SPOTIFY_CLIENT_ID,
    StepClock,
)
from fakes import FakeService, Internet  # noqa: E402
from fakes.spotify import FakeSpotify  # noqa: E402
from fakes.youtube import FakeYouTube  # noqa: E402

from segue.config import Settings  # noqa: E402

SPOTIFY_PAGES = 8322
GOOGLE_PAGES = 8323
LOCAL = "http://127.0.0.1"


class LiveClock(StepClock):
    """Goes on by itself, from wherever a scene has put it."""

    def __init__(self, start: datetime | None = None) -> None:
        """`start`: what time it is now for whoever looks at the app, if it is not the real one."""
        opened = datetime.now(UTC)
        self._from_real = timedelta(0) if start is None else start - opened
        self._ahead = timedelta(0)

    @property
    def present(self) -> datetime:
        """The time without the steps."""
        return datetime.now(UTC) + self._from_real

    @property
    def now(self) -> datetime:
        return self.present + self._ahead

    @now.setter
    def now(self, moment: datetime) -> None:
        self._ahead = moment - self.present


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
        self.spotify_host = urlparse(settings.spotify_api_url).hostname or ""
        self.youtube_host = urlparse(settings.youtube_api_url).hostname or ""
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
        if self.is_spotify_silent and request.url.host == self.spotify_host:
            await asyncio.Event().wait()
        return await super().handle_async_request(request)


class LiveRig(AppRig):
    clock: LiveClock
    internet: SlowInternet

    async def sleep(self, seconds: float) -> None:
        """Whoever looks at a missing connection has time for it."""
        if seconds == NAP and self.app.state.runner.waiting_for == "connection":
            await asyncio.sleep(seconds)
        else:
            await super().sleep(seconds)


@asynccontextmanager
async def open_live_app(
    fill: Callable[[AppRig], None], data_dir: Path, clock: LiveClock
) -> AsyncIterator[LiveRig]:
    """A new app before the first sign-in. `fill` puts the library of Jane Doe on the fakes."""
    settings = Settings(
        data_dir=data_dir,
        app_secret_key=None,
        spotify_accounts_url=f"{LOCAL}:{SPOTIFY_PAGES}",
        google_authorize_url=f"{LOCAL}:{GOOGLE_PAGES}/o/oauth2/v2/auth",
    )
    back = f"{LOCAL}:{settings.port}/api/connect"
    spotify = FakeSpotify(f"{back}/spotify/callback")
    spotify.account["display_name"] = "Jane Doe"
    spotify.add_client(SPOTIFY_CLIENT_ID)
    youtube = FakeYouTube(f"{back}/youtube/callback", clock)
    youtube.channel = {"id": "UC-jane-doe", "title": "Jane Doe"}
    youtube.add_client(GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET)
    internet = SlowInternet(settings, spotify, youtube)
    async with httpx.AsyncClient(transport=internet) as http:
        rig = LiveRig(settings, clock, http, internet, spotify, youtube)
        fill(rig)
        await rig.start()
        try:
            yield rig
        finally:
            await rig.stop()


class _Quiet(uvicorn.Server):
    """Leaves Ctrl+C to somebody else."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@asynccontextmanager
async def serving(apps: dict[int, ASGIApp]) -> AsyncIterator[None]:
    """Serves each of these on its port of 127.0.0.1."""
    configs = [
        uvicorn.Config(app, port=port, interface="asgi3", lifespan="off", log_level="warning")
        for port, app in apps.items()
    ]
    servers = [_Quiet(one) for one in configs]
    running = [asyncio.create_task(one.serve()) for one in servers]
    try:
        yield
    finally:
        for one in servers:
            one.should_exit = True
        await asyncio.gather(*running)
