"""The states a move goes through because the user says so.

Each change looks and writes in one transaction that starts with a write. So no request and no
save of the worker can come in between, and two equal requests at once change the state once.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.errors import NotPossible
from segue.library import library_is_read
from segue.models import Connection, Migration, MigrationState
from segue.move.version import need_version
from segue.planner.order import song_order
from segue.planner.writes import song_costs, sync_writes
from segue.signin import Service
from segue.worker.context import ACTIVE_STATES
from segue.worker.final_check import without_news

CLEANED_UP = "This move is finished and its data was removed."
PAUSE_FIRST = "Pause the move first."
_NOTHING_CHOSEN = "There is nothing to move. Choose at least one song first."
_READ_FIRST = "Read your Spotify library first."
_NOT_YET: dict[MigrationState, str] = {
    "choosing": "Test with 5 songs first.",
    "testing": "The test with 5 songs is still running.",
    "test_check": "Say first whether the 5 songs appeared in YouTube Music.",
    "paused": "The move is paused. Resume it instead.",
}
SIGN_IN: dict[Service, str] = {
    "spotify": "Sign in to Spotify again.",
    "youtube": "Sign in to YouTube again.",
}


def locked_move(session: Session) -> Migration:
    """The move, which nobody else can change before the commit. Must be the first statement."""
    result = session.execute(
        update(Migration)
        .where(Migration.id == 1, Migration.cleaned_up_at.is_(None))
        .values(cleaned_up_at=None)
    )
    if result.rowcount != 1:  # type: ignore[attr-defined]
        raise NotPossible(CLEANED_UP)
    return session.get_one(Migration, 1)


def refuse_after_clean_up(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        if session.scalars(select(Migration.cleaned_up_at)).one() is not None:
            raise NotPossible(CLEANED_UP)


def refuse_after_the_start(sessions: sessionmaker[Session]) -> None:
    """For a new choice, before YouTube is asked for it. Saving it looks again."""
    refuse_after_clean_up(sessions)
    with sessions() as session:
        allow_choice(session, session.get_one(Migration, 1))


def allow_choice(session: Session, move: Migration) -> None:
    _allow(move, ("choosing", "ready"), "What to move can only be changed before the move starts.")
    _need_library(session)


def refuse_while_active(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        if session.scalars(select(Migration.state)).one() in ACTIVE_STATES:
            raise NotPossible(PAUSE_FIRST)


def start_test(sessions: sessionmaker[Session], version: str) -> None:
    """Test again after a "no", too. If all songs were sent already, there is only the question.

    `version`: of what the user has read about it.
    """
    with sessions.begin() as session:
        move = locked_move(session)
        _allow(move, ("choosing",), "The test can only start while you choose what to move.")
        _need_connection(session, "spotify")
        _need_connection(session, "youtube")
        _need_library(session)
        sync_writes(session)  # the user may have read the library again since the last plan
        _need_songs(session)
        need_version(session, version)
        _change(move, "testing" if song_costs(session) else "test_check")
        move.test_goal = None  # a new test counts its five songs from here


def answer_test(sessions: sessionmaker[Session], appeared: bool) -> None:
    with sessions.begin() as session:
        move = locked_move(session)
        _allow(move, ("test_check",), "There is no finished test to answer for.")
        _change(move, "ready" if appeared else "choosing")
        move.test_passed = appeared


def start(sessions: sessionmaker[Session], now: datetime, version: str | None) -> None:
    """Start the full move, or the final check once more. Does nothing if either is on.

    `version`: of the plan that the user has read. Only the full move needs it.
    """
    with sessions.begin() as session:
        move = locked_move(session)
        if move.state in ("running", "checking"):
            return
        if move.state in _NOT_YET:
            raise NotPossible(_NOT_YET[move.state])
        _need_connection(session, "youtube")
        if move.state == "ready":
            _need_songs(session)  # if all of them were sent already, the final check follows
            need_version(session, version)
            move.started_at = now
            _change(move, "running")
        else:  # finished
            move.report = without_news(move.report)
            _change(move, "checking")


def pause(sessions: sessionmaker[Session]) -> None:
    with sessions.begin() as session:
        move = locked_move(session)
        _allow(move, ACTIVE_STATES, "Nothing is running that could be paused.")
        _change(move, "paused")


def resume(sessions: sessionmaker[Session]) -> None:
    with sessions.begin() as session:
        move = locked_move(session)
        _allow(move, ("paused",), "The move isn't paused.")
        _need_connection(session, "youtube")
        _change(move, "running" if move.test_passed else "testing")


def go_on(move: Migration) -> bool:
    """There is something to move again. Returns whether that changes the state."""
    if move.state != "finished":
        return False  # it is on, or the user starts or resumes it
    move.report = without_news(move.report)
    _change(move, "running")
    return True


def _allow(move: Migration, states: Sequence[MigrationState], otherwise: str) -> None:
    if move.state not in states:
        raise NotPossible(otherwise)


def _change(move: Migration, state: MigrationState) -> None:
    move.state = state
    move.pause_reason = None


def _need_songs(session: Session) -> None:
    if not song_order(session):
        raise NotPossible(_NOTHING_CHOSEN)


def _need_library(session: Session) -> None:
    if not library_is_read(session):
        raise NotPossible(_READ_FIRST)


def _need_connection(session: Session, service: Service) -> None:
    connection = session.get(Connection, service)
    if connection is None or connection.status != "connected":
        raise NotPossible(SIGN_IN[service])
