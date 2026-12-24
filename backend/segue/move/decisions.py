"""What the user decides about a song: this video, or none."""

from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from segue.api.shapes import SongDecided
from segue.errors import NotPossible, NotThere, Unusable
from segue.models import Candidate, Match, SourceList, Track, Write
from segue.move.again import (
    lowering_the_test_goal,
    start_over,
    try_again,
)
from segue.move.state import go_on, locked_move, refuse_after_clean_up
from segue.planner.order import CHOSEN
from segue.targets.base import Target
from segue.targets.youtube import video_id_from_link
from segue.worker.left_copies import forget_removed_videos
from segue.worker.status import song_status

_DECIDED = "This song doesn't need a decision any more. Reload the page."
_NOT_A_LINK = "That isn't a YouTube link."
_UNUSABLE = "This video can't be played or has been removed."
_NO_CANDIDATE = "This video isn't among the matches for this song. Reload the page."


def use_candidate(sessions: sessionmaker[Session], track_id: int, video_id: str) -> SongDecided:
    with sessions.begin() as session:
        move = locked_move(session)
        match = _open_match(session, track_id)
        found = session.scalars(
            select(Candidate).where(Candidate.track_id == track_id, Candidate.video_id == video_id)
        ).first()
        if found is None:
            raise Unusable(_NO_CANDIDATE)
        # As old as what YouTube said about it, so that it is refreshed in time.
        _use(session, match, video_id, found.score, found.fetched_at)
        go_on(move)
        return _decided(session, track_id)


async def use_link(
    sessions: sessionmaker[Session], target: Target, track_id: int, link: str, now: datetime
) -> SongDecided:
    refuse_after_clean_up(sessions)
    with sessions() as session:
        _open_match(session, track_id)  # before YouTube is asked
    video_id = video_id_from_link(link)
    if video_id is None:
        raise Unusable(_NOT_A_LINK)
    if not await target.videos([video_id]):
        raise Unusable(_UNUSABLE)
    with sessions.begin() as session:
        move = locked_move(session)
        _use(session, _open_match(session, track_id), video_id, None, now)
        go_on(move)
        return _decided(session, track_id)


def skip(sessions: sessionmaker[Session], track_id: int) -> SongDecided:
    """A finished move stays finished: there is nothing more to send."""
    with sessions.begin() as session:
        locked_move(session)
        match = _open_match(session, track_id)
        if match.state == "skipped":
            raise NotPossible(_DECIDED)
        match.state, match.decided_by, match.error_kind = "skipped", "user", None
        return _decided(session, track_id)


def _open_match(session: Session, track_id: int) -> Match:
    """The match of a song that a video can be chosen for: it is in review, something of it failed,
    or the user has skipped it."""
    if session.get(Track, track_id) is None:
        raise NotThere("There is no such song.")
    match = session.get(Match, track_id)
    if match is None:
        raise NotPossible(_DECIDED)
    if match.state not in ("review", "failed", "skipped"):
        failed = (
            select(Write.id)
            .join(SourceList, SourceList.id == Write.list_id)
            .where(Write.track_id == track_id, Write.state == "failed", CHOSEN)
        )
        if session.scalars(failed).first() is None:
            raise NotPossible(_DECIDED)
    return match


def _use(
    session: Session, match: Match, video_id: str, score: float | None, checked_at: datetime
) -> None:
    of_song = Write.track_id == match.track_id
    with lowering_the_test_goal(session):
        if match.video_id == video_id:
            try_again(session, of_song)
        else:
            gone = _gone_videos(session, match)
            forget_removed_videos(session, gone)
            sent_in_vain = Write.video_id.in_(gone)
            start_over(session, and_(of_song, or_(Write.state == "failed", sent_in_vain)))
        match.state = "matched"
        match.video_id = video_id
        match.score = score
        match.decided_by = "user"
        match.error_kind = None
        match.checked_at = checked_at


def _decided(session: Session, track_id: int) -> SongDecided:
    session.flush()
    return SongDecided(track_id=track_id, status=song_status(session, track_id))


def _gone_videos(session: Session, match: Match) -> set[str]:
    """The videos of this song that were removed. What was finished with them is gone too."""
    videos = session.scalars(
        select(func.coalesce(Write.video_id, match.video_id)).where(
            Write.track_id == match.track_id,
            Write.state == "failed",
            Write.error_kind == "video_removed",
        )
    )
    return {video_id for video_id in videos if video_id is not None}
