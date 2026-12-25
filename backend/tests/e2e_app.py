"""The real app over the fakes, for the browser tests in `frontend/e2e`.

    uv run python -m tests.e2e_app

serves http://127.0.0.1:8321 until Ctrl+C, with the interface that "npm run build" has made. What a
test does to the world outside, or to its clock, goes through the addresses under /__test__/. They
exist in this file only, and it is neither in the package nor in the image.
"""

import asyncio
import logging
import signal
import sys
import tempfile
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

sys.path.insert(0, str(Path(__file__).parent))

from live import (  # noqa: E402
    GOOGLE_PAGES,
    LOCAL,
    SPOTIFY_PAGES,
    LiveClock,
    LiveRig,
    open_live_app,
    serving,
)
from made_up import LIBRARIES  # noqa: E402
from scenes import play  # noqa: E402

START = datetime(2027, 1, 11, 12, tzinfo=UTC)  # a Monday, 15:00 in Istanbul
PORT = 8321


class Stage:
    """The app that is served now. Every reset puts a new one in its place."""

    def __init__(self) -> None:
        self.rig: LiveRig
        self._opened = AsyncExitStack[bool | None]()
        self._controls = Starlette(
            routes=[
                Route("/__test__/reset", self._reset, methods=["POST"]),
                Route("/__test__/next-day", self._next_day, methods=["POST"]),
                Route("/__test__/fail-next", self._fail_next, methods=["POST"]),
                Route("/__test__/end-google-access", self._end_google_access, methods=["POST"]),
                Route("/__test__/end-premium", self._end_premium, methods=["POST"]),
                Route("/__test__/go-on", self._go_on, methods=["POST"]),
                Route("/__test__/clock", self._clock),
                Route("/__test__/youtube", self._youtube),
            ]
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        is_control = scope["type"] == "http" and scope["path"].startswith("/__test__/")
        await (self._controls if is_control else self.rig.app)(scope, receive, send)

    async def spotify_pages(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.rig.spotify(scope, receive, send)

    async def google_pages(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.rig.youtube(scope, receive, send)

    async def reset(
        self, library: str = "modest", scene: str | None = None, searches: int | None = None
    ) -> None:
        """A new app with an empty data folder, before the first sign-in or in a scene.

        `searches`: after so many YouTube refuses the rest of the day.
        """
        await self.close()
        folder = self._opened.enter_context(tempfile.TemporaryDirectory(prefix="segue-e2e-"))
        self.rig = await self._opened.enter_async_context(
            open_live_app(LIBRARIES[library], Path(folder) / "data", LiveClock(START))
        )
        if searches is not None:
            self.rig.youtube.limit_searches(searches)
        if scene is not None:
            await play(self.rig, scene)

    async def close(self) -> None:
        await self._opened.aclose()

    async def next_day(self, days: int = 1, was_closed: bool = False) -> None:
        """To the moment at which YouTube's next day begins, or one that is later by days.

        `was_closed`: Segue did not run meanwhile.
        """
        if was_closed:
            await self.rig.stop()
        self.rig.next_day()
        self.rig.clock.now += timedelta(days=days - 1)
        if was_closed:
            await self.rig.start()

    # ---- the addresses

    async def _reset(self, request: Request) -> JSONResponse:
        await self.reset(**await request.json())
        spotify = self.rig.spotify
        likes = [_song(song) for _, song in spotify.likes]  # the oldest first
        # A list, because two playlists can have the same name.
        playlists = [
            {"title": one.name, "songs": [_song(song) for song in one.items]}
            for one in spotify.playlists
        ]
        return self._now(spotify={"likes": likes, "playlists": playlists})

    async def _next_day(self, request: Request) -> JSONResponse:
        await self.next_day(**await request.json())
        return self._now()

    async def _fail_next(self, request: Request) -> JSONResponse:
        """The next call of one endpoint of YouTube gets this error."""
        self.rig.youtube.fail_next_call(**await request.json())
        return self._now()

    async def _end_google_access(self, _request: Request) -> JSONResponse:
        """As if the user had removed Segue at Google, or the permission were too old."""
        self.rig.youtube.revoke_all_refresh_tokens()
        self.rig.youtube.access_tokens.clear()
        return self._now()

    async def _end_premium(self, _request: Request) -> JSONResponse:
        """The user has cancelled Spotify Premium."""
        self.rig.spotify.refuses_everything = True
        return self._now()

    async def _go_on(self, _request: Request) -> JSONResponse:
        """The songs of a scene that stands still move again."""
        self.rig.internet.go_on.set()
        return self._now()

    async def _clock(self, _request: Request) -> JSONResponse:
        return self._now()

    async def _youtube(self, _request: Request) -> JSONResponse:
        """What is on YouTube, in the order in which YouTube has it."""
        youtube = self.rig.youtube
        return JSONResponse(
            {
                "likes": [self._video(one) for one in youtube.like_order if one in youtube.likes],
                "likes_sent": [self._video(one) for one in self.rig.sent_likes()],
                "playlists": [
                    {
                        "title": one.title,
                        "songs": [self._video(item.video_id) for item in one.items],
                    }
                    for one in youtube.playlists.values()
                ],
            }
        )

    def _now(self, **more: Any) -> JSONResponse:
        now, reset = self.rig.clock(), self.rig.allowance.next_reset()
        return JSONResponse({"now": now.isoformat(), "next_reset": reset.isoformat(), **more})

    def _video(self, video_id: str) -> str:
        video = self.rig.youtube.videos[video_id]
        return f"{video.title} by {video.channel.removesuffix(' - Topic')}"


def _song(song: dict[str, Any]) -> str:
    """The same words as for its video, so that a test can compare them."""
    return f"{song['name']} by {song['artists'][0]['name']}"


async def main() -> None:
    # It tells of every refusal, and here each of them was ordered.
    logging.getLogger("segue.targets.youtube").setLevel(logging.ERROR)
    stop = asyncio.Event()
    for one in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(one, stop.set)
    stage = Stage()
    await stage.reset()
    apps = {PORT: stage, SPOTIFY_PAGES: stage.spotify_pages, GOOGLE_PAGES: stage.google_pages}
    try:
        async with serving(apps):
            print(f"{LOCAL}:{PORT}", flush=True)
            await stop.wait()
            await stage.close()  # first, because the servers wait for the streams of open pages
    finally:
        await stage.close()


if __name__ == "__main__":
    asyncio.run(main())
