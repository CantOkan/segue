"""Whole random moves over HTTP, from the first sign-in to the end of the final check. In the end
YouTube has to hold what Spotify holds, and the report has to say what is really there.

On the way there are crashes, lost answers, hours without a connection, refusals, days with a small
allowance, late decisions, and songs that come and go on Spotify; in some moves also a clock that
jumps, videos and playlists that are removed on YouTube, and a user who cancels Spotify. The number
of the test decides everything, so a move that goes wrong goes wrong again.
SEGUE_RANDOM_MOVES=1000-4000 plays others than usual, and SEGUE_ALL_TROUBLES=1 has every kind of
trouble in each of them, except that Spotify is cancelled in every second one.
"""

import asyncio
import contextlib
import os
import random
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import anyio.to_thread
import httpx
import pytest
from app_rig import AppRig, open_app, tunes, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakePlaylist, FakeVideo, FakeYouTube, SimulatedCrash
from sqlalchemy import select

import segue.main
import segue.targets.youtube
from segue.config import Settings
from segue.models import AllowanceDay, ByHandItem, Match, SourceList, Track
from segue.sources.base import Library
from segue.targets.base import Limits
from segue.worker import final_check

pytestmark = pytest.mark.anyio

FIRST, LAST = map(int, os.environ.get("SEGUE_RANDOM_MOVES", "0-60").split("-"))
ALL_TROUBLES = os.environ.get("SEGUE_ALL_TROUBLES") == "1"

GOOD = tunes(8)  # the search finds the right video
UNSURE = ["Dream 1", "Dream 2"]  # it finds one that the user has to look at
UNKNOWN = ["Ghost 1"]  # it finds nothing
TITLES = [*GOOD, *UNSURE, *UNKNOWN]
TWINS = GOOD[:2]  # Spotify has each of these twice, as two songs, and YouTube once
OTHER = " x"  # ends the title of the second video of each song, which the user chooses by its link

LINES = (
    "videos.rate",
    "playlistItems.insert",
    "playlists.insert",
    "search.list",
    "videos.list",
    "playlistItems.list",
    "playlists.list",
    "videos.getRating",
)
TROUBLES = (
    *("none", "crash", "crash", "crash", "lose", "lose", "error", "hide", "off", "conflict"),
    *("no connection", "no connection"),
)
OUTAGES = (90, 700, 700, 3 * 3600, 26 * 3600)  # seconds
JUMPS = (600, 5 * 3600, 2 * 86400 + 1234, 31 * 86400)  # seconds
CALIFORNIA = ZoneInfo("America/Los_Angeles")


class Outage:
    """For a while, no connection to these hosts can be opened, or only now and then."""

    def __init__(self, random: random.Random) -> None:
        self._random = random
        self.where = random.choice(["spotify", "google", "google", ""])  # "" is everywhere
        self.seconds = random.choice(OUTAGES)
        self._is_flaky = random.random() < 0.4
        self._after = random.randint(0, 12)  # requests
        self._ends: datetime | None = None
        self.error = random.choice([httpx.ConnectError, httpx.ConnectTimeout])

    def meets(self, request: httpx.Request, now: datetime) -> bool:
        if self.where not in request.url.host:
            return False
        if self._after > 0:
            self._after -= 1
            return False
        self._ends = self._ends or now + timedelta(seconds=self.seconds)
        return now < self._ends and not (self._is_flaky and self._random.random() < 0.5)


class Line(httpx.AsyncBaseTransport):
    """The app's way to the internet. Counts what YouTube receives on each allowance day."""

    def __init__(self, internet: Internet, clock: StepClock) -> None:
        self._internet = internet
        self._clock = clock
        self.received: dict[date, Counter[str]] = defaultdict(Counter)
        self.then: tuple[int, Callable[[], Any]] | None = None  # after so many requests, do this
        self._outage: Outage | None = None

    def cut(self, outage: Outage | None) -> None:
        self._outage = outage

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._outage is not None and self._outage.meets(request, self._clock.now):
            raise self._outage.error("no way", request=request)
        path = request.url.path
        if path.startswith("/youtube/v3") and not path.endswith("/channels"):
            day = (self._clock.now - timedelta(minutes=5)).astimezone(CALIFORNIA).date()
            kind = "writes" if request.method == "POST" else "reads"
            self.received[day]["searches" if path.endswith("/search") else kind] += 1
            await self._do_what_is_due()
        return await self._internet.handle_async_request(request)

    async def _do_what_is_due(self) -> None:
        if self.then is not None:
            left, act = self.then
            self.then = (left - 1, act) if left > 1 else None
            if left <= 1:
                await act()


