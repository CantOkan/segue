"""The shelf: one board for each day, with the songs of that day."""

from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from segue.allowance.ledger import Allowance
from segue.api.shapes import Board, BoardKind, NextDay, Shelf, ShelfSong
from segue.db import snapshot
from segue.models import Migration, Track
from segue.move.forecast import Forecast, Forecaster
from segue.move.needs_you import seconds, tracks_by_id
from segue.move.state import locked_move
from segue.planner.order import song_order
from segue.planner.writes import song_costs, sync_writes
from segue.worker.status import Failure, SongStatus, failures_of_songs, song_statuses


def read_shelf(
    sessions: sessionmaker[Session], allowance: Allowance, forecaster: Forecaster
) -> Shelf:
    plan_what_was_read(sessions)
    with snapshot(sessions) as session:
        move = session.get_one(Migration, 1)
        if move.cleaned_up_at is not None:
            return _after_clean_up(move, forecaster)
        return _shelf(session, allowance, forecaster)


def plan_what_was_read(sessions: sessionmaker[Session]) -> None:
    """While the user chooses, a read can have added songs. Without planned writes they would
    count as moved. Later nothing is added without them."""
    with sessions() as session:
        is_choosing = session.get_one(Migration, 1).state == "choosing"
    if is_choosing:
        with sessions.begin() as session:
            if locked_move(session).state == "choosing":
                sync_writes(session)


def _after_clean_up(move: Migration, forecaster: Forecaster) -> Shelf:
    """What was sent is deleted, so only the numbers of the report are left."""
    report = move.report or {}
    nothing = forecaster.forecast([])
    return Shelf(
        moved=report.get("songs_moved", 0),
        total=report.get("songs_total", 0),
        next=None,
        finishes_at=nothing.finishes_at,
        limited_by=nothing.limited_by,
        boards=[],
    )


def _shelf(session: Session, allowance: Allowance, forecaster: Forecaster) -> Shelf:
    order = song_order(session)
    statuses = song_statuses(session, order)
    failures = failures_of_songs(session)
    tracks = tracks_by_id(session, order)
    forecast = forecaster.forecast(song_costs(session))
    today = allowance.day_start(forecast.today)

    def song(track_id: int) -> ShelfSong:
        track, status = tracks[track_id], statuses[track_id]
        return ShelfSong(
            id=track_id,
            title=track.title,
            artist=", ".join(track.artists),
            duration_s=seconds(track),
            status=status,
            reason=_reason(status, failures.get(track_id, [])),
        )

    return Shelf(
        moved=sum(1 for status in statuses.values() if status == "moved"),
        total=len(order),
        next=_next_day(forecast),
        finishes_at=forecast.finishes_at,
        limited_by=forecast.limited_by,
        boards=[
            Board(
                starts_at=starts_at,
                kind=_kind(starts_at, today),
                songs=[song(track_id) for track_id in track_ids],
            )
            for starts_at, track_ids in sorted(_days(tracks, order, forecast, allowance).items())
        ],
    )


def _next_day(forecast: Forecast) -> NextDay | None:
    """Not the first planned board: a song that was handled before stays on its old one."""
    for starts_at, songs in forecast.boards[1:]:
        if songs:
            return NextDay(starts_at=starts_at, songs=len(songs))
    return None


def _days(
    tracks: Mapping[int, Track], order: Sequence[int], forecast: Forecast, allowance: Allowance
) -> dict[datetime, list[int]]:
    """The songs of each day, by the start of the day. Every song is on exactly one."""
    planned = {
        track_id: starts_at
        for starts_at, board in forecast.boards
        for track_id in board
        if tracks[track_id].handled_on is None  # otherwise it stays on the day it was handled
    }
    days: dict[datetime, list[int]] = {}
    for track_id in order:
        if track_id not in planned:
            # No day was noted: it was finished just now, or just before the app stopped.
            # A day after today: the clock was wrong.
            day = min(tracks[track_id].handled_on or forecast.today, forecast.today)
            days.setdefault(allowance.day_start(day), []).append(track_id)
    for track_id, starts_at in planned.items():  # today's come after those handled today
        days.setdefault(starts_at, []).append(track_id)
    return days


def _kind(starts_at: datetime, today: datetime) -> BoardKind:
    if starts_at == today:
        return "today"
    return "past" if starts_at < today else "planned"


def _reason(status: SongStatus, failures: Sequence[Failure]) -> str | None:
    if status != "failed":
        return None
    return " ".join(dict.fromkeys(failure.text for failure in failures)) or None
