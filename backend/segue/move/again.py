"""Sending writes once more. The worker does the sending; here they go back to `waiting`."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import ColumnElement, and_, delete, select, update
from sqlalchemy.orm import Session

from segue.models import LeftCopy, Migration, SourceList, Write
from segue.planner.order import CHOSEN
from segue.worker.left_copies import remember_copies
from segue.worker.status import begun_songs


def try_again(session: Session, writes: ColumnElement[bool]) -> None:
    """These may have landed after all: with `attempts` and the video kept, the worker looks
    before it sends. In a list that is not moved, what failed stays as it is."""
    moved = select(SourceList.id).where(CHOSEN)
    session.execute(
        update(Write)
        .where(writes, Write.state == "failed", Write.list_id.in_(moved))
        .values(state="waiting", error_kind=None)
    )


def start_over(session: Session, writes: ColumnElement[bool]) -> None:
    """Send these as if for the first time, also those that are finished."""
    session.execute(
        update(Write)
        .where(writes)
        .values(state="waiting", attempts=0, video_id=None, error_kind=None, done_on=None)
    )


def start_list_over(session: Session, list_id: int, left: str | None) -> None:
    """The songs of this list go to another playlist from now on, so it needs all of them.

    The worker looks what that one holds before it adds anything. `left` is the playlist that they
    went to so far, for when the list comes back to it. `sync_writes` has to follow: it plans the
    creation of a playlist if the list has none, or drops the one that is not needed.
    """
    if left is not None:
        remember_copies(session, list_id, left)
    start_over(session, and_(Write.list_id == list_id, Write.kind == "entry"))


def replace_lost_playlist(session: Session, list_id: int) -> None:
    """The playlist is gone. The list goes to the one that the move made for it or, if that is
    the one that is gone, to a new one. `sync_writes` has to follow."""
    row = session.get_one(SourceList, list_id)
    if row.target_id == row.made_id:
        forget_made_playlists(session, SourceList.id == list_id)
    row.mode, row.target_id = "new", row.made_id
    session.flush()
    start_list_over(session, list_id, None)


def forget_made_playlists(session: Session, lists: ColumnElement[bool]) -> None:
    """These lists get new playlists. `sync_writes` plans their creation, with a new code."""
    has_one = and_(lists, SourceList.made_id.is_not(None))
    made = select(SourceList.id).where(has_one)
    session.execute(delete(Write).where(Write.kind == "playlist", Write.list_id.in_(made)))
    playlists = select(SourceList.made_id).where(has_one)
    session.execute(delete(LeftCopy).where(LeftCopy.playlist_id.in_(playlists)))
    session.execute(update(SourceList).where(lists).values(made_id=None))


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
