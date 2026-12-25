"""The final check: reading Spotify once more, and comparing YouTube with the saved library.

After it the user cancels Spotify, so a song that is not on YouTube must show up here.
"""

import asyncio
import contextlib
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from functools import partial
from itertools import batched, groupby
from typing import Any

from sqlalchemy import ColumnElement, and_, distinct, func, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from segue.db import chunks
from segue.errors import ErrorKind, NoConnection, ServiceError
from segue.library import added_later_key, save_library
from segue.log import described
from segue.models import (
    ByHandItem,
    Entry,
    Match,
    Migration,
    SourceList,
    Write,
    WriteKind,
    WriteState,
)
from segue.planner.order import CHOSEN, song_order
from segue.planner.writes import sync_writes
from segue.sources.base import ByHand, Library, Source, is_short
from segue.worker.context import Context, PassEnded
from segue.worker.status import SongStatus, song_statuses

log = logging.getLogger(__name__)

ADDED_LATER = "Added on Spotify after you chose what to move"
_VIDEOS_AT_ONCE = 50  # so that a pause, or a busy answer, costs no more than that
_SECOND_LOOK_AFTER = 5  # seconds, so that one short fault does not spoil both looks
_SPOTIFY_DELAYS = (60, 120, 240)  # seconds between the tries, if only Spotify cannot be reached

_FINISHED: tuple[WriteState, ...] = ("done", "already_there")
_FOUND_MISSING: tuple[ErrorKind, ...] = ("not_found_at_check", "playlist_gone", "video_removed")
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


@dataclass(frozen=True)
class Report:
    songs_moved: int
    songs_total: int
    new_from_spotify: int  # songs to move, over all rounds of the check
    # Everything that can be moved was read once more, at `spotify_read_at`. That stays true if a
    # later check cannot read it again.
    spotify_checked: bool
    youtube_checked: bool  # everything that was moved was looked for
    missing: int  # songs that were on YouTube once and are not there any more
    repeats_refused: int  # playlist entries, not songs
    # Whether Google confirmed at the clean-up that Segue has no access any more. None before it.
    access_revoked: bool | None = None
    songs_skipped: int = 0  # by the user; they are not in `songs_moved`
    new_by_hand: int = 0  # things that only the user can add, over all rounds of the check
    # The kinds of things (see `ByHand.kind`) of which Spotify did not show all in the last round,
    # or at `spotify_read_at`. Playlists stand for the likes too, and for `spotify_checked`.
    read_in_part: list[str] = field(default_factory=list)
    # When a check last read all of Spotify, and when a later one could not do it any more. Both
    # are ISO 8601.
    spotify_read_at: str | None = None
    spotify_not_read_at: str | None = None
    # Of the lists that count as read, those with less in them than Spotify says. The user has
    # compared them and ticked off their notes.
    lists_checked_by_user: int = 0


# What a read of Spotify says. After a complete one, the user may cancel Spotify.
_ABOUT_SPOTIFY = (
    "spotify_checked",
    "read_in_part",
    "spotify_read_at",
    "spotify_not_read_at",
    "lists_checked_by_user",
)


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
    spotify = await _read_spotify(context, source)
    if spotify.has_more:
        return None
    await _check_youtube(context)
    with context.sessions() as session:
        if is_waiting(session):
            return None  # the user gave the worker something to do meanwhile
        return spotify.added_to(current_report(session, youtube_checked=True))


def is_waiting(session: Session) -> bool:
    """Whether a song is waiting to be moved.

    Not whether a write is: the creation of a playlist that was given up waits for good.
    """
    return "waiting" in song_statuses(session, song_order(session)).values()


def current_report(session: Session, *, youtube_checked: bool) -> Report:
    """What the database says now, what is new since the check began, and what the last complete
    read of Spotify said."""
    order = song_order(session)
    statuses = song_statuses(session, order)
    in_plan = select(Write).join(SourceList, SourceList.id == Write.list_id).where(CHOSEN)
    missing = in_plan.with_only_columns(func.count(distinct(Write.track_id))).where(
        Write.state == "failed",
        Write.error_kind.in_(_FOUND_MISSING),
        Write.done_on.is_not(None),  # finished once; the others never were on YouTube
        Write.track_id.not_in(select(Match.track_id).where(Match.state == "skipped")),
    )
    refused = in_plan.with_only_columns(func.count()).where(_WAS_REFUSED)
    earlier = session.scalars(select(Migration.report)).one() or {}
    report = Report(
        songs_moved=sum(1 for status in statuses.values() if status == "moved"),
        songs_total=len(order),
        new_from_spotify=earlier.get("new_from_spotify", 0),
        spotify_checked=False,
        youtube_checked=youtube_checked,
        missing=session.scalars(missing).one(),
        repeats_refused=session.scalars(refused).one(),
        songs_skipped=skipped_songs(statuses),
        new_by_hand=earlier.get("new_by_hand", 0),
    )
    if earlier.get("spotify_read_at") is None:
        return report
    return replace(report, **{name: earlier[name] for name in _ABOUT_SPOTIFY})


