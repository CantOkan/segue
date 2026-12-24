"""The end of a move: the final check, keeping YouTube's data fresh, and removing it all.

After the check the user cancels Spotify, so a song that is not on YouTube must show up here.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator, Sequence, Set
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from itertools import batched, groupby

from sqlalchemy import (
    ColumnElement,
    and_,
    delete,
    distinct,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from segue.clock import Clock
from segue.db import erase_deleted
from segue.errors import ErrorKind, ServiceError
from segue.library import save_library
from segue.matching.score import Video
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
    WriteKind,
    WriteState,
)
from segue.planner.order import song_order
from segue.planner.writes import sync_writes
from segue.signin import SignIns
from segue.sources.base import ByHand, Library, Source
from segue.worker.context import ACTIVE_STATES, Context, PassEnded
from segue.worker.status import UNFINISHED, SongStatus, failure_text, song_statuses

log = logging.getLogger(__name__)

MAX_AGE = timedelta(days=29)  # YouTube's data has to be refreshed or deleted after 30 days
ADDED_LATER = "Added on Spotify after you chose what to move"
_VIDEOS_AT_ONCE = 50  # so that a pause, or a busy answer, costs no more than that
_CHUNK = 500

_FINISHED: tuple[WriteState, ...] = ("done", "already_there")
_FOUND_MISSING: tuple[ErrorKind, ...] = ("not_found_at_check", "playlist_gone", "video_removed")
# The lists that `song_order` goes by.
_CHOSEN: ColumnElement[bool] = and_(SourceList.selected, SourceList.movable == "yes")
# What a check compares: whatever should be on YouTube, and what an earlier check did not find
# there, because that can have been a false alarm.
_COMPARED: ColumnElement[bool] = or_(
    Write.state.in_(_FINISHED),
    and_(Write.state == "failed", Write.error_kind == "not_found_at_check"),
)
# On YouTube once, until its video was gone. It is compared again if the video comes back.
_REMOVED: ColumnElement[bool] = and_(
    Write.state == "failed",
    Write.error_kind == "video_removed",
    Write.done_on.is_not(None),
    Write.video_id.is_not(None),  # none after a retry that failed before anything was sent
)
# A repeat in a playlist that YouTube refused, so that it added no copy.
_WAS_REFUSED: ColumnElement[bool] = and_(
    Write.state == "already_there", Write.error_kind.is_not(None)
)

# Failures whose sentence names the playlist itself.
_ABOUT_A_PLAYLIST: tuple[ErrorKind, ...] = ("playlist_full", "playlist_gone")

# Why a song was not moved, for those that never failed.
_NOT_MOVED: dict[SongStatus, str] = {
    "skipped": "You skipped this song.",
    "review": "Segue was not sure which video is right, and you chose none.",
    "waiting": "You ended the move before Segue was done with this song.",
}


@dataclass(frozen=True)
class Report:
    songs_moved: int
    songs_total: int
    new_from_spotify: int  # over all rounds of the check
    spotify_checked: bool  # everything that can be moved was read once more
    youtube_checked: bool  # everything that was moved was looked for
    missing: int  # songs that were on YouTube once and are not there any more
    repeats_refused: int  # playlist entries, not songs
    # Whether Google confirmed at the clean-up that Segue has no access any more. None before it.
    access_revoked: bool | None = None


class MoveUnderWay(Exception):
    """Nothing can be removed while the worker may be moving songs: pause the move first."""


class RestartNeeded(Exception):
    """The clean-up is done, but the database file was in use and still holds deleted data.

    Nothing has to be called again: the next start of the app finishes it. Until then
    `Migration.restart_needed` is set.
    """

    def __init__(self, access_revoked: bool) -> None:
        super().__init__("Restart Segue to finish removing the data.")
        self.access_revoked = access_revoked  # what `clean_up` would have returned


# ---- the final check -----------------------------------------------------------------------------


async def final_check(context: Context, source: Source | None) -> Report | None:
    """Read Spotify once more, then compare YouTube with the saved library.

    None: there is something to move again, so the move has to go on and be checked once more.
    What is not on YouTube any more becomes a failed write, which the user can retry. Whatever
    stops the check comes out as `PassEnded`, or as a `ServiceError` if the target stays busy or
    one of its answers cannot be used; the next check starts from the beginning and loses nothing.
    """
    context.check_active()
    with context.sessions.begin() as session:
        if sync_writes(session):  # a song without planned writes would count as moved
            return None
    has_more, was_checked = await _take_new_songs(context, source)
    if has_more:
        return None
    await _check_youtube(context)
    with context.sessions() as session:
        if is_waiting(session):
            return None  # the user gave the worker something to do meanwhile
        return _report(session, spotify_checked=was_checked, youtube_checked=True)


def is_waiting(session: Session) -> bool:
    """Whether a song is waiting to be moved.

    Not whether a write is: the creation of a playlist that was given up waits for good.
    """
    return "waiting" in song_statuses(session, song_order(session)).values()


def _report(
    session: Session, *, spotify_checked: bool, youtube_checked: bool, new_songs: int = 0
) -> Report:
    """What the database says now. `new_songs` come on top of those of earlier rounds."""
    order = song_order(session)
    statuses = song_statuses(session, order)
    in_plan = select(Write).join(SourceList, SourceList.id == Write.list_id).where(_CHOSEN)
    missing = in_plan.with_only_columns(func.count(distinct(Write.track_id))).where(
        Write.state == "failed",
        Write.error_kind.in_(_FOUND_MISSING),
        Write.done_on.is_not(None),  # finished once; the others never were on YouTube
        Write.track_id.not_in(select(Match.track_id).where(Match.state == "skipped")),
    )
    refused = in_plan.with_only_columns(func.count()).where(_WAS_REFUSED)
    earlier = session.scalars(select(Migration.report)).one() or {}
    return Report(
        songs_moved=sum(1 for status in statuses.values() if status == "moved"),
        songs_total=len(order),
        new_from_spotify=earlier.get("new_from_spotify", 0) + new_songs,
        spotify_checked=spotify_checked,
        youtube_checked=youtube_checked,
        missing=session.scalars(missing).one(),
        repeats_refused=session.scalars(refused).one(),
    )


# ---- Spotify


async def _take_new_songs(context: Context, source: Source | None) -> tuple[bool, bool]:
    """Whether Spotify has something new, which is in the plan then, and whether all was read.

    Nothing that Spotify does or sends may keep the move from finishing: the user may have
    cancelled it already.
    """
    if source is None:
        return False, False
    try:
        library = await source.read(lambda _message: context.check_active())
        context.check_active()
        return await asyncio.to_thread(_add_new, context.sessions, library), library.complete
    except (PassEnded, OperationalError):
        raise  # a pause, or a locked database: not Spotify's doing
    except Exception as error:
        # Only the kind or type: the message can hold titles.
        cause = error.kind if isinstance(error, ServiceError) else type(error).__name__
        log.warning("Spotify could not be checked: %s", cause)
        return False, False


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
            # The user may have ticked off the same problem of an earlier read.
            problems = [one.key for one in library.by_hand if one.is_problem]
            session.execute(
                update(ByHandItem).where(ByHandItem.key.in_(problems)).values(done=False)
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
                report = _report(
                    session,
                    spotify_checked=library.complete,
                    youtube_checked=False,
                    new_songs=songs,
                )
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


@dataclass(frozen=True)
class _Sent:
    """A like or an entry that should be on YouTube."""

    write_id: int
    video_id: str
    list_id: int | None
    playlist_id: str | None
    was_refused: bool


async def _check_youtube(context: Context) -> None:
    """Look for everything that was moved, and mark what is not there any more as failed.

    An answer that cannot be used must not hide what the others tell, so its error only comes
    out at the end. Whatever ends the pass stops the check at once, and so does a busy target.
    One playlist can stay busy on its own, but two in a row are an outage.
    """
    # The videos first, because YouTube goes on listing one that was removed.
    likes, entries = _what_was_sent(context, or_(_COMPARED, _REMOVED))
    videos = [partial(_check_videos, context, some) for some in _by_video([*likes, *entries])]
    errors = await _run_all(videos, max_busy=1)
    likes, entries = _what_was_sent(context, _COMPARED)  # not those whose video is gone
    liked = [partial(_check_likes, context, some) for some in _by_video(likes)]
    errors += await _run_all(liked, max_busy=1)
    playlists = [
        partial(_check_playlist, context, list(some))
        for _, some in groupby(entries, key=lambda entry: entry.list_id)
    ]
    errors += await _run_all(playlists, max_busy=2)
    if errors:
        raise errors[0]


async def _run_all(
    checks: Sequence[Callable[[], Awaitable[None]]], *, max_busy: int
) -> list[ServiceError]:
    """Returns the errors of these checks. Raises once so many in a row found the target busy."""
    errors: list[ServiceError] = []
    busy = 0
    for check in checks:
        try:
            await check()
        except ServiceError as error:
            busy = busy + 1 if error.kind == "busy" else 0
            if busy == max_busy:
                raise
            errors.append(error)
        else:
            busy = 0
    return errors


def _what_was_sent(
    context: Context, wanted: ColumnElement[bool]
) -> tuple[list[_Sent], list[_Sent]]:
    """Likes, and entries by list and position."""
    columns = Write.kind, Write.id, Write.video_id, Write.list_id, SourceList.target_id
    with context.sessions() as session:
        rows = session.execute(
            select(*columns, _WAS_REFUSED)
            .join(SourceList, SourceList.id == Write.list_id)
            .outerjoin(Entry, Entry.id == Write.entry_id)
            .where(_CHOSEN, Write.kind.in_(("like", "entry")), wanted)
            .order_by(Write.list_id, Entry.position)
        ).all()
    found: dict[WriteKind, list[_Sent]] = {"like": [], "entry": []}
    for kind, write_id, video_id, list_id, playlist_id, was_refused in rows:
        if video_id is None:
            raise RuntimeError("a finished write has no video")
        found[kind].append(_Sent(write_id, video_id, list_id, playlist_id, was_refused))
    return found["like"], found["entry"]


def _by_video(writes: Sequence[_Sent]) -> Iterator[dict[str, list[int]]]:
    """The IDs of these writes by the video they used, for a few videos at a time."""
    found: dict[str, list[int]] = {}
    for write in writes:
        found.setdefault(write.video_id, []).append(write.write_id)
    for some in batched(sorted(found.items()), _VIDEOS_AT_ONCE):
        yield dict(some)


async def _check_videos(context: Context, writes: dict[str, list[int]]) -> None:
    """An answer can be incomplete, so a video is only gone if two answers say so."""
    gone = set(writes)
    for _ in range(2):
        if gone:
            asked = sorted(gone)
            usable = await _ask(context, partial(context.target.videos, asked))
            gone.difference_update(video.id for video in usable)
    _mark_missing(context, _writes_of(writes, gone), "video_removed")
    # For the checks that follow, a video that came back is one like any other.
    back = _writes_of(writes, writes.keys() - gone)
    _change(context, back, _REMOVED, "failed", "not_found_at_check")


async def _check_likes(context: Context, writes: dict[str, list[int]]) -> None:
    liked = await _ask(context, lambda: context.target.liked_among(list(writes)))
    _mark_missing(context, _writes_of(writes, writes.keys() - liked), "not_found_at_check")
    _take_back(context, _writes_of(writes, writes.keys() & liked))


def _writes_of(writes: dict[str, list[int]], videos: Set[str]) -> list[int]:
    return [write_id for video in sorted(videos) for write_id in writes[video]]


async def _check_playlist(context: Context, entries: Sequence[_Sent]) -> None:
    """Every entry needs its own copy of its video in the playlist.

    Except a repeat that YouTube refused: it added none, so any copy at all is enough for it.
    """
    try:
        contents = await _contents(context, entries[0].playlist_id)
    except ServiceError as error:
        if error.kind != "playlist_gone":
            raise
        _mark_missing(context, [entry.write_id for entry in entries], "playlist_gone")
        return
    copies = Counter(contents)
    left = Counter(contents)
    there: list[int] = []
    missing: list[int] = []
    for entry in entries:  # by position, so that the last ones find no copy left
        if (copies if entry.was_refused else left)[entry.video_id] <= 0:
            missing.append(entry.write_id)
            continue
        there.append(entry.write_id)
        if not entry.was_refused:
            left[entry.video_id] -= 1
    _mark_missing(context, missing, "not_found_at_check")
    _take_back(context, there)


async def _contents(context: Context, playlist_id: str | None) -> list[str]:
    if playlist_id is None:
        raise ServiceError("playlist_gone", "This list has no playlist on YouTube.")
    request = partial(context.target.playlist_video_ids, playlist_id)
    return await _ask(context, request, playlist_id)


async def _ask[T](
    context: Context, request: Callable[[], Awaitable[T]], playlist_id: str | None = None
) -> T:
    return await context.retry_while_busy(lambda: context.call(request, playlist_id=playlist_id))


def _mark_missing(context: Context, write_ids: Sequence[int], kind: ErrorKind) -> None:
    """They keep their video and the day they were done on."""
    _change(context, write_ids, _COMPARED, "failed", kind)


def _take_back(context: Context, write_ids: Sequence[int]) -> None:
    """These are there after all, if an earlier check did not find them."""
    _change(context, write_ids, and_(_COMPARED, Write.state == "failed"), "done", None)


def _change(
    context: Context,
    write_ids: Sequence[int],
    still: ColumnElement[bool],
    state: WriteState,
    error: ErrorKind | None,
) -> None:
    """Change those that are still like that: the user may have changed something meanwhile."""
    songs: set[int | None] = set()
    with context.sessions.begin() as session:
        for chunk in batched(write_ids, _CHUNK):
            songs.update(
                session.scalars(
                    update(Write)
                    .where(Write.id.in_(chunk), still)
                    .values(state=state, error_kind=error)
                    .returning(Write.track_id)
                )
            )
    context.settle(sorted(track_id for track_id in songs if track_id is not None))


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
    Raises `MoveUnderWay` while the worker may run, and `RestartNeeded` if everything is deleted
    but the file could not be written anew. After a clean-up it only tells the same again. After a
    pause the worker can still be busy with its last request, so wait for `Runner.idle()` first.
    """
    with sessions.begin() as session:
        migration = _end_move(session, clock())
        is_over = migration.cleaned_up_at is not None
        is_connected = session.get(Connection, "youtube") is not None
    if not is_over:
        signins.forget_started()
        if is_connected:
            _save_answer(sessions, await signins.revoke("youtube"))
        await asyncio.to_thread(_delete_stored_data, sessions, clock())
    return _outcome(sessions)


