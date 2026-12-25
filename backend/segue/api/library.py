import json
from collections.abc import Sequence
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from segue.api.deps import ExistingDep, ReadingDep, SessionsDep, refusals
from segue.api.shapes import LibraryInfo, LibraryList, ReadingStarted
from segue.errors import NotPossible, ServiceError
from segue.library import added_later_key, export_csv, export_json, library_is_read
from segue.models import ByHandItem, Entry, Migration, SourceList
from segue.move.existing import with_same_name
from segue.move.state import refuse_after_clean_up
from segue.targets.base import TargetPlaylist

router = APIRouter(prefix="/api/library")


@router.post("/read", status_code=202, responses=refusals(409))
async def read(reading: ReadingDep, sessions: SessionsDep) -> ReadingStarted:
    refuse_after_clean_up(sessions)
    if not reading.running:
        if not reading.can_start():
            raise NotPossible("The library cannot be read again while a move is under way.")
        reading.start()
    return ReadingStarted()


@router.get("")
async def library(reading: ReadingDep, sessions: SessionsDep, existing: ExistingDep) -> LibraryInfo:
    with sessions() as session:
        is_finished = session.get_one(Migration, 1).state == "finished"
    try:
        # Only a choice needs it, and after the end there is none. Nobody has to wait for it then.
        playlists = None if is_finished else await existing.read()
    except ServiceError:  # YouTube could not be asked; the lists are shown without its answer
        playlists = None
    with sessions() as session:
        move = session.get_one(Migration, 1)
        is_read = library_is_read(session)
        lists = _lists(session, playlists) if is_read else []
    first = move.first_lists if is_read else None
    return LibraryInfo(
        lists=lists,
        first=first or [],
        country=move.country,
        chosen=first is not None,
        reading=reading.message,
        problem=reading.problem,
    )


def _lists(session: Session, playlists: Sequence[TargetPlaylist] | None) -> list[LibraryList]:
    songs = {
        list_id: total
        for list_id, total in session.execute(
            select(Entry.list_id, func.count()).group_by(Entry.list_id)
        )
    }
    same_name = with_same_name(session, playlists or [])
    by_hand = set(session.scalars(select(ByHandItem.key)))
    return [
        LibraryList(
            id=row.id,
            kind=row.kind,
            name=row.name,
            songs=songs.get(row.id, 0),
            movable=row.movable,
            selected=row.selected,
            mode=row.mode,
            same_name=None if playlists is None else bool(same_name.get(row.id)),
            added_later=added_later_key(row.spotify_id) in by_hand,
        )
        for row in session.scalars(
            select(SourceList).where(SourceList.in_library).order_by(SourceList.id)
        )
    ]


@router.get("/export", response_class=Response, responses=refusals(422))
def export(sessions: SessionsDep, format: Literal["json", "csv"]) -> Response:
    if format == "json":
        body = json.dumps(export_json(sessions), ensure_ascii=False, indent=2)
        media = "application/json"
    else:
        body = export_csv(sessions)
        media = "text/csv"
    return Response(
        body.encode("utf-8"),
        media_type=f"{media}; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="segue-library.{format}"'},
    )
