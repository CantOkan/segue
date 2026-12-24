"""Saving what was read from Spotify, and exporting the saved copy."""

import csv
import io
from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session, sessionmaker

from segue.models import ByHandItem, Connection, Entry, Migration, SourceList, Track
from segue.ref_code import new_ref_code
from segue.sources.base import ByHand, Library, ReadList, SourceSong

_CHUNK = 500
_SEARCH = "https://music.youtube.com/search?q="
_CSV_HEADER = ["list", "position", "title", "artists", "album", "spotify_id", "added_at"]
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def library_is_read(session: Session) -> bool:
    """Whether the saved library is the one of the Spotify account that the user signed in to."""
    account = session.scalars(select(Migration.library_account)).one()
    connection = session.get(Connection, "spotify")
    return account is not None and (connection is None or connection.account_id == account)


def save_library(
    sessions: sessionmaker[Session], library: Library, *, account: str | None = None
) -> int:
    """Save everything from one read, or nothing. Returns the number of new entries.

    Reading again adds only what is new: songs go at the end of their list, nothing is removed,
    and what the user chose (selected, mode, done marks, handled dates) is kept. Only the library
    of another Spotify account replaces what was there. Once the move has begun there can be no
    other, so `account` is not needed then.
    """
    with sessions.begin() as session:
        if account is not None:
            _make_room(session, account)
        tracks = _save_tracks(session, library)
        existing_refs = set(session.scalars(select(SourceList.ref_code)))
        added = 0
        for read_list in library.lists:
            row = _save_list(session, read_list, existing_refs)
            added += _save_entries(session, row, read_list, tracks)
        for item in library.by_hand:
            _save_by_hand(session, item)
        return added


def _chunks(values: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(values), _CHUNK):
        yield values[start : start + _CHUNK]


def _make_room(session: Session, account: str) -> None:
    move = session.get_one(Migration, 1)
    if move.library_account not in (None, account):
        # And with these, all that was planned, found or sent for them.
        for table in (SourceList, Track, ByHandItem):
            session.execute(delete(table))
        move.first_lists = move.test_goal = None
    move.library_account = account


def _save_tracks(session: Session, library: Library) -> dict[str, int]:
    """Track IDs by Spotify ID. A song in several lists is one track."""
    wanted: dict[str, SourceSong] = {}
    for read_list in library.lists:
        for song in read_list.songs:
            wanted.setdefault(song.spotify_id, song)
    ids: dict[str, int] = {}
    for chunk in _chunks(list(wanted)):
        for track in session.scalars(select(Track).where(Track.spotify_id.in_(chunk))):
            song = wanted[track.spotify_id]
            track.title, track.artists = song.title, list(song.artists)
            track.album, track.duration_ms = song.album, song.duration_ms
            ids[track.spotify_id] = track.id
    new = [
        {
            "spotify_id": song.spotify_id,
            "title": song.title,
            "artists": list(song.artists),
            "album": song.album,
            "duration_ms": song.duration_ms,
        }
        for spotify_id, song in wanted.items()
        if spotify_id not in ids
    ]
    if new:
        session.execute(insert(Track), new)
        for chunk in _chunks([str(row["spotify_id"]) for row in new]):
            for track_id, spotify_id in session.execute(
                select(Track.id, Track.spotify_id).where(Track.spotify_id.in_(chunk))
            ):
                ids[spotify_id] = track_id
    return ids


def _save_list(session: Session, read_list: ReadList, taken_refs: set[str]) -> SourceList:
    row = session.scalars(
        select(SourceList).where(SourceList.spotify_id == read_list.spotify_id)
    ).one_or_none()
    if row is None:
        row = SourceList(
            kind=read_list.kind,
            spotify_id=read_list.spotify_id,
            name=read_list.name,
            description=read_list.description,
            movable=read_list.movable,
            selected=read_list.movable == "yes",
            mode="new",
            ref_code=new_ref_code(taken_refs),
        )
        session.add(row)
    else:
        row.name, row.description = read_list.name, read_list.description
    session.flush()
    return row


