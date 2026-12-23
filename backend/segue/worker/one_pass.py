"""One walk through the plan, song by song."""

from itertools import chain

from sqlalchemy import select, update

from segue.errors import ErrorKind
from segue.models import Track, Write
from segue.planner.order import song_order
from segue.planner.writes import sync_writes
from segue.worker.context import Context, PassEnded
from segue.worker.searching import Searcher, without_match
from segue.worker.status import SongStatus, song_statuses
from segue.worker.writing import Writer

MAX_EQUAL_FAILURES = 10


class Pass:
    def __init__(self, context: Context, searcher: Searcher) -> None:
        self._context = context
        self._searcher = searcher
        self._writer = Writer(context)
        self._plan: list[int] = []
        # For each kind that the last song failed with: how many songs in a row did.
        self._in_a_row: dict[ErrorKind, int] = {}

    async def run(self, stop_after_moved: int | None, max_songs: int | None) -> None:
        """Return when nothing is waiting or enough songs were moved or looked at.

        Whatever else ends the pass is raised as PassEnded.
        """
        self._prepare()
        is_limited = stop_after_moved is not None or max_songs is not None
        moved = looked_at = place = 0
        while True:
            self._context.check_active()
            found = self._next_waiting(place)
            if found is None:
                return
            place = found + 1
            status = await self._move(self._plan[found], may_search_ahead=not is_limited)
            looked_at += 1
            moved += status == "moved"
            if stop_after_moved is not None and moved >= stop_after_moved:
                return
            if max_songs is not None and looked_at >= max_songs:
                return

    def _prepare(self) -> None:
        with self._context.sessions.begin() as session:
            # Interrupted while sending: such a write is looked for before it is sent again.
            session.execute(update(Write).where(Write.state == "sending").values(state="waiting"))
            sync_writes(session)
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

    def _next_waiting(self, place: int) -> int | None:
        """Where the next waiting song is, starting at `place` and going round once."""
        with self._context.sessions() as session:
            statuses = song_statuses(session, self._plan)
        for index in chain(range(place, len(self._plan)), range(place)):
            if statuses[self._plan[index]] == "waiting":
                return index
        return None

    async def _move(self, track_id: int, *, may_search_ahead: bool) -> SongStatus:
        failure = await self._searcher.find(track_id, self._plan)
        if failure is not None:
            return self._settle(track_id, {failure})
        try:
            failures = await self._writer.write_song(track_id)
        except PassEnded as end:
            if end.reason == "allowance" and may_search_ahead:
                await self._search_ahead()
            raise
        return self._settle(track_id, failures)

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

    def _settle(self, track_id: int, failures: set[ErrorKind]) -> SongStatus:
        status = self._context.settle([track_id])[track_id]
        self._in_a_row = {kind: self._in_a_row.get(kind, 0) + 1 for kind in failures}
        for kind, songs in self._in_a_row.items():
            if songs >= MAX_EQUAL_FAILURES:
                raise PassEnded("repeated_failures", kind)
        return status