@dataclass(frozen=True)
class SpotifyThen:
    """What Spotify held when the app read all of it."""

    began: datetime | None  # None: before the move
    likes: list[dict[str, Any]]
    playlists: list[tuple[str, str, list[dict[str, Any]]]]  # ID, name and songs

    @classmethod
    def of(cls, spotify: FakeSpotify, began: datetime | None = None) -> "SpotifyThen":
        playlists = [(one.id, one.name, list(one.items)) for one in spotify.playlists]
        return cls(began, [song for _, song in spotify.likes], playlists)


class RandomMove:
    def __init__(self, rig: AppRig, line: Line, seed: int) -> None:
        self.rig = rig
        self.line = line
        self.random = random.Random(seed)
        self.log: list[object] = [("seed", seed)]  # what was done, to tell when the end is wrong
        self.changed: set[str] = set()  # songs that got another video, or whose video was removed
        self.happened: set[str] = set()
        self.has_jumps = self.sometimes(0.4) or ALL_TROUBLES
        self.has_removals = self.sometimes(0.4) or ALL_TROUBLES
        self.spotify_can_end = self.sometimes(0.5 if ALL_TROUBLES else 0.3)
        self.is_spotify_over = False
        self.last_read: SpotifyThen
        # What the user had on YouTube before: the playlist, and how often each song was in it.
        self.before: dict[str, tuple[FakePlaylist, Counter[str]]] = {}
        self.late_playlists = 0

    def sometimes(self, share: float) -> bool:
        return self.random.random() < share

    def say(self, *what: object) -> None:
        self.log.append(what)

    # ---- the library

    def some_songs(self, least: int, most: int) -> list[dict[str, Any]]:
        songs = [self.rig.a_song(title) for title in TITLES]
        songs += [{**self.rig.a_song(title), "id": f"sp-{title}-twin"} for title in TWINS]
        return [self.random.choice(songs) for _ in range(self.random.randint(least, most))]

    def fill(self) -> list[str]:
        """Songs on Spotify, and what is on YouTube already. Returns the names of the lists."""
        rig = self.rig
        rig.videos(*GOOD)
        for title in UNSURE:
            rig.unsure_video(title)
        for title in TITLES:
            name = f"{title}{OTHER}"
            rig.youtube.add_video(FakeVideo(video_id(name), name, "Somebody else"))
        for song in {song["id"]: song for song in self.some_songs(0, 8)}.values():
            rig.spotify.add_like(song)
        for name in ["Mix", "Gym", "Car"][: self.random.randint(0, 3)]:
            rig.spotify.add_playlist(f"sp-{name}", name, self.some_songs(1, 9))
            there = self.random.choices(GOOD, k=self.random.randint(0, 3))
            existing = rig.youtube.add_playlist(name, video_ids=tuple(map(video_id, there)))
            self.before[name] = existing, Counter(there)
        return (["likes"] if rig.spotify.likes else []) + list(self.before)

    async def choose(self, names: list[str]) -> None:
        if len(names) > 1 and self.sometimes(0.3):
            names = self.random.sample(names, len(names) - 1)
        first = self.random.sample(names, self.random.randint(0, len(names)))
        modes = {n: self.random.choice(["new", "append"]) for n in names if n != "likes"}
        lists = {p.name: [song["id"] for song in p.items] for p in self.rig.spotify.playlists}
        self.say("likes", [song["id"] for _, song in self.rig.spotify.likes], "lists", lists)
        self.say("there", {name: dict(songs) for name, (_, songs) in self.before.items()})
        self.say("chosen", names, modes, "first", first)
        await self.rig.choose(*names, first=first, **modes)
        self.last_read = SpotifyThen.of(self.rig.spotify)

    # ---- what happens on the way

    def make_trouble(self) -> None:
        youtube, what = self.rig.youtube, self.random.choice(TROUBLES)
        self.say("trouble", what)
        if what == "crash":
            write = youtube.writes_applied + self.random.randint(1, 6)
            youtube.crash_on(write, self.random.choice(["before", "after"]))
        elif what == "lose":
            youtube.lose_next_answer()
        elif what == "error":
            line, times = self.random.choice(LINES), self.random.randint(1, 9)
            youtube.fail_next_call(line, 500, "backendError", times=times)
        elif what == "hide":  # nobody can look for a playlist whose answer was lost
            times = self.random.randint(3, 20)
            youtube.fail_next_call("playlists.list", 500, "backendError", times=times)
        elif what == "off":
            times = self.random.randint(1, 2)
            youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=times)
        elif what == "conflict":
            times = self.random.randint(1, 3)
            youtube.fail_next_call("playlistItems.insert", 409, "SERVICE_UNAVAILABLE", times=times)
        elif what == "no connection":
            outage = Outage(random.Random(self.random.random()))
            self.say("to", outage.where or "anywhere", "for", outage.seconds)
            self.line.cut(outage)
        if self.sometimes(0.2):
            requests = self.random.randint(1, 30)
            self.say("pause after", requests)
            self.line.then = requests, lambda: self.rig.client.post("/api/migration/pause")

    async def decide(self) -> None:
        """The user looks at some of what needs a decision, and at some that is skipped."""
        for place, share in (("/review", 0.7), ("/skipped", 0.2)):
            for song in await self.rig.get(place):
                if self.sometimes(share):
                    await self._decide_about(song, can_skip=place == "/review")
        failed = await self.rig.get("/failures")
        if failed and self.sometimes(0.7):
            self.say("retry", {one["title"]: _kinds(one) for one in failed})
            await self.rig.client.post("/api/failures/retry", json={"track_ids": []})
        for song in await self.rig.get("/failures"):
            if self.sometimes(0.6):
                await self._use(song, None if self.sometimes(0.2) else f"{song['title']}{OTHER}")

    async def _decide_about(self, song: dict[str, Any], *, can_skip: bool) -> None:
        way = self.random.random()
        if way < 0.5 and song["candidates"]:
            choice = {"video_id": song["candidates"][0]["video_id"]}
            self.say("decided", song["title"], choice)
            await self.rig.client.post(f"/api/review/{song['track_id']}", json=choice)
        elif way < 0.85:
            await self._use(song, f"{song['title']}{OTHER}")
        elif can_skip:
            await self._use(song, None)

    async def _use(self, song: dict[str, Any], video: str | None) -> None:
        """Paste the link of this video, or skip the song."""
        self.changed.add(song["title"])
        choice = {"link": f"https://youtu.be/{video_id(video)}"} if video else {"skip": True}
        answer = await self.rig.client.post(f"/api/review/{song['track_id']}", json=choice)
        self.say("pasted" if video else "skipped", song["title"], answer.status_code)

    def change_spotify(self) -> None:
        spotify = self.rig.spotify
        what = self.random.choice(["like", "song", "song", "removal", "playlist", "nothing"])
        if what == "like":
            spotify.add_like(self.some_songs(1, 1)[0])
        elif what == "song" and spotify.playlists:
            songs = self.random.choice(spotify.playlists).items
            songs.insert(0 if self.sometimes(0.3) else len(songs), self.some_songs(1, 1)[0])
        elif what == "removal" and spotify.playlists:
            songs = self.random.choice(spotify.playlists).items
            if len(songs) > 1:
                songs.pop(self.random.randrange(len(songs)))
                self.happened.add("removal on Spotify")
        elif what == "playlist":
            self.late_playlists += 1
            name = f"Late {self.late_playlists}"
            spotify.add_playlist(f"sp-{name}", name, self.some_songs(1, 3))
        self.say("on Spotify", what)

    def end_spotify(self) -> None:
        """The user cancels, now or too early. From now on Spotify refuses everything."""
        spotify, self.is_spotify_over = self.rig.spotify, True
        if self.sometimes(0.5):
            spotify.refuses_everything = True
        else:
            spotify.revoke_all_refresh_tokens()
            spotify.access_tokens.clear()
        self.say("Spotify is over")

    def remove_on_youtube(self) -> None:
        youtube = self.rig.youtube
        what = self.random.choice(["video", "like", "entry", "playlist", "nothing"])
        gone: object = None
        if what == "video" and youtube.videos:
            gone = self.random.choice(sorted(youtube.videos))
            self.changed.add(youtube.videos.pop(str(gone)).title.removesuffix(OTHER))
        elif what == "like" and youtube.likes:
            gone = self.random.choice(sorted(youtube.likes))
            youtube.likes.discard(str(gone))
        elif what == "entry" and (full := [p for p in youtube.playlists.values() if p.items]):
            playlist = self.random.choice(full)
            item = playlist.items.pop(self.random.randrange(len(playlist.items)))
            gone = playlist.title, item.video_id
        elif what == "playlist" and youtube.playlists:
            gone = youtube.playlists.pop(self.random.choice(sorted(youtube.playlists))).title
        if gone is not None:
            self.happened.add("removal on YouTube")
        self.say("removed on YouTube", what, gone)

    # ---- getting on

    async def run_to(self, state: str, *, is_quiet: bool = False) -> None:
        """Until the move is there. All kinds of things happen on the way, unless it is quiet."""
        nights = 0
        async with asyncio.timeout(30):
            while True:
                await asyncio.sleep(0)
                now = self.rig.migration().state
                if self.rig.has_crashed:
                    self.say("crashed")
                    await self._start_again()
                elif now == state and self.rig.is_idle:
                    return
                elif now == "paused":
                    self.say("paused", self.rig.migration().pause_reason)
                    if self.sometimes(0.8):
                        self.rig.youtube._queued.clear()
                    await self.rig.post("/migration/resume")
                elif self.rig.is_napping:
                    nights += 1
                    assert nights < 80, ("the move does not end", self.log)
                    if not is_quiet:
                        await self._have_an_evening()
                    self._end_the_night()

    async def _have_an_evening(self) -> None:
        if self.sometimes(0.5):
            self.make_trouble()
        if self.sometimes(0.5):
            await self.decide()
        if self.sometimes(0.25):
            self.change_spotify()
        if self.has_removals and self.sometimes(0.25):
            self.remove_on_youtube()
        if self.spotify_can_end and self.sometimes(0.1):
            self.end_spotify()
        if self.sometimes(0.15):
            self.say("restart")
            await self._start_again()

    def _end_the_night(self) -> None:
        if self.rig.is_napping and self.has_jumps and self.sometimes(0.4):
            jump = self.random.choice(JUMPS)
            self.say("jump", jump)
            self.rig.clock.advance(jump)
            self.rig.end_nap()
        elif self.rig.is_napping:
            self.rig.next_day()

    async def _start_again(self) -> None:
        with contextlib.suppress(SimulatedCrash):
            await self.rig.stop()
        await self.rig.start()
        while self.rig.has_crashed:  # or rather: has not started yet
            await asyncio.sleep(0)

    async def settle_everything(self) -> None:
        """No more trouble. The user decides about every song, and lets Segue check once more."""
        youtube = self.rig.youtube
        youtube._queued.clear()
        youtube._crash, youtube._lose_answer, self.line.then = None, False, None
        self.line.cut(None)
        has_checked_again = False
        for _ in range(20):
            await self.run_to("finished", is_quiet=True)
            if self.spotify_can_end and not has_checked_again and self.sometimes(0.5):
                self.end_spotify()
            unsettled = await self.rig.get("/review") + await self.rig.get("/failures")
            if not unsettled:
                if has_checked_again:
                    return
                await self.rig.post("/migration/start")
            has_checked_again = not unsettled
            for song in unsettled:
                await self._settle(song)
                await self.run_to("finished", is_quiet=True)
        raise AssertionError(("this is never settled", unsettled, self.log))

    async def _settle(self, song: dict[str, Any]) -> None:
        kinds = _kinds(song) if "reasons" in song else []
        if kinds and "rating_disabled" not in kinds and self.sometimes(0.7):
            self.say("retried", song["title"], kinds)
            await self.rig.post("/failures/retry", {"track_ids": [song["track_id"]]})
            return
        videos = (f"{song['title']}{OTHER}", song["title"])
        there = [video for video in videos if video_id(video) in self.rig.youtube.videos]
        await self._use(song, there[0] if there else None)


