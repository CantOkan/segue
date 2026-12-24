"""Random moves with everything the user can change before the start: lists, modes, first lists,
videos, and the Spotify account for a while. In the end YouTube has to hold what Spotify does,
whatever got lost or was removed on the way."""

import asyncio
import random
from collections import Counter
from collections.abc import AsyncIterator, Iterable

import httpx
import pytest
from app_rig import AppRig, open_app, tunes, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings

pytestmark = pytest.mark.anyio

SONGS = tunes(9)
FIRST = {title: video_id(title) for title in SONGS}  # what the search finds
OTHER = {title: video_id(f"{title} live") for title in SONGS}  # what the user chooses instead
NEW = {title: video_id(f"{title} new") for title in SONGS}  # what the search finds after a removal
SONG_OF = {videos[title]: title for videos in (FIRST, OTHER, NEW) for title in SONGS}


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


class RandomMove:
    def __init__(self, rig: AppRig, seed: int) -> None:
        self.rig = rig
        self.random = random.Random(seed)
        self.log: list[object] = [seed]  # what was done, to tell when the end is wrong
        self.changed: set[str] = set()  # songs that got another video at some time
        self.modes: dict[str, str] = {}

    def some_songs(self, least: int, most: int) -> list[str]:
        return [self.random.choice(SONGS) for _ in range(self.random.randint(least, most))]

    async def choose(self, *, everything: bool = False) -> None:
        names = ["likes", "Mix", "Gym"]
        if not everything:
            names = self.random.sample(names, self.random.randint(1, 3))
        self.modes = {n: self.random.choice(["new", "append"]) for n in names if n != "likes"}
        first = self.random.sample(names, self.random.randint(0, len(names)))
        self.log.append((names, self.modes, first))
        await self.rig.choose(*names, first=first, **self.modes)

    def make_trouble(self) -> None:
        youtube = self.rig.youtube
        trouble = self.random.choice(["none", "none", "rate", "rate", "lose", "lose", "add", "all"])
        self.log.append(trouble)
        if trouble == "rate":
            for _ in range(self.random.randint(1, 3)):
                youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
        if trouble in ("lose", "all"):
            youtube.lose_next_answer()
        if trouble == "all":  # nobody can look for a playlist whose answer was lost
            times = self.random.randint(5, 30)
            youtube.fail_next_call("playlists.list", 500, "backendError", times=times)
        if trouble == "add":
            times = self.random.randint(1, 8)
            youtube.fail_next_call("playlistItems.insert", 500, "backendError", times=times)

    def remove_a_video(self) -> None:
        """YouTube goes on listing it in playlists and among the likes. Mostly one of a song that
        has got another video, because Segue may remember more than one for it."""
        title = self.random.choice([*SONGS, *sorted(self.changed) * 9])
        there = [one[title] for one in (FIRST, OTHER, NEW) if one[title] in self.rig.youtube.videos]
        removed = self.random.choice(there)
        self.log.append(("removed", removed))
        self.changed.add(title)
        del self.rig.youtube.videos[removed]
        if removed != OTHER[title]:
            self.rig.video(title, NEW[title] if removed == FIRST[title] else FIRST[title])

    async def settled(self, state: str) -> None:
        """Until the worker is there, resuming the move whenever it was paused."""
        async with asyncio.timeout(30):
            while (now := self.rig.migration().state) != state:
                if now == "paused":
                    self.rig.youtube._queued.clear()
                    await self.rig.post("/migration/resume")
                elif self.rig._napping:  # after an outage
                    self.rig.next_day()
                await asyncio.sleep(0.001)
        await self.rig.app.state.runner.idle()
        self.rig.youtube._queued.clear()

    async def choose_other_videos(self) -> None:
        """For songs whose like failed. The copies of the first video in playlists are fine."""
        for song in await self.rig.get("/failures"):
            if {reason["kind"] for reason in song["reasons"]} == {"rating_disabled"}:
                title = song["title"]
                videos = (OTHER[title], FIRST[title], NEW[title])
                chosen = next(one for one in videos if one in self.rig.youtube.videos)
                self.log.append(("chosen", chosen))
                self.changed.add(title)
                link = f"https://youtu.be/{chosen}"
                await self.rig.post(f"/review/{song['track_id']}", {"link": link})

    async def test(self, *, appeared: bool) -> None:
        self.make_trouble()
        response = await self.rig.client.post("/api/migration/test")
        if response.status_code == 409:  # these lists are finished
            return
        assert response.status_code == 200
        await self.settled("test_check")
        if self.random.random() < 0.3:
            self.log.append("retry")
            await self.rig.post("/failures/retry", {"track_ids": []})
            await self.settled("test_check")
        await self.choose_other_videos()
        await self.settled("test_check")
        await self.rig.post("/migration/test/answer", {"appeared": appeared})

    async def look_into_another_account(self) -> None:
        self.log.append("another listener")
        spotify = self.rig.spotify
        first = spotify.account, spotify.likes, spotify.playlists
        spotify.account = {"id": "listener-2", "display_name": "Second Listener"}
        spotify.likes, spotify.playlists = first[1][:2], []
        await self.rig.connect("spotify")
        await self.rig.read_library()
        spotify.account, spotify.likes, spotify.playlists = first
        await self.rig.connect("spotify")
        await self.rig.read_library()

    async def finish(self) -> None:
        self.make_trouble()
        await self.rig.post("/migration/start")
        for _ in range(6):
            await self.settled("finished")
            await self.choose_other_videos()
            await self.settled("finished")
            if not await self.rig.get("/failures"):
                return
            await self.rig.post("/failures/retry", {"track_ids": []})
        await self.settled("finished")


