"""Another YouTube account was signed in to while the user still chooses what to move."""

from sqlalchemy import delete, select, true, update
from sqlalchemy.orm import Session

from segue.models import LeftCopy, Match, Migration, SourceList, Track, Write
from segue.move.again import start_over
from segue.planner.writes import NOT_MOVING, sync_writes


def plan_for_new_channel(session: Session) -> None:
    """Nothing that was sent to the old account counts for the new one, so all of it is planned
    again. The matches stay: they do not depend on the account."""
    session.execute(delete(Write).where(Write.kind == "playlist"))  # planned again, with new codes
    session.execute(delete(LeftCopy))
    start_over(session, true())
    session.execute(update(SourceList).values(target_id=None, made_id=None, mode="new"))
    needs_no_write = select(Match.track_id).where(Match.state.in_(NOT_MOVING))
    session.execute(update(Track).where(Track.id.not_in(needs_no_write)).values(handled_on=None))
    session.execute(update(Migration).values(test_passed=False, test_goal=None))
    sync_writes(session)
