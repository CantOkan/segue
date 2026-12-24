"""The writes a move needs, and what is still left to do."""

from collections.abc import Collection, Iterator, Sequence

from sqlalchemy import and_, delete, insert, or_, select
from sqlalchemy.orm import Session

from segue.models import Entry, Match, MatchState, SourceList, Write
from segue.planner.estimate import SongCost
from segue.planner.order import CHOSEN, song_order
from segue.ref_code import new_ref_code

_CHUNK = 500
_UNFINISHED = ("waiting", "sending")
NOT_MOVING: tuple[MatchState, ...] = ("review", "skipped", "failed")
# Writes that can be dropped and planned again without a loss. A creation that was sent cannot: it
# may have landed, and only its code tells which playlist that is.
_DROPPABLE = and_(Write.state == "waiting", or_(Write.kind != "playlist", Write.attempts == 0))


def _chunks(values: Sequence[int]) -> Iterator[Sequence[int]]:
    for start in range(0, len(values), _CHUNK):
        yield values[start : start + _CHUNK]


def _wanted(session: Session) -> dict[str, dict[str, object]]:
    """The writes the current choice needs, by key."""
    by_id = {row.id: row for row in session.scalars(select(SourceList).where(CHOSEN))}
    wanted: dict[str, dict[str, object]] = {}
    if not by_id:
        return wanted
    entries = session.execute(
        select(Entry.id, Entry.list_id, Entry.track_id)
        .where(Entry.list_id.in_(by_id))
        .order_by(Entry.list_id, Entry.position)
    )
    has_entries: set[int] = set()
    for entry_id, list_id, track_id in entries:
        has_entries.add(list_id)
        if by_id[list_id].kind == "liked":
            wanted.setdefault(
                f"like:{track_id}", {"kind": "like", "track_id": track_id, "list_id": list_id}
            )
        else:
            wanted[f"entry:{entry_id}"] = {
                "kind": "entry",
                "track_id": track_id,
                "list_id": list_id,
                "entry_id": entry_id,
            }
    for list_id in sorted(has_entries):
        if by_id[list_id].kind == "playlist" and by_id[list_id].mode == "new":
            wanted[f"playlist:{list_id}"] = {"kind": "playlist", "list_id": list_id}
    return wanted


def sync_writes(session: Session) -> int:
    """Create the writes that are missing and drop waiting ones that are no longer needed.

    Returns how many were created. The caller owns the transaction: this flushes, never commits.
    """
    wanted = _wanted(session)
    have = {
        key: (id_, droppable)
        for id_, key, droppable in session.execute(select(Write.id, Write.key, _DROPPABLE))
    }
    stale = [id_ for key, (id_, droppable) in have.items() if key not in wanted and droppable]
    for chunk in _chunks(stale):
        session.execute(delete(Write).where(Write.id.in_(chunk), _DROPPABLE))
    new = [{"key": key, **values} for key, values in wanted.items() if key not in have]
    _give_new_codes(session, {row["list_id"] for row in new if row["kind"] == "playlist"})
    for start in range(0, len(new), _CHUNK):
        batch = new[start : start + _CHUNK]
        # every row needs the same columns for one executemany
        session.execute(
            insert(Write),
            [
                {
                    "key": row["key"],
                    "kind": row["kind"],
                    "track_id": row.get("track_id"),
                    "list_id": row.get("list_id"),
                    "entry_id": row.get("entry_id"),
                    "state": "waiting",
                    "attempts": 0,
                }
                for row in batch
            ],
        )
    session.flush()
    return len(new)


def _give_new_codes(session: Session, list_ids: Collection[object]) -> None:
    """A playlist that was made for the same list before must never be taken for the new one."""
    if list_ids:
        taken = set(session.scalars(select(SourceList.ref_code)))
        for row in session.scalars(select(SourceList).where(SourceList.id.in_(list_ids))):
            row.ref_code = new_ref_code(taken)


def song_costs(session: Session) -> list[SongCost]:
    """The songs that still have something to do, in order."""
    blocked = set(session.scalars(select(Match.track_id).where(Match.state.in_(NOT_MOVING))))
    searched = set(session.scalars(select(Match.track_id).where(Match.state != "waiting")))
    writes: dict[int, int] = {}
    lists_of: dict[int, set[int]] = {}
    playlists: list[int] = []
    unfinished = session.execute(
        select(Write.kind, Write.track_id, Write.list_id, SourceList.target_id)
        .join(SourceList, SourceList.id == Write.list_id)
        .where(Write.state.in_(_UNFINISHED), CHOSEN)
    )
    for kind, track_id, list_id, target_id in unfinished:
        if kind == "playlist":
            if list_id is not None and target_id is None:  # else an existing one is used instead
                playlists.append(list_id)
        elif track_id is not None:
            writes[track_id] = writes.get(track_id, 0) + 1
            if kind == "entry" and list_id is not None:
                lists_of.setdefault(track_id, set()).add(list_id)
    ordered = [t for t in song_order(session) if t in writes and t not in blocked]
    first_in: dict[int, int] = {}
    for track_id in ordered:
        for list_id in lists_of.get(track_id, ()):
            first_in.setdefault(list_id, track_id)
    for list_id in playlists:
        if list_id in first_in:
            writes[first_in[list_id]] += 1
    return [SongCost(t, t not in searched, writes[t]) for t in ordered]
