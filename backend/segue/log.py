"""The log. It never holds a title, a name or a key, and so never the text of an error."""

import logging
from pathlib import Path
from traceback import walk_tb
from typing import TextIO

_HERE = Path(__file__).parent


def start_log(stream: TextIO | None = None) -> None:
    """Write down what Segue and its server say, and of all others the warnings. To the standard
    error unless a stream is given."""
    handler = logging.StreamHandler(stream)
    line = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    handler.setFormatter(_OneLine(line, "%Y-%m-%d %H:%M:%S%z"))
    logging.getLogger().addHandler(handler)
    for name in ("segue", "uvicorn"):
        logging.getLogger(name).setLevel(logging.INFO)


def described(error: BaseException) -> str:
    """Its type, and the last line of Segue that it came through: "KeyError at segue/db.py:7"."""
    ours = [
        f" at {Path(frame.f_code.co_filename).relative_to(_HERE.parent)}:{line}"
        for frame, line in walk_tb(error.__traceback__)
        if Path(frame.f_code.co_filename).is_relative_to(_HERE)
    ]
    return type(error).__name__ + "".join(ours[-1:])


class _OneLine(logging.Formatter):
    """For uvicorn and asyncio, too. They hand over whole errors, and asyncio's own lines after the
    first one repeat the text of the error."""

    def format(self, record: logging.LogRecord) -> str:
        error = record.exc_info[1] if record.exc_info else None
        if error is not None:
            what = f"{record.getMessage().partition('\n')[0]}: {described(error)}"
            changed = {"msg": what, "args": None, "exc_info": None, "exc_text": None}
            record = logging.makeLogRecord(record.__dict__ | changed)
        return super().format(record)
