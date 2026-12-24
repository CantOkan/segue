"""The days that are still to come, with their dates."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from segue.allowance.ledger import Allowance
from segue.clock import Clock
from segue.planner.estimate import SongCost, estimate
from segue.targets.base import Limits


@dataclass(frozen=True)
class Forecast:
    today: date
    days: int
    limited_by: Literal["searches", "writes"]
    # When each day starts, and the songs finished on it. The first day is today.
    boards: tuple[tuple[datetime, tuple[int, ...]], ...]
    # When the last day starts: now, if that is today. None if nothing is left to do.
    finishes_at: datetime | None


class Forecaster:
    def __init__(self, limits: Limits, allowance: Allowance, clock: Clock) -> None:
        self._limits = limits
        self._allowance = allowance
        self._clock = clock

    def forecast(self, songs: Sequence[SongCost]) -> Forecast:
        """What today's remaining allowance and the days after it are enough for."""
        allowance = self._allowance
        today = allowance.today()
        expected = estimate(songs, self._limits, allowance.searches_left(), allowance.writes_left())
        boards = tuple(
            (allowance.day_start(today + timedelta(days=number)), board)
            for number, board in enumerate(expected.boards)
        )
        finishes_at = None
        if boards:
            finishes_at = self._clock() if len(boards) == 1 else boards[-1][0]
        return Forecast(today, expected.days, expected.limited_by, boards, finishes_at)
