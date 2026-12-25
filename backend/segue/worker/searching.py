"""Finding the video for a song, with one or two searches."""

import asyncio
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import partial
from itertools import batched

from sqlalchemy import delete, insert, select
from sqlalchemy.dialects import sqlite
from sqlalchemy.orm import Session

from segue.errors import ErrorKind, ServiceError
from segue.matching.choose import MAX_CANDIDATES, Decision, accept_from_other_search, decide
from segue.matching.clean import artist_search_query, search_query
from segue.matching.score import Scored, Song, Video
from segue.models import Candidate, Match, Track
from segue.worker.context import Context, PassEnded
from segue.worker.status import song_statuses

SEARCH_GAP = 1.0  # seconds; YouTube refused some searches in quick succession
DAILY_LIMIT_DELAYS = (60, 120, 240, 480)  # seconds, after a refusal because of the daily limit
_CHUNK = 500


def without_match(session: Session, track_ids: Sequence[int]) -> list[int]:
    """The waiting songs among these that still have to be searched for."""
    matched = set(session.scalars(select(Match.track_id).where(Match.state == "matched")))
    statuses = song_statuses(session, track_ids)
    return [t for t, status in statuses.items() if status == "waiting" and t not in matched]


@dataclass(frozen=True)
class _Found:
    """A candidate for review, as it is saved."""

    video_id: str
    title: str
    channel: str
    duration_s: int | None
    score: float
    fetched_at: datetime

    @classmethod
    def of(cls, scored: Scored, now: datetime) -> "_Found":
        video = scored.video
        length = round(video.duration_s) or None  # 0 means unknown
        return cls(video.id, video.title, video.channel, length, scored.score, now)


def _saved(session: Session, track_id: int) -> list[_Found]:
    query = select(Candidate).where(Candidate.track_id == track_id).order_by(Candidate.rank)
    return [
        _Found(c.video_id, c.title, c.channel, c.duration_s, c.score, c.fetched_at)
        for c in session.scalars(query)
    ]


def _best_of_both(
    first: Sequence[_Found], second: Sequence[_Found], accepted: Scored | None
) -> list[_Found]:
    """The best few of two searches, each video once, the accepted one always among them."""
    by_video = {one.video_id: one for one in [*first, *second]}
    ranked = sorted(by_video.values(), key=lambda one: -one.score)
    best = ranked[:MAX_CANDIDATES]
    if accepted is not None and all(one.video_id != accepted.video.id for one in best):
        best[-1] = by_video[accepted.video.id]
    return best


def _songs(session: Session, track_ids: Sequence[int]) -> dict[int, Song]:
    found: dict[int, Song] = {}
    for chunk in batched(track_ids, _CHUNK):
        for track_id, title, artists, duration_ms in session.execute(
            select(Track.id, Track.title, Track.artists, Track.duration_ms).where(
                Track.id.in_(chunk)
            )
        ):
            found[track_id] = Song(title, tuple(artists), duration_ms / 1000)
    return found


def _fitting(songs: dict[int, Song], videos: Sequence[Video]) -> dict[int, Scored]:
    """The songs that one of these videos settles, although nobody searched for them."""
    found: dict[int, Scored] = {}
    for track_id, song in songs.items():
        allowed = [video for video in videos if accept_from_other_search(song, video)]
        accepted = decide(song, allowed).accepted if allowed else None
        if accepted is not None:
            found[track_id] = accepted
    return found


