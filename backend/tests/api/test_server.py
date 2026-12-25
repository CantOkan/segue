"""The event stream, the log and stopping, with a real server on a port of this computer."""

import asyncio
import json
import os
import re
import signal
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import StringIO
from pathlib import Path
from time import monotonic
from typing import Any

import fastapi.routing
import httpx
import pytest
from app_rig import ARTIST, AppRig, open_app, tunes, until
from conftest import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, SPOTIFY_CLIENT_ID, StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

import segue.main
from segue.__main__ import STOP_WITHIN, Server
from segue.config import Settings
from segue.targets.base import Limits
from segue.targets.youtube import YouTube

pytestmark = pytest.mark.anyio

EVENTS = "/api/migration/events"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", app_secret_key=None, port=free_port())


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


@asynccontextmanager
async def served(
    rig: AppRig,
) -> AsyncIterator[tuple[Server, asyncio.Task[None], httpx.AsyncClient]]:
    """The app of the rig on its port. The rig itself starts and stops the worker."""
    server = Server(rig.app, rig.settings.port)
    server.config.lifespan = "off"
    running = asyncio.create_task(server.serve())
    address = f"http://127.0.0.1:{rig.settings.port}"
    try:
        async with httpx.AsyncClient(base_url=address) as client:
            await until(lambda: server.started)
            yield server, running, client
    finally:
        server.should_exit = True
        await running


class Page:
    """Reads an event stream, as an open page does."""

    def __init__(self, response: httpx.Response) -> None:
        self._lines = response.aiter_lines()

    async def line(self) -> str:
        async with asyncio.timeout(5):
            while not (line := await anext(self._lines)):
                pass
            return line

    async def event(self) -> dict[str, Any]:
        line = await self.line()
        assert line.startswith("data: ")
        return json.loads(line.removeprefix("data: "))  # type: ignore[no-any-return]


async def test_the_stream_begins_with_the_state_and_goes_on(rig: AppRig) -> None:
    rig.likes(tunes(6))
    await rig.ready_to_choose()
    async with served(rig) as (_, _, client), client.stream("GET", EVENTS) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        page = Page(response)
        assert await page.event() == {"type": "state", "state": "choosing", "reason": None}
        await rig.post("/migration/test")
        assert await page.event() == {"type": "state", "state": "testing", "reason": None}
        seen = []
        while (event := await page.event()) != {
            "type": "state",
            "state": "test_check",
            "reason": None,
        }:
            seen.append(event)
        assert [one for one in seen if one["type"] == "song"] == [
            {"type": "song", "id": rig.track_id(title), "status": "moved"} for title in tunes(5)
        ]
        assert {"type": "allowance"} in seen


async def test_a_paused_move_is_told_with_its_reason(rig: AppRig) -> None:
    rig.change_migration(state="paused", pause_reason="signed_out")
    async with served(rig) as (_, _, client), client.stream("GET", EVENTS) as response:
        assert await Page(response).event() == {
            "type": "state",
            "state": "paused",
            "reason": "signed_out",
        }


async def test_a_quiet_stream_is_kept_alive(rig: AppRig, monkeypatch: pytest.MonkeyPatch) -> None:
    assert fastapi.routing._PING_INTERVAL == 15  # seconds
    monkeypatch.setattr(fastapi.routing, "_PING_INTERVAL", 0.02)
    async with served(rig) as (_, _, client), client.stream("GET", EVENTS) as response:
        page = Page(response)
        await page.event()
        for _ in range(3):
            assert (await page.line()).startswith(":")  # a comment
        rig.app.state.events.publish({"type": "allowance"})
        while (line := await page.line()).startswith(":"):
            pass
        assert line == 'data: {"type":"allowance"}'


async def test_a_page_that_is_closed_is_forgotten(rig: AppRig) -> None:
    events = rig.app.state.events
    async with served(rig) as (_, _, client):
        for _ in range(2):
            async with client.stream("GET", EVENTS) as response:
                await Page(response).event()
                await until(lambda: events.subscribers == 1)
            await until(lambda: events.subscribers == 0)


async def test_open_pages_do_not_keep_the_server_from_stopping(rig: AppRig) -> None:
    async with (
        served(rig) as (server, running, client),
        client.stream("GET", EVENTS) as one,
        client.stream("GET", EVENTS) as two,
    ):
        pages = [Page(one), Page(two)]
        for page in pages:
            await page.event()
        began = monotonic()
        server.should_exit = True
        for page in pages:
            with pytest.raises(StopAsyncIteration):  # a clean end, not a broken connection
                await page.line()
        await running
        assert monotonic() - began < STOP_WITHIN


