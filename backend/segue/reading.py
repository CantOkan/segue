"""Runs one read of the Spotify library in the background and remembers how it is going."""

import asyncio
import contextlib
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from segue.errors import ServiceError
from segue.library import save_library
from segue.models import Connection, Migration
from segue.sources.base import Source

log = logging.getLogger(__name__)

PROBLEMS = {
    "busy": "Spotify is busy right now. Wait a little while and read again.",
    "signed_out": "Spotify needs you to sign in again before the library can be read.",
    "unknown": "Spotify answered in a way this app does not understand. Try again later.",
}
SAVE_PROBLEM = "The library could not be saved. Nothing was changed. Try again."
MOVE_STARTED = "A move started while the library was being read, so nothing was saved."
OTHER_ACCOUNT = (
    "Another Spotify account signed in while the library was being read, so nothing was saved. "
    "Read it again."
)


class LibraryReading:
    def __init__(self, sessions: sessionmaker[Session], source: Source) -> None:
        self._sessions = sessions
        self._source = source
        self._task: asyncio.Task[None] | None = None
        self.message: str | None = None  # the latest progress while a read runs
        self.problem: str | None = None  # why the last read failed

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def can_start(self) -> bool:
        """Reading is only allowed while the user is still choosing."""
        with self._sessions() as session:
            return session.scalars(select(Migration.state)).one() == "choosing"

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

    async def _run(self) -> None:
        try:
            account = self._account()
            library = await self._source.read(self._progress)
            self.message = "Saving your library"
            if not self.can_start():
                self.problem = MOVE_STARTED
            elif account is None or self._account() != account:
                self.problem = OTHER_ACCOUNT
            else:
                save_library(self._sessions, library, account=account)
        except asyncio.CancelledError:
            raise
        except ServiceError as error:
            log.warning("reading the library failed: %s", error.kind)
            self.problem = PROBLEMS.get(error.kind, PROBLEMS["unknown"])
        except Exception as error:
            log.warning("reading the library failed: %s", type(error).__name__)
            self.problem = SAVE_PROBLEM
        finally:
            self.message = None
