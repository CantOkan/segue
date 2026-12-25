"""The shelf: every song on one board, and quick with a big library."""

import asyncio
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import httpx
import pytest
from app_rig import ARTIST, RATE, AppRig, counted_statements, open_app, tunes, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify, song
from fakes.youtube import FakeYouTube
from sqlalchemy import delete, select, update

from segue.config import Settings
from segue.models import Candidate, Entry, Match, SourceList, Track, Write
from segue.planner.writes import sync_writes

pytestmark = pytest.mark.anyio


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


def boards(shelf: dict[str, Any]) -> list[tuple[str, list[tuple[str, str]]]]:
    return [
        (board["kind"], [(one["title"], one["status"]) for one in board["songs"]])
        for board in shelf["boards"]
    ]


async def test_the_plan_is_on_the_shelf_before_anything_moves(rig: AppRig) -> None:
    rig.likes(tunes(100))
    long = song("sp-long", "Long one", ("A", "B"), duration_ms=599_600)
    rig.spotify.add_playlist("sp-mix", "Mix", [long, rig.a_song("Tune 1")])
    await rig.connect("spotify")
    await rig.read_library()  # and without any plan
    shelf = await rig.get("/migration/shelf")
    assert [(board["kind"], len(board["songs"])) for board in shelf["boards"]] == [
        ("today", 84),
        ("planned", 17),
    ]
    assert (shelf["moved"], shelf["total"], shelf["limited_by"]) == (0, 101, "searches")
    assert [board["starts_at"] for board in shelf["boards"]] == [
        "2026-12-23T08:05:00Z",
        "2026-12-24T08:05:00Z",
    ]
    assert shelf["finishes_at"] == "2026-12-24T08:05:00Z"
    assert shelf["boards"][1]["songs"][-1] == {
        "id": rig.track_id("Long one"),
        "title": "Long one",
        "artist": "A, B",
        "duration_s": 600,
        "status": "waiting",
        "reason": None,
    }


async def test_songs_read_after_the_plan_do_not_count_as_moved(rig: AppRig) -> None:
    rig.likes(["One"])
    await rig.ready_to_choose()
    await rig.choose("likes")
    rig.likes(["Two"])
    await rig.read_library()
    shelf = await rig.get("/migration/shelf")
    assert boards(shelf) == [("today", [("One", "waiting"), ("Two", "waiting")])]
    assert shelf["moved"] == 0


async def test_each_song_has_its_status_and_a_reason(rig: AppRig) -> None:
    rig.likes(["Fine", "Off", "Unsure", "Skipped", "Not there"], videos=False)
    rig.playlist("Mix", ["Fine", "Off"], videos=False)
    rig.videos("Fine", "Off")
    rig.unsure_video("Unsure")
    await rig.ready_to_choose()

    async def fail_the_next_like() -> None:
        rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")

    rig.at_next(RATE, fail_the_next_like, "POST")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post(f"/review/{rig.track_id('Skipped')}", {"skip": True})
    shelf = await rig.get("/migration/shelf")
    assert boards(shelf) == [
        (
            "today",
            [
                ("Fine", "moved"),
                ("Off", "failed"),
                ("Unsure", "review"),
                ("Skipped", "skipped"),
                ("Not there", "review"),
            ],
        )
    ]
    reasons = [one["reason"] for one in shelf["boards"][0]["songs"]]
    assert reasons == [None, "Likes are turned off for this video.", None, None, None]
    assert (shelf["moved"], shelf["total"], shelf["finishes_at"]) == (1, 5, None)


async def test_a_song_approved_later_waits_on_its_old_board(rig: AppRig) -> None:
    rig.likes(tunes(120), videos=False)
    rig.videos(*[title for title in tunes(120) if title != "Tune 3"])
    rig.unsure_video("Tune 3")
    await rig.started()
    await rig.asleep()
    await rig.post("/migration/pause")
    rig.next_day()
    await rig.post(f"/review/{rig.track_id('Tune 3')}", {"video_id": video_id("Tune 3")})
    shelf = await rig.get("/migration/shelf")
    (first, handled), (second, planned) = boards(shelf)
    assert (first, second) == ("past", "today")
    assert handled[2] == ("Tune 3", "waiting")
    assert "Tune 3" not in [title for title, _ in planned]
    assert len(handled) + len(planned) == shelf["total"] == 120
    assert {status for _, status in planned} == {"waiting"}


async def test_next_is_the_first_day_after_today_that_moves_something(rig: AppRig) -> None:
    rig.likes(tunes(120))
    await rig.started()
    await rig.asleep()
    shelf = await rig.get("/migration/shelf")
    planned = shelf["boards"][1]
    assert shelf["next"] == {"starts_at": planned["starts_at"], "songs": len(planned["songs"])}
    rig.next_day()
    await rig.until_state("finished")
    assert (await rig.get("/migration/shelf"))["next"] is None


async def test_songs_approved_after_the_daily_limit_are_what_comes_next(rig: AppRig) -> None:
    """They stay on the board of the day that handled them, so no planned board has them."""
    rig.likes(["Fine", "Unsure", "Off"], videos=False)
    rig.videos("Fine", "Off")
    rig.unsure_video("Unsure")
    await rig.started()
    await rig.until_state("finished")
    assert (await rig.get("/migration/shelf"))["next"] is None
    rig.allowance.mark_spent("units")
    await rig.post(f"/review/{rig.track_id('Unsure')}", {"video_id": video_id("Unsure")})
    await rig.asleep()
    assert (await rig.get("/migration"))["waiting_for"] == "tomorrow"
    shelf = await rig.get("/migration/shelf")
    assert boards(shelf) == [
        ("today", [("Fine", "moved"), ("Unsure", "waiting"), ("Off", "moved")])
    ]
    assert shelf["next"] == {"starts_at": "2026-12-24T08:05:00Z", "songs": 1}
    assert shelf["finishes_at"] == "2026-12-24T08:05:00Z"


