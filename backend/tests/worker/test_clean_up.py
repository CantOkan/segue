"""The clean-up: what it deletes, what it keeps and what it tells the user."""

import asyncio
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx
import pytest
from conftest import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    SPOTIFY_CLIENT_ID,
    StepClock,
    connect_spotify,
    connect_youtube,
)
from fakes import Internet
from fakes.youtube import FakeYouTube
from helpers import (
    ARTIST,
    Rig,
    around,
    by_hand,
    check,
    limits,
    moved,
    open_rig,
    playlist,
    running,
    to_the_end,
    tunes,
    unselect,
    until,
)
from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.exc import OperationalError

from segue.config import Settings
from segue.db import erase_deleted
from segue.errors import ErrorKind
from segue.library import export_json
from segue.models import (
    AllowanceDay,
    ByHandItem,
    Candidate,
    Connection,
    Entry,
    Match,
    Migration,
    SourceList,
    Track,
    Write,
)
from segue.signin import SignInProblem
from segue.worker import runner
from segue.worker.clean_up import CleanUps, MoveUnderWay, RestartNeeded, clean_up
from segue.worker.final_check import Report

pytestmark = pytest.mark.anyio

NOT_CHOSEN = "Segue was not sure which video is right, and you chose none."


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


def rows(rig: Rig, *models: type) -> list[int]:
    with rig.sessions() as session:
        return [session.scalar(select(func.count()).select_from(m)) or 0 for m in models]


def cleaned_up_at(rig: Rig) -> datetime | None:
    with rig.sessions() as session:
        return session.scalars(select(Migration.cleaned_up_at)).one()


async def approved(rig: Rig) -> dict[str, str]:
    """What a browser brings back from Google after a new sign-in there."""
    address = rig.sign_ins.begin("youtube", GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET)
    response = await rig.internet.handle_async_request(httpx.Request("GET", address))
    query = parse_qs(urlparse(response.headers["location"]).query)
    return {key: values[0] for key, values in query.items()}


def stored_bytes(rig: Rig) -> bytes:
    """Everything in the folder of the app: the database and the files next to it."""
    return b"".join(p.read_bytes() for p in rig.settings.data_dir.iterdir() if p.is_file())


async def test_clean_up(rig: Rig) -> None:
    await connect_spotify(rig.sign_ins, rig.internet)
    # Enough songs that the deleted rows fill whole pages of the file.
    titles = tunes(60)
    rig.library([*titles, "Unknown"], {"Mix": titles[:3]}, videos=False)
    for title in titles:
        rig.topic_video(title, f"video-{title.replace(' ', '-')}")
    rig.plain_video("Unknown", "a-candidate", channel=f"{ARTIST} on file", duration="PT9M")
    with rig.sessions.begin() as session:
        session.add(ByHandItem(key="album:1", kind="album", name="Rumours", done=True))
    await to_the_end(rig)
    report, library = rig.report(), export_json(rig.sessions)
    readable = [playlist(rig, "Mix").id, "video-Tune-1", "video-Tune-60", "a-candidate"]
    readable += [GOOGLE_CLIENT_ID, SPOTIFY_CLIENT_ID, "Test Channel", "on file"]
    assert [name for name in readable if name.encode() not in stored_bytes(rig)] == []

    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True
    assert rig.fake.refresh_tokens == {}  # Google no longer accepts it
    assert rows(rig, Connection, Match, Candidate, Write, AllowanceDay) == [0] * 5
    assert rows(rig, Track, SourceList, Entry, ByHandItem) == [61, 2, 64, 2]
    with rig.sessions() as session:
        assert set(session.scalars(select(SourceList.target_id))) == {None}
    assert export_json(rig.sessions)["lists"] == library["lists"]
    assert by_hand(rig) == [
        ("album", "Rumours", "", True),
        ("song", "Unknown", f"{ARTIST} · {NOT_CHOSEN}", False),
    ]
    assert rig.report() == {**report, "access_revoked": True}
    assert rig.migration() == ("finished", None)
    assert cleaned_up_at(rig) == rig.clock()
    left = stored_bytes(rig)
    assert [name for name in readable if name.encode() in left] == []
    assert b"Tune 60" in left  # the library itself is still there
    # Nothing is left to do a second time.
    after, day = export_json(rig.sessions), rig.clock()
    rig.next_day()
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True
    assert rig.report() == {**report, "access_revoked": True}
    assert export_json(rig.sessions) == after
    assert cleaned_up_at(rig) == day


