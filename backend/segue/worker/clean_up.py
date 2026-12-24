"""Cleaning up: ending the move, signing out and removing everything that came from YouTube."""

import asyncio
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime

from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.clock import Clock
from segue.db import erase_deleted
from segue.errors import ErrorKind
from segue.models import (
    AllowanceDay,
    ByHandItem,
    Candidate,
    Connection,
    Match,
    Migration,
    SourceList,
    Track,
    Write,
)
from segue.planner.order import song_order
from segue.planner.writes import sync_writes
from segue.signin import SignIns
from segue.worker.context import ACTIVE_STATES
from segue.worker.final_check import current_report
from segue.worker.status import SongStatus, failure_text, song_statuses

# Failures whose sentence names the playlist itself.
_ABOUT_A_PLAYLIST: tuple[ErrorKind, ...] = ("playlist_full", "playlist_gone")

# Why a song was not moved, for those that never failed.
_NOT_MOVED: dict[SongStatus, str] = {
    "skipped": "You skipped this song.",
    "review": "Segue was not sure which video is right, and you chose none.",
    "waiting": "You ended the move before Segue was done with this song.",
}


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
        report = current_report(session, spotify_checked=False, youtube_checked=False)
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


@dataclass(frozen=True)
class _Failure:
    kind: ErrorKind
    playlist: str | None = None  # its name on Spotify, if the song failed in one
    is_repeat: bool = False  # the playlist holds the song, and only another copy failed


def _why(failures: Sequence[_Failure]) -> str:
    """Each reason once, and then the playlists that miss the song, or a copy of it."""
    sentences: list[str] = []
    without_song: list[str] = []
    without_copy: list[str] = []
    for failure in failures:
        names_it = failure.kind in _ABOUT_A_PLAYLIST
        sentences.append(failure_text(failure.kind, failure.playlist if names_it else None))
        if failure.playlist is not None and not names_it:
            playlists = without_copy if failure.is_repeat else without_song
            playlists.append(f"“{failure.playlist}”")
    if without_song:
        sentences.append(f"The song is not in {' or '.join(dict.fromkeys(without_song))}.")
    if without_copy:
        sentences.append(f"A copy is missing in {' and '.join(dict.fromkeys(without_copy))}.")
    return " ".join(dict.fromkeys(sentences))


def _failures(session: Session) -> dict[int, list[_Failure]]:
    """Why songs failed, and where."""
    of_matches = session.execute(
        select(Match.track_id, Match.error_kind).where(Match.state == "failed")
    )
    held = select(Write.track_id, Write.list_id).where(
        Write.kind == "entry", Write.state.in_(("done", "already_there"))
    )
    in_playlists = {(song, list_id) for song, list_id in session.execute(held)}
    of_writes = session.execute(
        select(Write.track_id, Write.error_kind, SourceList.name, Write.kind, Write.list_id)
        .join(SourceList, SourceList.id == Write.list_id)
        .where(Write.state == "failed")  # in any list, as `song_statuses` sees it
        .order_by(Write.id)
    )
    found: dict[int, list[_Failure]] = {}
    for track_id, error in of_matches:
        found[track_id] = [_Failure(error or "unknown")]
    for song, error, playlist, kind, list_id in of_writes:
        if song is None:
            continue
        if kind == "entry":
            is_repeat = (song, list_id) in in_playlists
            failure = _Failure(error or "unknown", playlist, is_repeat)
        else:
            failure = _Failure(error or "unknown")
        found.setdefault(song, []).append(failure)
    return found
