"""The playlists the user had on YouTube before the move, and which Spotify playlist fits which."""

import asyncio
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from segue.clock import Clock
from segue.errors import ServiceError
from segue.models import Connection, SourceList
from segue.ref_code import reference
from segue.targets.base import Target, TargetPlaylist
from segue.targets.youtube import playlist_title

ASK_AGAIN_AFTER = timedelta(minutes=1)


class ExistingPlaylists:
    """Asks YouTube once for each account that is connected, and once more after the Spotify
    library was read, and remembers the answer."""

    def __init__(self, sessions: sessionmaker[Session], target: Target, clock: Clock) -> None:
        self._sessions = sessions
        self._target = target
        self._clock = clock
        self._lock = asyncio.Lock()  # so that two requests at once ask only once
        self._account: str | None = None  # the one that everything below is about
        self._found: Sequence[TargetPlaylist] | None = None
        self._failure: tuple[datetime, ServiceError] | None = None

    async def read(self) -> Sequence[TargetPlaylist] | None:
        """None while YouTube is not connected.

        Raises the `ServiceError` of a failed read, for a minute without asking once more.
        """
        async with self._lock:
            while (account := self._connected()) is not None:
                if account != self._account:
                    self.forget()
                    self._account = account
                if self._found is not None:
                    return self._found
                self._raise_recent_failure()
                try:
                    found = await self._target.playlists()
                except ServiceError as error:
                    self._failure = (self._clock(), error)
                    raise
                if self._connected() == account:  # nobody signed in with another one meanwhile
                    self._found = found
            return None

    def forget(self) -> None:
        self._account = self._found = self._failure = None

    def _connected(self) -> str | None:
        with self._sessions() as session:
            connection = session.get(Connection, "youtube")
            if connection is None or connection.status != "connected":
                return None
            return connection.account_id

    def _raise_recent_failure(self) -> None:
        if self._failure is not None:
            failed_at, error = self._failure
            if timedelta(0) <= self._clock() - failed_at < ASK_AGAIN_AFTER:
                raise ServiceError(error.kind, error.message, starts_again_at=error.starts_again_at)


def with_same_name(
    session: Session, playlists: Sequence[TargetPlaylist]
) -> dict[int, list[TargetPlaylist]]:
    """For each Spotify playlist (by its ID here) the existing ones it may use, first one first.

    Of several Spotify playlists with one name only the first gets any: two lists are never
    merged. Playlists that this move made do not count as existing, also if it was for a library
    that is not the present one.
    """
    made = set(session.scalars(select(SourceList.made_id)))
    # And those that were made without an answer, so that nobody knows their ID yet.
    marks = [reference(code) for code in session.scalars(select(SourceList.ref_code))]
    by_name: dict[str, list[TargetPlaylist]] = {}
    for playlist in playlists:
        if playlist.id not in made and not any(mark in playlist.description for mark in marks):
            by_name.setdefault(_key(playlist.title), []).append(playlist)
    names = session.execute(
        select(SourceList.id, SourceList.name)
        .where(SourceList.kind == "playlist", SourceList.movable == "yes", SourceList.in_library)
        .order_by(SourceList.id)
    )
    return {list_id: by_name.pop(_key(name), []) for list_id, name in names}


def _key(name: str) -> str:
    return playlist_title(name).strip().casefold()
