"""The end of a move: the final check, keeping YouTube's data fresh, and removing it all.

After the check the user cancels Spotify, so a song that is not on YouTube must show up here.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from itertools import batched, groupby

from sqlalchemy import ColumnElement, and_, delete, distinct, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from segue.clock import Clock
from segue.errors import ErrorKind, ServiceError
from segue.library import save_library
from segue.matching.score import Video
from segue.models import (
    AllowanceDay,
    Candidate,
    Connection,
    Entry,
    Match,
    Migration,
    SourceList,
    Write,
    WriteState,
)
from segue.planner.order import song_order
from segue.planner.writes import sync_writes
from segue.signin import SignIns
from segue.sources.base import ByHand, Library, Source
from segue.worker.context import ACTIVE_STATES, RETRY_DELAYS, Context, PassEnded
from segue.worker.status import UNFINISHED, song_statuses

log = logging.getLogger(__name__)

MAX_AGE = timedelta(days=29)  # YouTube's data has to be refreshed or deleted after 30 days
ADDED_LATER = "Added on Spotify after you chose what to move"
_LIKES_AT_ONCE = 50  # so that a pause, or a busy answer, costs no more than that
_CHUNK = 500

_FINISHED: tuple[WriteState, ...] = ("done", "already_there")
_FOUND_MISSING: tuple[ErrorKind, ...] = ("not_found_at_check", "playlist_gone")
# The lists that `song_order` goes by.
_CHOSEN: ColumnElement[bool] = and_(SourceList.selected, SourceList.movable == "yes")


@dataclass(frozen=True)
class Report:
    songs_moved: int
    songs_total: int
    new_from_spotify: int  # over all rounds of the check
    spotify_checked: bool
    missing: int  # songs that were on YouTube once and are not there any more
    repeats_refused: int  # playlist entries, not songs


class MoveUnderWay(Exception):
    """Nothing can be removed while the worker may be moving songs: pause the move first."""


# ---- the final check -----------------------------------------------------------------------------


async def final_check(context: Context, source: Source | None) -> Report | None:
    """Read Spotify once more, then compare YouTube with the saved library.

    None: there is something to move again, so the move has to go on and be checked once more.
    What is not on YouTube any more becomes a failed write, which the user can retry. Whatever
    stops the check comes out as `PassEnded`, or as the `ServiceError` of a target that stays
    busy; the next check then starts from the beginning and loses nothing.
    """
    context.check_active()
    with context.sessions.begin() as session:
        if sync_writes(session):  # a song without planned writes would count as moved
            return None
    has_more = await _take_new_songs(context, source)
    if has_more:
        return None
    await _check_likes(context)
    await _check_playlists(context)
    with context.sessions() as session:
        if is_waiting(session):
            return None  # the user gave the worker something to do meanwhile
        return _report(session, spotify_checked=has_more is not None)


def is_waiting(session: Session) -> bool:
    """Whether a song is waiting to be moved.

    Not whether a write is: the creation of a playlist that was given up waits for good.
    """
    return "waiting" in song_statuses(session, song_order(session)).values()


def _report(session: Session, *, spotify_checked: bool, new_songs: int = 0) -> Report:
    """What the database says now. `new_songs` come on top of those of earlier rounds."""
    order = song_order(session)
    statuses = song_statuses(session, order)
    in_plan = select(Write).join(SourceList, SourceList.id == Write.list_id).where(_CHOSEN)
    missing = in_plan.with_only_columns(func.count(distinct(Write.track_id))).where(
        Write.state == "failed",
        Write.error_kind.in_(_FOUND_MISSING),
        Write.done_on.is_not(None),  # finished once; the others never were on YouTube
    )
    refused = in_plan.with_only_columns(func.count()).where(
        Write.state == "already_there", Write.error_kind.is_not(None)
    )
    earlier = session.scalars(select(Migration.report)).one() or {}
    return Report(
        songs_moved=sum(1 for status in statuses.values() if status == "moved"),
        songs_total=len(order),
        new_from_spotify=earlier.get("new_from_spotify", 0) + new_songs,
        spotify_checked=spotify_checked,
        missing=session.scalars(missing).one(),
        repeats_refused=session.scalars(refused).one(),
    )


# ---- Spotify


async def _take_new_songs(context: Context, source: Source | None) -> bool | None:
    """Whether Spotify has something new, which is in the plan then. None: nobody could tell.

    Nothing that Spotify does or sends may keep the move from finishing: the user may have
    cancelled it already.
    """
    if source is None:
        return None
    try:
        library = await source.read(lambda _message: context.check_active())
        context.check_active()
        return await asyncio.to_thread(_add_new, context.sessions, library)
    except (PassEnded, OperationalError):
        raise  # a pause, or a locked database: not Spotify's doing
    except Exception as error:
        # Only the kind or type: the message can hold titles.
        cause = error.kind if isinstance(error, ServiceError) else type(error).__name__
        log.warning("Spotify could not be checked: %s", cause)
        return None


def _add_new(sessions: sessionmaker[Session], library: Library) -> bool:
    """Save what was read and plan what is new in it. Returns whether anything is.

    All in one transaction. `save_library` marks every new playlist as chosen, and a crash must
    not leave one like that which the user would have to choose first.
    """
    with sessions.kw["bind"].begin() as connection:
        # Commits of these sessions only end them; the connection commits everything at the end.
        inside: sessionmaker[Session] = sessionmaker(
            connection, expire_on_commit=False, join_transaction_mode="rollback_only"
        )
        with inside.begin() as session:
            left_out = _playlists_to_leave_out(session, library)
        by_hand = tuple(
            ByHand("playlist", name, ADDED_LATER, f"added-later:{spotify_id}")
            for spotify_id, name in left_out.items()
        )
        save_library(inside, replace(library, by_hand=(*library.by_hand, *by_hand)))
        with inside.begin() as session:
            session.execute(
                update(SourceList)
                .where(SourceList.spotify_id.in_(list(left_out)))
                .values(selected=False)
            )
            planned = set(session.scalars(select(Write.key)))
            sync_writes(session)
            new = [
                track_id
                for key, track_id in session.execute(select(Write.key, Write.track_id))
                if key not in planned
            ]
            if new:
                songs = len({track_id for track_id in new if track_id is not None})
                report = _report(session, spotify_checked=True, new_songs=songs)
                session.execute(
                    update(Migration).where(Migration.id == 1).values(report=asdict(report))
                )
            return bool(new)


def _playlists_to_leave_out(session: Session, library: Library) -> dict[str, str]:
    """The playlists (ID and name) that are new since the user chose, if they stay behind.

    They are moved only if the user wanted every playlist there was.
    """
    known = {
        spotify_id: selected
        for spotify_id, selected in session.execute(
            select(SourceList.spotify_id, SourceList.selected).where(
                SourceList.kind == "playlist", SourceList.movable == "yes"
            )
        )
    }
    if all(known.values()):
        return {}
    return {
        one.spotify_id: one.name
        for one in library.lists
        if one.kind == "playlist" and one.movable == "yes" and one.spotify_id not in known
    }


# ---- YouTube


async def _check_likes(context: Context) -> None:
    with context.sessions() as session:
        likes = session.execute(
            select(Write.id, Write.video_id)
            .join(SourceList, SourceList.id == Write.list_id)
            .where(_CHOSEN, Write.kind == "like", Write.state.in_(_FINISHED))
        ).all()
    videos = sorted({like.video_id for like in likes if like.video_id is not None})
    liked: set[str] = set()
    for some in batched(videos, _LIKES_AT_ONCE):
        liked |= await _ask(context, partial(context.target.liked_among, some))
    _fail(context, [like.id for like in likes if like.video_id not in liked], "not_found_at_check")


async def _check_playlists(context: Context) -> None:
    """Every entry needs its own copy of its video in the playlist.

    Except a repeat that YouTube refused: it added none, so any copy at all is enough for it.
    """
    with context.sessions() as session:
        entries = session.execute(
            select(
                Write.list_id,
                SourceList.target_id,
                Write.id,
                Write.video_id,
                Write.error_kind.is_not(None).label("was_refused"),
            )
            .join(SourceList, SourceList.id == Write.list_id)
            .join(Entry, Entry.id == Write.entry_id)
            .where(_CHOSEN, Write.kind == "entry", Write.state.in_(_FINISHED))
            .order_by(Write.list_id, Entry.position)
        ).all()
    for (_, playlist_id), group in groupby(entries, key=lambda row: (row.list_id, row.target_id)):
        in_list = list(group)
        contents = await _contents(context, playlist_id)
        if contents is None:
            _fail(context, [entry.id for entry in in_list], "playlist_gone")
            continue
        there = Counter(contents)
        left = Counter(contents)
        missing: list[int] = []
        for entry in in_list:  # the last ones find no copy left
            if (there if entry.was_refused else left)[entry.video_id] <= 0:
                missing.append(entry.id)
            elif not entry.was_refused:
                left[entry.video_id] -= 1
        _fail(context, missing, "not_found_at_check")


async def _contents(context: Context, playlist_id: str | None) -> list[str] | None:
    """The videos in a playlist, or None if it does not exist any more."""
    if playlist_id is None:
        return None
    try:
        return await _ask(context, partial(context.target.playlist_video_ids, playlist_id))
    except ServiceError as error:
        if error.kind != "playlist_gone":
            raise
        return None


async def _ask[T](context: Context, request: Callable[[], Awaitable[T]]) -> T:
    """Ask the target, with the worker's waits when it is busy."""
    for delay in RETRY_DELAYS:
        try:
            return await context.call(request)
        except ServiceError as error:
            if error.kind != "busy":
                raise
        await context.sleep(delay)
    return await context.call(request)


