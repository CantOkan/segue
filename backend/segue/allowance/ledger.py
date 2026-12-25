from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, sessionmaker

from segue.clock import Clock
from segue.errors import ServiceError
from segue.models import AllowanceDay
from segue.targets.base import Limits

Bucket = Literal["searches", "units"]
Column = Literal["searches", "read_units", "write_units"]

# This computer's clock can be ahead of YouTube's. A request sent before YouTube starts its new
# day is refused, and that refusal would then count as the end of the whole new day.
DAY_STARTS_AFTER_MIDNIGHT = timedelta(minutes=5)

_SEARCHES_GONE = "Today's YouTube search allowance is used up. It starts again at {reset} UTC."
_UNITS_GONE = (
    "Today's YouTube allowance for adding and reading songs is used up. "
    "It starts again at {reset} UTC."
)


@dataclass(frozen=True)
class Charge:
    """What one request was charged, and on which day."""

    day: date
    column: Column
    cost: int


class Allowance:
    """Counts what is sent to YouTube against its daily allowance.

    A request is charged before it is sent, so a crash can only over-count. The charge of one that
    cannot have been sent is given back.
    Days start shortly after midnight in the limits' time zone.
    """

    def __init__(self, sessions: sessionmaker[Session], limits: Limits, clock: Clock) -> None:
        self._sessions = sessions
        self._limits = limits
        self._clock = clock
        self._zone = ZoneInfo(limits.timezone)

    def take_search(self) -> Charge:
        row = AllowanceDay
        return self._take(
            "searches",
            1,
            row.searches_spent == 0,
            row.searches + 1 <= self._limits.searches_per_day,
        )

    def take_read(self) -> Charge:
        row = AllowanceDay
        cost = self._limits.read_cost
        return self._take(
            "read_units",
            cost,
            row.units_spent == 0,
            row.write_units + row.read_units + cost <= self._limits.units_per_day,
        )

    def take_write(self) -> Charge:
        row = AllowanceDay
        cost = self._limits.write_cost
        limits = self._limits
        return self._take(
            "write_units",
            cost,
            row.units_spent == 0,
            row.write_units + cost <= limits.units_per_day - limits.units_for_reads,
            row.write_units + row.read_units + cost <= limits.units_per_day,
        )

    def give_back(self, charge: Charge) -> None:
        """Only for a request of which nothing can have arrived."""
        column = getattr(AllowanceDay, charge.column)
        with self._sessions.begin() as session:
            session.execute(
                update(AllowanceDay)
                .where(AllowanceDay.day == charge.day, column >= charge.cost)
                .values({charge.column: column - charge.cost})
            )

    def mark_spent(self, bucket: Bucket) -> None:
        """YouTube said the allowance is gone: stop until the next reset."""
        column = "searches_spent" if bucket == "searches" else "units_spent"
        today = self.today()
        with self._sessions.begin() as session:
            self._ensure_row(session, today)
            session.execute(
                update(AllowanceDay).where(AllowanceDay.day == today).values({column: 1})
            )

    def searches_left(self) -> int:
        row = self._row()
        if row is None:
            return self._limits.searches_per_day
        if row.searches_spent:
            return 0
        return max(0, self._limits.searches_per_day - row.searches)

    def writes_left(self) -> int:
        """How many more take_write calls would succeed now."""
        limits = self._limits
        row = self._row()
        if row is None:
            return limits.writes_per_day
        if row.units_spent:
            return 0
        by_reserve = limits.units_per_day - limits.units_for_reads - row.write_units
        by_total = limits.units_per_day - row.write_units - row.read_units
        return max(0, min(by_reserve, by_total) // limits.write_cost)

    def today(self) -> date:
        return (self._clock() - DAY_STARTS_AFTER_MIDNIGHT).astimezone(self._zone).date()

    def day_start(self, day: date) -> datetime:
        midnight = datetime.combine(day, time.min, tzinfo=self._zone)
        return midnight.astimezone(UTC) + DAY_STARTS_AFTER_MIDNIGHT

    def next_reset(self) -> datetime:
        return self.day_start(self.today() + timedelta(days=1))

    def _row(self) -> AllowanceDay | None:
        with self._sessions() as session:
            return session.get(AllowanceDay, self.today())

    @staticmethod
    def _ensure_row(session: Session, day: date) -> None:
        # Writing first takes SQLite's write lock, so what follows cannot interleave.
        session.execute(insert(AllowanceDay).values(day=day).on_conflict_do_nothing())

    def _take(self, column: Column, cost: int, *conditions: ColumnElement[bool]) -> Charge:
        today = self.today()
        with self._sessions.begin() as session:
            self._ensure_row(session, today)
            result = session.execute(
                update(AllowanceDay)
                .where(AllowanceDay.day == today, *conditions)
                .values({column: getattr(AllowanceDay, column) + cost})
            )
            taken = result.rowcount == 1  # type: ignore[attr-defined]
        if not taken:
            template = _SEARCHES_GONE if column == "searches" else _UNITS_GONE
            raise ServiceError("allowance", template.format(reset=self._reset_text()))
        return Charge(today, column, cost)

    def _reset_text(self) -> str:
        return self.next_reset().strftime("%Y-%m-%d %H:%M")
