"""The event stream and stopping, with a real server on a port of this computer."""

import asyncio
import json
import os
import signal
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from typing import Any

import fastapi.routing
import httpx
import pytest
from app_rig import AppRig, open_app, tunes, until
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.__main__ import STOP_WITHIN, Server
from segue.config import Settings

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
    server.config.log_config = None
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
    assert b"Finished server process" in output
    assert b"Traceback" not in output and b"ERROR" not in output


async def test_segue_says_why_it_cannot_start(settings: Settings) -> None:
    settings.data_dir.write_text("")  # a file where the folder should be
    process = await start_segue(settings)
    output, _ = await process.communicate()
    assert process.returncode == 1
    assert output.startswith(b"Segue cannot start: it cannot use its data folder")
    assert b"Traceback" not in output
