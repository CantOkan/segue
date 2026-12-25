"""The whole app over HTTP, with its own worker, the fake Spotify, Google and YouTube, and a clock
that the test moves from one day to the next."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import fakes.base
import httpx
from conftest import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, SPOTIFY_CLIENT_ID, StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify, song
from fakes.youtube import FakePlaylist, FakeVideo, FakeYouTube
from fastapi import FastAPI
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from segue.allowance.ledger import Allowance
from segue.config import Settings
from segue.main import create_app
from segue.models import Match, Migration, SourceList, Track, Write

ARTIST = "Paper Lanterns"  # invented
NAP = 60  # the worker's sleep between two days; every other one only moves the clock
RATE = "/youtube/v3/videos/rate"
SEARCH = "/youtube/v3/search"
PLAYLISTS = "/youtube/v3/playlists"
ITEMS = "/youtube/v3/playlistItems"
VIDEOS = "/youtube/v3/videos"

# What /connections says before the first sign-in and after a clean-up.
NOTHING_CONNECTED = [
    {"service": service, "account_name": None, "status": None, "has_keys": False}
    for service in ("spotify", "youtube")
]


def tunes(count: int) -> list[str]:
    return [f"Tune {n}" for n in range(1, count + 1)]


def video_id(title: str) -> str:
    """The ID of a song's video. As long as a real one, so that it works in a link."""
    return title.replace(" ", "-").ljust(11, "_")[:11]


