"""Keeping YouTube's data fresh: it may not be stored for more than 30 days as it is."""

import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from itertools import batched

from sqlalchemy import ColumnElement, and_, delete, select, update
from sqlalchemy.orm import Session

from segue.errors import ServiceError
from segue.matching.score import Video
from segue.models import Candidate, Match, Write
from segue.worker.context import Context
from segue.worker.left_copies import forget_removed_videos
from segue.worker.status import UNFINISHED

log = logging.getLogger(__name__)

MAX_AGE = timedelta(days=29)  # YouTube's data has to be refreshed or deleted after 30 days
_CHUNK = 500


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
        forget_removed_videos(session, gone)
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
