"""The user can skip a song or choose another video while a request for it is on its way."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
from conftest import StepClock
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import ITEMS, PLAYLISTS, RATE, Rig, around, open_rig

from segue.config import Settings

pytestmark = pytest.mark.anyio

OTHER = "v-Other"  # the video the user chooses for One

# Every await of the three writes: the method, which of its calls, and an error that makes the
# worker look a write up before it sends it again.
AWAITS = [
    pytest.param("liked_among", 1, None, id="like: already liked?"),
    pytest.param("like", 1, None, id="like: sending"),
    pytest.param("liked_among", 2, "videos.rate", id="like: did it land?"),
    pytest.param("playlist_video_ids", 1, None, id="entry: reading the playlist"),
    pytest.param("add_to_playlist", 1, None, id="entry: sending"),
    pytest.param("count_in_playlist", 1, "playlistItems.insert", id="entry: did it land?"),
    pytest.param("create_playlist", 1, None, id="playlist: sending"),
    pytest.param("playlists", 1, "playlists.insert", id="playlist: did it land?"),
]


@pytest.fixture
async def rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake_youtube: FakeYouTube,
) -> AsyncIterator[Rig]:
    async with open_rig(settings, clock, http, internet, fake_youtube) as made:
        yield made


def prepare(rig: Rig, method: str) -> None:
    """One and Two are liked and in Mix, which is an existing playlist if it has to be read."""
    rig.library(["One", "Two"], {"Mix": ["One", "Two"]})
    rig.topic_video("One", OTHER)
    if method == "playlist_video_ids":
        rig.append_to("Mix")


def decide_during(
    rig: Rig, patch: pytest.MonkeyPatch, method: str, call: int, decide: Callable[[], None]
) -> list[int]:
    """Let the user decide while an answer is on its way; returns the requests made by then."""
    seen: list[int] = []

    async def act(send: Callable[[], Awaitable[Any]]) -> Any:
        try:
            return await send()
        finally:
            decide()
            seen.append(len(rig.fake.requests))

    around(rig, patch, method, call, act)
    return seen


def sent_after(rig: Rig, start: int) -> list[str]:
    """The videos sent in likes and entries since then, and a word for each new playlist."""
    sent: list[str] = []
    for request in rig.fake.requests[start:]:
        if request.path == RATE:
            sent.append(request.query["id"])
        elif request.path == ITEMS and request.method == "POST":
            sent.append(request.json["snippet"]["resourceId"]["videoId"])
        elif request.path == PLAYLISTS and request.method == "POST":
            sent.append("playlist")
    return sent


@pytest.mark.parametrize("method,call,error", AWAITS)
async def test_nothing_is_sent_for_a_song_after_it_was_skipped(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, method: str, call: int, error: str | None
) -> None:
    prepare(rig, method)
    if error is not None:
        rig.fake.fail_next_call(error, 503, "backendError")
    seen = decide_during(rig, monkeypatch, method, call, lambda: rig.skip("One"))
    assert await rig.runner.run_once() == "done"
    assert rig.video_id("One") not in sent_after(rig, seen[0])
    assert (rig.status("One"), rig.status("Two")) == ("skipped", "moved")
    assert "Two" in rig.on_youtube("Mix")
    assert {w.state for w in rig.writes("One")} <= {"waiting", "done"}


@pytest.mark.parametrize("method,call,error", AWAITS)
async def test_the_video_chosen_meanwhile_is_the_one_that_is_sent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, method: str, call: int, error: str | None
) -> None:
    prepare(rig, method)
    if error is not None:
        rig.fake.fail_next_call(error, 503, "backendError")
    seen = decide_during(rig, monkeypatch, method, call, lambda: rig.approve("One", OTHER))
    assert await rig.runner.run_once() == "done"
    # The old video is sent no more, and the new one goes wherever nothing was finished yet.
    later = sent_after(rig, seen[0])
    assert rig.video_id("One") not in later
    old_likes = {rig.video_id("One")} if method in SENT_LIKE_BEFORE else set()
    new_likes = {OTHER} if method not in FINISHED_LIKE_BEFORE else set()
    assert rig.fake.likes == old_likes | new_likes | {rig.video_id("Two")}
    in_mix = [title for title in rig.on_youtube("Mix") if title != "One"]
    assert in_mix == ["Other", "Two"]
    assert len(rig.fake.playlists) == 1
    if method == "create_playlist":
        assert rig.reads_of(PLAYLISTS) == 0  # its ID was kept, although the song changed
    assert ("One" in rig.on_youtube("Mix")) == (method == "add_to_playlist")
    assert {w.state for w in rig.writes()} == {"done"}
    assert (rig.status("One"), rig.status("Two")) == ("moved", "moved")


# The like goes before the entries, so it is finished when these are on their way, and what is
# finished stays.
FINISHED_LIKE_BEFORE = ("playlist_video_ids", "add_to_playlist", "count_in_playlist")
SENT_LIKE_BEFORE = ("like", *FINISHED_LIKE_BEFORE)


@pytest.mark.parametrize(
    "method,endpoint,status,reason",
    [
        ("like", "videos.rate", 404, "videoNotFound"),
        ("add_to_playlist", "playlistItems.insert", 404, "videoNotFound"),
        ("create_playlist", "playlists.insert", 400, "somethingOdd"),
    ],
)
async def test_a_failure_of_the_old_video_does_not_fail_the_new_one(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    endpoint: str,
    status: int,
    reason: str,
) -> None:
    prepare(rig, method)
    rig.fake.fail_next_call(endpoint, status, reason)
    decide_during(rig, monkeypatch, method, 1, lambda: rig.approve("One", OTHER))
    assert await rig.runner.run_once() == "done"
    assert {w.state for w in rig.writes()} == {"done"}
    assert {w.error_kind for w in rig.writes()} == {None}
    assert (OTHER in rig.fake.likes) == (method not in FINISHED_LIKE_BEFORE)
    assert rig.on_youtube("Mix") == ["Other", "Two"]


async def test_an_old_video_that_was_there_already_does_not_settle_the_new_one(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], {"Mix": ["One"]})
    rig.topic_video("One", OTHER)
    rig.append_to("Mix", "One")
    rig.fake.likes.add(rig.video_id("One"))
    decide_during(rig, monkeypatch, "liked_among", 1, lambda: rig.approve("One", OTHER))
    assert await rig.runner.run_once() == "done"
    assert OTHER in rig.fake.likes
    assert rig.on_youtube("Mix") == ["One", "Other"]
