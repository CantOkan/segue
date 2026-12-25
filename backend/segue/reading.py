"""Runs one read of the Spotify library in the background and remembers how it is going."""

import asyncio
import contextlib
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from segue.errors import NoConnection, ServiceError
from segue.library import save_library
from segue.log import described
from segue.models import Connection, Migration, MigrationState
from segue.move.existing import ExistingPlaylists
from segue.signin import SignIns
from segue.sources.base import Source

log = logging.getLogger(__name__)

PROBLEMS = {
    "busy": "Spotify is busy right now. Wait a little while and read again.",
    "signed_out": "Spotify needs you to sign in again before the library can be read.",
    "unknown": "Spotify answered in a way this app does not understand. Try again later.",
}
SAVE_PROBLEM = "The library could not be saved. Nothing was changed. Try again."
MOVE_STARTED = "A move started while the library was being read, so nothing was saved."
MOVE_ENDED = "The move was ended while the library was being read, so nothing was saved."
SIGNED_IN = (
    "You signed in to Spotify again while the library was being read, so nothing was saved. "
    "Read it once more."
)


def _sentence(error: ServiceError) -> str:
    if isinstance(error, NoConnection):
        return error.message
    return PROBLEMS.get(error.kind, PROBLEMS["unknown"])


class LibraryReading:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        source: Source,
        sign_ins: SignIns,
        existing: ExistingPlaylists,
    ) -> None:
        self._sessions = sessions
        self._source = source
        self._sign_ins = sign_ins
        self._existing = existing
        self._task: asyncio.Task[None] | None = None
        self.message: str | None = None  # the latest progress while a read runs
        self.problem: str | None = None  # why the last read failed

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def can_start(self) -> bool:
        """Reading is only allowed while the user is still choosing."""
        return self._state() == "choosing"

    def start(self) -> None:
        """Begin a read unless one is running. Must be called from the running event loop."""
        if self.running:
            return
        self.problem = None
        self.message = "Starting to read your Spotify library"
        self._task = asyncio.create_task(self._run())

    async def aclose(self) -> None:
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    def _account(self) -> str | None:
        with self._sessions() as session:
            return session.scalar(
                select(Connection.account_id).where(Connection.service == "spotify")
            )

    def _progress(self, message: str) -> None:
        self.message = message  # names can be in it, so it is shown but never logged

    def _state(self) -> MigrationState:
        with self._sessions() as session:
            return session.scalars(select(Migration.state)).one()

    def _in_vain(self, sign_ins: int) -> str | None:
        """What the user did during the read that makes it useless, as a sentence.

        `sign_ins`: how many there were before it. After another one, part of what was read can be
        from another account, even if the user is back with the first one by now.
        """
        state = self._state()
        if state != "choosing":
            return MOVE_ENDED if state == "finished" else MOVE_STARTED
        return SIGNED_IN if self._sign_ins.completed["spotify"] != sign_ins else None

    async def _run(self) -> None:
        account, sign_ins = self._account(), self._sign_ins.completed["spotify"]
        try:
            library = await self._source.read(self._progress)
            self.message = "Saving your library"
            self.problem = self._in_vain(sign_ins)
            if self.problem is None:
                save_library(self._sessions, library, account=account)
                self._existing.forget()  # the lists that may use them are other ones now
        except asyncio.CancelledError:
            raise
        except ServiceError as error:
            log.warning("reading the library failed: %s", error.kind)
            # After the end of the move, for example, there is no sign-in any more.
            self.problem = self._in_vain(sign_ins) or _sentence(error)
        except Exception as error:
            log.warning("reading the library failed: %s", described(error))
            self.problem = SAVE_PROBLEM
        finally:
            self.message = None
