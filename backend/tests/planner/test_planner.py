from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from segue.db import open_database
from segue.models import Entry, Match, Migration, SourceList, Track, Write
from segue.planner.estimate import Estimate, SongCost, estimate, songs_per_day
from segue.planner.order import song_order
from segue.planner.writes import song_costs, sync_writes
from segue.targets.base import Limits
from segue.targets.youtube import YOUTUBE_LIMITS as YT


def lib(songs: int, entries: int, lists: int) -> list[SongCost]:
    writes = [1] * songs
    for number in range(entries):
        writes[number % songs] += 1
    for number in range(min(lists, songs)):
        writes[number] += 1
    return [SongCost(number, True, count) for number, count in enumerate(writes)]


def sizes(result: Estimate) -> list[int]:
    return [len(board) for board in result.boards]


@pytest.mark.parametrize(
    "library,days",
    [((300, 200, 5), 4), ((1000, 0, 0), 12), ((1000, 600, 10), 12), ((1000, 1500, 15), 13)],
)
def test_estimate_matches_spec(library: tuple[int, int, int], days: int) -> None:
    assert estimate(lib(*library), YT, 100, 196).days == days


@pytest.mark.parametrize(
    "library,boards,limit",
    [
        ((300, 200, 5), [84, 84, 83, 49], "searches"),
        ((1000, 0, 0), [84, 84, 83, 84, 84, 83, 84, 83, 84, 84, 83, 80], "searches"),
        ((1000, 600, 10), [84, 84, 83, 84, 84, 83, 84, 83, 84, 84, 83, 80], "searches"),
        ((1000, 1500, 15), [60, 65, 66, 65, 65, 66, 65, 74, 98, 98, 98, 98, 82], "writes"),
        ((84, 0, 0), [84], "searches"),
        ((85, 0, 0), [84, 1], "searches"),
    ],
)
def test_boards(library: tuple[int, int, int], boards: list[int], limit: str) -> None:
    result = estimate(lib(*library), YT, 100, 196)
    assert sizes(result) == boards
    assert result.limited_by == limit


def test_partly_used_day() -> None:
    result = estimate(lib(250, 0, 0), YT, 40, 196)
    assert sizes(result) == [29, 84, 84, 53]
    assert (result.days, result.limited_by) == (4, "searches")


def test_a_day_with_fewer_searches_left_than_are_refused_finds_nothing() -> None:
    for left in (0, 7, 8):
        assert sizes(estimate(lib(10, 0, 0), YT, left, 196)) == [0, 10]
    assert sizes(estimate(lib(10, 0, 0), YT, 9, 196)) == [1, 9]


def test_boards_hold_track_ids_in_order() -> None:
    songs = [SongCost(10 + n, True, 1) for n in range(100)]
    result = estimate(songs, YT, 100, 196)
    assert result.boards[0][:3] == (10, 11, 12)
    assert result.boards[1][-1] == 109


def test_empty_library() -> None:
    result = estimate([], YT, 100, 196)
    assert result.days == 0
    assert result.boards == ()


def test_songs_with_a_match_need_no_search_and_do_not_count_towards_every_10th() -> None:
    songs = [SongCost(n, n % 2 == 0, 1) for n in range(60)]
    # 30 songs need a search: 30 + 3 second searches = 33 searches, and 8 are refused
    assert sizes(estimate(songs, YT, 41, 196)) == [60]
    assert sizes(estimate(songs, YT, 40, 196)) == [58, 2]


def test_a_day_with_no_searches_left_is_an_empty_board() -> None:
    result = estimate(lib(10, 0, 0), YT, 0, 196)
    assert sizes(result) == [0, 10]


def test_a_song_with_more_writes_than_a_day_is_spread() -> None:
    result = estimate([SongCost(1, False, 400)], YT, 100, 196)
    assert sizes(result) == [0, 0, 1]


def test_negative_allowances_count_as_zero() -> None:
    songs = lib(10, 0, 0)
    assert estimate(songs, YT, -5, 196) == estimate(songs, YT, 0, 196)
    assert estimate(songs, YT, 100, -5) == estimate(songs, YT, 100, 0)
    assert sizes(estimate(songs, YT, 100, -5)) == [0, 10]


def test_the_last_song_may_use_the_last_write_of_the_day() -> None:
    songs = [SongCost(n, False, 1) for n in range(195)] + [SongCost(195, False, 1)]
    result = estimate(songs, YT, 100, 196)
    assert result.days == 1
    assert sizes(result) == [196]
    assert estimate(songs + [SongCost(196, False, 1)], YT, 100, 196).days == 2


