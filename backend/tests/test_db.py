import stat
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, StatementError

from segue.db import open_database
from segue.models import (
    AllowanceDay,
    Base,
    Candidate,
    Entry,
    Match,
    Migration,
    SourceList,
    Track,
    Write,
)


def engine_of(factory) -> Engine:  # type: ignore[no-untyped-def]
    engine = factory.kw["bind"]
    assert isinstance(engine, Engine)
    return engine


def a_track(spotify_id: str = "t1") -> Track:
    return Track(spotify_id=spotify_id, title="Song", artists=["A"], album="Al", duration_ms=1000)


def a_list(spotify_id: str = "l1") -> SourceList:
    return SourceList(
        kind="playlist",
        spotify_id=spotify_id,
        name="P",
        description="",
        movable="yes",
        selected=False,
        mode="new",
        ref_code="ab12",
    )


def test_migrations_match_models(tmp_path: Path) -> None:
    factory = open_database(tmp_path / "segue.db")
    with engine_of(factory).connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_data_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "segue.db"
    factory = open_database(path)
    with factory.begin() as session:
        session.add(a_track())
    engine_of(factory).dispose()
    again = open_database(path)
    with again() as session:
        assert session.query(Track).one().spotify_id == "t1"
        assert session.query(Migration).count() == 1


def test_migration_row_is_created_once(tmp_path: Path) -> None:
    path = tmp_path / "segue.db"
    open_database(path)
    factory = open_database(path)
    with factory() as session:
        row = session.query(Migration).one()
        assert (row.id, row.state, row.test_passed) == (1, "choosing", False)


def test_folder_is_created_private_and_file_is_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "new" / "segue.db"
    open_database(path)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_wal_foreign_keys_and_busy_timeout(tmp_path: Path) -> None:
    factory = open_database(tmp_path / "segue.db")
    with factory() as session:
        assert session.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert session.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert session.execute(text("PRAGMA busy_timeout")).scalar() == 5000


def test_naive_datetime_is_refused_and_utc_comes_back(tmp_path: Path) -> None:
    factory = open_database(tmp_path / "segue.db")
    with pytest.raises(StatementError), factory.begin() as session:
        session.add(
            Match(track_id=1, state="waiting", searches_done=0, checked_at=datetime(2026, 1, 1))
        )
        session.flush()
    plus_two = timezone(timedelta(hours=2))
    with factory.begin() as session:
        track = a_track()
        session.add(track)
        session.flush()
        session.add(
            Match(
                track_id=track.id,
                state="waiting",
                searches_done=0,
                checked_at=datetime(2026, 1, 1, 12, tzinfo=plus_two),
            )
        )
    with factory() as session:
        got = session.query(Match).one().checked_at
        assert got == datetime(2026, 1, 1, 10, tzinfo=UTC)
        assert got is not None and got.utcoffset() == timedelta(0)


def test_dates_are_plain_dates(tmp_path: Path) -> None:
    factory = open_database(tmp_path / "segue.db")
    with factory.begin() as session:
        session.add(
            AllowanceDay(
                day=date(2026, 1, 2),
                searches=1,
                write_units=2,
                read_units=3,
                searches_spent=0,
                units_spent=0,
            )
        )
    with factory() as session:
        assert session.query(AllowanceDay).one().day == date(2026, 1, 2)


def test_bad_state_is_refused_by_the_database(tmp_path: Path) -> None:
    factory = open_database(tmp_path / "segue.db")
    with factory.begin() as session:
        session.add(a_track())
    with pytest.raises(IntegrityError), factory.begin() as session:
        session.execute(text("UPDATE migrations SET state = 'chosing' WHERE id = 1"))
    with pytest.raises(IntegrityError), factory.begin() as session:
        session.execute(
            text("INSERT INTO matches (track_id, state, searches_done) VALUES (1, 'bogus', 0)")
        )
    with pytest.raises(IntegrityError), factory.begin() as session:
        session.execute(
            text("INSERT INTO matches (track_id, state, searches_done) VALUES (1, 'waiting', 3)")
        )


def test_children_go_with_their_parents(tmp_path: Path) -> None:
    factory = open_database(tmp_path / "segue.db")
    with factory.begin() as session:
        track, source = a_track(), a_list()
        session.add_all([track, source])
        session.flush()
        entry = Entry(
            list_id=source.id,
            position=0,
            track_id=track.id,
            occurrence=1,
            added_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        session.add_all(
            [
                entry,
                Match(track_id=track.id, state="waiting", searches_done=0),
                Candidate(
                    track_id=track.id,
                    rank=0,
                    video_id="v",
                    title="t",
                    channel="c",
                    duration_s=1,
                    score=0.5,
                    fetched_at=datetime(2026, 1, 1, tzinfo=UTC),
                ),
            ]
        )
        session.flush()
        session.add(
            Write(
                key="k",
                kind="entry",
                track_id=track.id,
                list_id=source.id,
                entry_id=entry.id,
                state="waiting",
                attempts=0,
            )
        )
    with factory.begin() as session:
        session.delete(session.query(Track).one())
    with factory() as session:
        for model in (Entry, Match, Candidate, Write):
            assert session.query(model).count() == 0
        assert session.query(SourceList).count() == 1


def test_entry_position_is_unique_per_list(tmp_path: Path) -> None:
    factory = open_database(tmp_path / "segue.db")
    with factory.begin() as session:
        t1, t2, source = a_track("a"), a_track("b"), a_list()
        session.add_all([t1, t2, source])
        session.flush()
        when = datetime(2026, 1, 1, tzinfo=UTC)
        session.add(
            Entry(list_id=source.id, position=0, track_id=t1.id, occurrence=1, added_at=when)
        )
        session.flush()
        with pytest.raises(IntegrityError):
            session.add(
                Entry(list_id=source.id, position=0, track_id=t2.id, occurrence=1, added_at=when)
            )
            session.flush()