class AppRig:
    def __init__(
        self,
        settings: Settings,
        clock: StepClock,
        http: httpx.AsyncClient,
        internet: Internet,
        spotify: FakeSpotify,
        youtube: FakeYouTube,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.http = http
        self.internet = internet
        self.spotify = spotify
        self.youtube = youtube
        self.answers: list[str] = []  # every answer of the app, with its headers
        self.on_sleep: Callable[[float], None] | None = None
        self._napping = 0
        self._new_day = asyncio.Event()
        self.app: FastAPI
        self.client: httpx.AsyncClient
        self._life: AbstractAsyncContextManager[Any]

    # ---- the app

    async def start(self) -> None:
        """A new app on the same data directory."""
        self._napping = 0  # a crash leaves this behind
        self.app = create_app(self.settings, clock=self.clock, sleep=self.sleep, http=self.http)
        self._life = self.app.router.lifespan_context(self.app)
        await self._life.__aenter__()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url=f"http://127.0.0.1:{self.settings.port}",
            event_hooks={"response": [self._keep]},
        )

    async def stop(self) -> None:
        await self.client.aclose()
        await self._life.__aexit__(None, None, None)

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def _keep(self, response: httpx.Response) -> None:
        await response.aread()
        self.answers.append(f"{response.headers}\n{response.text}")

    async def sleep(self, seconds: float) -> None:
        if self.on_sleep is not None:
            self.on_sleep(seconds)
        if seconds < NAP or self.app.state.runner.waiting_for == "connection":
            self.clock.advance(seconds)
            await asyncio.sleep(0)
            return
        self._napping += 1
        try:
            await self._new_day.wait()
        finally:
            self._napping -= 1

    async def asleep(self) -> None:
        """Until the worker waits for the next day."""
        await until(lambda: self.is_napping)

    @property
    def is_napping(self) -> bool:
        return self._napping > 0

    @property
    def is_idle(self) -> bool:
        """Whether the worker has nothing under way."""
        return self.app.state.runner._idle.is_set()  # type: ignore[no-any-return]

    @property
    def has_crashed(self) -> bool:
        """Whether the worker is gone. Also true for a moment after the start."""
        return self.app.state.runner._loop is None

    def next_day(self) -> None:
        """The allowance starts again, and the worker notices."""
        self.clock.now = self.allowance.next_reset()
        self.end_nap()

    def end_nap(self) -> None:
        """The minute is over, whatever the clock says now."""
        waiting, self._new_day = self._new_day, asyncio.Event()
        waiting.set()

    @property
    def sessions(self) -> sessionmaker[Session]:
        return self.app.state.sessions  # type: ignore[no-any-return]

    @property
    def allowance(self) -> Allowance:
        return self.app.state.allowance  # type: ignore[no-any-return]

    # ---- talking to it

    async def get(self, path: str, status: int = 200, **params: str) -> Any:
        response = await self.client.get(f"/api{path}", params=params)
        assert response.status_code == status, response.text
        return response.json()

    async def post(self, path: str, body: Any = None, status: int = 200) -> Any:
        body = await self._agreed(path, body)
        response = await self.client.post(f"/api{path}", json=body)
        assert response.status_code == status, response.text
        return response.json()

    async def refusal(self, path: str, body: Any = None, status: int = 409) -> str:
        """The sentence that says why this is not possible."""
        answer = await self.post(path, body, status)
        assert set(answer) == {"detail"}
        assert isinstance(answer["detail"], str)
        return answer["detail"]

    async def _agreed(self, path: str, body: Any) -> Any:
        """Unless the test says otherwise, the user has just read what starts now."""
        if body is None and path in ("/migration/test", "/migration/start"):
            return {"version": (await self.get("/migration/test"))["version"]}
        return body

    async def connect(self, service: str) -> None:
        """Sign in the way a browser does."""
        body = {"client_id": SPOTIFY_CLIENT_ID}
        if service == "youtube":
            body = {"client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET}
        address = (await self.post(f"/connect/{service}", body))["open"]
        there = await self.internet.handle_async_request(httpx.Request("GET", address))
        back = await self.client.get(there.headers["location"])
        assert back.headers["location"] == "/setup"

    async def read_library(self) -> dict[str, Any]:
        await self.post("/library/read", status=202)
        while (library := await self.get("/library"))["reading"] is not None:
            await asyncio.sleep(0.001)
        assert library["problem"] is None
        return library  # type: ignore[no-any-return]

    async def choose(self, *names: str, first: Sequence[str] = (), **modes: str) -> dict[str, Any]:
        """Plan the move of these lists. The mode is "new" unless given by name."""
        body = {
            "lists": [{"id": self.list_id(n), "mode": modes.get(n, "new")} for n in names],
            "first": [self.list_id(name) for name in first],
            "country": None,
        }
        return await self.post("/plan", body)  # type: ignore[no-any-return]

    async def at_once(self, *requests: tuple[str, Any]) -> list[tuple[int, Any]]:
        """Post all of these at the same time. The status and the answer of each."""
        agreed = [(path, await self._agreed(path, body)) for path, body in requests]
        answers = await asyncio.gather(
            *(self.client.post(f"/api{path}", json=body) for path, body in agreed)
        )
        return [(answer.status_code, answer.json()) for answer in answers]

    async def state(self) -> str:
        return (await self.get("/migration"))["state"]  # type: ignore[no-any-return]

    async def until_state(self, state: str) -> None:
        await until(lambda: self.migration().state == state)
        await self.app.state.runner.idle()

    async def statuses(self) -> dict[str, str]:
        """The status of each song on the shelf by its title."""
        shelf = await self.get("/migration/shelf")
        songs = [one for board in shelf["boards"] for one in board["songs"]]
        assert len({one["id"] for one in songs}) == len(songs)
        return {one["title"]: one["status"] for one in songs}

    # ---- what Spotify and YouTube hold

    def likes(self, titles: Sequence[str], *, videos: bool = True) -> None:
        for title in titles:
            self.spotify.add_like(self.a_song(title))
        if videos:
            self.videos(*titles)

    def playlist(self, name: str, titles: Sequence[str], *, videos: bool = True) -> None:
        self.spotify.add_playlist(f"sp-{name}", name, [self.a_song(title) for title in titles])
        if videos:
            self.videos(*titles)

    @staticmethod
    def a_song(title: str) -> dict[str, Any]:
        return song(f"sp-{title}", title, (ARTIST,), duration_ms=210_000)

    def videos(self, *titles: str) -> None:
        """A video for each song that the first search finds and accepts."""
        for title in titles:
            if video_id(title) not in self.youtube.videos:
                self.video(title)

    def video(self, title: str, id: str | None = None, **fields: Any) -> FakeVideo:
        fields.setdefault("channel", f"{ARTIST} - Topic")
        fields.setdefault("description", f"Provided to YouTube by Label\n\n{title} · {ARTIST}\n\n")
        return self.youtube.add_video(FakeVideo(id or video_id(title), title, **fields))

    def unsure_video(self, title: str, id: str | None = None) -> FakeVideo:
        """A video of the wrong length on another channel: the song goes to review with it."""
        return self.video(title, id, channel=f"{ARTIST} on file", description="", duration="PT9M")

    def on_youtube(self, name: str) -> list[str]:
        """The videos of the one playlist with this name, in order."""
        return [item.video_id for item in self.youtube_playlist(name).items]

    def youtube_playlist(self, name: str) -> FakePlaylist:
        (found,) = [one for one in self.youtube.playlists.values() if one.title == name]
        return found

    def sent_likes(self) -> list[str]:
        """The videos in the order in which likes were sent, repeats included."""
        return [r.query["id"] for r in self.youtube.requests_to(RATE)]

    def calls(self, path: str, method: str = "GET") -> int:
        return sum(1 for r in self.youtube.requests_to(path) if r.method == method)

    def at_next(self, path: str, act: Callable[[], Awaitable[object]], method: str = "GET") -> None:
        """Do this once, when YouTube has handled the next such request but the app that sent it
        does not have the answer yet."""
        handle = self.internet.handle_async_request

        async def watched(request: httpx.Request) -> httpx.Response:
            answer = await handle(request)
            if (request.url.path, request.method) == (path, method):
                self.internet.handle_async_request = handle  # type: ignore[method-assign]
                await act()
            return answer

        self.internet.handle_async_request = watched  # type: ignore[method-assign]

    # ---- the database

    def migration(self) -> Migration:
        with self.sessions() as session:
            return session.get_one(Migration, 1)

    def change_migration(self, **values: Any) -> None:
        with self.sessions.begin() as session:
            migration = session.get_one(Migration, 1)
            for name, value in values.items():
                setattr(migration, name, value)

    def list_id(self, name: str) -> int:
        name = "Liked Songs" if name == "likes" else name
        with self.sessions() as session:
            return session.scalars(
                select(SourceList.id)
                .where(SourceList.name == name, SourceList.in_library)
                .order_by(SourceList.id)
            ).all()[0]

    def source_list(self, name: str) -> SourceList:
        with self.sessions() as session:
            return session.get_one(SourceList, self.list_id(name))

    def track_id(self, title: str) -> int:
        with self.sessions() as session:
            return session.scalars(select(Track.id).where(Track.title == title)).one()

    def handled_on(self, title: str) -> date | None:
        with self.sessions() as session:
            return session.scalars(select(Track.handled_on).where(Track.title == title)).one()

    def match(self, title: str) -> Match:
        with self.sessions() as session:
            return session.get_one(Match, self.track_id(title))

    def writes(self, title: str | None = None, kind: str | None = None) -> list[Write]:
        query = select(Write).order_by(Write.id)
        if title is not None:
            query = query.where(Write.track_id == self.track_id(title))
        if kind is not None:
            query = query.where(Write.kind == kind)
        with self.sessions() as session:
            return list(session.scalars(query))

    def write(self, title: str, kind: str) -> Write:
        (found,) = self.writes(title, kind)
        return found

    # ---- shortcuts through a move

    async def ready_to_choose(self) -> None:
        await self.connect("spotify")
        await self.connect("youtube")
        await self.read_library()

    async def tested(self) -> None:
        """Up to the question whether the five songs appeared."""
        await self.ready_to_choose()
        await self.post("/migration/test")
        await self.until_state("test_check")

    async def started(self) -> None:
        """The full move is on. Nothing says how far it is."""
        await self.tested()
        await self.post("/migration/test/answer", {"appeared": True})
        await self.post("/migration/start")

    async def finished(self) -> None:
        await self.started()
        await self.until_state("finished")


async def until(condition: Callable[[], bool], seconds: float = 10) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.001)


@asynccontextmanager
async def open_app(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    spotify: FakeSpotify,
    youtube: FakeYouTube,
) -> AsyncIterator[AppRig]:
    rig = AppRig(settings, clock, http, internet, spotify, youtube)
    # Each answer of the fakes takes 10 ms, which adds up over several days.
    quick = SimpleNamespace(sleep=lambda _: asyncio.sleep(0))
    with patch.object(fakes.base, "asyncio", quick):
        await rig.start()
        try:
            yield rig
        finally:
            await rig.stop()


@contextmanager
def counted_statements(sessions: sessionmaker[Session]) -> Iterator[list[str]]:
    """Collects the SQL statements that are sent while the block runs."""
    engine = sessions.kw["bind"]
    assert isinstance(engine, Engine)
    seen: list[str] = []

    def note(_c: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", note)
