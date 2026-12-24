"""What the user wants to move: saving it, and saying what it means."""

from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from segue.api.shapes import Plan, PlanRequest
from segue.errors import Unusable
from segue.models import ListMode, SourceList, Write
from segue.move.again import start_list_over
from segue.move.existing import with_same_name
from segue.move.forecast import Forecaster
from segue.move.state import allow_choice, locked_move
from segue.planner.writes import song_costs, sync_writes
from segue.targets.base import TargetPlaylist
from segue.worker.status import UNFINISHED


def save_choice(
    sessions: sessionmaker[Session],
    request: PlanRequest,
    playlists: Sequence[TargetPlaylist],
    forecaster: Forecaster,
) -> Plan:
    """Save everything or, if something cannot be used, nothing.

    `playlists`: what the user has on YouTube, if a list is to be added to an existing one.
    """
    with sessions.begin() as session:
        move = locked_move(session)
        allow_choice(move)
        lists = {row.id: row for row in session.scalars(select(SourceList))}
        modes = _wanted(request, lists)
        existing = with_same_name(session, playlists)
        elsewhere: list[int] = []
        for row in lists.values():
            row.selected = row.id in modes
            if row.selected and _set_target(row, modes[row.id], existing.get(row.id, [])):
                elsewhere.append(row.id)
        move.first_lists = request.first
        move.country = request.country
        session.flush()
        for list_id in elsewhere:  # songs of an earlier test are in the old playlist
            start_list_over(session, list_id)
        sync_writes(session)
        return _plan(session, forecaster)


def _wanted(request: PlanRequest, lists: Mapping[int, SourceList]) -> dict[int, ListMode]:
    modes = {one.id: one.mode for one in request.lists}
    if len(modes) != len(request.lists):
        raise Unusable("One of the lists was chosen twice.")
    if not modes.keys() <= lists.keys():
        raise Unusable("One of the lists isn't in your library any more. Reload the page.")
    if any(lists[list_id].movable != "yes" for list_id in modes):
        raise Unusable("A playlist made by Spotify or by someone else can't be moved.")
    if not set(request.first) <= modes.keys():
        raise Unusable("Only lists that are moved can go first.")
    return modes


def _set_target(row: SourceList, mode: ListMode, existing: Sequence[TargetPlaylist]) -> bool:
    """Returns whether the songs of this list go to another playlist than so far."""
    if mode == "new":
        target = row.target_id if row.mode == "new" else None  # one that the move made stays
    elif not existing:
        raise Unusable(
            f"“{row.name}” can't be added to an existing playlist: YouTube Music has none with "
            "that name, or another list with the same name uses it."
        )
    else:
        ids = [playlist.id for playlist in existing]
        target = row.target_id if row.target_id in ids else ids[0]
    is_other = (mode, target) != (row.mode, row.target_id)
    row.mode, row.target_id = mode, target
    return is_other


def _plan(session: Session, forecaster: Forecaster) -> Plan:
    costs = song_costs(session)
    moving = {song.track_id for song in costs}
    likes = 0
    with_songs: set[int] = set()  # the playlists that get songs
    to_make: set[int] = set()
    unfinished = select(Write.kind, Write.track_id, Write.list_id).where(
        Write.state.in_(UNFINISHED)
    )
    for kind, track_id, list_id in session.execute(unfinished):
        if kind == "playlist" and list_id is not None:
            to_make.add(list_id)
        elif track_id in moving and kind == "like":
            likes += 1
        elif track_id in moving and list_id is not None:
            with_songs.add(list_id)
    selected = set(session.scalars(select(SourceList.id).where(SourceList.selected)))
    with_songs &= selected
    forecast = forecaster.forecast(costs)
    return Plan(
        days=forecast.days,
        finishes_at=forecast.finishes_at,
        limited_by=forecast.limited_by,
        songs=len(costs),
        likes=likes,
        new_playlists=len(with_songs & to_make),
        existing_playlists=len(with_songs - to_make),
    )
