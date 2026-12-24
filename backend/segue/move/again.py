"""Sending writes once more. The worker does the sending; here they go back to `waiting`."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import ColumnElement, and_, update
from sqlalchemy.orm import Session

from segue.models import Migration, SourceList, Write
from segue.worker.status import begun_songs


def try_again(session: Session, writes: ColumnElement[bool]) -> None:
    """These may have landed after all: with `attempts` and the video kept, the worker looks
    before it sends."""
    session.execute(
        update(Write)
        .where(writes, Write.state == "failed")
        .values(state="waiting", error_kind=None)
    )


def start_over(session: Session, writes: ColumnElement[bool]) -> None:
    """Send these as if for the first time, also those that are finished."""
    session.execute(
        update(Write)
        .where(writes)
        .values(state="waiting", attempts=0, video_id=None, error_kind=None)
    )


def start_list_over(session: Session, list_id: int) -> None:
    """The songs of this list go to another playlist from now on, so it needs all of them.

    `sync_writes` has to follow: it adds the creation of a new playlist if the list has none, or
    drops the one that is not needed.
    """
    start_over(session, and_(Write.list_id == list_id, Write.kind.in_(("playlist", "entry"))))


def make_playlist_again(session: Session, list_id: int) -> None:
    """The playlist is gone. Whatever it was, the list gets a new one with all its songs."""
    session.execute(
        update(SourceList).where(SourceList.id == list_id).values(mode="new", target_id=None)
    )
    start_list_over(session, list_id)


@contextmanager
def lowering_the_test_goal(session: Session) -> Iterator[None]:
    """For changes that make begun songs count as new ones.

    The 5-song test ends at a number of begun songs, so without this it would begin others in
    their place and send more than five.
    """
    before = begun_songs(session)
    yield
    session.flush()
    lost = len(before - begun_songs(session))
    if lost:
        session.execute(
            update(Migration)
            .where(Migration.id == 1, Migration.test_goal.is_not(None))
            .values(test_goal=Migration.test_goal - lost)
        )
