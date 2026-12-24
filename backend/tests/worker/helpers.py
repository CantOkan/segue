"""A whole worker on a real database file, with the fake YouTube behind the real adapter."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import date
from itertools import pairwise
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import fakes.base
import httpx
import pytest
from conftest import StepClock, connect_youtube
from fakes import Internet
from fakes.youtube import FakePlaylist, FakeVideo, FakeYouTube
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.allowance.ledger import Allowance
from segue.config import Settings
from segue.crypto import Vault
from segue.db import open_database
from segue.library import save_library
from segue.models import ByHandItem, Candidate, Match, Migration, SourceList, Track, Write
from segue.signin import SignIns
from segue.sources.base import Library, ReadList, Source, SourceSong
from segue.targets.base import Limits
from segue.targets.youtube import YOUTUBE_LIMITS, YouTube
from segue.worker.context import Context
from segue.worker.events import Events
from segue.worker.final_check import Report, final_check
from segue.worker.runner import Runner
from segue.worker.status import SongStatus, song_status

SEARCH = "/youtube/v3/search"
RATINGS = "/youtube/v3/videos/getRating"
RATE = "/youtube/v3/videos/rate"
PLAYLISTS = "/youtube/v3/playlists"
ITEMS = "/youtube/v3/playlistItems"
VIDEOS = "/youtube/v3/videos"

ARTIST = "Paper Lanterns"  # invented
PHRASE = '"Provided to YouTube by"'


def limits(searches: int = 100, writes: int = 196) -> Limits:
    """YouTube's limits with smaller numbers, so that a day ends after a few songs."""
    return Limits(searches, writes * 50 + 200, 200, 50, 1, "America/Los_Angeles", 5_000)


def song(title: str, artist: str = ARTIST) -> SourceSong:
    return SourceSong(f"sp-{title}-{artist}", title, (artist,), "Album", 210_000, None)


def tunes(count: int) -> list[str]:
    """Titles that matching keeps apart: it takes numbers up to 999 for parts of a series."""
    return [f"Tune {n}" for n in range(1, count + 1)]


def a_library(
    likes: list[str] | None = None,
    playlists: dict[str, list[str]] | None = None,
    description: str = "",
) -> Library:
    """What a read of Spotify returns when it holds these titles."""
    lists = [ReadList("liked", "liked", "Liked songs", "", "yes", tuple(map(song, likes or [])))]
    for name, titles in (playlists or {}).items():
        songs = tuple(map(song, titles))
        lists.append(ReadList("playlist", f"sp-{name}", name, description, "yes", songs))
    return Library(tuple(lists), (), complete=True)


class FakeSource:
    """Spotify at the final check. It returns `library`, or raises `error` if there is one."""

    def __init__(self, library: Library) -> None:
        self.library = library
        self.error: Exception | None = None
        self.reads = 0
        self.on_read: Callable[[int], None] | None = None  # called with 1 on the first read

    async def read(self, progress: Callable[[str], None]) -> Library:
        self.reads += 1
        if self.on_read is not None:
            self.on_read(self.reads)
        progress("Reading")
        await asyncio.sleep(0)
        if self.error is not None:
            raise self.error
        return self.library


