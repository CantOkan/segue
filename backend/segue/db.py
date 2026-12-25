import logging
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import batched
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Engine, create_engine, event, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from segue.config import ensure_private_dir
from segue.models import Migration

log = logging.getLogger(__name__)

_BACKEND = Path(__file__).resolve().parents[1]
_BUSY_TIMEOUT_MS = 5000
_VALUES_AT_ONCE = 500
_CHECKPOINT_TRIES = 3


def _set_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
    cursor.close()


def _migrate(engine: Engine) -> None:
    config = Config(str(_BACKEND / "alembic.ini"))
    migrations = str(_BACKEND / "migrations").replace("%", "%%")  # which stands for "%" there
    config.set_main_option("script_location", migrations)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def chunks[T](values: Iterable[T]) -> Iterator[tuple[T, ...]]:
    """Some of the values at a time: a statement of SQLite can only hold so many."""
    return batched(values, _VALUES_AT_ONCE)


def open_database(path: Path) -> sessionmaker[Session]:
    """Open (creating if needed) the database, bring it up to date and return a session factory.

    Sessions are synchronous and short, and are never held across an await.
    """
    ensure_private_dir(path.parent)
    if not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    # Not from a text: "?", "#" and "%" are part of the name of a folder, but not of an address.
    engine = create_engine(URL.create("sqlite", database=str(path)), hide_parameters=True)
    event.listen(engine, "connect", _set_pragmas)
    _migrate(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as session:
        migration = session.get(Migration, 1)
        if migration is None:
            session.add(Migration(id=1, state="choosing", test_passed=False))
        must_erase = migration is not None and migration.restart_needed
    if must_erase:  # the file was in use, or the app stopped before the clean-up could do it
        erase_deleted(engine)
    return factory


@contextmanager
def snapshot(sessions: sessionmaker[Session]) -> Iterator[Session]:
    """A session for reading only, in which every query sees the same moment.

    Without it, the worker could save something between two queries of one answer.
    """
    with sessions() as session:
        session.connection().exec_driver_sql("BEGIN")  # the driver starts none for a SELECT
        yield session


def erase_deleted(engine: Engine) -> bool:
    """Write the file anew, because deleted rows can still be read in it.

    False if that is not possible now, for example because somebody is reading the database.
    `Migration.restart_needed` stays set then, and `open_database` tries again at the next start.
    """
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            # VACUUM writes the new file into the write-ahead log. Only the checkpoint after it
            # replaces the old file and empties the log; the other way round, old rows would stay.
            connection.exec_driver_sql("VACUUM")
            for _ in range(_CHECKPOINT_TRIES):  # each waits as long as `busy_timeout` says
                if connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").one()[0] == 0:
                    connection.execute(update(Migration).values(restart_needed=False))
                    return True
    except OperationalError:  # locked by somebody who writes, or no space left on the disk
        pass
    log.warning("deleted data stays in the database file until the next start")
    return False
