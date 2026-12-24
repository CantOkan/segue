"""What the user agrees to, as one short word.

The interface sends back the word that came with a plan or with the songs of the test. If another
window has changed something since, it is another word, and nothing starts.
"""

import json
from collections.abc import Sequence
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from segue.errors import NotPossible
from segue.models import Connection, Migration, SourceList, Write
from segue.planner.estimate import SongCost
from segue.planner.order import CHOSEN
from segue.planner.writes import song_costs
from segue.worker.status import UNFINISHED

_CHANGED = "What will be moved has changed. Read it again, then decide."


def version_of(session: Session, costs: Sequence[SongCost]) -> str:
    """Changes with the choice, the account and every single addition. Days and dates are left
    out, because time alone changes them.

    `costs`: from `song_costs`.
    """
    move = session.get_one(Migration, 1)
    account = select(Connection.account_id).where(Connection.service == "youtube")
    lists = (
        select(SourceList.id, SourceList.name, SourceList.mode, SourceList.target_id)
        .where(CHOSEN)
        .order_by(SourceList.id)
    )
    additions = (
        select(Write.track_id, Write.list_id)
        .join(SourceList, SourceList.id == Write.list_id)
        .where(CHOSEN, Write.state.in_(UNFINISHED), Write.track_id.is_not(None))
        .order_by(Write.track_id, Write.list_id)
    )
    facts = [
        move.first_lists or [],
        move.country,
        session.scalar(account),
        [list(row) for row in session.execute(lists)],
        [song.track_id for song in costs],
        [list(row) for row in session.execute(additions)],
    ]
    return sha256(json.dumps(facts).encode()).hexdigest()[:16]


def need_version(session: Session, version: str | None) -> None:
    if version != version_of(session, song_costs(session)):
        raise NotPossible(_CHANGED)
