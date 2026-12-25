"""What the interface shows for the user to decide or to do: review, failures, by hand."""

from collections.abc import Sequence
from itertools import batched
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from segue.api.shapes import ByHandEntry, FailedSong, FailureReason, ReviewSong, VideoChoice
from segue.errors import NotThere
from segue.models import ByHandItem, Candidate, Match, SourceList, Track, Write
from segue.planner.order import CHOSEN, song_order
from segue.sources.base import is_short
from segue.worker.status import Failure, failures_of_songs

_CHUNK = 500


def review_songs(
    session: Session, state: Literal["review", "skipped"] = "review"
) -> list[ReviewSong]:
    """The songs without a sure match, or those that the user skipped, in the order in which they
    are moved."""
    wanted = set(session.scalars(select(Match.track_id).where(Match.state == state)))
    ids = [track_id for track_id in song_order(session) if track_id in wanted]
    tracks, candidates = tracks_by_id(session, ids), _candidates(session, ids)
    liked = set(
        session.scalars(
            select(Write.track_id)
            .join(SourceList, SourceList.id == Write.list_id)
            .where(Write.kind == "like", CHOSEN)
        )
    )
    return [
        ReviewSong(
            track_id=track_id,
            title=tracks[track_id].title,
            artists=tracks[track_id].artists,
            duration_s=seconds(tracks[track_id]),
            liked=track_id in liked,
            candidates=candidates.get(track_id, []),
        )
        for track_id in ids
    ]


def failing_songs(session: Session) -> dict[int, list[Failure]]:
    """Why songs of the plan failed. Not those that wait for the user in another way, or that
    the user skipped."""
    decided = set(
        session.scalars(select(Match.track_id).where(Match.state.in_(("review", "skipped"))))
    )
    failures = failures_of_songs(session)
    return {
        track_id: failures[track_id]
        for track_id in song_order(session)
        if track_id in failures and track_id not in decided
    }


def failed_songs(session: Session) -> list[FailedSong]:
    failing = failing_songs(session)
    ids = list(failing)
    tracks, candidates = tracks_by_id(session, ids), _candidates(session, ids)
    useless = _useless_videos(session)
    return [
        FailedSong(
            track_id=track_id,
            title=tracks[track_id].title,
            artists=tracks[track_id].artists,
            duration_s=seconds(tracks[track_id]),
            reasons=[
                FailureReason(kind=failure.kind, text=failure.text)
                for failure in dict.fromkeys(failures)
            ],
            candidates=[
                one
                for one in candidates.get(track_id, [])
                if (track_id, one.video_id) not in useless
            ],
        )
        for track_id, failures in failing.items()
    ]


def _useless_videos(session: Session) -> set[tuple[int, str]]:
    """The videos that are the reason why their songs failed, as (song, video)."""
    rows = session.execute(
        select(Match.track_id, func.coalesce(Write.video_id, Match.video_id))
        .join(Write, Write.track_id == Match.track_id)
        .where(Write.state == "failed", Write.error_kind.in_(("video_removed", "rating_disabled")))
    )
    return {(track_id, video_id) for track_id, video_id in rows}


def by_hand(session: Session) -> list[ByHandEntry]:
    return [_entry(item) for item in session.scalars(select(ByHandItem).order_by(ByHandItem.id))]


def tick_off(session: Session, item_id: int, done: bool) -> ByHandEntry:
    item = session.scalars(
        update(ByHandItem).where(ByHandItem.id == item_id).values(done=done).returning(ByHandItem)
    ).one_or_none()
    if item is None:
        raise NotThere("This isn't on the list any more. Reload the page.")
    return _entry(item)


def _entry(item: ByHandItem) -> ByHandEntry:
    return ByHandEntry(
        id=item.id,
        kind=item.kind,
        cause=item.cause,
        tick_settles=is_short(item.key),
        name=item.name,
        detail=item.detail,
        url=item.url,
        done=item.done,
    )


def tracks_by_id(session: Session, track_ids: Sequence[int]) -> dict[int, Track]:
    return {
        track.id: track
        for chunk in batched(track_ids, _CHUNK)
        for track in session.scalars(select(Track).where(Track.id.in_(chunk)))
    }


def seconds(track: Track) -> int:
    return round(track.duration_ms / 1000)


def _candidates(session: Session, track_ids: Sequence[int]) -> dict[int, list[VideoChoice]]:
    found: dict[int, list[VideoChoice]] = {}
    for chunk in batched(track_ids, _CHUNK):
        for one in session.scalars(
            select(Candidate)
            .where(Candidate.track_id.in_(chunk))
            .order_by(Candidate.track_id, Candidate.rank)
        ):
            found.setdefault(one.track_id, []).append(
                VideoChoice(
                    video_id=one.video_id,
                    title=one.title,
                    channel=one.channel,
                    duration_s=one.duration_s,
                    score=one.score,
                )
            )
    return found