def _end_move(session: Session, now: datetime) -> Migration:
    """Finish the move where it is, with a report if the final check did not write one."""
    result = session.execute(  # first, for the lock: the worker cannot start meanwhile
        update(Migration)
        .where(Migration.id == 1, Migration.state.not_in(ACTIVE_STATES))
        .values(pause_reason=None)
    )
    if result.rowcount != 1:  # type: ignore[attr-defined]
        raise MoveUnderWay("The move is under way. Pause it first.")
    migration = session.get_one(Migration, 1)
    if migration.state != "finished" or migration.report is None:
        sync_writes(session)  # without its writes, a song would count as moved
        # Google can have answered already, before the user went on with the move once more.
        answer = (migration.report or {}).get("access_revoked")
        report = _report(session, spotify_checked=False, youtube_checked=False)
        migration.report = asdict(replace(report, access_revoked=answer))
        migration.finished_at = now
        migration.state = "finished"
    return migration


def _save_answer(sessions: sessionmaker[Session], was_revoked: bool) -> None:
    """Keep what Google said: the sign-in is gone, so nobody can ask a second time."""
    with sessions.begin() as session:
        migration = session.get_one(Migration, 1)
        migration.report = {**(migration.report or {}), "access_revoked": was_revoked}


def _outcome(sessions: sessionmaker[Session]) -> bool:
    """What a clean-up that deleted everything returns, or raises."""
    with sessions() as session:
        migration = session.get_one(Migration, 1)
        was_revoked = (migration.report or {}).get("access_revoked") is True
        restart_needed = migration.restart_needed
    if restart_needed:
        raise RestartNeeded(was_revoked)
    return was_revoked


