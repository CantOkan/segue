"""What searching, writing and the loop share: the way to the target, and telling what changed."""

import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Literal, get_args

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.allowance.ledger import Allowance
from segue.clock import Clock, Sleep
from segue.db import chunks
from segue.errors import ErrorKind, NoConnection, ServiceError
from segue.models import Migration, MigrationState, Track
from segue.planner.order import song_order
from segue.targets.base import Target
from segue.worker.events import Events
from segue.worker.status import SongStatus, song_statuses

log = logging.getLogger(__name__)

StopReason = Literal["done", "allowance", "signed_out", "repeated_failures", "connection", "paused"]
ActiveState = Literal["testing", "running", "checking"]
WaitingFor = Literal["youtube", "tomorrow", "connection"]

ACTIVE_STATES: tuple[MigrationState, ...] = get_args(ActiveState)
RETRY_DELAYS = (2, 4, 8, 16, 32)  # seconds, after "busy"
WAIT_STEP = 10  # seconds between two looks for a pause during a long wait
MAX_EQUAL_FAILURES = 10  # songs in a row that fail with the same kind; then the move pauses

_ENDS_THE_PASS: dict[ErrorKind, StopReason] = {
    "allowance": "allowance",
    "signed_out": "signed_out",
    "no_channel": "signed_out",
}
_HANDLED: tuple[SongStatus, ...] = ("moved", "review", "failed")


class PassEnded(Exception):
    """This pass cannot go on. Not a failure of the song it was working on."""

    def __init__(self, reason: StopReason, kind: ErrorKind | None = None) -> None:
        super().__init__(reason)
        self.reason: StopReason = reason
        self.kind = kind


@dataclass(frozen=True)
class SongAt:
    title: str
    artist: str
    at: datetime


@dataclass(frozen=True)
class Latest:
    """What the worker has been busy with since the app started."""

    moving: SongAt | None = None  # the song it is moving now, and when it began
    moved: SongAt | None = None  # the last one that arrived, and when


class Context:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        target: Target,
        allowance: Allowance,
        clock: Clock,
        sleep: Sleep,
        events: Events,
    ) -> None:
        self.sessions = sessions
        self.target = target
        self.allowance = allowance
        self.clock = clock
        self.sleep = sleep
        self.events = events
        # Why nothing moves although the move is on: YouTube refused a search and is asked again
        # in a few minutes, the day's allowance for the next step is used up, or there is no way
        # to YouTube at all.
        self.waiting_for: WaitingFor | None = None
        self.tries_to_connect = 0  # that failed since the last answer
        self.latest = Latest()

    def set_waiting_for(self, what: WaitingFor | None) -> None:
        if what != self.waiting_for:
            self.waiting_for = what
            self.announce_state()

    def announce_state(self) -> None:
        """Tell the interface that the state of the move, or what it waits for, has changed."""
        with self.sessions() as session:
            state, reason = session.execute(select(Migration.state, Migration.pause_reason)).one()
        self.events.publish({"type": "state", "state": state, "reason": reason})

    def begin(self, track_id: int) -> None:
        """Tell the interface which song is moved now."""
        with self.sessions() as session:
            song = session.get_one(Track, track_id)
            moving = SongAt(song.title, ", ".join(song.artists), self.clock())
        self._tell(replace(self.latest, moving=moving))

    def note_arrival(self) -> None:
        """The song that was moving has moved. That is told together with what comes next."""
        if self.latest.moving is not None:
            self.latest = replace(self.latest, moved=replace(self.latest.moving, at=self.clock()))

    def end(self) -> None:
        """Tell the interface that no song is moved now."""
        if self.latest.moving is not None:
            self._tell(replace(self.latest, moving=None))

    def _tell(self, latest: Latest) -> None:
        self.latest = latest
        self.events.publish({"type": "latest", "latest": asdict(latest)})

    def migration_state(self) -> MigrationState:
        with self.sessions() as session:
            return session.scalars(select(Migration.state)).one()

    def numbers(self) -> str:
        """How far the move is and what is left of the day, for the log."""
        with self.sessions() as session:
            songs = Counter(song_statuses(session, song_order(session)).values())
        counted = ", ".join(f"{songs[status]} {status}" for status in get_args(SongStatus))
        searches, writes = self.allowance.searches_left(), self.allowance.writes_left()
        return f"songs: {counted}; left today: {searches} searches, {writes} writes"

    def check_active(self) -> None:
        """End the pass if the user paused the move, or anything else stopped it."""
        if self.migration_state() not in ACTIVE_STATES:
            raise PassEnded("paused")

    async def call[T](
        self,
        request: Callable[[], Awaitable[T]],
        *,
        playlist_id: str | None = None,
        before: Callable[[], None] | None = None,
    ) -> T:
        """The only way to the target.

        `before` runs once it is sure that the request is made. A `ServiceError` that comes
        out of here is about this request; what stops everything comes out as `PassEnded`. So does
        a missing connection: it is nobody's failure, and whatever was asked for is still to do.

        Name the playlist that the request is about, if it is about one. YouTube can answer "not
        found" for a moment, so `playlist_gone` is only believed when the playlist is not listed
        any more either. Until then it counts as `busy`.
        """
        self.check_active()
        if before is not None:
            before()
        try:
            answer = await request()
        except NoConnection:
            self.tries_to_connect += 1
            raise PassEnded("connection") from None
        except ServiceError as error:
            self._is_connected()
            if error.kind in _ENDS_THE_PASS:
                raise PassEnded(_ENDS_THE_PASS[error.kind], error.kind) from None
            if error.kind == "playlist_gone" and playlist_id is not None:
                listed = await self.call(self.target.playlists)
                if any(playlist.id == playlist_id for playlist in listed):
                    raise ServiceError("busy", "YouTube lost sight of a playlist.") from None
            raise
        else:
            self._is_connected()
            return answer
        finally:
            self.events.publish({"type": "allowance"})

    def _is_connected(self) -> None:
        """Only now: while the worker tried again, the interface went on saying that it waits."""
        if self.tries_to_connect:
            log.info("connected again")
        self.tries_to_connect = 0
        if self.waiting_for == "connection":
            self.set_waiting_for(None)

    async def retry_while_busy[T](self, ask: Callable[[], Awaitable[T]]) -> T:
        """Ask, and as long as the target is busy wait and ask again. `ask` uses `call`.

        Not after a refusal because of the daily limit: these waits are much too short for it.
        """
        for delay in RETRY_DELAYS:
            try:
                return await ask()
            except ServiceError as error:
                if error.kind != "busy" or error.daily_limit:
                    raise
            await self.sleep(delay)
        return await ask()

    async def wait(self, seconds: float) -> None:
        """A long wait. It ends the pass soon after the user pauses the move."""
        while seconds > 0:
            self.check_active()
            await self.sleep(min(seconds, WAIT_STEP))
            seconds -= WAIT_STEP

    def settle(self, track_ids: Sequence[int]) -> dict[int, SongStatus]:
        """Note the day on which songs were first handled, and tell what became of them."""
        with self.sessions.begin() as session:
            statuses = song_statuses(session, track_ids)
            handled = [track_id for track_id, status in statuses.items() if status in _HANDLED]
            for chunk in chunks(handled):
                session.execute(
                    update(Track)
                    .where(Track.id.in_(chunk), Track.handled_on.is_(None))
                    .values(handled_on=self.allowance.today())
                )
        for track_id, status in statuses.items():
            if status != "waiting":
                self.events.publish({"type": "song", "id": track_id, "status": status})
        return statuses
