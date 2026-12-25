"""The real app in the middle of a made-up move, to look at in a browser.

    uv run python tests/scenes.py test_check --library many

serves http://127.0.0.1:8321 with a new data directory until Ctrl+C. Everything outside is a fake:
see `live`.

The move gets into its state through the API, as a person would bring it there.
"""

import argparse
import asyncio
import contextlib
import random
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import fakes.base
from live import (
    GOOGLE_PAGES,
    LOCAL,
    SPOTIFY_PAGES,
    LiveClock,
    LiveRig,
    open_live_app,
    serving,
    until,
)
from made_up import LIBRARIES, complete

from segue.__main__ import Server

# ---- how far the move is


async def choosing(rig: LiveRig) -> None:
    """Nothing is chosen yet, as after the first read."""
    await rig.ready_to_choose()


async def _all_chosen(rig: LiveRig) -> dict[str, Any]:
    """What the interface proposes: everything, and into the playlists that are there already.
    Returns the plan."""
    await rig.ready_to_choose()
    lists = [
        {"id": one["id"], "mode": "append" if one["same_name"] else "new"}
        for one in (await rig.get("/library"))["lists"]
        if one["movable"] == "yes"
    ]
    plan = await rig.post("/plan", {"lists": lists, "first": [], "country": "TR"})
    return plan  # type: ignore[no-any-return]


async def testing(rig: LiveRig) -> None:
    """Three songs in, and there it stays."""
    await _all_chosen(rig)
    rig.internet.searches_until_stop = 4  # the third song takes two
    await rig.post("/migration/test")
    handled = {"moved", "review", "failed"}
    async with asyncio.timeout(10):
        while sum(one in handled for one in (await rig.statuses()).values()) < 3:
            await asyncio.sleep(0.01)


async def paused_test(rig: LiveRig) -> None:
    """Google has ended the access."""
    await _all_chosen(rig)
    rig.youtube.revoke_all_refresh_tokens()
    rig.youtube.access_tokens.clear()
    await rig.post("/migration/test")
    await rig.until_state("paused")


async def test_check(rig: LiveRig) -> None:
    await _all_chosen(rig)
    await rig.post("/migration/test")
    await rig.until_state("test_check")


async def test_in_vain(rig: LiveRig) -> None:
    """No song could be added. For a library with less than ten."""
    await _all_chosen(rig)
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=10)
    await rig.post("/migration/test")
    await rig.until_state("test_check")


async def ready(rig: LiveRig) -> None:
    await test_check(rig)
    await rig.post("/migration/test/answer", {"appeared": True})


