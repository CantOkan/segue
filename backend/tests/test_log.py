import logging
import re
from io import StringIO
from pathlib import Path

import pytest
from sqlalchemy.exc import DatabaseError

from segue.db import open_database
from segue.log import described

LINE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[+-]\d{4} (INFO|WARNING|ERROR) (\S+): (.+)")


@pytest.fixture
def error(tmp_path: Path) -> Exception:
    """One that begins in SQLAlchemy, below a line of Segue."""
    (tmp_path / "Dreams.db").write_text("This is no database.")
    with pytest.raises(DatabaseError) as caught:
        open_database(tmp_path / "Dreams.db")
    return caught.value


def test_each_line_has_the_time_the_level_and_the_module(real_log: StringIO) -> None:
    logging.getLogger("segue.worker.runner").info("work begins: %d waiting", 7)
    logging.getLogger("uvicorn.access").info('%s - "%s %s"', "127.0.0.1:1", "GET", "/")
    logging.getLogger("segue.db").warning("careful")
    logging.getLogger("httpx").info("HTTP Request: GET https://example.com/?id=secret")
    found = [LINE.fullmatch(line) for line in real_log.getvalue().splitlines()]
    assert [match and match.groups() for match in found] == [
        ("INFO", "segue.worker.runner", "work begins: 7 waiting"),
        ("INFO", "uvicorn.access", '127.0.0.1:1 - "GET /"'),
        ("WARNING", "segue.db", "careful"),
    ]


def test_an_error_is_told_by_its_type_and_place_only(error: Exception, real_log: StringIO) -> None:
    assert re.fullmatch(r"DatabaseError at segue/db\.py:\d+", described(error))
    assert described(RuntimeError("Dreams")) == "RuntimeError"  # not from a line of Segue

    # As uvicorn does after a crash, and asyncio with a task that nobody waited for.
    logging.getLogger("uvicorn.error").error("Exception in ASGI application\n", exc_info=error)
    logging.getLogger("asyncio").error("Never retrieved\nfuture: <Task Dreams>", exc_info=error)
    assert [line.split(": ", 1)[1] for line in real_log.getvalue().splitlines()] == [
        f"Exception in ASGI application: {described(error)}",
        f"Never retrieved: {described(error)}",
    ]