def _delete_stored_data(sessions: sessionmaker[Session], now: datetime) -> None:
    with sessions.begin() as session:
        # Once more: the user can have gone on with the move while Google was asked.
        migration = _end_move(session, now)
        if migration.cleaned_up_at is None:  # otherwise another call was faster
            _list_what_was_not_moved(session)
            for table in (Connection, Candidate, Match, Write, AllowanceDay):
                session.execute(delete(table))
            session.execute(update(SourceList).values(target_id=None))
            migration.cleaned_up_at = now
            migration.restart_needed = True  # until `erase_deleted` is done
    erase_deleted(sessions.kw["bind"])


def _list_what_was_not_moved(session: Session) -> None:
    """Put each song that was not moved on the by-hand list: nothing else will tell after this."""
    sync_writes(session)
    statuses = song_statuses(session, song_order(session))
    failures = _failures(session)
    items: list[dict[str, str]] = []
    for track in session.scalars(select(Track).order_by(Track.id)):
        status = statuses.get(track.id, "moved")  # or only in lists that were not chosen
        if status == "moved":
            continue
        reason = _NOT_MOVED.get(status) or _why(failures[track.id])
        items.append(
            {
                "key": f"not-moved:{track.spotify_id}",
                "kind": "song",
                "name": track.title,
                "detail": " · ".join(filter(None, [", ".join(track.artists), reason])),
            }
        )
    if items:
        session.execute(insert(ByHandItem), items)


