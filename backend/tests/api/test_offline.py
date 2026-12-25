"""Without a way to the internet the user reads what is wrong, and the move goes on by itself."""

from collections.abc import AsyncIterator

import httpx
import pytest
from app_rig import AppRig, open_app, tunes, until, video_id
from conftest import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, SPOTIFY_CLIENT_ID, StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings

pytestmark = pytest.mark.anyio

YOUTUBE = "www.googleapis.com"
GOOGLE = "oauth2.googleapis.com"
SPOTIFY = "api.spotify.com"
SENTENCE = "Segue can't reach YouTube right now. Check this computer's internet connection."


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


@pytest.mark.parametrize("host", [YOUTUBE, GOOGLE])
async def test_a_pasted_link(rig: AppRig, host: str) -> None:
    rig.likes(tunes(5))
    rig.likes(["Unsure"], videos=False)
    rig.unsure_video("Unsure")
    await rig.finished()
    rig.clock.advance(3600)  # a new token is needed
    rig.internet.break_host(host)
    other = {"link": f"https://youtu.be/{video_id('Tune 1')}"}
    path = f"/review/{rig.track_id('Unsure')}"
    assert await rig.refusal(path, other, 503) == SENTENCE
    rig.internet.mend_host(host)
    await rig.post(path, other)


@pytest.mark.parametrize("host", [YOUTUBE, GOOGLE])
async def test_choosing_an_existing_playlist(rig: AppRig, host: str) -> None:
    rig.playlist("Mix", tunes(2))
    rig.youtube.add_playlist("Mix")
    await rig.connect("spotify")
    await rig.read_library()
    await rig.connect("youtube")
    rig.clock.advance(3600)
    rig.internet.break_host(host)
    choice = {"lists": [{"id": rig.list_id("Mix"), "mode": "append"}], "first": []}
    for _ in range(2):  # the second answer is a remembered one
        assert await rig.refusal("/plan", choice, 503) == SENTENCE
    rig.internet.mend_host(host)
    rig.clock.advance(60)
    await rig.post("/plan", choice)


@pytest.mark.parametrize(
    "service,host,code",
    [
        ("spotify", "accounts.spotify.com", "spotify_unreachable"),
        ("spotify", SPOTIFY, "spotify_unreachable"),
        ("youtube", GOOGLE, "youtube_unreachable"),
        ("youtube", YOUTUBE, "youtube_unreachable"),
    ],
)
async def test_connecting(rig: AppRig, service: str, host: str, code: str) -> None:
    await rig.connect("spotify")
    body = {"client_id": SPOTIFY_CLIENT_ID}
    if service == "youtube":
        body = {"client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET}
    address = (await rig.post(f"/connect/{service}", body))["open"]
    there = await rig.internet.handle_async_request(httpx.Request("GET", address))
    rig.internet.break_host(host)
    back = await rig.client.get(there.headers["location"])
    assert back.headers["location"] == f"/setup?problem={code}"


async def test_reading_spotify(rig: AppRig) -> None:
    rig.likes(tunes(1))
    await rig.connect("spotify")
    rig.internet.break_host(SPOTIFY)
    await rig.post("/library/read", status=202)
    await until(lambda: not rig.app.state.reading.running)
    assert (await rig.get("/library"))["problem"] == (
        "Segue can't reach Spotify right now. Check this computer's internet connection."
    )


async def test_the_interface_hears_what_the_move_waits_for(rig: AppRig) -> None:
    rig.likes(tunes(7))
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    seen: list[str | None] = []
    rig.internet.break_host(YOUTUBE)

    def look(seconds: float) -> None:
        if seconds == 60:
            seen.append(rig.app.state.runner.waiting_for)
        if len(seen) == 20:
            rig.internet.mend_host(YOUTUBE)

    rig.on_sleep = look
    await rig.post("/migration/start")
    await until(lambda: len(seen) > 5)
    move = await rig.get("/migration")
    assert (move["state"], move["pause_reason"]) == ("running", None)
    assert move["waiting_for"] == "connection"
    await rig.until_state("finished")
    assert set(seen) == {"connection"}
    assert (await rig.get("/migration"))["waiting_for"] is None
    assert len(rig.sent_likes()) == 7