def test_a_day_that_allows_nothing_is_refused() -> None:
    songs = lib(3, 0, 0)
    no_writes = Limits(100, 200, 200, 50, 1, "UTC", 5_000)
    for searches in (0, 7, 8):  # as many as are refused every day
        with pytest.raises(ValueError):
            estimate(songs, Limits(searches, 10_000, 200, 50, 1, "UTC", 5_000), 100, 5)
    one_a_day = Limits(9, 10_000, 200, 50, 1, "UTC", 5_000)
    assert sizes(estimate(songs, one_a_day, 9, 5)) == [1, 1, 1]
    with pytest.raises(ValueError):
        estimate(songs, no_writes, 5, 0)


# ---- database ---------------------------------------------------------------------------------


@pytest.fixture
def sessions(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    made = open_database(tmp_path / "plan.db")
    yield made
    made.kw["bind"].dispose()


@pytest.fixture
def session(sessions: sessionmaker[Session]) -> Iterator[Session]:
    with sessions.begin() as opened:
        yield opened


def make_list(
    session: Session,
    name: str,
    tracks: list[int],
    *,
    kind: str = "playlist",
    selected: bool = True,
    movable: str = "yes",
    mode: str = "new",
) -> SourceList:
    row = SourceList(
        kind=kind,
        spotify_id=f"sp-{name}",
        name=name,
        movable=movable,
        selected=selected,
        mode=mode,
        ref_code=name,
    )
    session.add(row)
    session.flush()
    for position, track_id in enumerate(tracks):
        session.add(Entry(list_id=row.id, position=position, track_id=track_id, occurrence=1))
    session.flush()
    return row


@pytest.fixture
def tracks(session: Session) -> list[int]:
    rows = [
        Track(spotify_id=f"t{n}", title=f"Song {n}", artists=["A"], album="B", duration_ms=1000)
        for n in range(1, 9)
    ]
    session.add_all(rows)
    session.flush()
    return [row.id for row in rows]


def choose(session: Session, first: list[int] | None) -> None:
    migration = session.get(Migration, 1)
    assert migration is not None
    migration.first_lists = first
    session.flush()


def test_order_is_likes_oldest_first_then_playlist_only_songs(
    session: Session, tracks: list[int]
) -> None:
    t = tracks
    make_list(session, "mix", [t[5], t[0], t[4]])
    make_list(session, "liked", [t[0], t[1], t[2]], kind="liked")
    make_list(session, "other", [t[6], t[1], t[5]])
    assert song_order(session) == [t[0], t[1], t[2], t[5], t[4], t[6]]


def test_chosen_playlists_go_first(session: Session, tracks: list[int]) -> None:
    t = tracks
    liked = make_list(session, "liked", [t[0], t[1]], kind="liked")
    first = make_list(session, "first", [t[5], t[1]])
    second = make_list(session, "second", [t[4], t[5]])
    choose(session, [second.id, first.id])
    assert song_order(session) == [t[4], t[5], t[1], t[0]]
    choose(session, [liked.id, 9999, second.id, second.id])
    assert song_order(session) == [t[0], t[1], t[4], t[5]]
    choose(session, [])
    assert song_order(session) == [t[0], t[1], t[5], t[4]]


def test_unselected_and_unmovable_lists_are_ignored(session: Session, tracks: list[int]) -> None:
    t = tracks
    make_list(session, "liked", [t[0]], kind="liked")
    off = make_list(session, "off", [t[1]], selected=False)
    spotify = make_list(session, "spotify", [t[2]], movable="made_by_spotify")
    make_list(session, "other", [t[3]], movable="made_by_other")
    choose(session, [off.id, spotify.id])
    assert song_order(session) == [t[0]]


def test_order_without_lists_is_empty(session: Session) -> None:
    assert song_order(session) == []


def keys(session: Session) -> set[str]:
    return set(session.scalars(select(Write.key)))


def test_sync_writes_is_repeatable(session: Session, tracks: list[int]) -> None:
    t = tracks
    liked = make_list(session, "liked", [t[0], t[1]], kind="liked")
    mix = make_list(session, "mix", [t[1], t[2], t[1]])
    entries = list(session.scalars(select(Entry).where(Entry.list_id == mix.id)))
    assert sync_writes(session) == 6
    assert keys(session) == {
        f"like:{t[0]}",
        f"like:{t[1]}",
        f"playlist:{mix.id}",
        *(f"entry:{e.id}" for e in entries),
    }
    assert sync_writes(session) == 0
    like = session.scalars(select(Write).where(Write.key == f"like:{t[0]}")).one()
    assert (like.kind, like.track_id, like.list_id, like.entry_id) == ("like", t[0], liked.id, None)
    entry = session.scalars(select(Write).where(Write.key == f"entry:{entries[0].id}")).one()
    assert (entry.kind, entry.track_id, entry.list_id, entry.entry_id) == (
        "entry",
        entries[0].track_id,
        mix.id,
        entries[0].id,
    )
    playlist = session.scalars(select(Write).where(Write.key == f"playlist:{mix.id}")).one()
    assert (playlist.track_id, playlist.list_id, playlist.entry_id) == (None, mix.id, None)


def test_append_list_has_no_playlist_write(session: Session, tracks: list[int]) -> None:
    make_list(session, "added", [tracks[0]], mode="append")
    make_list(session, "empty", [])
    assert sync_writes(session) == 1
    assert not any(key.startswith("playlist:") for key in keys(session))


def entry_ids(session: Session, source: SourceList) -> list[int]:
    return list(
        session.scalars(select(Entry.id).where(Entry.list_id == source.id).order_by(Entry.position))
    )


def set_state(session: Session, key: str, state: str) -> None:
    session.scalars(select(Write).where(Write.key == key)).one().state = state  # type: ignore[assignment]
    session.flush()


def test_sync_drops_unneeded_waiting_writes_only(session: Session, tracks: list[int]) -> None:
    t = tracks
    keep = make_list(session, "keep", [t[0], t[1]])
    gone = make_list(session, "gone", [t[2], t[3], t[4], t[5], t[6]])
    sent = make_list(session, "sent", [t[0]])
    done = make_list(session, "done", [t[1]])
    waits = make_list(session, "waits", [t[2]])
    assert sync_writes(session) == 3 + 6 + 2 + 2 + 2
    keep_e = entry_ids(session, keep)
    gone_e = entry_ids(session, gone)
    sent_e, done_e, waits_e = (entry_ids(session, x) for x in (sent, done, waits))
    # gone: one row in each state, the 5th entry stays waiting
    for entry, state in zip(gone_e, ["sending", "done", "failed", "already_there"], strict=False):
        set_state(session, f"entry:{entry}", state)
    set_state(session, f"playlist:{sent.id}", "sending")
    set_state(session, f"playlist:{done.id}", "done")
    gone.selected = False
    for source in (sent, done, waits):
        source.mode = "append"
    session.flush()

    assert sync_writes(session) == 0

    assert keys(session) == {
        f"playlist:{keep.id}",
        f"entry:{keep_e[0]}",
        f"entry:{keep_e[1]}",
        # the unselected list: only the rows that are not waiting stay
        f"entry:{gone_e[0]}",
        f"entry:{gone_e[1]}",
        f"entry:{gone_e[2]}",
        f"entry:{gone_e[3]}",
        # lists changed to append: entries stay, the playlist row stays unless it is waiting
        f"entry:{sent_e[0]}",
        f"entry:{done_e[0]}",
        f"entry:{waits_e[0]}",
        f"playlist:{sent.id}",
        f"playlist:{done.id}",
    }
    states = {w.key: w.state for w in session.scalars(select(Write))}
    assert states[f"entry:{gone_e[0]}"] == "sending"
    assert states[f"entry:{gone_e[3]}"] == "already_there"
    assert states[f"playlist:{done.id}"] == "done"


def test_costs_leave_out_songs_only_in_an_unselected_list(
    session: Session, tracks: list[int]
) -> None:
    t = tracks
    make_list(session, "liked", [t[0]], kind="liked")
    off = make_list(session, "off", [t[1]])
    sync_writes(session)
    off.selected = False
    session.flush()
    # its waiting rows still exist, but the worker goes by song_order and never sends them
    assert session.scalars(select(Write).where(Write.list_id == off.id)).first() is not None
    assert [c.track_id for c in song_costs(session)] == [t[0]]


def test_a_liked_song_in_a_new_playlist_costs_three(session: Session, tracks: list[int]) -> None:
    t = tracks
    make_list(session, "liked", [t[0]], kind="liked")
    make_list(session, "mix", [t[0], t[1]])
    sync_writes(session)
    assert [(c.track_id, c.writes) for c in song_costs(session)] == [(t[0], 3), (t[1], 1)]


def test_a_song_twice_in_one_playlist_costs_each_entry(session: Session, tracks: list[int]) -> None:
    t = tracks
    make_list(session, "mix", [t[0], t[1], t[0]])
    sync_writes(session)
    assert [(c.track_id, c.writes) for c in song_costs(session)] == [(t[0], 3), (t[1], 1)]


def count_statements(sessions: sessionmaker[Session], work: Callable[[Session], object]) -> int:
    engine = sessions.kw["bind"]
    seen: list[str] = []

    def record(*args: object) -> None:
        seen.append("statement")

    event.listen(engine, "before_cursor_execute", record)
    try:
        with sessions.begin() as opened:
            work(opened)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(seen)


def fill(sessions: sessionmaker[Session], songs: int) -> None:
    with sessions.begin() as session:
        rows = [
            Track(spotify_id=f"x{n}", title=f"S{n}", artists=["A"], album="B", duration_ms=1)
            for n in range(songs)
        ]
        session.add_all(rows)
        session.flush()
        ids = [row.id for row in rows]
        make_list(session, "liked", ids, kind="liked")
        make_list(session, "mix", ids[: songs // 2])
        make_list(session, "more", ids[songs // 2 :])
        sync_writes(session)
        session.add_all(Match(track_id=i, state="matched") for i in ids[::3])


@pytest.mark.parametrize("which", ["order", "sync", "costs"])
def test_statement_count_does_not_grow_with_the_library(tmp_path: Path, which: str) -> None:
    def work(session: Session) -> object:
        if which == "order":
            return song_order(session)
        if which == "sync":
            return sync_writes(session)
        return song_costs(session)

    counts = []
    for songs in (6, 1200):
        made = open_database(tmp_path / f"{which}-{songs}.db")
        try:
            fill(made, songs)
            counts.append(count_statements(made, work))
        finally:
            made.kw["bind"].dispose()
    assert counts[0] == counts[1]


def test_costs_follow_the_order_and_skip_what_is_done(session: Session, tracks: list[int]) -> None:
    t = tracks
    make_list(session, "liked", [t[0], t[1], t[2], t[3]], kind="liked")
    make_list(session, "mix", [t[1], t[4]])
    sync_writes(session)
    session.add(Match(track_id=t[0], state="matched", searches_done=1, video_id="v"))
    session.add(Match(track_id=t[2], state="review"))
    session.add(Match(track_id=t[3], state="waiting", searches_done=1))
    session.flush()
    like_done = session.scalars(select(Write).where(Write.key == f"like:{t[0]}")).one()
    like_done.state = "done"
    session.flush()
    costs = song_costs(session)
    # t0 has no unfinished write, t2 is under review; t1 gets the playlist creation
    assert [(c.track_id, c.needs_search, c.writes) for c in costs] == [
        (t[1], True, 3),
        (t[3], True, 1),
        (t[4], True, 1),
    ]


def test_failed_writes_do_not_count_and_sending_writes_do(
    session: Session, tracks: list[int]
) -> None:
    t = tracks
    make_list(session, "liked", [t[0], t[1]], kind="liked")
    sync_writes(session)
    for key, state in ((f"like:{t[0]}", "failed"), (f"like:{t[1]}", "sending")):
        session.scalars(select(Write).where(Write.key == key)).one().state = state  # type: ignore[assignment]
    session.flush()
    assert [(c.track_id, c.writes) for c in song_costs(session)] == [(t[1], 1)]


def test_playlist_creation_goes_to_first_song_with_an_unfinished_entry(
    session: Session, tracks: list[int]
) -> None:
    t = tracks
    make_list(session, "mix", [t[0], t[1], t[2]])
    sync_writes(session)
    session.add(Match(track_id=t[0], state="skipped"))
    session.flush()
    costs = song_costs(session)
    assert [(c.track_id, c.writes) for c in costs] == [(t[1], 2), (t[2], 1)]


def test_songs_per_day_agrees_with_the_boards() -> None:
    likes = [SongCost(number, needs_search=True, writes=1) for number in range(1_000)]
    boards = estimate(likes, YT, YT.searches_per_day, YT.writes_per_day).boards
    sizes = [len(board) for board in boards[:-1]]  # the last day has what is left
    assert songs_per_day(YT) == 84 == sizes[0]
    assert set(sizes) == {83, 84}  # it depends on which songs need a second search
    fewer = replace(YT, searches_per_day=50)
    assert songs_per_day(fewer) == len(estimate(likes, fewer, 50, 196).boards[0])