def _kinds(song: dict[str, Any]) -> list[str]:
    return [reason["kind"] for reason in song["reasons"]]


# ---- what has to be true in the end


class Ending:
    """Compares what the app says with what YouTube holds."""

    def __init__(self, move: RandomMove, report: dict[str, Any], songs: list[dict[str, Any]]):
        self.move, self.report, self.songs = move, report, songs
        self.rig = move.rig
        with self.rig.sessions() as session:
            chosen = select(SourceList).where(SourceList.selected, SourceList.in_library)
            self.lists = {one.spotify_id: one for one in session.scalars(chosen)}
            of_skipped = select(Track.spotify_id).join(Match, Match.track_id == Track.id)
            self.skipped = set(session.scalars(of_skipped.where(Match.state == "skipped")))
            self.by_hand = set(session.scalars(select(ByHandItem.name)))
            self.charged = {
                day.day: Counter(
                    searches=day.searches, reads=day.read_units, writes=day.write_units // 50
                )
                for day in session.scalars(select(AllowanceDay))
            }

    def because(self, *what: object) -> object:
        return *what, self.report, self.move.log

    def check(self) -> None:
        self._check_report()
        self._check_what_is_said_about_spotify()
        self._check_likes()
        for playlist_id, name, songs in self.move.last_read.playlists:
            if playlist_id in self.lists:
                self._check_playlist(name, songs, self.lists[playlist_id])
            elif name.startswith("Late"):
                assert name in self.by_hand, self.because("untold", name)

    def _check_report(self) -> None:
        report, statuses = self.report, Counter(song["status"] for song in self.songs)
        assert len({song["id"] for song in self.songs}) == len(self.songs), self.because()
        assert statuses.keys() <= {"moved", "skipped"}, self.because(statuses)
        assert report["songs_total"] == len(self.songs), self.because()
        assert report["songs_moved"] == statuses["moved"], self.because(statuses)
        assert report["songs_skipped"] == statuses["skipped"], self.because(statuses)
        assert report["missing"] == 0, self.because()
        assert report["youtube_checked"] is True, self.because()

    def _check_what_is_said_about_spotify(self) -> None:
        began, not_again = self.report["spotify_read_at"], self.report["spotify_not_read_at"]
        read = self.move.last_read
        assert self.report["spotify_checked"] is (read.began is not None), self.because()
        assert (began and datetime.fromisoformat(began)) == read.began, self.because(read.began)
        if self.move.is_spotify_over:
            assert (not_again is None) is (began is None), self.because()
        else:
            assert (began is None, not_again) == (False, None), self.because()
            now = SpotifyThen.of(self.rig.spotify, read.began)
            assert now == read, self.because("not read", now, read)

    def _titles(self, videos: Iterable[str]) -> Counter[str]:
        """How often each song is there. A video that was removed is not a copy of it any more."""
        known = self.rig.youtube.videos
        return Counter(known[one].title.removesuffix(OTHER) for one in videos if one in known)

    def _wanted(self, songs: Sequence[dict[str, Any]]) -> Counter[str]:
        return Counter(song["name"] for song in songs if song["id"] not in self.skipped)

    def _check_likes(self) -> None:
        if "liked" in self.lists:
            wanted = self._wanted(self.move.last_read.likes)
            lost = wanted.keys() - self._titles(self.rig.youtube.likes).keys()
            assert not lost, self.because("likes lost", lost)

    def _check_playlist(self, name: str, songs: list[dict[str, Any]], source: SourceList) -> None:
        move, youtube = self.move, self.rig.youtube
        wanted = self._wanted(songs)
        if not wanted:
            return
        target = youtube.playlists.get(source.target_id or "")
        assert target is not None, self.because("no playlist", name)
        there = self._titles(item.video_id for item in target.items)
        assert there >= wanted, self.because("entries lost", name, wanted - there)
        if move.changed or move.happened:
            return  # what was added before the change is there as well
        existing, before = move.before.get(name, (None, Counter[str]()))
        if source.mode == "append":
            wanted |= before
        assert there <= wanted, self.because("doubled", name, there - wanted)
        made = [p for p in youtube.playlists.values() if p.title == name and p is not existing]
        assert len(made) == (source.mode == "new"), self.because("playlists", name, len(made))

    def check_allowance(self, limits: Limits) -> None:
        """What the app has counted is what YouTube has received, and never too much for a day."""
        # A day on which everything was given back has a row without any use.
        charged, received = (
            {day: +used for day, used in days.items() if +used}
            for days in (self.charged, self.move.line.received)
        )
        assert charged == received, self.because()
        for used in received.values():
            units = used["reads"] * limits.read_cost + used["writes"] * limits.write_cost
            assert used["searches"] <= limits.searches_per_day, self.because(used)
            assert units <= limits.units_per_day, self.because(used)


