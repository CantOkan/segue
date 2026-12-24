"""What the interface shows for the user to decide or to do: review, failures, by hand."""

from collections.abc import Sequence
from itertools import batched

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from segue.api.shapes import ByHandEntry, FailedSong, FailureReason, ReviewSong, VideoChoice
from segue.errors import NotThere
from segue.models import ByHandItem, Candidate, Match, Track
from segue.planner.order import song_order
from segue.worker.status import Failure, failures_of_songs

_CHUNK = 500


def review_songs(session: Session) -> list[ReviewSong]:
    """The songs without a sure match, in the order in which they are moved."""
    in_review = set(session.scalars(select(Match.track_id).where(Match.state == "review")))
    ids = [track_id for track_id in song_order(session) if track_id in in_review]
    tracks, candidates = tracks_by_id(session, ids), _candidates(session, ids)
    return [
        ReviewSong(
            track_id=track_id,
            title=tracks[track_id].title,
            artists=tracks[track_id].artists,
            duration_s=seconds(tracks[track_id]),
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
    return [
        FailedSong(
            track_id=track_id,
            title=tracks[track_id].title,
            artists=tracks[track_id].artists,
            reasons=[
                FailureReason(kind=failure.kind, text=failure.text)
                for failure in dict.fromkeys(failures)
            ],
            candidates=candidates.get(track_id, []),
        )
        for track_id, failures in failing.items()
    ]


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
