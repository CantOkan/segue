import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select

from segue.api.deps import ReadingDep, SessionsDep
from segue.library import export_csv, export_json
from segue.models import Entry, SourceList

router = APIRouter(prefix="/api/library")


@router.post("/read", status_code=202)
async def read(reading: ReadingDep) -> JSONResponse:
    if reading.running:
        return JSONResponse({"reading": True}, status_code=202)
    if not reading.can_start():
        raise HTTPException(409, "The library cannot be read again while a move is under way.")
    reading.start()
    return JSONResponse({"reading": True}, status_code=202)


@router.get("")
def library(reading: ReadingDep, sessions: SessionsDep) -> dict[str, object]:
    with sessions() as session:
        counts = {
            list_id: total
            for list_id, total in session.execute(
                select(Entry.list_id, func.count()).group_by(Entry.list_id)
            )
        }
        lists = [
            {
                "id": row.id,
                "kind": row.kind,
                "name": row.name,
                "songs": counts.get(row.id, 0),
                "movable": row.movable,
                "selected": row.selected,
                "mode": row.mode,
            }
            for row in session.scalars(select(SourceList).order_by(SourceList.id))
        ]
    return {"lists": lists, "reading": reading.message, "problem": reading.problem}


@router.get("/export")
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
