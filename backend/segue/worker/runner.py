"""The worker: one loop that lives as long as the app and moves songs while a move is on."""

import asyncio
import logging
from dataclasses import asdict
from datetime import date, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from segue.allowance.ledger import Allowance
from segue.clock import Clock, Sleep
from segue.errors import ErrorKind, ServiceError
from segue.log import described
from segue.models import Migration, MigrationState
from segue.sources.base import Source
from segue.targets.base import Target
from segue.worker.context import (
    ACTIVE_STATES,
    Context,
    Latest,
    PassEnded,
    StopReason,
    WaitingFor,
)
from segue.worker.events import Events
from segue.worker.final_check import Report, final_check, is_waiting
from segue.worker.old_data import refresh_old_matches
from segue.worker.one_pass import Pass
from segue.worker.recovery import recover
from segue.worker.searching import Searcher

__all__ = ["Runner", "StopReason"]

log = logging.getLogger(__name__)

TEST_SONGS = 5
TEST_SONGS_LOOKED_AT = 15
NAP = 60  # seconds
CONNECTION_NAPS = (1, 2, 4, 5)  # before each new try to reach YouTube; then always the last
MAX_ERRORS = 10  # unexpected ones in a row


class Runner:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        target: Target,
        allowance: Allowance,
        clock: Clock,
        sleep: Sleep,
        events: Events,
        *,
        source: Source | None = None,
    ) -> None:
        self._context = Context(sessions, target, allowance, clock, sleep, events)
        self._source = source  # for the final check
        self._searcher = Searcher(self._context)
        self._refreshed_on: date | None = None  # the last allowance day that began with it
        self._woken = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self._loop: asyncio.AbstractEventLoop | None = None  # while run_forever runs
        self._state: MigrationState | None = None  # when the current turn began

    async def run_once(
        self, stop_after_moved: int | None = None, max_songs: int | None = None
    ) -> StopReason:
        """Move songs until something ends the pass.

        The limits are for the 5-song test. `stop_after_moved` counts the songs that this pass
        begins (something is sent, or found to be there already), whatever becomes of them:
        after so many, only songs already begun are finished. `max_songs` counts the songs
        looked at. Both end with "done".
        """
        reason, _ = await self._pass(stop_after_moved, max_songs)
        return reason

    async def _pass(
        self,
        new_songs: int | None = None,
        max_songs: int | None = None,
        *,
        is_test: bool = False,
    ) -> tuple[StopReason, ErrorKind | None]:
        """Why the pass ended, and the failure behind it if there is one."""
        reason: StopReason = "done"
        kind: ErrorKind | None = None
        try:
            created = await recover(self._context)
            await self._refresh()
            await Pass(self._context, self._searcher, created).run(
                new_songs, max_songs, is_test=is_test
            )
        except PassEnded as end:
            reason, kind = end.reason, end.kind
        self._note_the_end("work", reason)
        return reason, kind

    def _note_the_end(self, what: str, reason: StopReason) -> None:
        """Without a connection only once, and not at each new try."""
        if reason != "connection" or self._context.tries_to_connect == 1:
            log.info("%s ends (%s): %s", what, reason, self._context.numbers())

    async def _refresh(self) -> None:
        """Look at old matches at the start of the first pass of each allowance day."""
        today = self._context.allowance.today()
        if self._refreshed_on != today:
            await refresh_old_matches(self._context)
            self._refreshed_on = today

    async def _check(self) -> tuple[StopReason, ErrorKind | None]:
        """The final check. Afterwards the move is finished, or goes on with what is new."""
        if not self._context.tries_to_connect:
            log.info("the final check begins: %s", self._context.numbers())
        try:
            report = await final_check(self._context, self._source)
        except PassEnded as end:
            self._note_the_end("the final check", end.reason)
            return end.reason, end.kind
        self._note_the_end("the final check", "done")
        if report is None:
            self._change_state("checking", "running", None)
        else:
            self._finish(report)
        return "done", None

    @property
    def waiting_for(self) -> WaitingFor | None:
        """What a move that is on waits for, if nothing moves now."""
        return self._context.waiting_for

    @property
    def latest(self) -> Latest:
        """The song that is moved now, and the one that has moved last."""
        return self._context.latest

    def announce(self) -> None:
        """Tell the interface about a state that somebody else has changed."""
        self._context.announce_state()

    async def idle(self) -> None:
        """Wait until no request and no saving is under way.

        A pause is only noticed before the next request, so the worker can still be saving an
        answer when the state has long changed.
        """
        await self._idle.wait()

    def wake(self) -> None:
        """End any wait now, or the next one if the worker is busy. Works from any thread."""
        loop = self._loop
        if loop is None:
            self._woken.set()
        else:
            loop.call_soon_threadsafe(self._woken.set)

    async def run_forever(self) -> None:
        self._loop = asyncio.get_running_loop()
        errors = 0
        try:
            while True:
                try:
                    await self._turn()
                    errors = 0
                except Exception as error:
                    errors += 1
                    cause: ErrorKind = error.kind if isinstance(error, ServiceError) else "unknown"
                    log.warning("the worker met an unexpected %s", described(error))
                    if errors >= MAX_ERRORS and self._give_up(cause):
                        errors = 0
                    else:
                        await self._nap()
        finally:
            self._loop = None

    async def _turn(self) -> None:
        """One pass and what follows from it, or one wait if there is nothing to do."""
        self._woken.clear()  # before reading the state, so that no change is missed
        self._state = state = self._context.migration_state()
        if state not in ACTIVE_STATES:
            self._context.set_waiting_for(None)
            await self._woken.wait()
            return
        # Taken before the pass: one that runs past midnight has a new allowance to use at once.
        reset = self._context.allowance.next_reset()
        self._idle.clear()
        try:
            if state == "testing":
                reason, kind = await self._pass(TEST_SONGS, TEST_SONGS_LOOKED_AT, is_test=True)
            elif state == "checking":
                reason, kind = await self._check()
            else:
                reason, kind = await self._pass()
        finally:
            self._idle.set()
        if reason == "allowance":
            await self._wait_until(reset)
        elif reason == "connection":
            await self._wait_for_connection()
        elif reason in ("signed_out", "repeated_failures"):
            self._change_state(state, "paused", kind)
        elif reason == "done" and state == "testing":
            self._change_state(state, "test_check", None)
        elif reason == "done" and state == "running":
            self._change_state(state, "checking", None)

    async def _wait_until(self, reset: datetime) -> None:
        """Wait for the next allowance day, or until something wakes the worker.

        `reset`: when that day begins. A clock that ran ahead and is put right makes it another
        one, and then the worker looks what is left of the day that it really is.
        """
        try:
            while self._context.allowance.next_reset() == reset and not self._woken.is_set():
                self._context.set_waiting_for("tomorrow")
                await self._nap()
        finally:
            self._context.set_waiting_for(None)

    async def _wait_for_connection(self) -> None:
        """Wait a few minutes, or until something wakes the worker. Then it tries again, for as long
        as it takes. The interface says that it waits until YouTube answers."""
        context = self._context
        context.set_waiting_for("connection")
        naps = CONNECTION_NAPS[min(context.tries_to_connect, len(CONNECTION_NAPS)) - 1]
        end = context.clock() + timedelta(seconds=naps * NAP)
        for _ in range(naps):  # not by the clock alone, which can be set back
            if self._woken.is_set() or context.clock() >= end:
                return
            await self._nap()

    async def _nap(self) -> None:
        """Sleep a minute at most, so that a computer that was asleep notices the new day."""
        sleeping = asyncio.ensure_future(self._context.sleep(NAP))
        waking = asyncio.ensure_future(self._woken.wait())
        try:
            await asyncio.wait((sleeping, waking), return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleeping.cancel()
            waking.cancel()
            await asyncio.gather(sleeping, waking, return_exceptions=True)

    def _give_up(self, cause: ErrorKind) -> bool:
        """Pause after too many unexpected errors. False if there is no move, or no way to."""
        if self._state is None or self._state not in ACTIVE_STATES:
            return False
        try:
            self._change_state(self._state, "paused", cause)
        except Exception as error:
            log.warning("the worker could not pause: %s", described(error))
            return False
        return True

    def _change_state(
        self, seen: MigrationState, new: MigrationState, reason: ErrorKind | None
    ) -> None:
        """Change the state, unless somebody else did since it was read."""
        with self._context.sessions.begin() as session:
            changed = _set_state(session, seen, new, reason)
        if changed:
            log.info("the move is now %s%s", new, f" ({reason})" if reason else "")
            self._context.announce_state()

    def _finish(self, report: Report) -> None:
        """Save the report, unless the user gave the worker something to do since the check."""
        with self._context.sessions.begin() as session:
            # First, for the lock: no song can be approved between the look and the commit.
            if not _set_state(session, "checking", "finished", None):
                return
            goes_on = is_waiting(session)
            if goes_on:
                _set_state(session, "finished", "running", None)
            else:
                session.execute(
                    update(Migration)
                    .where(Migration.id == 1)
                    .values(report=asdict(report), finished_at=self._context.clock())
                )
        log.info("the move is now %s", "running" if goes_on else "finished")
        self._context.announce_state()


def _set_state(
    session: Session, seen: MigrationState, new: MigrationState, reason: ErrorKind | None
) -> bool:
    values = {"state": new, "pause_reason": reason}
    if new == "test_check":
        values["test_goal"] = None  # the test is over; the next one counts from there
    result = session.execute(
        update(Migration).where(Migration.id == 1, Migration.state == seen).values(values)
    )
    return bool(result.rowcount == 1)  # type: ignore[attr-defined]