async def test_the_log_of_a_whole_move_has_numbers_but_no_title_name_or_key(
    rig: AppRig, monkeypatch: pytest.MonkeyPatch, real_log: StringIO
) -> None:
    limits = Limits(100, 11 * 50 + 200, 200, 50, 1, "America/Los_Angeles", 5_000)
    monkeypatch.setattr(segue.main, "YOUTUBE_LIMITS", limits)
    monkeypatch.setattr(YouTube, "limits", limits)
    await rig.restart()
    rig.likes(tunes(9))
    rig.likes(["Dreams", "Nowhere"], videos=False)
    rig.unsure_video("Dreams")
    rig.playlist("Holiday Rides", tunes(3))
    google = [httpx.URL(rig.settings.youtube_api_url), httpx.URL(rig.settings.google_oauth_url)]

    def break_once(owner: Any, name: str) -> None:
        """With an error that no part of the app expects."""
        works = getattr(owner, name)

        def breaks(*_: Any) -> None:
            monkeypatch.setattr(owner, name, works)
            raise RuntimeError(f"Tune 6 by {ARTIST}")

        monkeypatch.setattr(owner, name, breaks)

    async with served(rig) as (_, _, client):
        await rig.client.aclose()
        rig.client = client
        await rig.tested()
        break_once(segue.api.migration, "read_shelf")
        await rig.get("/migration/shelf", 500)
        break_once(rig.app.state.youtube, "like")
        await rig.post("/migration/test/answer", {"appeared": True})
        await rig.post("/migration/start")
        await rig.asleep()
        rig.end_nap()  # a minute after the unexpected error
        await until(lambda: rig.app.state.runner.waiting_for == "tomorrow")
        await rig.asleep()
        for url in google:
            rig.internet.break_host(url.host)
        rig.next_day()
        await until(lambda: rig.app.state.runner.waiting_for == "connection")
        for url in google:
            rig.internet.mend_host(url.host)
        await rig.until_state("finished")
        await rig.post(f"/review/{rig.track_id('Dreams')}", {"skip": True})
        await rig.post("/finish")

    log = real_log.getvalue()
    lines = [line.split(": ", 1)[1] for line in log.splitlines() if " segue.worker." in line]
    assert [re.sub(r":\d+$", ":…", line) for line in lines] == [
        "work begins: songs: 0 moved, 11 waiting, 0 review, 0 failed, 0 skipped;"
        " left today: 100 searches, 11 writes",
        "work ends (done): songs: 5 moved, 6 waiting, 0 review, 0 failed, 0 skipped;"
        " left today: 95 searches, 2 writes",
        "the move is now test_check",
        "work begins: songs: 5 moved, 6 waiting, 0 review, 0 failed, 0 skipped;"
        " left today: 95 searches, 2 writes",
        "the worker met an unexpected RuntimeError at segue/worker/writing.py:…",
        "work begins: songs: 5 moved, 6 waiting, 0 review, 0 failed, 0 skipped;"
        " left today: 94 searches, 2 writes",
        "work ends (allowance): songs: 7 moved, 2 waiting, 2 review, 0 failed, 0 skipped;"
        " left today: 87 searches, 0 writes",
        "work begins: songs: 7 moved, 2 waiting, 2 review, 0 failed, 0 skipped;"
        " left today: 100 searches, 11 writes",
        "work ends (connection): songs: 7 moved, 2 waiting, 2 review, 0 failed, 0 skipped;"
        " left today: 100 searches, 11 writes",
        "connected again",
        "work ends (done): songs: 9 moved, 0 waiting, 2 review, 0 failed, 0 skipped;"
        " left today: 100 searches, 9 writes",
        "the move is now checking",
        "the final check begins: songs: 9 moved, 0 waiting, 2 review, 0 failed, 0 skipped;"
        " left today: 100 searches, 9 writes",
        "the final check ends (done): songs: 9 moved, 0 waiting, 2 review, 0 failed, 0 skipped;"
        " left today: 100 searches, 9 writes",
        "the move is now finished",
    ]
    assert "Exception in ASGI application: RuntimeError at segue/api/migration.py:" in log
    forms = [r.form for r in rig.spotify.requests + rig.youtube.requests]
    sent = [value for form in forms for name, value in form.items() if name != "redirect_uri"]
    keys = [GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, SPOTIFY_CLIENT_ID]
    keys += rig.spotify.issued + rig.youtube.issued + sent
    names = ["Tune", "Dreams", "Nowhere", ARTIST, "Holiday", "Listener", "listener-1", "Channel"]
    assert [one for one in keys + names if one in log] == []


async def start_segue(settings: Settings) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "segue",
        env=os.environ
        | {"SEGUE_PORT": str(settings.port), "SEGUE_DATA_DIR": str(settings.data_dir)},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )


async def test_ctrl_c_stops_segue_with_a_page_open(settings: Settings) -> None:
    process = await start_segue(settings)
    address = f"http://127.0.0.1:{settings.port}"
    try:
        async with httpx.AsyncClient(base_url=address) as client, asyncio.timeout(20):
            while True:
                try:
                    assert (await client.get("/api/health")).json() == {"ok": True}
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)
            second = await start_segue(settings)  # the port is taken
            output, _ = await second.communicate()
            assert second.returncode != 0
            assert b"address already in use" in output
            async with client.stream("GET", EVENTS) as response:
                await Page(response).event()
                process.send_signal(signal.SIGINT)
                output, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert process.returncode == 0
    assert re.search(rb"^[\d-]+ [\d:+-]+ INFO uvicorn.error: Finished server process", output, re.M)
    assert b"Traceback" not in output and b"ERROR" not in output


async def test_segue_says_why_it_cannot_start(settings: Settings) -> None:
    settings.data_dir.write_text("")  # a file where the folder should be
    process = await start_segue(settings)
    output, _ = await process.communicate()
    assert process.returncode == 1
    assert output.startswith(b"Segue cannot start: it cannot use its data folder")
    assert b"Traceback" not in output