def _fail(context: Context, write_ids: Sequence[int], kind: ErrorKind) -> None:
    """Mark finished writes as failed. They keep their video and the day they were done on."""
    songs: set[int] = set()
    with context.sessions.begin() as session:
        for chunk in batched(write_ids, _CHUNK):
            failed = session.scalars(
                update(Write)
                .where(Write.id.in_(chunk), Write.state.in_(_FINISHED))
                .values(state="failed", error_kind=kind)
                .returning(Write.track_id)
            )
            songs.update(track_id for track_id in failed if track_id is not None)
    context.settle(sorted(songs))


# ---- old data ------------------------------------------------------------------------------------


async def refresh_old_matches(context: Context) -> None:
    """Ask YouTube again for what it said about videos more than 29 days ago.

    What cannot be used any more is forgotten, and a song that still needs it is searched for
    again. A failure that says nothing about the allowance or the sign-in is left for tomorrow.
    """
    old = context.clock() - MAX_AGE
    with context.sessions() as session:
        matched = session.scalars(
            select(Match.video_id).where(Match.state == "matched", Match.checked_at < old)
        )
        ids = {video_id for video_id in matched if video_id is not None}
        ids.update(session.scalars(select(Candidate.video_id).where(Candidate.fetched_at < old)))
    if not ids:
        return
    asked = sorted(ids)
    try:
        videos = await context.call(lambda: context.target.videos(asked))
    except ServiceError as error:
        log.warning("old matches could not be refreshed: %s", error.kind)
        return
    with context.sessions.begin() as session:
        _save_refreshed(session, asked, {video.id: video for video in videos}, old, context.clock())