async def test_clean_up_when_google_is_unreachable(rig: Rig) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    rig.internet.break_host("oauth2.googleapis.com")
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is False
    assert rows(rig, Connection, Match, Candidate, Write, AllowanceDay) == [0] * 5
    assert b"v-One" not in stored_bytes(rig)
    rig.internet.mend_host("oauth2.googleapis.com")
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is False  # it never confirmed


@pytest.mark.parametrize("is_reachable", [True, False])
async def test_the_answer_of_google_is_kept_when_the_deletion_fails(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, is_reachable: bool
) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    if not is_reachable:
        rig.internet.break_host("oauth2.googleapis.com")

    def locked(_: Any) -> int:
        raise OperationalError("", {}, Exception("database is locked"))

    with monkeypatch.context() as patch:
        patch.setattr("segue.worker.clean_up.sync_writes", locked)
        with pytest.raises(OperationalError):
            await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert rows(rig, Connection, Match, Write) == [0, 1, 1]
    assert cleaned_up_at(rig) is None
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is is_reachable
    assert rows(rig, Match, Write) == [0, 0]
    assert rig.report()["access_revoked"] is is_reachable


async def test_without_a_sign_in_google_has_confirmed_nothing(rig: Rig) -> None:
    with rig.sessions.begin() as session:
        session.execute(delete(Connection))
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is False
    assert rig.fake.requests_to("/revoke") == []


async def test_two_clean_ups_at_once_do_the_work_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One", "Two"], videos=False)
    rig.topic_video("One")
    await to_the_end(rig)
    erased: list[Engine] = []

    def erase(engine: Engine) -> bool:
        erased.append(engine)
        return erase_deleted(engine)

    monkeypatch.setattr("segue.worker.clean_up.erase_deleted", erase)
    clean_ups = CleanUps(rig.sessions, rig.sign_ins, rig.clock)
    assert await asyncio.gather(clean_ups.run(), clean_ups.run()) == [True, True]
    assert len(erased) == 1
    assert by_hand(rig) == [("song", "Two", f"{ARTIST} · {NOT_CHOSEN}", False)]


