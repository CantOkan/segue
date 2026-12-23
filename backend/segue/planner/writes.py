"""The writes a move needs, and what is still left to do."""

from collections.abc import Iterator, Sequence

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from segue.models import Entry, Match, SourceList, Write
from segue.planner.estimate import SongCost
from segue.planner.order import song_order

_CHUNK = 500
_UNFINISHED = ("waiting", "sending")
_NOT_MOVING = ("review", "skipped", "failed")


def _chunks(values: Sequence[int]) -> Iterator[Sequence[int]]:
    for start in range(0, len(values), _CHUNK):
        yield values[start : start + _CHUNK]


def _wanted(session: Session) -> dict[str, dict[str, object]]:
    """The writes the current choice needs, by key."""
    lists = session.scalars(
        select(SourceList).where(SourceList.selected, SourceList.movable == "yes")
    ).all()
    by_id = {row.id: row for row in lists}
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
        key: (id_, state)
        for id_, key, state in session.execute(select(Write.id, Write.key, Write.state))
    }
    stale = [id_ for key, (id_, state) in have.items() if key not in wanted and state == "waiting"]
    for chunk in _chunks(stale):
        session.execute(delete(Write).where(Write.id.in_(chunk), Write.state == "waiting"))
    new = [{"key": key, **values} for key, values in wanted.items() if key not in have]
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


def song_costs(session: Session) -> list[SongCost]:
    """The songs that still have something to do, in order."""
    blocked = set(session.scalars(select(Match.track_id).where(Match.state.in_(_NOT_MOVING))))
    searched = set(session.scalars(select(Match.track_id).where(Match.state != "waiting")))
    writes: dict[int, int] = {}
    lists_of: dict[int, set[int]] = {}
    playlists: list[int] = []
    unfinished = session.execute(
        select(Write.kind, Write.track_id, Write.list_id).where(Write.state.in_(_UNFINISHED))
    )
    for kind, track_id, list_id in unfinished:
        if kind == "playlist":
            if list_id is not None:
                playlists.append(list_id)
        elif track_id is not None:
            writes[track_id] = writes.get(track_id, 0) + 1
            if kind == "entry" and list_id is not None:
                lists_of.setdefault(track_id, set()).add(list_id)
    # Songs only in lists that are no longer selected are not in song_order, so they are left out:
    # the worker goes by song_order and never sends their waiting writes.
    ordered = [t for t in song_order(session) if t in writes and t not in blocked]
    first_in: dict[int, int] = {}
    for track_id in ordered:
        for list_id in lists_of.get(track_id, ()):
            first_in.setdefault(list_id, track_id)
    for list_id in playlists:
        if list_id in first_in:
            writes[first_in[list_id]] += 1
    return [SongCost(t, t not in searched, writes[t]) for t in ordered]
