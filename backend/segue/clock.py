from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

Clock = Callable[[], datetime]  # always aware, UTC
Sleep = Callable[[float], Awaitable[None]]


def utc_now() -> datetime:
    return datetime.now(UTC)