def watched(add_new: Callable[..., Any], move: RandomMove) -> Callable[..., Any]:
    """The place where the final check saves what it has read. The move remembers what that was."""

    def add_new_and_remember(sessions: Any, library: Library, began: datetime) -> Any:
        reading = add_new(sessions, library, began)
        assert library.complete
        move.last_read = SpotifyThen.of(move.rig.spotify, began)
        return reading

    return add_new_and_remember


@pytest.fixture
def one_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the app does in threads happens at once, so that every step comes in its turn."""

    async def at_once(work: Callable[..., Any], *args: Any, **_options: Any) -> Any:
        await asyncio.sleep(0)
        return work(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", at_once)
    monkeypatch.setattr(asyncio, "to_thread", at_once)


@pytest.fixture
async def line(internet: Internet, clock: StepClock) -> AsyncIterator[Line]:
    yield Line(internet, clock)


@pytest.mark.parametrize("seed", range(FIRST, LAST))
async def test_a_random_move_ends_well(
    settings: Settings,
    clock: StepClock,
    internet: Internet,
    line: Line,
    fake_spotify: FakeSpotify,
    fake_youtube: FakeYouTube,
    one_thread: None,
    monkeypatch: pytest.MonkeyPatch,
    seed: int,
) -> None:
    luck = random.Random(-seed - 1)
    searches, writes = luck.choice([9, 10, 100]), luck.choice([5, 8, 12, 196])
    limits = Limits(searches, writes * 50 + 200, 200, 50, 1, "America/Los_Angeles", 5_000)
    monkeypatch.setattr(segue.main, "YOUTUBE_LIMITS", limits)
    monkeypatch.setattr(segue.targets.youtube.YouTube, "limits", limits)
    http = httpx.AsyncClient(transport=line)
    async with open_app(settings, clock, http, internet, fake_spotify, fake_youtube) as rig:
        move = RandomMove(rig, line, seed)
        move.say("limits", searches, writes)
        if move.has_jumps and move.sometimes(0.5):  # the searches run out bit by bit
            refusals = [move.sometimes(0.5) for _ in range(4)]
            fake_youtube.limit_searches(searches - move.random.randint(0, 5), refusals)
        monkeypatch.setattr(final_check, "_add_new", watched(final_check._add_new, move))
        names = move.fill()
        if not names:
            return
        await rig.ready_to_choose()
        await move.choose(names)
        move.make_trouble()
        await rig.post("/migration/test")
        await move.run_to("test_check")
        await rig.post("/migration/test/answer", {"appeared": True})
        move.make_trouble()
        await rig.post("/migration/start")
        await move.run_to("finished")
        await move.settle_everything()

        shelf = await rig.get("/migration/shelf")
        songs = [song for board in shelf["boards"] for song in board["songs"]]
        ending = Ending(move, (await rig.get("/migration"))["report"], songs)
        ending.check()
        ending.check_allowance(limits)