def _save_refreshed(
    session: Session, asked: Sequence[str], usable: dict[str, Video], old: datetime, now: datetime
) -> None:
    """Every statement looks again at what it changes: the user may have chosen meanwhile."""
    is_old = and_(Match.state == "matched", Match.checked_at < old)
    for gone in batched([video_id for video_id in asked if video_id not in usable], _CHUNK):
        session.execute(
            delete(Candidate).where(Candidate.video_id.in_(gone), Candidate.fetched_at < old)
        )
        _search_again(session, and_(is_old, Match.video_id.in_(gone)))
    # Also the songs that are moved although their video is gone: its ID tells what was added.
    for chunk in batched(asked, _CHUNK):
        session.execute(
            update(Match).where(is_old, Match.video_id.in_(chunk)).values(checked_at=now)
        )
    for candidate in session.scalars(select(Candidate).where(Candidate.fetched_at < old)):
        video = usable.get(candidate.video_id)
        if video is not None:
            candidate.title, candidate.channel = video.title, video.channel
            candidate.duration_s = round(video.duration_s) or None  # 0 means unknown
            candidate.fetched_at = now


def _search_again(session: Session, matches: ColumnElement[bool]) -> None:
    """Songs among these that still have something to send start again without a video."""
    unfinished = select(Write.track_id).where(
        Write.state.in_(UNFINISHED), Write.track_id.is_not(None)
    )
    songs = session.scalars(
        update(Match)
        .where(matches, Match.track_id.in_(unfinished))
        .values(
            state="waiting",
            searches_done=0,
            video_id=None,
            score=None,
            decided_by=None,
            checked_at=None,
        )
        .returning(Match.track_id)
    ).all()
    for chunk in batched(songs, _CHUNK):
        session.execute(
            update(Write)
            .where(Write.track_id.in_(chunk), Write.state.in_(UNFINISHED))
            .values(attempts=0, video_id=None)
        )


# ---- cleaning up ---------------------------------------------------------------------------------


async def clean_up(sessions: sessionmaker[Session], signins: SignIns, clock: Clock) -> bool:
    """End the move, sign out and delete everything that came from YouTube.

    Returns whether Google confirmed that access was revoked; the local data goes either way.
    Raises `MoveUnderWay` while the worker may run. After a pause it can still be busy with its
    last request, so wait for `Runner.idle()` first.
    """
    _end_move(sessions, clock())
    was_revoked = await signins.revoke("youtube")
    await asyncio.to_thread(_delete_stored_data, sessions)
    return was_revoked


def _end_move(sessions: sessionmaker[Session], now: datetime) -> None:
    """Finish the move where it is, with a report if the final check did not write one."""
    with sessions.begin() as session:
        result = session.execute(  # first, for the lock: the worker cannot start meanwhile
            update(Migration)
            .where(Migration.id == 1, Migration.state.not_in(ACTIVE_STATES))
            .values(pause_reason=None)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise MoveUnderWay("The move is under way. Pause it first.")
        migration = session.get_one(Migration, 1)
        if migration.state == "finished" and migration.report is not None:
            return
        sync_writes(session)  # without its writes, a song would count as moved
        migration.report = asdict(_report(session, spotify_checked=False))
        migration.finished_at = now
        migration.state = "finished"


def _delete_stored_data(sessions: sessionmaker[Session]) -> None:
    with sessions.begin() as session:
        for table in (Connection, Candidate, Match, Write, AllowanceDay):
            session.execute(delete(table))
        session.execute(update(SourceList).values(target_id=None))
    # Deleted rows can still be read in the file until it is written anew. VACUUM does that, but
    # into the write-ahead log. Only the checkpoint after it replaces the old file and empties
    # the log; the other way round, the old rows would stay.
    engine = sessions.kw["bind"]
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql("VACUUM")
        is_busy = connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").one()[0]
    if is_busy:
        log.warning("deleted data stays in the database file until the app is closed")