def _why(failures: Sequence[tuple[ErrorKind, str | None]]) -> str:
    """Each reason once, and then the playlists that the song is not in because of them."""
    sentences: list[str] = []
    playlists: list[str] = []
    for kind, playlist in failures:
        names_it = kind in _ABOUT_A_PLAYLIST
        sentences.append(failure_text(kind, playlist if names_it else None))
        if playlist is not None and not names_it:
            playlists.append(f"“{playlist}”")
    if playlists:
        sentences.append(f"The song is not in {' or '.join(dict.fromkeys(playlists))}.")
    return " ".join(dict.fromkeys(sentences))


def _failures(session: Session) -> dict[int, list[tuple[ErrorKind, str | None]]]:
    """Why songs failed, and in which playlist (its name on Spotify), if it was one."""
    of_matches = session.execute(
        select(Match.track_id, Match.error_kind).where(Match.state == "failed")
    )
    of_writes = session.execute(
        select(Write.track_id, Write.error_kind, SourceList.name, Write.kind)
        .join(SourceList, SourceList.id == Write.list_id)
        .where(Write.state == "failed")  # in any list, as `song_statuses` sees it
        .order_by(Write.id)
    )
    found: dict[int, list[tuple[ErrorKind, str | None]]] = {}
    for track_id, error in of_matches:
        found[track_id] = [(error or "unknown", None)]
    for song, error, playlist, kind in of_writes:
        if song is not None:
            failure = (error or "unknown", playlist if kind == "entry" else None)
            found.setdefault(song, []).append(failure)
    return found
