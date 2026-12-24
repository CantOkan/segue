"""The order in which songs are moved."""

from sqlalchemy import ColumnElement, and_, select
from sqlalchemy.orm import Session

from segue.models import Entry, Migration, SourceList

# The lists that are moved.
CHOSEN: ColumnElement[bool] = and_(SourceList.selected, SourceList.movable == "yes")


def song_order(session: Session) -> list[int]:
    """Track IDs: songs of the chosen lists first, then likes, then songs only in playlists."""
    lists = {row.id: row for row in session.scalars(select(SourceList).where(CHOSEN))}
    migration = session.get(Migration, 1)
    chosen: list[int] = []
    for list_id in (migration.first_lists if migration else None) or []:
        if list_id in lists and list_id not in chosen:
            chosen.append(list_id)
    rest = sorted(lists, key=lambda i: (lists[i].kind != "liked", i))
    list_ids = chosen + [i for i in rest if i not in chosen]
    rank = {list_id: place for place, list_id in enumerate(list_ids)}
    if not rank:
        return []
    query = (
        select(Entry.list_id, Entry.track_id)
        .where(Entry.list_id.in_(rank))
        .order_by(Entry.list_id, Entry.position)
    )
    rows = sorted(session.execute(query).all(), key=lambda row: rank[row[0]])  # stable
    seen: set[int] = set()
    order: list[int] = []
    for _, track_id in rows:
        if track_id not in seen:
            seen.add(track_id)
            order.append(track_id)
    return order