def without_news(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """This saved report for a move that goes on after its end: the next check is another one, and
    counts what is new from zero."""
    return report and {**report, "new_from_spotify": 0, "new_by_hand": 0}


def skipped_songs(statuses: Mapping[int, SongStatus]) -> int:
    return sum(1 for status in statuses.values() if status == "skipped")


# ---- Spotify


@dataclass(frozen=True)
class _Reading:
    began: datetime
    has_more: bool = False  # there are new songs, which are in the plan now
    is_complete: bool = False
    in_part: list[str] = field(default_factory=list)  # as in the report
    lists_checked_by_user: int = 0
    has_new_numbers: bool = False  # there is a note that the user can tick off, but has not

    def added_to(self, report: Report) -> Report:
        """This report after the read. One that was not complete takes nothing back from an earlier
        one that was: the user may have cancelled Spotify since then, as the interface advised.

        Except from one that was only complete because the user had compared a list: with other
        numbers, that has to be done again.
        """
        began = self.began.isoformat()
        if self.is_complete:
            return replace(
                report,
                spotify_checked=True,
                read_in_part=self.in_part,
                spotify_read_at=began,
                spotify_not_read_at=None,
                lists_checked_by_user=self.lists_checked_by_user,
            )
        if report.spotify_read_at is None:
            return replace(report, read_in_part=self.in_part)
        report = replace(report, spotify_not_read_at=began)
        if report.lists_checked_by_user > 0 and self.has_new_numbers:
            return replace(
                report,
                spotify_checked=False,
                read_in_part=self.in_part,
                lists_checked_by_user=0,
            )
        return report


async def _read_spotify(context: Context, source: Source | None) -> _Reading:
    """Read Spotify once more, and save and plan what is new.

    Nothing that Spotify does or sends may keep the move from finishing: the user may have
    cancelled it already.
    """
    began = context.clock()
    if source is None:
        return _Reading(began)
    try:
        library = await _library_of(context, source)
        context.check_active()
        return await asyncio.to_thread(_add_new, context.sessions, library, began)
    except (PassEnded, OperationalError):
        raise  # a pause, or a locked database: not Spotify's doing
    except Exception as error:
        cause = error.kind if isinstance(error, ServiceError) else described(error)
        log.warning("Spotify could not be checked: %s", cause)
        return _Reading(began)


async def _library_of(context: Context, source: Source) -> Library:
    """Without a way to Spotify, look whether there is one to YouTube. If not, the whole check waits
    for the connection. If only Spotify is out of reach, it is tried a few times more."""

    def progress(_message: str) -> None:
        context.check_active()

    for delay in _SPOTIFY_DELAYS:
        try:
            return await source.read(progress)
        except NoConnection:
            with contextlib.suppress(ServiceError):  # which is an answer, too
                await context.call(context.target.playlists)
        await context.wait(delay)
    return await source.read(progress)


def _add_new(sessions: sessionmaker[Session], library: Library, began: datetime) -> _Reading:
    """Save what was read and plan what is new in it.

    All in one transaction. `save_library` marks every new playlist as chosen, and a crash must
    not leave one like that which the user would have to choose first. The report is saved also
    if there is nothing new: the check can be interrupted, and Spotify be gone at the next one.
    """
    with sessions.kw["bind"].begin() as connection:
        # Commits of these sessions only end them; the connection commits everything at the end.
        inside: sessionmaker[Session] = sessionmaker(
            connection, expire_on_commit=False, join_transaction_mode="rollback_only"
        )
        with inside.begin() as session:
            left_out = _playlists_to_leave_out(session, library)
            listed = set(session.scalars(select(ByHandItem.key)))
        by_hand = (
            *library.by_hand,
            *(
                ByHand("playlist", name, ADDED_LATER, added_later_key(spotify_id))
                for spotify_id, name in left_out.items()
            ),
        )
        save_library(inside, replace(library, by_hand=by_hand))
        with inside.begin() as session:
            session.execute(
                update(SourceList)
                .where(SourceList.spotify_id.in_(list(left_out)))
                .values(selected=False)
            )
            reading = _judge(session, library, began)
            planned = set(session.scalars(select(Write.key)))
            sync_writes(session)
            new = [
                track_id
                for key, track_id in session.execute(select(Write.key, Write.track_id))
                if key not in planned
            ]
            songs = len({track_id for track_id in new if track_id is not None})
            # Not the notes on what could not be read: those are nothing that the user could add.
            things = len({one.key for one in by_hand if not one.is_problem} - listed)
            reading = replace(reading, has_more=bool(new))
            report = reading.added_to(current_report(session, youtube_checked=False))
            report = replace(
                report,
                new_from_spotify=report.new_from_spotify + songs,
                new_by_hand=report.new_by_hand + things,
            )
            session.execute(
                update(Migration).where(Migration.id == 1).values(report=asdict(report))
            )
            return reading


def _judge(session: Session, library: Library, began: datetime) -> _Reading:
    """How much of Spotify was read, after everything was saved."""
    problems = {one.key: one.kind for one in library.by_hand if one.is_problem}
    # The user may have ticked off the same problem of an earlier read.
    again = [key for key in problems if not is_short(key)]
    session.execute(update(ByHandItem).where(ByHandItem.key.in_(again)).values(done=False))
    done = set(session.scalars(select(ByHandItem.key).where(ByHandItem.done)))
    lists = {key for key, kind in problems.items() if kind == "playlist"}
    is_complete = library.complete or (bool(lists) and lists <= done)
    others = sorted(set(problems.values()) - {"playlist"})
    return _Reading(
        began,
        is_complete=is_complete,
        in_part=others if is_complete else ["playlist", *others],
        lists_checked_by_user=len(lists & done),
        has_new_numbers=any(is_short(key) for key in lists - done),
    )


def _playlists_to_leave_out(session: Session, library: Library) -> dict[str, str]:
    """The playlists (ID and name) that are new since the user chose, if they stay behind.

    They are moved only if the user wanted every playlist there was.
    """
    known = {
        spotify_id: selected
        for spotify_id, selected in session.execute(
            select(SourceList.spotify_id, SourceList.selected).where(
                SourceList.kind == "playlist", SourceList.movable == "yes", SourceList.in_library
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
            .where(CHOSEN, Write.kind.in_(("like", "entry")), wanted)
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
    gone = await _unusable(context, writes)
    if gone:
        await context.sleep(_SECOND_LOOK_AFTER)
        gone = await _unusable(context, gone)
    _mark_missing(context, _writes_of(writes, gone), "video_removed")
    # For the checks that follow, a video that came back is one like any other.
    back = _writes_of(writes, writes.keys() - gone)
    _change(context, back, _REMOVED, "failed", "not_found_at_check")


async def _unusable(context: Context, videos: Iterable[str]) -> set[str]:
    """The videos among these that the target does not describe as usable."""
    asked = sorted(videos)
    usable = await _ask(context, partial(context.target.videos, asked))
    return set(asked).difference(video.id for video in usable)


async def _check_likes(context: Context, writes: dict[str, list[int]]) -> None:
    """As with the videos, a like is only missing if two answers say so."""
    missing = await _not_liked(context, writes)
    if missing:
        await context.sleep(_SECOND_LOOK_AFTER)
        missing = await _not_liked(context, missing)
    _mark_missing(context, _writes_of(writes, missing), "not_found_at_check")
    _take_back(context, _writes_of(writes, writes.keys() - missing))


async def _not_liked(context: Context, videos: Iterable[str]) -> set[str]:
    asked = sorted(videos)
    return set(asked) - await _ask(context, partial(context.target.liked_among, asked))


def _writes_of(writes: dict[str, list[int]], videos: Set[str]) -> list[int]:
    return [write_id for video in sorted(videos) for write_id in writes[video]]


async def _check_playlist(context: Context, entries: Sequence[_Sent]) -> None:
    """As with the videos, an entry is only missing if two answers say so."""
    writes = [entry.write_id for entry in entries]
    try:
        missing = _without_a_copy(entries, await _contents(context, entries[0].playlist_id))
        if missing:
            await context.sleep(_SECOND_LOOK_AFTER)
            missing &= _without_a_copy(entries, await _contents(context, entries[0].playlist_id))
    except ServiceError as error:
        if error.kind != "playlist_gone":
            raise
        _mark_missing(context, writes, "playlist_gone")
        return
    _mark_missing(context, sorted(missing), "not_found_at_check")
    _take_back(context, [write_id for write_id in writes if write_id not in missing])


def _without_a_copy(entries: Sequence[_Sent], contents: Sequence[str]) -> set[int]:
    """Every entry needs its own copy of its video in the playlist.

    Except a repeat that YouTube refused: it added none, so any copy at all is enough for it.
    """
    copies = Counter(contents)
    left = Counter(contents)
    missing: set[int] = set()
    for entry in entries:  # by position, so that the last ones find no copy left
        if (copies if entry.was_refused else left)[entry.video_id] <= 0:
            missing.add(entry.write_id)
        elif not entry.was_refused:
            left[entry.video_id] -= 1
    return missing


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
        for chunk in chunks(write_ids):
            songs.update(
                session.scalars(
                    update(Write)
                    .where(Write.id.in_(chunk), still)
                    .values(state=state, error_kind=error)
                    .returning(Write.track_id)
                )
            )
    context.settle(sorted(track_id for track_id in songs if track_id is not None))
