import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings
from segue.log import start_log
from segue.signin import SignIns

SPOTIFY_CLIENT_ID = "spotify-test-client"
GOOGLE_CLIENT_ID = "google-test-client.apps.example"
GOOGLE_CLIENT_SECRET = "google-test-secret"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Without an interface, so that no test depends on whether one was built here."""
    return Settings(
        data_dir=tmp_path / "data", interface_dir=tmp_path / "no-interface", app_secret_key=None
    )


@pytest.fixture
def fixed_clock():  # type: ignore[no-untyped-def]
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    return lambda: moment


class StepClock:
    """A clock the test moves forward by hand."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> StepClock:
    return StepClock()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _redirect(settings: Settings, service: str) -> str:
    return f"http://127.0.0.1:{settings.port}/api/connect/{service}/callback"


@pytest.fixture
def fake_spotify(settings: Settings) -> FakeSpotify:
    fake = FakeSpotify(_redirect(settings, "spotify"))
    fake.add_client(SPOTIFY_CLIENT_ID)
    return fake


@pytest.fixture
def fake_youtube(settings: Settings, clock: StepClock) -> FakeYouTube:
    fake = FakeYouTube(_redirect(settings, "youtube"), clock)
    fake.add_client(GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET)
    return fake


@pytest.fixture
def internet(settings: Settings, fake_spotify: FakeSpotify, fake_youtube: FakeYouTube) -> Internet:
    """Each fake answers for the hosts in Settings. Any other host fails the test."""

    def host(url: str) -> str:
        return urlparse(url).hostname or ""

    return Internet(
        {
            host(settings.spotify_accounts_url): fake_spotify,
            host(settings.spotify_api_url): fake_spotify,
            host(settings.google_authorize_url): fake_youtube,
            host(settings.google_oauth_url): fake_youtube,
            host(settings.youtube_api_url): fake_youtube,
        }
    )


@pytest.fixture
def http(internet: Internet) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=internet)


@pytest.fixture
def real_log() -> Iterator[StringIO]:
    """What Segue writes when it runs, line for line."""
    root, others = logging.getLogger(), [logging.getLogger(name) for name in ("segue", "uvicorn")]
    handlers, levels = root.handlers[:], [one.level for one in (root, *others)]
    written = StringIO()
    start_log(written)
    yield written
    root.handlers[:] = handlers
    for logger, level in zip((root, *others), levels, strict=True):
        logger.setLevel(level)


async def connect_spotify(sign_ins: SignIns, internet: Internet) -> None:
    """Sign in to the fake Spotify the way a browser would."""
    address = sign_ins.begin("spotify", SPOTIFY_CLIENT_ID, None)
    response = await internet.handle_async_request(httpx.Request("GET", address))
    query = parse_qs(urlparse(response.headers["location"]).query)
    await sign_ins.finish("spotify", query["state"][0], query["code"][0])


async def connect_youtube(sign_ins: SignIns, internet: Internet) -> None:
    """Sign in to the fake Google the way a browser would."""
    address = sign_ins.begin("youtube", GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET)
    response = await internet.handle_async_request(httpx.Request("GET", address))
    query = parse_qs(urlparse(response.headers["location"]).query)
    await sign_ins.finish("youtube", query["state"][0], query["code"][0])
