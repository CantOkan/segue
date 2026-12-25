"""One walk through the plan, song by song."""

import logging
from collections.abc import Collection
from itertools import chain

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from segue.errors import ErrorKind
from segue.models import Migration, Track
from segue.planner.order import song_order
from segue.planner.writes import sync_writes
from segue.worker.context import MAX_EQUAL_FAILURES, Context, PassEnded
from segue.worker.searching import Searcher, without_match
from segue.worker.status import begun_songs, song_statuses
from segue.worker.writing import Writer

log = logging.getLogger(__name__)


class Pass:
    def __init__(self, context: Context, searcher: Searcher, created: Collection[str]) -> None:
        self._context = context
        self._searcher = searcher
        self._writer = Writer(context, created)
        self._plan: list[int] = []
        # For each kind that the last song failed with: how many songs in a row did.
        self._in_a_row: dict[ErrorKind, int] = {}

    async def run(
        self, new_songs: int | None, max_songs: int | None, *, is_test: bool = False
    ) -> None:
        """Return when nothing is waiting, or enough new songs were begun or looked at.

        In the test, the end of the new songs is saved, so that a restart or a new day does not
        start their count again. Whatever else ends the pass is raised as PassEnded.
        """
        goal = self._prepare(new_songs, is_test=is_test)
        if not self._context.tries_to_connect:  # otherwise it began long ago
            log.info("work begins: %s", self._context.numbers())
        is_limited = goal is not None or max_songs is not None
        looked_at = place = 0
        try:
            while True:
                self._context.check_active()
                found = self._next_waiting(place, goal, is_test=is_test)
                if found is None:
                    return
                place = found + 1
                await self._move(self._plan[found], may_search_ahead=not is_limited)
                looked_at += 1
                if max_songs is not None and looked_at >= max_songs:
                    return
        finally:
            self._context.end()

    def _prepare(self, new_songs: int | None, *, is_test: bool) -> int | None:
        """Bring the plan up to date. Returns how many songs may have been begun in the end."""
        with self._context.sessions.begin() as session:
            sync_writes(session)
            goal = None if new_songs is None else len(begun_songs(session)) + new_songs
            if goal is not None and is_test:
                session.execute(  # unless the test is on already
                    update(Migration)
                    .where(Migration.id == 1, Migration.test_goal.is_(None))
                    .values(test_goal=goal)
                )
                goal = _goal_of_test(session, goal)
            self._plan = song_order(session)
            statuses = song_statuses(session, self._plan)
            new = set(session.scalars(select(Track.id).where(Track.handled_on.is_(None))))
        # Songs that were finished just before the app stopped, so that nobody noted the day.
        unnoted = [
            track_id
            for track_id, status in statuses.items()
            if track_id in new and status not in ("waiting", "skipped")
        ]
        if unnoted:
            self._context.settle(unnoted)
        return goal

    def _next_waiting(self, place: int, goal: int | None, *, is_test: bool) -> int | None:
        """Where the next waiting song is, starting at `place` and going round once.

        Once the goal is reached, only songs that were begun are still finished. The goal of the
        test is read each time: what the user decides about a song can lower it.
        """
        with self._context.sessions() as session:
            if is_test and goal is not None:
                goal = _goal_of_test(session, goal)
            statuses = song_statuses(session, self._plan)
            begun = begun_songs(session) if goal is not None else set()
        only_begun = goal is not None and len(begun) >= goal
        for index in chain(range(place, len(self._plan)), range(place)):
            track_id = self._plan[index]
            if statuses[track_id] == "waiting" and (not only_begun or track_id in begun):
                return index
        return None

    async def _move(self, track_id: int, *, may_search_ahead: bool) -> None:
        self._context.begin(track_id)
        failure = await self._searcher.find(track_id, self._plan)
        if failure is not None:
            self._settle(track_id, {failure})
            return
        try:
            failures = await self._writer.write_song(track_id)
        except PassEnded as end:
            if end.reason == "allowance" and may_search_ahead:
                self._context.end()  # what follows is for the days to come
                await self._search_ahead()
            raise
        self._settle(track_id, failures)

    async def _search_ahead(self) -> None:
        """Today's writes are used up: spend the searches that are left on the next songs."""
        while True:
            self._context.check_active()
            with self._context.sessions() as session:
                unmatched = without_match(session, self._plan)
            if not unmatched:
                return
            failure = await self._searcher.find(unmatched[0], self._plan)
            self._settle(unmatched[0], set() if failure is None else {failure})

    def _settle(self, track_id: int, failures: set[ErrorKind]) -> None:
        if self._context.settle([track_id])[track_id] == "moved":
            self._context.note_arrival()
        self._in_a_row = {kind: self._in_a_row.get(kind, 0) + 1 for kind in failures}
        for kind, songs in self._in_a_row.items():
            if songs >= MAX_EQUAL_FAILURES:
                raise PassEnded("repeated_failures", kind)


def _goal_of_test(session: Session, goal: int) -> int:
    """The saved goal, which can be 0, or this one if none is saved."""
    saved = session.scalars(select(Migration.test_goal)).one()
    return goal if saved is None else saved