async def test_a_clean_up_that_is_cancelled_is_waited_for(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its thread goes on, so the next one must neither touch the file nor report half the work."""
    rig.library(["One"])
    await to_the_end(rig)
    reached, may_go_on = threading.Event(), threading.Event()
    erased: list[Engine] = []

    def slowly(engine: Engine) -> bool:
        erased.append(engine)
        reached.set()
        may_go_on.wait(30)
        return erase_deleted(engine)

    monkeypatch.setattr("segue.worker.clean_up.erase_deleted", slowly)
    clean_ups = CleanUps(rig.sessions, rig.sign_ins, rig.clock)
    try:
        first = asyncio.create_task(clean_ups.run())
        await until(reached.is_set)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(clean_ups.run())
        await asyncio.sleep(0.05)
        assert not second.done()
    finally:
        may_go_on.set()
    assert await second is True
    assert len(erased) == 1
    assert b"v-One" not in stored_bytes(rig)


async def test_nothing_is_deleted_if_the_move_goes_on_meanwhile(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    revoke = rig.sign_ins.revoke

    async def slowly(service: Any) -> bool:
        confirmed = await revoke(service)
        rig.set_state("running")
        return confirmed

    with monkeypatch.context() as patch:
        patch.setattr(rig.sign_ins, "revoke", slowly)
        with pytest.raises(MoveUnderWay):
            await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert rows(rig, Match, Write) == [1, 1]
    assert (rig.migration(), cleaned_up_at(rig)) == (("running", None), None)
    rig.set_state("paused")
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True
    assert Report(**rig.report()) == Report(1, 1, 0, False, False, 0, 0, True)


async def test_an_old_answer_of_google_is_not_in_a_later_report(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    revoke = rig.sign_ins.revoke

    async def go_on(service: Any) -> bool:
        confirmed = await revoke(service)
        rig.set_state("running")
        return confirmed

    with monkeypatch.context() as patch:
        patch.setattr(rig.sign_ins, "revoke", go_on)
        with pytest.raises(MoveUnderWay):
            await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert rig.report()["access_revoked"] is True
    await connect_youtube(rig.sign_ins, rig.internet)
    await to_the_end(rig)
    assert Report(**rig.report()) == Report(1, 1, 0, False, True, 0, 0)
    rig.internet.break_host("oauth2.googleapis.com")
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is False


@pytest.mark.parametrize(
    "failures,text",
    [
        (["like video_removed"], "Removed from YouTube."),
        (
            ["like video_removed", "Mix video_removed", "More video_removed"],
            "Removed from YouTube. The song is not in “More”. A copy is missing in “Mix”.",
        ),
        (["Mix busy"], "YouTube did not respond. A copy is missing in “Mix”."),
        (["Mix busy", "Mix busy"], "YouTube did not respond. The song is not in “Mix”."),
        (
            ["Mix busy", "Mix busy", "More busy"],
            "YouTube did not respond. The song is not in “Mix” or “More”.",
        ),
        (
            ["like rating_disabled", "Mix busy", "More unknown"],
            "The uploader has turned likes off. YouTube did not respond. "
            "YouTube answered in a way Segue does not understand. "
            "The song is not in “More”. A copy is missing in “Mix”.",
        ),
        (
            ["like not_found_at_check", "Mix not_found_at_check"],
            "Missing on YouTube at the final check. A copy is missing in “Mix”.",
        ),
        (
            ["Mix playlist_gone", "More playlist_full", "Mix playlist_gone"],
            "The YouTube playlist “Mix” no longer exists. The YouTube playlist “More” is full.",
        ),
    ],
)
async def test_a_reason_is_given_once(rig: Rig, failures: list[str], text: str) -> None:
    rig.library(["One"], {"Mix": ["One", "One"], "More": ["One"]})
    await rig.runner.run_once()
    with rig.sessions.begin() as session:
        for failure in failures:
            place, kind = failure.split()
            query = (
                select(Write)
                .join(SourceList, SourceList.id == Write.list_id)
                .where(
                    Write.state == "done", Write.kind == ("like" if place == "like" else "entry")
                )
                .order_by(Write.id)
            )
            if place != "like":
                query = query.where(SourceList.name == place)
            write = session.scalars(query).first()
            assert write is not None
            write.state, write.error_kind = "failed", kind
    rig.set_state("paused")
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert [detail for _, _, detail, _ in by_hand(rig)] == [f"{ARTIST} · {text}"]


@pytest.mark.parametrize(
    "state,error", [("done", None), ("already_there", None), ("already_there", "already_there")]
)
async def test_a_song_that_is_in_the_playlist_once_only_misses_a_copy(
    rig: Rig, state: str, error: str | None
) -> None:
    rig.library(playlists={"Mix": ["One", "One"], "More": ["One", "One"]})
    await rig.runner.run_once()
    with rig.sessions.begin() as session:
        for number, write in enumerate(rig.writes("One", "entry")):
            failed = number % 2 == 1  # the second one in each playlist
            values = ("failed", "busy") if failed else (state, error)
            saved = session.get_one(Write, write.id)
            saved.state, saved.error_kind = values  # type: ignore[assignment]
    rig.set_state("paused")
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert [detail for _, _, detail, _ in by_hand(rig)] == [
        f"{ARTIST} · YouTube did not respond. A copy is missing in “Mix” and “More”."
    ]


async def test_songs_that_were_not_moved_go_on_the_by_hand_list(rig: Rig) -> None:
    likes = ["Moved", "Unsure", "Refused", "Skipped", "Never found"]
    playlists = {"Mix": ["Moved", "Full"], "More": ["Full"], "Old": ["Left out"]}
    rig.library(likes, playlists, videos=False)
    unselect(rig, "Old")
    for title in ("Moved", "Refused", "Never found", "Full"):
        rig.topic_video(title)
    rig.plain_video("Unsure", "a-candidate", channel=f"{ARTIST} on file", duration="PT9M")
    rig.skip("Skipped")
    await rig.runner.run_once()
    rig.library([*likes, "Late"], playlists, state="paused", videos=False)  # not planned yet
    failures: dict[int, ErrorKind] = {
        rig.write("Refused", "like").id: "rating_disabled",
        rig.writes("Full", "entry")[0].id: "playlist_full",
        rig.writes("Full", "entry")[1].id: "playlist_gone",
    }
    with rig.sessions.begin() as session:
        for write_id, kind in failures.items():
            session.get_one(Write, write_id).state = "failed"
            session.get_one(Write, write_id).error_kind = kind
        match = session.get_one(Match, rig.track_id("Never found"))
        match.state, match.error_kind = "failed", "unknown"

    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert {name: detail for _, name, detail, _ in by_hand(rig)} == {
        "Unsure": f"{ARTIST} · {NOT_CHOSEN}",
        "Refused": f"{ARTIST} · The uploader has turned likes off.",
        "Skipped": f"{ARTIST} · You skipped this song.",
        "Never found": f"{ARTIST} · YouTube answered in a way Segue does not understand.",
        "Full": f"{ARTIST} · The YouTube playlist “Mix” is full. "
        "The YouTube playlist “More” no longer exists.",
        "Late": f"{ARTIST} · You ended the move before Segue was done with this song.",
    }
    assert {(kind, done) for kind, _, _, done in by_hand(rig)} == {("song", False)}
    with rig.sessions() as session:
        late = session.scalars(select(ByHandItem).where(ByHandItem.name == "Late")).one()
    assert late.key == f"not-moved:sp-Late-{ARTIST}"
    assert late.url == "https://music.youtube.com/search?q=" + quote(f"Late {ARTIST}")
    report = Report(**rig.report())
    assert report.songs_total - report.songs_moved == 6  # as many as are listed
    assert report.songs_skipped == 1
    assert b"on file" not in stored_bytes(rig)


async def test_the_report_counts_what_was_skipped_after_the_final_check(rig: Rig) -> None:
    rig.library(["One", "Two"], videos=False)
    rig.topic_video("One")
    await to_the_end(rig)
    assert rig.report()["songs_skipped"] == 0
    rig.skip("Two")  # which leaves the move finished
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(1, 2, 0, False, True, 0, 0, True, songs_skipped=1)
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert rig.report()["songs_skipped"] == 1  # now that nothing else knows it


async def test_a_failure_in_a_list_that_was_dropped_is_not_on_the_by_hand_list(rig: Rig) -> None:
    await moved(rig, ["One"], {"Old": ["One"]})
    with rig.sessions.begin() as session:
        session.execute(
            update(Write)
            .where(Write.kind == "entry")
            .values(state="failed", error_kind="playlist_full")
        )
    unselect(rig, "Old")
    rig.set_state("paused")
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True
    assert by_hand(rig) == []  # the song is where the user wants it


async def test_a_sign_in_that_began_before_the_clean_up_saves_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    begun, waiting = await approved(rig), await approved(rig)
    asked, answer = asyncio.Event(), asyncio.Event()
    identify = rig.sign_ins._identify

    async def slowly(*args: Any) -> tuple[str, str]:
        asked.set()
        await answer.wait()
        return await identify(*args)

    monkeypatch.setattr(rig.sign_ins, "_identify", slowly)
    callback = asyncio.create_task(rig.sign_ins.finish("youtube", begun["state"], begun["code"]))
    await asked.wait()
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    answer.set()
    with pytest.raises(SignInProblem) as problem:
        await callback
    assert problem.value.code == "expired_link"
    with pytest.raises(SignInProblem) as problem:
        await rig.sign_ins.finish("youtube", waiting["state"], waiting["code"])
    assert problem.value.code == "expired_link"
    assert rows(rig, Connection) == [0]


async def test_a_sign_in_cannot_come_back_while_google_is_asked(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting = await approved(rig)
    revoke = rig.sign_ins.revoke

    async def come_back(service: Any) -> bool:
        confirmed = await revoke(service)
        with pytest.raises(SignInProblem) as problem:
            await rig.sign_ins.finish("youtube", waiting["state"], waiting["code"])
        assert problem.value.code == "expired_link"
        return confirmed

    monkeypatch.setattr(rig.sign_ins, "revoke", come_back)
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True


async def test_no_keys_are_left_after_a_clean_up(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither those of an attempt before it, nor of one that begins while Google is asked."""
    await approved(rig)
    revoke = rig.sign_ins.revoke

    async def meanwhile(service: Any) -> bool:
        await approved(rig)
        return await revoke(service)

    monkeypatch.setattr(rig.sign_ins, "revoke", meanwhile)
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert [one["has_keys"] for one in rig.sign_ins.connections()] == [False, False]


async def test_a_file_in_use_is_reported_and_finished_at_the_next_start(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    with monkeypatch.context() as patch:
        patch.setattr("segue.worker.clean_up.erase_deleted", lambda _: False)
        with pytest.raises(RestartNeeded) as raised:
            await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert raised.value.access_revoked is True
    assert rows(rig, Connection, Match, Write) == [0] * 3
    assert cleaned_up_at(rig) == rig.clock()
    with pytest.raises(RestartNeeded) as raised:
        await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert raised.value.access_revoked is True
    assert b"v-One" in stored_bytes(rig)
    rig.restart()
    assert b"v-One" not in stored_bytes(rig)
    assert await clean_up(rig.sessions, rig.sign_ins, rig.clock) is True


@pytest.mark.parametrize("state", ["testing", "running", "checking"])
async def test_clean_up_is_refused_while_the_worker_may_run(rig: Rig, state: str) -> None:
    rig.library(["One"])
    await rig.runner.run_once()
    rig.set_state(state)
    with pytest.raises(MoveUnderWay):
        await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert rig.migration() == (state, None)
    assert rig.fake.requests_to("/revoke") == []
    assert rows(rig, Connection, Match, Write) == [1, 1, 1]


async def test_clean_up_half_way_saves_what_was_reached(rig: Rig) -> None:
    rig.use(limits(writes=2))
    rig.library(["One", "Two", "Three"])
    assert await rig.runner.run_once() == "allowance"
    rig.set_state("paused")
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(2, 3, 0, False, False, 0, 0, True)
    assert rig.migration() == ("finished", None)
    with rig.sessions() as session:
        assert session.scalars(select(Migration.finished_at)).one() == rig.clock()


async def test_clean_up_before_the_start_does_not_call_the_songs_moved(rig: Rig) -> None:
    rig.library(["One", "Two"], state="ready")  # nothing is planned yet
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(0, 2, 0, False, False, 0, 0, True)


async def test_clean_up_keeps_only_the_last_read_of_an_earlier_check(rig: Rig) -> None:
    rig.library(["One"])
    await to_the_end(rig)
    rig.on_spotify(["One", "Two", "Three"])
    rig.set_state("checking")
    read_at = rig.clock().isoformat()
    assert await check(rig) is None  # Two and Three are new
    rig.set_state("paused")
    await clean_up(rig.sessions, rig.sign_ins, rig.clock)
    assert Report(**rig.report()) == Report(
        1, 3, 2, True, False, 0, 0, True, spotify_read_at=read_at
    )


async def test_idle_waits_for_the_request_that_is_under_way(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.library(["One"], state="choosing")
    asked, answer = asyncio.Event(), asyncio.Event()

    async def slowly(send: Callable[[], Awaitable[Any]]) -> Any:
        asked.set()
        await answer.wait()
        return await send()

    around(rig, monkeypatch, "search", 1, slowly)
    async with running(rig), asyncio.timeout(5):
        await rig.runner.idle()  # nothing to do yet
        rig.set_state("running")
        rig.runner.wake()
        await asked.wait()
        rig.set_state("paused")
        idle = asyncio.create_task(rig.runner.idle())
        await asyncio.sleep(0.02)
        assert not idle.done()
        answer.set()
        await idle
        await clean_up(rig.sessions, rig.sign_ins, rig.clock)
        await asyncio.sleep(0.02)
    assert rows(rig, Match, Candidate, Write, AllowanceDay) == [0] * 4


async def test_an_unexpected_failure_leaves_the_worker_idle(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(runner, "final_check", broken)
    rig.library(["One"], state="checking")
    async with running(rig), asyncio.timeout(5):
        await until(lambda: rig.migration()[0] == "paused")
        await rig.runner.idle()