def _save_entries(
    session: Session, row: SourceList, read_list: ReadList, tracks: dict[str, int]
) -> int:
    have = set(
        session.execute(
            select(Entry.track_id, Entry.occurrence).where(Entry.list_id == row.id)
        ).all()
    )
    last = session.scalars(
        select(Entry.position).where(Entry.list_id == row.id).order_by(Entry.position.desc())
    ).first()
    position = 0 if last is None else last + 1
    copies: dict[int, int] = {}
    new: list[dict[str, Any]] = []
    for song in read_list.songs:
        track_id = tracks[song.spotify_id]
        copies[track_id] = copies.get(track_id, 0) + 1
        if (track_id, copies[track_id]) in have:
            continue
        new.append(
            {
                "list_id": row.id,
                "position": position,
                "track_id": track_id,
                "occurrence": copies[track_id],
                "added_at": song.added_at,
            }
        )
        position += 1
    if new:
        session.execute(insert(Entry), new)
    return len(new)


def _search_link(item: ByHand) -> str | None:
    if item.kind == "album":
        words = f"{item.name} {item.detail}".strip()
    elif item.kind in ("artist", "podcast"):
        words = item.name
    else:
        return None
    return _SEARCH + quote(words, safe="")


def _save_by_hand(session: Session, item: ByHand) -> None:
    row = session.scalars(select(ByHandItem).where(ByHandItem.key == item.key)).one_or_none()
    if row is None:
        row = ByHandItem(key=item.key, done=False)
        session.add(row)
    row.kind, row.name, row.detail = item.kind, item.name, item.detail  # type: ignore[assignment]
    row.url = _search_link(item)


# ---- export ----------------------------------------------------------------------------------


def _rows(session: Session) -> Iterator[tuple[SourceList, Entry, Track]]:
    query = (
        select(SourceList, Entry, Track)
        .join(Entry, Entry.list_id == SourceList.id)
        .join(Track, Track.id == Entry.track_id)
        .order_by(SourceList.id, Entry.position)
    )
    for found in session.execute(query):
        yield found[0], found[1], found[2]


def export_json(sessions: sessionmaker[Session]) -> dict[str, Any]:
    """Everything needed to rebuild the library: lists with their songs in order, by-hand items."""
    with sessions() as session:
        sources = list(session.scalars(select(SourceList).order_by(SourceList.id)))
        by_id: dict[int, dict[str, Any]] = {
            row.id: {
                "kind": row.kind,
                "spotify_id": row.spotify_id,
                "name": row.name,
                "description": row.description,
                "movable": row.movable,
                "selected": row.selected,
                "mode": row.mode,
                "songs": [],
            }
            for row in sources
        }
        for source, entry, track in _rows(session):
            by_id[source.id]["songs"].append(
                {
                    "position": entry.position,
                    "occurrence": entry.occurrence,
                    "spotify_id": track.spotify_id,
                    "title": track.title,
                    "artists": list(track.artists),
                    "album": track.album,
                    "duration_ms": track.duration_ms,
                    "added_at": entry.added_at.isoformat() if entry.added_at else None,
                }
            )
        by_hand = [
            {
                "key": item.key,
                "kind": item.kind,
                "name": item.name,
                "detail": item.detail,
                "url": item.url,
                "done": item.done,
            }
            for item in session.scalars(select(ByHandItem).order_by(ByHandItem.id))
        ]
    return {"lists": list(by_id.values()), "by_hand": by_hand}


def _safe(value: str) -> str:
    """A spreadsheet runs a cell that starts like a formula: a leading quote stops that."""
    return "'" + value if value.startswith(_FORMULA_STARTS) else value


def export_csv(sessions: sessionmaker[Session]) -> str:
    """One row per entry. Starts with a byte order mark so Excel reads it as UTF-8."""
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(_CSV_HEADER)
    with sessions() as session:
        for source, entry, track in _rows(session):
            writer.writerow(
                [
                    _safe(source.name),
                    entry.position + 1,  # stored positions start at 0; people count from 1
                    _safe(track.title),
                    _safe("; ".join(track.artists)),
                    _safe(track.album),
                    _safe(track.spotify_id),
                    entry.added_at.isoformat() if entry.added_at else "",
                ]
            )
    return "\ufeff" + out.getvalue()