class Rig:
    def __init__(
        self,
        settings: Settings,
        clock: StepClock,
        http: httpx.AsyncClient,
        internet: Internet,
        fake: FakeYouTube,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.http = http
        self.internet = internet
        self.fake = fake
        self.sessions: sessionmaker[Session] = open_database(settings.data_dir / "segue.db")
        self.sign_ins = SignIns(settings, self.sessions, Vault(settings), http, clock)
        self.sleeps: list[float] = []
        self.on_sleep: Callable[[float], None] | None = None
        self.events = Events()
        self.source: Source | None = None
        self.use(YOUTUBE_LIMITS)

    def use(self, limits: Limits) -> None:
        """A new worker with these limits and the present source, as after a restart."""
        self.allowance_limits = limits
        self.allowance = Allowance(self.sessions, limits, self.clock)
        self.youtube = YouTube(self.settings, self.sign_ins, self.allowance, self.http)
        self.runner = Runner(
            self.sessions,
            self.youtube,
            self.allowance,
            self.clock,
            self.sleep,
            self.events,
            source=self.source,
        )

    def restart(self) -> None:
        """What a crash leaves: the same database file and YouTube, and everything else new."""
        self.sessions.kw["bind"].dispose()
        self.sessions = open_database(self.settings.data_dir / "segue.db")
        self.sign_ins = SignIns(
            self.settings, self.sessions, Vault(self.settings), self.http, self.clock
        )
        self.events = Events()
        self.use(YOUTUBE_LIMITS)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.clock.advance(seconds)
        if self.on_sleep is not None:
            self.on_sleep(seconds)
        await asyncio.sleep(0)

    def next_day(self) -> None:
        self.clock.now = self.allowance.next_reset()

    # ---- the library and what YouTube has

    def library(
        self,
        likes: list[str] | None = None,
        playlists: dict[str, list[str]] | None = None,
        *,
        description: str = "",
        state: str = "running",
        videos: bool = True,
    ) -> None:
        """Save a library, give each of its songs a video on its artist's Topic channel, start."""
        library = a_library(likes, playlists, description)
        save_library(self.sessions, library)
        if videos:
            self._videos_for(library)
        self.set_state(state)

    def on_spotify(
        self, likes: list[str] | None = None, playlists: dict[str, list[str]] | None = None
    ) -> FakeSource:
        """What Spotify holds at the final check, with a video for each song that has none."""
        library = a_library(likes, playlists)
        self._videos_for(library)
        if not isinstance(self.source, FakeSource):
            self.source = FakeSource(library)
            self.use(self.allowance_limits)
        self.source.library = library
        return self.source

    def _videos_for(self, library: Library) -> None:
        for title in dict.fromkeys(song.title for one in library.lists for song in one.songs):
            if self.video_id(title) not in self.fake.videos:
                self.topic_video(title)

    def topic_video(self, title: str, video_id: str | None = None, **fields: Any) -> FakeVideo:
        """A video the first search finds."""
        fields.setdefault("channel", f"{ARTIST} - Topic")
        fields.setdefault(
            "description", f"Provided to YouTube by Test Label\n\n{title} · {ARTIST}\n\n"
        )
        return self.fake.add_video(FakeVideo(video_id or self.video_id(title), title, **fields))

    def plain_video(self, title: str, video_id: str | None = None, **fields: Any) -> FakeVideo:
        """A video that only the second search finds."""
        fields.setdefault("channel", ARTIST)
        return self.fake.add_video(FakeVideo(video_id or self.video_id(title), title, **fields))

    @staticmethod
    def video_id(title: str) -> str:
        return f"v-{title}"

    def append_to(self, name: str, *titles: str) -> FakePlaylist:
        """Let a Spotify playlist go into an existing YouTube playlist that holds these songs."""
        for title in titles:
            if self.video_id(title) not in self.fake.videos:
                self.topic_video(title)
        playlist = self.fake.add_playlist(name, video_ids=tuple(map(self.video_id, titles)))
        with self.sessions.begin() as session:
            session.execute(
                update(SourceList)
                .where(SourceList.name == name)
                .values(mode="append", target_id=playlist.id)
            )
        return playlist

    def on_youtube(self, name: str) -> list[str]:
        """The titles of the songs in the one playlist with this name, in order."""
        found = [p for p in self.fake.playlists.values() if p.title == name]
        assert len(found) == 1
        return [item.video_id.removeprefix("v-") for item in found[0].items]

    def liked(self) -> list[str]:
        """The titles in the order the likes were sent."""
        return [r.query["id"].removeprefix("v-") for r in self.fake.requests_to(RATE)]

    def searches(self) -> list[str]:
        return [r.query["q"] for r in self.fake.requests_to(SEARCH)]

    def writes_to(self, path: str) -> int:
        return sum(1 for r in self.fake.requests_to(path) if r.method == "POST")

    def reads_of(self, path: str) -> int:
        return sum(1 for r in self.fake.requests_to(path) if r.method == "GET")

    # ---- the database

    def set_state(self, state: str) -> None:
        with self.sessions.begin() as session:
            session.execute(update(Migration).values(state=state, pause_reason=None))

    def migration(self) -> tuple[str, str | None]:
        with self.sessions() as session:
            row = session.get(Migration, 1)
            assert row is not None
            return row.state, row.pause_reason

    def report(self) -> dict[str, Any]:
        with self.sessions() as session:
            report = session.scalars(select(Migration.report)).one()
        assert report is not None
        return report

    def test_goal(self) -> int | None:
        with self.sessions() as session:
            return session.scalars(select(Migration.test_goal)).one()

    def track_id(self, title: str) -> int:
        with self.sessions() as session:
            return session.scalars(select(Track.id).where(Track.title == title)).one()

    def status(self, title: str) -> SongStatus:
        with self.sessions() as session:
            return song_status(session, self.track_id(title))

    def handled_on(self, title: str) -> date | None:
        with self.sessions() as session:
            return session.scalars(select(Track.handled_on).where(Track.title == title)).first()

    def match(self, title: str) -> Match:
        with self.sessions() as session:
            match = session.get(Match, self.track_id(title))
            assert match is not None
            return match

    def candidates(self, title: str) -> list[Candidate]:
        with self.sessions() as session:
            return list(
                session.scalars(
                    select(Candidate)
                    .where(Candidate.track_id == self.track_id(title))
                    .order_by(Candidate.rank)
                )
            )

    def writes(self, title: str | None = None, kind: str | None = None) -> list[Write]:
        """Writes in the order they were planned; without a title, those of every song."""
        query = select(Write).order_by(Write.id)
        if title is not None:
            query = query.where(Write.track_id == self.track_id(title))
        if kind is not None:
            query = query.where(Write.kind == kind)
        with self.sessions() as session:
            return list(session.scalars(query))

    def write(self, title: str, kind: str) -> Write:
        found = self.writes(title, kind)
        assert len(found) == 1
        return found[0]

    # ---- what the user does

    def approve(self, title: str, video_id: str | None = None) -> None:
        with self.sessions.begin() as session:
            session.execute(
                update(Match)
                .where(Match.track_id == self.track_id(title))
                .values(
                    state="matched", video_id=video_id or self.video_id(title), decided_by="user"
                )
            )

    def skip(self, title: str) -> None:
        with self.sessions.begin() as session:
            match = session.get(Match, self.track_id(title))
            if match is None:
                match = Match(track_id=self.track_id(title))
                session.add(match)
            match.state = "skipped"

    def retry_failures(self) -> None:
        with self.sessions.begin() as session:
            session.execute(update(Write).where(Write.state == "failed").values(state="waiting"))
            session.execute(update(Match).where(Match.state == "failed").values(state="waiting"))


def around(rig: Rig, patch: pytest.MonkeyPatch, method: str, call: int, act: Any) -> None:
    """Run `act(send)` instead of the given call (1, 2, ...) of one of the target's methods."""
    original = getattr(rig.youtube, method)
    calls = 0

    async def wrapped(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == call:
            return await act(lambda: original(*args))
        return await original(*args)

    patch.setattr(rig.youtube, method, wrapped)


class Listener:
    """Collects events in the background from the moment it is made."""

    def __init__(self, events: Events) -> None:
        self.seen: list[dict[str, Any]] = []
        self._task = asyncio.create_task(self._collect(events.subscribe()))

    async def _collect(self, stream: Any) -> None:
        async for event in stream:
            self.seen.append(event)

    async def stop(self) -> list[dict[str, Any]]:
        for _ in range(3):
            await asyncio.sleep(0)
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        return self.seen


async def until(condition: Callable[[], bool], seconds: float = 30) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.002)


@asynccontextmanager
async def open_rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake: FakeYouTube,
) -> AsyncIterator[Rig]:
    made = Rig(settings, clock, http, internet, fake)
    # Each answer of the fakes takes 10 ms, which adds up here, and the worker never overlaps calls.
    with patch.object(fakes.base, "asyncio", SimpleNamespace(sleep=lambda _: asyncio.sleep(0))):
        await connect_youtube(made.sign_ins, internet)
        yield made
    made.sessions.kw["bind"].dispose()