async def _started(rig: LiveRig, days_ago: int, *, is_smooth: bool = False) -> int:
    """The move began on an earlier day, if it is long enough for that. Returns how
    many days ago that was. Some videos of a large library cannot be liked, unless all is smooth."""
    videos = sorted(rig.youtube.videos)
    if not is_smooth:
        rig.internet.without_likes = set(random.Random(1).sample(videos, len(videos) // 90))
    days_ago = min(days_ago, (await _all_chosen(rig))["days"] - 1)
    rig.clock.now = rig.clock.present - timedelta(days=days_ago)
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": True})
    return days_ago


async def _day_is_over(rig: LiveRig) -> bool:
    """Until the worker waits for the next day. False if all songs are handled before that."""

    def is_waiting() -> bool:
        return rig.app.state.runner.waiting_for == "tomorrow"

    def is_last() -> bool:
        return rig.migration().state in ("checking", "finished")

    await until(lambda: is_waiting() or is_last(), seconds=300)
    if is_waiting():
        await rig.asleep()
    return is_waiting()


async def _next_day(rig: LiveRig) -> None:
    rig.next_day()
    await until(lambda: rig.app.state.runner.waiting_for is None)


async def _in_the_middle_of_day(rig: LiveRig, day: int) -> None:
    """Or of the last day, if there are not so many. In the browser it goes on from there."""
    past_days = await _started(rig, days_ago=day - 1)
    if past_days == 0:
        shelf = await rig.get("/migration/shelf")
        rig.internet.searches_until_stop = min(45, (shelf["total"] - shelf["moved"]) // 2)
    await rig.post("/migration/start")
    for left in reversed(range(past_days)):
        await _day_is_over(rig)
        if left == 0:
            rig.internet.searches_until_stop = 45
        await _next_day(rig)
    await until(lambda: rig.internet.searches_until_stop == 0, seconds=60)
    await asyncio.sleep(0.1)  # what that search has found is saved
    rig.clock.now = rig.clock.present


async def first_day(rig: LiveRig) -> None:
    await _in_the_middle_of_day(rig, 1)


async def running(rig: LiveRig) -> None:
    await _in_the_middle_of_day(rig, 3)


async def tenth_day(rig: LiveRig) -> None:
    """With enough past days for low boards."""
    await _in_the_middle_of_day(rig, 10)


async def waiting(rig: LiveRig) -> None:
    """The songs of day 3 are done."""
    await _started(rig, days_ago=2)
    await rig.post("/migration/start")
    for _ in range(2):
        await _day_is_over(rig)
        await _next_day(rig)
    assert await _day_is_over(rig), "this library is too small for this scene"
    rig.clock.now = rig.clock.present


async def paused(rig: LiveRig) -> None:
    """By the user, in the middle of day 3."""
    await running(rig)
    await rig.post("/migration/pause")


async def signed_out(rig: LiveRig) -> None:
    """In the middle of day 3, Google ends the access."""
    await running(rig)
    rig.youtube.revoke_all_refresh_tokens()
    rig.youtube.access_tokens.clear()
    rig.internet.go_on.set()
    await rig.until_state("paused")


async def no_connection(rig: LiveRig) -> None:
    """In the middle of day 3, the computer loses its connection."""
    await running(rig)
    rig.internet.break_host(rig.internet.youtube_host)
    rig.internet.go_on.set()
    await until(lambda: rig.app.state.runner.waiting_for == "connection")


async def needs_you(rig: LiveRig) -> None:
    """The songs of the first day are done. YouTube was not sure about some and refused three, so
    this fits best with the library `unsure`."""
    await _started(rig, days_ago=0)
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    rig.youtube.fail_next_call("videos.rate", 404, "videoNotFound")
    rig.youtube.fail_next_call("videos.rate", 400, "somethingOdd")
    await rig.post("/migration/start")
    if not await _day_is_over(rig):
        await rig.until_state("finished")


async def _to_the_end(rig: LiveRig, *, is_smooth: bool = False) -> None:
    """The move ends today, or later if it takes more than a month."""
    await _started(rig, days_ago=30, is_smooth=is_smooth)
    if not is_smooth:  # one more, for the small libraries
        rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await _go_on_to_the_end(rig)


async def _go_on_to_the_end(rig: LiveRig) -> None:
    await rig.post("/migration/start")
    while await _day_is_over(rig):
        await _next_day(rig)
    await rig.until_state("finished")
    rig.clock.now = max(rig.clock.now, rig.clock.present)


async def finished(rig: LiveRig) -> None:
    """Every song was moved, whatever the library."""
    complete(rig)
    await _to_the_end(rig, is_smooth=True)


async def one_left(rig: LiveRig) -> None:
    """Every song was moved for which YouTube has a video. In the library `small` that is all but
    one."""
    await _to_the_end(rig, is_smooth=True)


async def finished_unchecked(rig: LiveRig) -> None:
    """Every song was moved, but Spotify could not be read again."""
    complete(rig)
    await _started(rig, days_ago=30, is_smooth=True)
    rig.internet.break_host(rig.internet.spotify_host)
    await _go_on_to_the_end(rig)


async def finished_with_rest(rig: LiveRig) -> None:
    """Some songs were not moved, and the user has skipped one of them."""
    await _to_the_end(rig)
    unsure = await rig.get("/review")
    if unsure:
        await rig.post(f"/review/{unsure[0]['track_id']}", {"skip": True})


async def cleaned_up(rig: LiveRig) -> None:
    """The same, and then the user has removed the access and the data."""
    await finished_with_rest(rig)
    await rig.post("/finish")


async def checking(rig: LiveRig) -> None:
    """All songs are handled. Spotify does not answer the final check, so it stays on."""
    await _started(rig, days_ago=30)
    rig.internet.is_spotify_silent = True
    await rig.post("/migration/start")
    while await _day_is_over(rig):
        await _next_day(rig)
    rig.clock.now = max(rig.clock.now, rig.clock.present)


SCENES: dict[str, Callable[[LiveRig], Awaitable[None]]] = {
    one.__name__: one
    for one in (
        choosing,
        testing,
        paused_test,
        test_check,
        test_in_vain,
        ready,
        first_day,
        running,
        tenth_day,
        waiting,
        paused,
        signed_out,
        no_connection,
        needs_you,
        checking,
        finished,
        finished_unchecked,
        one_left,
        finished_with_rest,
        cleaned_up,
    )
}


# ---- the app


@asynccontextmanager
async def open_scene(name: str, library: str, data_dir: Path) -> AsyncIterator[LiveRig]:
    async with open_live_app(LIBRARIES[library], data_dir / "data", LiveClock()) as rig:
        await play(rig, name)
        yield rig


async def play(rig: LiveRig, name: str) -> None:
    """Brings a new app into this scene."""
    # Each answer of the fakes takes 10 ms, which adds up over several days.
    quick = SimpleNamespace(sleep=lambda _: asyncio.sleep(0))
    with patch.object(fakes.base, "asyncio", quick):
        await SCENES[name](rig)


async def _serve(rig: LiveRig) -> None:
    app = Server(rig.app, rig.settings.port)
    app.config.lifespan = "off"  # the rig has started it
    app.config.log_level = "warning"
    app.config.configure_logging()
    async with serving({SPOTIFY_PAGES: rig.spotify, GOOGLE_PAGES: rig.youtube}):
        await app.serve()


async def main() -> None:
    options = argparse.ArgumentParser(description="Serves the app in the middle of a move.")
    options.add_argument("scene", choices=SCENES)
    options.add_argument("--library", choices=LIBRARIES, default="typical")
    options.add_argument("--seconds", type=float, default=1, help="for each song from now on")
    chosen = options.parse_args()
    with tempfile.TemporaryDirectory(prefix="segue-scene-") as folder:
        async with open_scene(chosen.scene, chosen.library, Path(folder)) as rig:
            rig.internet.seconds_per_search = chosen.seconds
            if chosen.scene in ("first_day", "running", "tenth_day"):
                rig.internet.go_on.set()
            print(f"{chosen.scene}, {chosen.library}: {LOCAL}:{rig.settings.port}", flush=True)
            await _serve(rig)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
