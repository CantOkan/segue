"""What needs the user: songs to review, failures, and what has to be done by hand."""

from fastapi import APIRouter

from segue.api.deps import ClockDep, EventsDep, RunnerDep, SessionsDep, YouTubeDep, refusals
from segue.api.shapes import (
    ByHandDone,
    ByHandEntry,
    FailedSong,
    RetryRequest,
    RetryResult,
    ReviewSong,
    RowId,
    SkipSong,
    SongDecided,
    UseCandidate,
    UseLink,
)
from segue.db import snapshot
from segue.move.decisions import skip, use_candidate, use_link
from segue.move.needs_you import by_hand, failed_songs, review_songs, tick_off
from segue.move.retry import retry

router = APIRouter(prefix="/api")


@router.get("/review")
def review(sessions: SessionsDep) -> list[ReviewSong]:
    with snapshot(sessions) as session:
        return review_songs(session)


@router.get("/skipped")
def skipped(sessions: SessionsDep) -> list[ReviewSong]:
    """For these, a video can still be chosen in the same way."""
    with snapshot(sessions) as session:
        return review_songs(session, "skipped")


@router.post("/review/{track_id}", responses=refusals(404, 409, 422, 503))
async def decide(
    track_id: RowId,
    body: UseCandidate | UseLink | SkipSong,
    sessions: SessionsDep,
    youtube: YouTubeDep,
    runner: RunnerDep,
    events: EventsDep,
    clock: ClockDep,
) -> SongDecided:
    if isinstance(body, UseCandidate):
        decided = use_candidate(sessions, track_id, body.video_id)
    elif isinstance(body, UseLink):
        decided = await use_link(sessions, youtube, track_id, body.link, clock())
    else:
        decided = skip(sessions, track_id)
    events.publish({"type": "song", "id": track_id, "status": decided.status})
    runner.announce()  # a finished move goes on
    runner.wake()
    return decided


@router.get("/failures")
def failures(sessions: SessionsDep) -> list[FailedSong]:
    with snapshot(sessions) as session:
        return failed_songs(session)


@router.post("/failures/retry", responses=refusals(409, 422, 503))
async def retry_failures(
    body: RetryRequest, sessions: SessionsDep, youtube: YouTubeDep, runner: RunnerDep
) -> RetryResult:
    result = await retry(sessions, youtube, body.track_ids)
    runner.announce()  # many songs can have changed, so the page reads all of them again
    runner.wake()
    return result


@router.get("/by-hand")
def list_by_hand(sessions: SessionsDep) -> list[ByHandEntry]:
    with sessions() as session:
        return by_hand(session)


@router.post("/by-hand/{item_id}", responses=refusals(404, 422))
def mark_by_hand(item_id: RowId, body: ByHandDone, sessions: SessionsDep) -> ByHandEntry:
    with sessions.begin() as session:
        return tick_off(session, item_id, body.done)
