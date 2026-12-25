"""Trying again what failed."""

from collections.abc import Collection, Mapping, Sequence
from itertools import batched

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.api.shapes import RetryResult
from segue.errors import ErrorKind, NotPossible, ServiceError, Unusable
from segue.models import Match, SourceList, Write
from segue.move.again import (
    lowering_the_test_goal,
    replace_lost_playlist,
    start_over,
    try_again,
)
from segue.move.needs_you import failing_songs, tracks_by_id
from segue.move.state import go_on, locked_move, refuse_after_clean_up
from segue.planner.order import CHOSEN
from segue.planner.writes import sync_writes
from segue.targets.base import Target
from segue.worker.left_copies import forget_removed_videos

_CHUNK = 500
_LIKES_ARE_OFF = "Likes are turned off for this video. Choose another match instead."


async def retry(
    sessions: sessionmaker[Session], target: Target, track_ids: Sequence[int]
) -> RetryResult:
    """Try what failed once more, for these songs or, if none is named, for all.

    Where likes are turned off only another match helps, so that stays as it is. A song whose
    video was removed is searched for again, unless YouTube has the video after all: the search
    would find the same one, and the song would be added twice. If YouTube cannot be asked about
    that, these songs are left out, and its error is raised if there are no others.
    """
    refuse_after_clean_up(sessions)
    with sessions() as session:
        removed = _removed_videos(session, _failing(session, track_ids))
    usable: set[str] = set()
    problem: ServiceError | None = None
    if removed:
        try:
            usable = {video.id for video in await target.videos(sorted(set(removed.values())))}
        except ServiceError as error:
            problem = error
    with sessions.begin() as session:
        move = locked_move(session)
        failing = _failing(session, track_ids)
        hopeless = {song for song, kinds in failing.items() if kinds == {"rating_disabled"}}
        # Left alone: a song whose video changed or was removed while YouTube was asked.
        now_removed = _removed_videos(session, failing)
        songs = {s for s in failing if now_removed.get(s) == removed.get(s)} - hopeless
        left_out: set[int] = set()
        if problem is not None:
            left_out = songs & removed.keys()
            songs -= left_out
            if not songs:
                raise problem
        if track_ids and hopeless and not songs:
            raise NotPossible(_LIKES_ARE_OFF)
        if songs:
            gone = {song for song in songs & removed.keys() if removed[song] not in usable}
            with lowering_the_test_goal(session):
                _make_missing_playlists_again(session, songs)
                _search_again(session, gone)
                forget_removed_videos(session, {removed[song] for song in gone})
                _try_again(session, songs)
            sync_writes(session)
            go_on(move)
    return RetryResult(songs=len(songs), left_out=len(left_out))


def _failing(session: Session, track_ids: Sequence[int]) -> dict[int, set[ErrorKind]]:
    """The kinds of failure of each song that failed, among these or among all."""
    wanted = set(track_ids)
    if len(tracks_by_id(session, sorted(wanted))) != len(wanted):
        raise Unusable("One of these songs isn't in your library.")
    return {
        song: {failure.kind for failure in failures}
        for song, failures in failing_songs(session).items()
        if song in wanted or not wanted
    }


def _removed_videos(session: Session, failing: Mapping[int, set[ErrorKind]]) -> dict[int, str]:
    """The present video of each song of which one was removed."""
    songs = [song for song, kinds in failing.items() if "video_removed" in kinds]
    found: dict[int, str] = {}
    for chunk in batched(songs, _CHUNK):
        for song, video_id in session.execute(
            select(Match.track_id, Match.video_id).where(
                Match.track_id.in_(chunk), Match.state == "matched"
            )
        ):
            if video_id is not None:
                found[song] = video_id
    return found


def _make_missing_playlists_again(session: Session, songs: Collection[int]) -> None:
    gone = session.execute(
        select(Write.track_id, Write.list_id)
        .join(SourceList, SourceList.id == Write.list_id)
        .where(Write.state == "failed", Write.error_kind == "playlist_gone", CHOSEN)
    )
    for list_id in sorted({one for song, one in gone if song in songs and one is not None}):
        replace_lost_playlist(session, list_id)


def _search_again(session: Session, songs: Collection[int]) -> None:
    """The videos of these songs are gone. Whatever was sent with them is gone, too."""
    video = select(Match.video_id).where(Match.track_id == Write.track_id).scalar_subquery()
    for chunk in batched(sorted(songs), _CHUNK):
        lost = or_(Write.state.not_in(("done", "already_there")), Write.video_id == video)
        start_over(session, and_(Write.track_id.in_(chunk), lost))
        session.execute(
            update(Match)
            .where(Match.track_id.in_(chunk))
            .values(
                state="waiting",
                searches_done=0,
                video_id=None,
                score=None,
                decided_by=None,
                error_kind=None,
                checked_at=None,
            )
        )


def _try_again(session: Session, songs: Collection[int]) -> None:
    for chunk in batched(sorted(songs), _CHUNK):
        can_work = Write.error_kind.is_distinct_from("rating_disabled")
        try_again(session, and_(Write.track_id.in_(chunk), can_work))
        session.execute(  # `searches_done` stays: the search that failed is the one to repeat
            update(Match)
            .where(Match.track_id.in_(chunk), Match.state == "failed")
            .values(state="waiting", error_kind=None)
        )
