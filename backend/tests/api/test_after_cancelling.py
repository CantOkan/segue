"""The user has cancelled Spotify, as the page advised. A later check of the same move cannot read
it any more, and that takes nothing back."""

from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from app_rig import AppRig, open_app, tunes, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube

from segue.config import Settings

pytestmark = pytest.mark.anyio

Cancel = Callable[[AppRig], None]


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


def without_premium(rig: AppRig) -> None:
    """Spotify refuses everything that this app asks for."""
    rig.spotify.refuses_everything = True


def without_access(rig: AppRig) -> None:
    """Spotify does not even renew the sign-in."""
    rig.spotify.revoke_all_refresh_tokens()
    rig.spotify.access_tokens.clear()


def with_closed_playlists(rig: AppRig) -> None:
    """Spotify still tells which playlists there are, but opens none."""
    for playlist in rig.spotify.playlists:
        playlist.items_status = 403


ways = pytest.mark.parametrize("cancel", [without_premium, without_access, with_closed_playlists])


async def report_of(rig: AppRig) -> dict[str, Any]:
    move = await rig.get("/migration")
    assert move["state"] == "finished"
    return move["report"]  # type: ignore[no-any-return]


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text)


async def cancelled(rig: AppRig, cancel: Cancel) -> dict[str, Any]:
    """A good end, and three days later the user cancels. Returns the good report."""
    report = await report_of(rig)
    assert (report["spotify_checked"], report["youtube_checked"]) == (True, True)
    assert moment(report["spotify_read_at"]) <= rig.clock()
    assert report["spotify_not_read_at"] is None
    rig.clock.advance(3 * 24 * 3600)
    cancel(rig)
    return report


async def is_kept(rig: AppRig, good: dict[str, Any], **changed: Any) -> None:
    """The report says the same as before, and that Spotify could not be read again just now."""
    await rig.until_state("finished")
    report = await report_of(rig)
    not_read = moment(report.pop("spotify_not_read_at"))
    assert timedelta(0) <= rig.clock() - not_read < timedelta(minutes=10)
    assert report == {k: v for k, v in (good | changed).items() if k != "spotify_not_read_at"}


@ways
async def test_a_check_keeps_what_was_read(rig: AppRig, cancel: Cancel) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(3))
    await rig.finished()
    good = await cancelled(rig, cancel)
    for _ in range(2):
        await rig.post("/migration/start")
        await is_kept(rig, good)


@ways
async def test_a_skipped_song_is_moved_after_all(rig: AppRig, cancel: Cancel) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(3))
    rig.likes(["Unsure"], videos=False)
    rig.unsure_video("Unsure")
    await rig.finished()
    path = f"/review/{rig.track_id('Unsure')}"
    await rig.post(path, {"skip": True})
    good = await cancelled(rig, cancel)
    await rig.post(path, {"video_id": video_id("Unsure")})
    await is_kept(rig, good, songs_moved=7, songs_skipped=0)


@ways
async def test_a_failed_song_is_tried_again(rig: AppRig, cancel: Cancel) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(3))
    await rig.started()
    await rig.until_state("finished")
    rig.youtube.likes.discard(video_id("Tune 4"))
    await rig.post("/migration/start")
    await rig.until_state("finished")
    good = await cancelled(rig, cancel)
    assert (good["songs_moved"], good["missing"]) == (5, 1)
    await rig.post("/failures/retry", {"track_ids": []})
    await is_kept(rig, good, songs_moved=6, missing=0)


async def test_songs_that_the_last_read_found_are_not_forgotten(rig: AppRig) -> None:
    """Spotify ends between that read and the check of these songs."""
    rig.likes(tunes(6))
    await rig.finished()
    rig.likes(["Tune 7"])
    rig.likes(["Unsure"], videos=False)
    rig.unsure_video("Unsure")
    handle, asked = rig.internet.handle_async_request, 0

    async def cancel_after_one_read(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += request.url.path == "/v1/me"
        if asked == 2:
            without_premium(rig)
        return await handle(request)

    rig.internet.handle_async_request = cancel_after_one_read  # type: ignore[method-assign]
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert asked == 2
    report = await report_of(rig)
    assert report["spotify_checked"] is True
    assert report["spotify_read_at"] is not None and report["spotify_not_read_at"] is not None
    assert (report["songs_moved"], report["songs_total"]) == (7, 8)
    assert report["new_from_spotify"] == 2
    assert [song["title"] for song in await rig.get("/review")] == ["Unsure"]


@ways
async def test_without_one_complete_read_nothing_is_called_checked(
    rig: AppRig, cancel: Cancel
) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(3))
    await rig.tested()
    cancel(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    for _ in range(2):
        await rig.until_state("finished")
        report = await report_of(rig)
        assert (report["spotify_checked"], report["youtube_checked"]) == (False, True)
        assert (report["spotify_read_at"], report["spotify_not_read_at"]) == (None, None)
        await rig.post("/migration/start")


async def test_a_complete_read_afterwards_counts_again(rig: AppRig) -> None:
    rig.likes(tunes(6))
    await rig.finished()
    good = await cancelled(rig, without_premium)
    await rig.post("/migration/start")
    await rig.until_state("finished")
    rig.spotify.refuses_everything = False
    rig.likes(["Tune 7"])
    await rig.post("/migration/start")
    await rig.until_state("finished")
    report = await report_of(rig)
    assert (report["songs_moved"], report["new_from_spotify"]) == (7, 1)
    assert moment(report["spotify_read_at"]) > moment(good["spotify_read_at"])
    assert report["spotify_not_read_at"] is None


async def test_a_read_counts_although_its_check_was_interrupted(rig: AppRig) -> None:
    """The first check reads Spotify, and is paused while it compares YouTube."""
    rig.likes(tunes(6))
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})

    async def pause_soon() -> None:
        rig.at_next("/youtube/v3/videos", lambda: rig.post("/migration/pause"))

    rig.at_next("/v1/me/following", pause_soon)
    await rig.post("/migration/start")
    await rig.until_state("paused")
    read_at = rig.clock()
    rig.clock.advance(24 * 3600)
    without_premium(rig)
    await rig.post("/migration/resume")
    await rig.until_state("finished")
    report = await report_of(rig)
    assert report["spotify_checked"] is True
    assert timedelta(0) <= read_at - moment(report["spotify_read_at"]) < timedelta(minutes=10)
    assert report["spotify_not_read_at"] is not None


async def test_the_end_of_a_paused_check_keeps_it_too(rig: AppRig) -> None:
    rig.likes(tunes(6))
    await rig.finished()
    good = await cancelled(rig, without_premium)
    rig.at_next("/youtube/v3/videos/getRating", lambda: rig.post("/migration/pause"))
    await rig.post("/migration/start")
    await rig.until_state("paused")
    await rig.post("/finish")
    report = await report_of(rig)
    assert (report["spotify_checked"], report["youtube_checked"]) == (True, False)
    assert report["spotify_read_at"] == good["spotify_read_at"]