def songs_of(rig: AppRig, videos: Iterable[str]) -> Counter[str]:
    """How often each song is there. A video that was removed is not a copy of it any more."""
    return Counter(SONG_OF[video] for video in videos if video in rig.youtube.videos)


@pytest.mark.parametrize("seed", range(40))
async def test_a_random_move_ends_well(rig: AppRig, seed: int) -> None:
    move = RandomMove(rig, seed)
    lists = {"Mix": move.some_songs(4, 10), "Gym": move.some_songs(2, 8)}
    likes = SONGS[: move.random.randint(1, 6)]
    rig.likes(likes)
    rig.videos(*SONGS)
    for title, other in OTHER.items():
        rig.video(f"{title} (Live)", other, channel="Somebody", description="")
    there = {}
    for name, titles in lists.items():
        rig.playlist(name, titles)
        before = move.some_songs(0, 3)
        existing = rig.youtube.add_playlist(name, video_ids=tuple(FIRST[one] for one in before))
        there[name] = existing, Counter(before)
    await rig.ready_to_choose()

    for _ in range(move.random.randint(1, 4)):
        for _ in range(move.random.randint(1, 3)):
            await move.choose()
        if move.random.random() < 0.3:
            move.log.append("restart")
            await rig.restart()
        if move.random.random() < 0.3:
            move.remove_a_video()
        await move.test(appeared=False)
        if move.random.random() < 0.2:
            await move.look_into_another_account()
    await move.choose(everything=True)
    for _ in range(move.random.randint(0, 3)):
        move.remove_a_video()
    await move.test(appeared=True)
    await move.finish()

    report = (await rig.get("/migration"))["report"]
    assert await rig.get("/failures") == [], move.log
    assert (report["songs_moved"], report["missing"]) == (report["songs_total"], 0), move.log
    assert songs_of(rig, rig.youtube.likes).keys() >= set(likes), move.log
    for name, titles in lists.items():
        wanted = Counter(titles)
        existing, before = there[name]
        made = [
            songs_of(rig, (item.video_id for item in playlist.items))
            for playlist in rig.youtube.playlists.values()
            if playlist.title == name and playlist is not existing
        ]
        assert len(made) <= 1, (move.log, name)
        if move.modes[name] == "new":
            assert made == [wanted], (move.log, name)
        elif made:
            assert made[0] <= wanted, (move.log, name)
        now = songs_of(rig, (item.video_id for item in existing.items))
        if move.modes[name] == "append":
            assert now >= wanted, (move.log, name)
        for title, copies in now.items():
            # The user's own copy counts, but not if it is of a video that the song has no more.
            had, needed = before[title], wanted[title]
            most = had + needed if title in move.changed else max(had, needed)
            assert copies <= most, (move.log, name, title)