class Searcher:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._answered_at: float | None = None  # when the last search ended, for the gap

    async def find(self, track_id: int, plan: Sequence[int]) -> ErrorKind | None:
        """Search until the song has a match or goes to review; does nothing if it has.

        Returns why the search failed, if it did. What each search returns is also offered to
        the other songs of the plan.
        """
        while (step := self._next_search(track_id)) is not None:
            song, number = step
            query = artist_search_query(song) if number == 1 else search_query(song)
            try:
                videos = await self._ask(query)
            except ServiceError as error:
                self._save_failure(track_id, error.kind)
                return error.kind
            self._save_search(track_id, number, decide(song, videos))
            await self._offer(videos, plan)
        return None

    def _next_search(self, track_id: int) -> tuple[Song, int] | None:
        """The song and which of its two searches comes next, or None if none does."""
        with self._context.sessions() as session:
            match = session.get(Match, track_id)
            if match is not None and match.state != "waiting":
                return None
            done = match.searches_done if match is not None else 0
            return _songs(session, [track_id])[track_id], min(done + 1, 2)

    # ---- asking

    async def _ask(self, query: str) -> list[Video]:
        """Search, and try again as long as it makes sense. Ends the pass if the day is over.

        YouTube does not stop at once when the day's searches run out: for a while some still
        get through between refusals. Only refusals after every one of the waits are the end.
        If a new day began during the waits, they say nothing about it, and the waits start over.
        """
        context = self._context
        is_over = False
        try:
            while not is_over:
                day = context.allowance.today()
                for delay in (0, *DAILY_LIMIT_DELAYS):
                    await context.wait(delay)
                    try:
                        return await context.retry_while_busy(partial(self._search, query))
                    except ServiceError as error:
                        if not error.daily_limit:
                            raise
                        context.set_waiting_for("youtube")
                is_over = context.allowance.today() == day
        finally:
            if context.waiting_for == "youtube":
                context.set_waiting_for(None)
        context.allowance.mark_spent("searches")
        context.events.publish({"type": "allowance"})
        raise PassEnded("allowance", "allowance")

    async def _search(self, query: str) -> list[Video]:
        context = self._context
        if self._answered_at is not None:
            passed = context.clock().timestamp() - self._answered_at
            if passed < SEARCH_GAP:  # at most one gap, also if the clock was set back
                await context.sleep(min(SEARCH_GAP, SEARCH_GAP - passed))
        try:
            return await context.call(lambda: context.target.search(query))
        finally:
            self._answered_at = context.clock().timestamp()

    # ---- saving

    def _save_search(self, track_id: int, number: int, decision: Decision) -> None:
        now = self._context.clock()
        found = [_Found.of(scored, now) for scored in decision.candidates]
        with self._context.sessions.begin() as session:
            match = _match(session, track_id)
            if match.state != "waiting":
                return  # the user decided meanwhile
            match.searches_done = number
            match.error_kind = None
            if number == 2:
                found = _best_of_both(_saved(session, track_id), found, decision.accepted)
            session.execute(delete(Candidate).where(Candidate.track_id == track_id))
            if found:
                rows = [
                    {"track_id": track_id, "rank": rank, **asdict(one)}
                    for rank, one in enumerate(found, start=1)
                ]
                session.execute(insert(Candidate), rows)
            if decision.accepted is not None:
                self._accept(match, decision.accepted)
            elif number == 2:
                match.state = "review"
                match.checked_at = now

    def _save_failure(self, track_id: int, kind: ErrorKind) -> None:
        with self._context.sessions.begin() as session:
            match = _match(session, track_id)
            if match.state == "waiting":
                match.state = "failed"
                match.error_kind = kind

    def _accept(self, match: Match, scored: Scored) -> None:
        match.state = "matched"
        match.video_id = scored.video.id
        match.score = scored.score
        match.decided_by = "app"
        match.error_kind = None
        match.checked_at = self._context.clock()

    # ---- the other songs

    async def _offer(self, videos: Sequence[Video], plan: Sequence[int]) -> None:
        """Settle other songs with these results. Comparing takes about a second, so in a thread."""
        if not videos:
            return
        with self._context.sessions() as session:
            songs = _songs(session, without_match(session, plan))
        fitting = await asyncio.to_thread(_fitting, songs, videos)
        if not fitting:
            return
        with self._context.sessions.begin() as session:
            for track_id, scored in fitting.items():
                match = _match(session, track_id)
                if match.state == "waiting":
                    self._accept(match, scored)


def _match(session: Session, track_id: int) -> Match:
    """The song's match, made if it has none. Nobody else can change it before the commit."""
    # Writing first takes SQLite's write lock.
    session.execute(
        sqlite.insert(Match)
        .values(track_id=track_id, state="waiting", searches_done=0)
        .on_conflict_do_nothing()
    )
    return session.get_one(Match, track_id)
