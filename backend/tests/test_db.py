import stat
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, StaticPool, create_engine, event, inspect, select, text, update
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from segue import db
from segue.db import erase_deleted, open_database, snapshot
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


def shape_of(engine: Engine) -> dict[str, object]:
    """Everything that SQLite enforces, whatever the order of the columns."""
    tables = inspect(engine)
    return {
        name: (
            {column["name"]: str(column) for column in tables.get_columns(name)},
            tables.get_pk_constraint(name)["constrained_columns"],
            sorted(str(one) for one in tables.get_foreign_keys(name)),
            sorted(str(one) for one in tables.get_unique_constraints(name)),
            sorted(str(one) for one in tables.get_check_constraints(name)),
            sorted(str(one) for one in tables.get_indexes(name)),
        )
        for name in tables.get_table_names()
        if name != "alembic_version"
    }


def test_a_database_that_was_migrated_is_the_one_that_the_models_describe(tmp_path: Path) -> None:
    """`compare_metadata` does not look at the values that a column allows, for example."""
    described = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(described)
    migrated = shape_of(engine_of(open_database(tmp_path / "segue.db")))
    assert migrated == shape_of(described)


@pytest.mark.parametrize("name", ["really?", "50%", "%41", "a#b", "a&mode=memory", "ş ü", "a:b@c"])
def test_the_folder_may_have_any_name(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, data = tmp_path / name / "backend", tmp_path / name / "data"
    source.parent.mkdir()
    source.symlink_to(db._BACKEND)  # without Docker, both can be in the same one
    monkeypatch.setattr(db, "_BACKEND", source)
    open_database(data / "segue.db")
    open_database(data / "segue.db")
    assert {file.name for file in data.iterdir()} <= {"segue.db", "segue.db-wal", "segue.db-shm"}
    assert (data / "segue.db").stat().st_size > 0
    assert [file.name for file in tmp_path.iterdir()] == [name]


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


# ---- deleting for good ---------------------------------------------------------------------------


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "segue.db"


@pytest.fixture
def engine(path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    """A database that held video IDs in rows which were deleted since."""
    monkeypatch.setattr(db, "_BUSY_TIMEOUT_MS", 1)
    factory = open_database(path)
    with factory.begin() as session:
        session.add_all([a_track(f"t{n}") for n in range(300)])
        session.flush()
        for track in session.query(Track):
            session.add(Match(track_id=track.id, state="matched", video_id=f"secret-{track.id}"))
    with factory.begin() as session:
        # Ubuntu's SQLite wipes deleted rows at once. Then there would be nothing left to erase.
        session.connection().exec_driver_sql("PRAGMA secure_delete = OFF")
        session.query(Match).delete()
    yield engine_of(factory)
    engine_of(factory).dispose()


def stored_bytes(path: Path) -> bytes:
    return b"".join(file.read_bytes() for file in path.parent.iterdir())


def checkpoints(engine: Engine) -> list[str]:
    """Collects each checkpoint that is asked for from now on."""
    seen: list[str] = []

    def note(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if "wal_checkpoint" in statement:
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", note)
    return seen


def test_deleted_rows_cannot_be_read_in_the_file(path: Path, engine: Engine) -> None:
    assert b"secret-1" in stored_bytes(path)
    assert erase_deleted(engine) is True
    assert b"secret-1" not in stored_bytes(path)


@pytest.mark.parametrize("ends_at,erased", [(3, True), (4, False)])
def test_a_reader_is_waited_for_a_few_times(
    path: Path, engine: Engine, ends_at: int, erased: bool
) -> None:
    reader = engine.connect()
    reader.exec_driver_sql("BEGIN")
    reader.exec_driver_sql("SELECT count(*) FROM tracks").one()
    seen = checkpoints(engine)

    def finish_reading(*_: Any) -> None:
        if len(seen) == ends_at:
            reader.close()

    event.listen(engine, "before_cursor_execute", finish_reading)
    assert erase_deleted(engine) is erased
    assert len(seen) == 3
    assert (b"secret-1" not in stored_bytes(path)) is erased
    reader.close()


def test_a_database_that_somebody_writes_to_is_not_erased_now(engine: Engine) -> None:
    with engine.connect() as writer:
        writer.exec_driver_sql("BEGIN IMMEDIATE")
        assert erase_deleted(engine) is False


def needs_restart(engine: Engine, now: bool | None = None) -> bool:
    with engine.begin() as connection:
        if now is not None:
            connection.execute(text("UPDATE migrations SET restart_needed = :now"), {"now": now})
        return bool(connection.execute(text("SELECT restart_needed FROM migrations")).scalar_one())


@pytest.mark.parametrize("is_needed", [True, False])
def test_the_next_start_finishes_a_deletion(path: Path, engine: Engine, is_needed: bool) -> None:
    assert needs_restart(engine) is False
    needs_restart(engine, is_needed)
    engine.dispose()  # as when the app stops before the file was written anew
    assert b"secret-1" in stored_bytes(path)
    engine_of(open_database(path)).dispose()
    assert (b"secret-1" in stored_bytes(path)) is not is_needed
    assert needs_restart(engine) is False


def test_a_start_that_cannot_finish_a_deletion_leaves_it_to_the_next(
    path: Path, engine: Engine
) -> None:
    needs_restart(engine, True)
    with engine.connect() as reader:
        reader.exec_driver_sql("BEGIN")
        reader.exec_driver_sql("SELECT count(*) FROM tracks").one()
        engine_of(open_database(path)).dispose()
        assert b"secret-1" in stored_bytes(path)
    assert needs_restart(engine) is True
    engine_of(open_database(path)).dispose()
    assert b"secret-1" not in stored_bytes(path)
    assert needs_restart(engine) is False


def test_a_snapshot_does_not_change_while_somebody_writes(tmp_path: Path) -> None:
    sessions = open_database(tmp_path / "segue.db")

    def country(session: Session) -> str | None:
        return session.scalars(select(Migration.country)).one()

    with snapshot(sessions) as reading:
        assert country(reading) is None
        with sessions.begin() as writing:
            writing.execute(update(Migration).values(country="TR"))
        assert country(reading) is None
    with snapshot(sessions) as reading:
        assert country(reading) == "TR"
