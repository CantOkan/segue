"""The 5-song test, song by song and list by list. A song goes to every chosen list it is in, so
"5 songs" can also mean a playlist or two. The user has to know that before saying yes."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from segue.api.shapes import SongTest, TestPlace
from segue.db import snapshot
from segue.models import Migration, SourceList, Write, WriteState
from segue.move.shelf import plan_what_was_read
from segue.move.version import version_of
from segue.planner.estimate import SongCost
from segue.planner.order import CHOSEN, song_order
from segue.planner.writes import song_costs
from segue.worker.runner import TEST_SONGS, TEST_SONGS_LOOKED_AT
from segue.worker.status import UNFINISHED, begun_songs

_THERE: tuple[WriteState, ...] = ("done", "already_there")


def read_song_test(sessions: sessionmaker[Session]) -> SongTest:
    """What the test adds next or, while the user is asked about it, what it has added."""
    plan_what_was_read(sessions)
    with snapshot(sessions) as session:
        move = session.get_one(Migration, 1)
        costs = song_costs(session)
        if move.state == "test_check":
            begun = begun_songs(session)
            songs = [track_id for track_id in song_order(session) if track_id in begun]
            places = _places(session, songs, _THERE)
            there = {track_id for place in places for track_id in place.songs}
            songs = [track_id for track_id in songs if track_id in there]
        else:
            songs = _next_songs(session, costs, move.test_goal)
            places = _places(session, songs, UNFINISHED)
        version = version_of(session, costs)
    return SongTest(songs=songs, places=places, version=version)


def _next_songs(session: Session, costs: Sequence[SongCost], goal: int | None) -> list[int]:
    """The songs that the worker takes if YouTube has all of them. `goal`: see `Migration`."""
    begun = begun_songs(session)
    new = TEST_SONGS if goal is None else goal - len(begun)
    songs: list[int] = []
    for song in costs:
        if song.track_id in begun:  # it is finished in any case
            songs.append(song.track_id)
        elif new > 0:
            songs.append(song.track_id)
            new -= 1
    return songs[:TEST_SONGS_LOOKED_AT]


def _places(
    session: Session, songs: Sequence[int], states: Sequence[WriteState]
) -> list[TestPlace]:
    """Where these songs go to, by writes in these states: the likes first, then playlists."""
    rows = session.execute(
        select(SourceList, Write.track_id)
        .join(Write, Write.list_id == SourceList.id)
        .where(CHOSEN, Write.kind != "playlist", Write.state.in_(states), Write.track_id.in_(songs))
        .order_by(SourceList.kind != "liked", SourceList.id)
    )
    found: dict[int, tuple[SourceList, set[int | None]]] = {}
    for source, track_id in rows:
        found.setdefault(source.id, (source, set()))[1].add(track_id)
    return [
        TestPlace(
            kind=source.kind,
            name=source.name,
            playlist_id=source.target_id,
            songs=[track_id for track_id in songs if track_id in there],
        )
        for source, there in found.values()
    ]
