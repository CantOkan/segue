"""What the database says about a song: one word for its state, one sentence for a failure."""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Literal

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from segue.errors import ErrorKind
from segue.models import Match, MatchState, SourceList, Write, WriteState
from segue.planner.order import CHOSEN

SongStatus = Literal["moved", "waiting", "review", "failed", "skipped"]

UNFINISHED: tuple[WriteState, ...] = ("waiting", "sending")
# Something was sent, or found to be there already.
BEGUN: ColumnElement[bool] = or_(Write.state.in_(("done", "already_there")), Write.attempts > 0)
_CHUNK = 500
_DECIDED_BY_MATCH: dict[MatchState, SongStatus] = {
    "skipped": "skipped",
    "review": "review",
    "failed": "failed",
}


def song_status(session: Session, track_id: int) -> SongStatus:
    return song_statuses(session, [track_id])[track_id]


def song_statuses(session: Session, track_ids: Sequence[int]) -> dict[int, SongStatus]:
    """The status of each song, in the order given.

    It goes by the planned writes of the lists that are moved, so `sync_writes` has to run first: a
    song without any has nothing left to do and counts as moved.
    """
    by_match: dict[int, SongStatus] = {}
    writes: dict[int, set[WriteState]] = {}
    for chunk in batched(track_ids, _CHUNK):
        for track_id, match in session.execute(
            select(Match.track_id, Match.state).where(
                Match.track_id.in_(chunk), Match.state.in_(_DECIDED_BY_MATCH)
            )
        ):
            by_match[track_id] = _DECIDED_BY_MATCH[match]
        for write_track, state in session.execute(
            select(Write.track_id, Write.state)
            .join(SourceList, SourceList.id == Write.list_id)
            .where(Write.track_id.in_(chunk), CHOSEN)
            .distinct()
        ):
            if write_track is not None:
                writes.setdefault(write_track, set()).add(state)
    return {
        track_id: by_match.get(track_id) or _from_writes(writes.get(track_id, set()))
        for track_id in track_ids
    }


def _from_writes(states: set[WriteState]) -> SongStatus:
    if not states.isdisjoint(UNFINISHED):
        return "waiting"
    return "failed" if "failed" in states else "moved"


def begun_songs(session: Session) -> set[int]:
    """The songs for which something was sent, or found to be there already, in the lists that are
    moved."""
    begun = session.scalars(
        select(Write.track_id)
        .join(SourceList, SourceList.id == Write.list_id)
        .where(BEGUN, CHOSEN)
        .distinct()
    )
    return {track_id for track_id in begun if track_id is not None}  # None: a new playlist


# The interface shows each of these once, above all songs that failed for it. So they speak neither
# of "the song" nor of "this video".
_REASONS: dict[ErrorKind, str] = {
    "busy": "YouTube did not respond.",
    "allowance": "Today's YouTube allowance is used up.",
    "signed_out": "Segue is no longer signed in to YouTube.",
    "no_channel": "Your Google account has no YouTube channel.",
    "video_removed": "Removed from YouTube.",
    "rating_disabled": "The uploader has turned likes off.",
    "playlist_full": "The YouTube playlist is full.",
    "playlist_gone": "The YouTube playlist no longer exists.",
    "already_there": "Already on YouTube.",
    "not_found_at_check": "Missing on YouTube at the final check.",
    "unknown": "YouTube answered in a way Segue does not understand.",
}
_PLAYLIST_REASONS: dict[ErrorKind, str] = {
    "playlist_full": "The YouTube playlist “{}” is full.",
    "playlist_gone": "The YouTube playlist “{}” no longer exists.",
    "already_there": "Already in the YouTube playlist “{}”.",
    "not_found_at_check": "Missing in “{}” at the final check.",
}


def failure_text(kind: ErrorKind, playlist: str | None, *, is_repeat: bool = False) -> str:
    """Why a song could not be moved. `playlist` is the one it failed in, if it was one.

    `is_repeat`: that playlist holds the song, and only one more copy of it is missing.
    """
    if playlist is None:
        return _REASONS[kind]
    if is_repeat and kind != "playlist_gone":  # otherwise no copy is left
        copy = f"One more copy is not in “{playlist}” yet."
        if kind == "not_found_at_check":
            return copy
        cause = _PLAYLIST_REASONS.get(kind, _REASONS[kind]).format(playlist)
        return f"{cause} {copy}"
    if kind in _PLAYLIST_REASONS:
        return _PLAYLIST_REASONS[kind].format(playlist)
    return f"{_REASONS[kind]} Not in “{playlist}” yet."


@dataclass(frozen=True)
class Failure:
    kind: ErrorKind
    playlist: str | None = None  # its name on Spotify, if the song failed in one
    is_repeat: bool = False  # the playlist holds the song, and only another copy failed

    @property
    def text(self) -> str:
        return failure_text(self.kind, self.playlist, is_repeat=self.is_repeat)


def failures_of_songs(session: Session) -> dict[int, list[Failure]]:
    """Why songs failed, and in which of the lists that are moved."""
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
        .where(Write.state == "failed", CHOSEN)
        .order_by(Write.id)
    )
    found: dict[int, list[Failure]] = {}
    for track_id, error in of_matches:
        found[track_id] = [Failure(error or "unknown")]
    for song, error, playlist, kind, list_id in of_writes:
        if song is None:
            continue
        if kind == "entry":
            is_repeat = (song, list_id) in in_playlists
            failure = Failure(error or "unknown", playlist, is_repeat)
        else:
            failure = Failure(error or "unknown")
        found.setdefault(song, []).append(failure)
    return found