@asynccontextmanager
async def running(rig: Rig) -> AsyncIterator[None]:
    """The endless loop, for as long as the block lasts. It must not end on its own."""
    task = asyncio.create_task(rig.runner.run_forever())
    await asyncio.sleep(0)
    yield
    assert not task.done()
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def context(rig: Rig) -> Context:
    return Context(rig.sessions, rig.youtube, rig.allowance, rig.clock, rig.sleep, rig.events)


async def check(rig: Rig) -> Report | None:
    return await final_check(context(rig), rig.source)


async def moved(rig: Rig, *args: Any, **kwargs: Any) -> None:
    """A library that was moved completely and is about to be checked."""
    rig.library(*args, **kwargs)
    assert await rig.runner.run_once() == "done"
    rig.set_state("checking")


async def to_the_end(rig: Rig, state: str = "running") -> list[str]:
    """Let the loop run until the move is finished; returns the states it went through.

    A wait is announced with the state it happens in, so equal ones in a row count once.
    """
    listener = Listener(rig.events)
    rig.set_state(state)
    async with running(rig):
        rig.runner.wake()
        await until(lambda: rig.migration()[0] == "finished")
    seen = [event["state"] for event in await listener.stop() if event["type"] == "state"]
    return [new for old, new in pairwise([state, *seen]) if new != old]


def playlist(rig: Rig, name: str) -> FakePlaylist:
    (found,) = [p for p in rig.fake.playlists.values() if p.title == name]
    return found


def unselect(rig: Rig, name: str) -> None:
    with rig.sessions.begin() as session:
        session.execute(update(SourceList).where(SourceList.name == name).values(selected=False))


def by_hand(rig: Rig) -> list[tuple[str, str, str, bool]]:
    with rig.sessions() as session:
        return [(i.kind, i.name, i.detail, i.done) for i in session.scalars(select(ByHandItem))]


def ends(rig: Rig, title: str, kind: str) -> list[tuple[str, str | None]]:
    return [(w.state, w.error_kind) for w in rig.writes(title, kind)]


def asked_for(rig: Rig, path: str = VIDEOS) -> list[set[str]]:
    """The videos of each request for details, or for ratings."""
    return [set(r.query["id"].split(",")) for r in rig.fake.requests_to(path)]