async def test_the_shelf_is_consistent_while_songs_are_moved(rig: AppRig) -> None:
    """It is read in other threads than the one in which the worker saves."""
    rig.likes(tunes(60))
    rig.playlist("Mix", tunes(60))
    await rig.started()
    moved = [0]
    is_over = False

    async def look() -> None:
        while not is_over:
            shelf = await rig.get("/migration/shelf")
            songs = [one for board in shelf["boards"] for one in board["songs"]]
            assert len({one["id"] for one in songs}) == len(songs) == shelf["total"] == 60
            assert shelf["moved"] == sum(1 for one in songs if one["status"] == "moved")
            moved.append(shelf["moved"])

    looking = [asyncio.create_task(look()) for _ in range(3)]
    await rig.until_state("finished")
    is_over = True
    await asyncio.gather(*looking)
    assert len(set(moved)) > 5
    assert rig.youtube.like_order == [video_id(title) for title in tunes(60)]


async def test_a_wrong_clock_makes_no_board_after_today(rig: AppRig) -> None:
    rig.likes(tunes(6))
    await rig.finished()
    with rig.sessions.begin() as session:
        session.execute(update(Track).values(handled_on=date(2027, 1, 5)))
    shelf = await rig.get("/migration/shelf")
    assert [(kind, len(songs)) for kind, songs in boards(shelf)] == [("today", 6)]


def _big_library(rig: AppRig, songs: int) -> None:
    """Likes that are all in two playlists as well. A third of them was handled; of these a half
    failed. Another third waits, and the last is in review."""
    with rig.sessions.begin() as session:
        for table in (Candidate, Match, Write, Entry, Track, SourceList):
            session.execute(delete(table))
        lists = [
            SourceList(
                kind="liked" if n == 0 else "playlist",
                spotify_id=f"list-{n}",
                name=f"List {n}",
                movable="yes",
                selected=True,
                ref_code=f"code-{n}",
            )
            for n in range(3)
        ]
        tracks = [
            Track(
                spotify_id=f"t-{n}",
                title=f"Tune {n}",
                artists=[ARTIST],
                album="Album",
                duration_ms=200_000,
                handled_on=None if n % 3 else date(2026, 12, 20),
            )
            for n in range(songs)
        ]
        session.add_all([*lists, *tracks])
        session.flush()
        for n, track in enumerate(tracks):
            state = ("matched", "waiting", "review")[n % 3]
            session.add(Match(track_id=track.id, state=state, video_id=f"v-{n}"))
            session.add(
                Candidate(
                    track_id=track.id,
                    rank=0,
                    video_id=f"v-{n}",
                    title=track.title,
                    channel=ARTIST,
                    duration_s=200,
                    score=0.5,
                    fetched_at=rig.clock.now,
                )
            )
            for one in lists:
                session.add(Entry(list_id=one.id, position=n, track_id=track.id, occurrence=1))
        session.flush()
        sync_writes(session)
        ends: list[dict[str, Any]] = [
            {"state": "failed", "error_kind": "unknown"},
            {"state": "done"},
        ]
        for half, values in enumerate(ends):
            ids = [track.id for n, track in enumerate(tracks) if n % 6 == 3 * half]
            session.execute(update(Write).where(Write.track_id.in_(ids)).values(values))


async def test_no_query_for_each_song(rig: AppRig) -> None:
    """1,000 songs may only take a few statements more than 100: they are read in portions."""
    rig.app.state.runner.wake = lambda: None  # the worker stays asleep
    ways: list[tuple[str, dict[str, Any] | None]] = [
        ("/migration/shelf", None),
        ("/review", None),
        ("/failures", None),
        ("/library", None),
        ("/plan", {"first": []}),
        ("/failures/retry", {"track_ids": []}),
    ]
    sent: dict[int, dict[str, int]] = {}
    for songs in (100, 1_000):
        _big_library(rig, songs)
        rig.change_migration(state="ready", library_account=rig.spotify.account["id"])
        with rig.sessions() as session:
            lists = session.scalars(select(SourceList.id)).all()
            writes = session.scalars(select(Write.id)).all()
        assert len(writes) == 3 * songs + 2
        sent[songs] = {}
        for path, body in ways:
            if path == "/plan":
                body = {"first": [], "lists": [{"id": one, "mode": "new"} for one in lists]}
            with counted_statements(rig.sessions) as statements:
                answer = await (rig.get(path) if body is None else rig.post(path, body))
            sent[songs][path] = len(statements)
            if path == "/migration/shelf":
                past = answer["boards"][0]["songs"]
                assert (answer["total"], len(past)) == (songs, len(range(0, songs, 3)))
            elif path in ("/review", "/failures"):
                assert len(answer) > songs / 7
            elif path == "/failures/retry":
                assert answer == {"songs": len(range(0, songs, 6)), "left_out": 0}
    assert max(sent[100].values()) <= 30
    assert all(sent[1_000][path] <= sent[100][path] + 10 for path, _ in ways)
