import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select

from segue.allowance.ledger import Allowance
from segue.db import open_database
from segue.errors import ServiceError
from segue.models import AllowanceDay
from segue.targets.base import Limits

LIMITS = Limits(100, 10_000, 200, 50, 1, "America/Los_Angeles", 5_000)


class Moment:
    def __init__(self, text: str = "2026-12-23T12:00Z") -> None:
        self.set(text)

    def set(self, text: str) -> None:
        self.now = datetime.strptime(text, "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def sessions(tmp_path: Path):  # type: ignore[no-untyped-def]
    return open_database(tmp_path / "data" / "segue.db")


@pytest.fixture
def moment() -> Moment:
    return Moment()


@pytest.fixture
def allowance(sessions, moment: Moment) -> Allowance:  # type: ignore[no-untyped-def]
    return Allowance(sessions, LIMITS, moment)


def refused(call) -> ServiceError:  # type: ignore[no-untyped-def]
    with pytest.raises(ServiceError) as caught:
        call()
    assert caught.value.kind == "allowance"
    return caught.value


def test_writes_per_day() -> None:
    assert LIMITS.writes_per_day == 196


def test_196_writes_then_stop(allowance: Allowance) -> None:
    for _ in range(196):
        allowance.take_write()
    refused(allowance.take_write)
    assert allowance.writes_left() == 0
    for _ in range(200):
        allowance.take_read()
    refused(allowance.take_read)


def test_100_searches_then_stop(allowance: Allowance) -> None:
    for _ in range(100):
        allowance.take_search()
    error = refused(allowance.take_search)
    assert "search" in error.message.lower()
    assert allowance.searches_left() == 0
    allowance.take_write()  # searches are counted apart from units


def test_a_charge_can_be_given_back(allowance: Allowance, sessions) -> None:  # type: ignore[no-untyped-def]
    for take in (allowance.take_search, allowance.take_read, allowance.take_write):
        take()
        allowance.give_back(take())
    with sessions() as session:
        row = session.scalars(select(AllowanceDay)).one()
        assert (row.searches, row.read_units, row.write_units) == (1, 1, 50)


def test_a_charge_goes_back_to_the_day_it_was_taken_from(
    allowance: Allowance, moment: Moment
) -> None:
    taken = [allowance.take_search(), allowance.take_write()]
    moment.set("2026-12-24T08:05Z")
    allowance.take_search()
    allowance.take_write()
    for one in taken:
        allowance.give_back(one)
    assert (allowance.searches_left(), allowance.writes_left()) == (99, 195)
    moment.set("2026-12-23T12:00Z")
    assert (allowance.searches_left(), allowance.writes_left()) == (100, 196)


def test_giving_back_after_the_clean_up_changes_nothing(allowance: Allowance, sessions) -> None:  # type: ignore[no-untyped-def]
    taken = allowance.take_search()
    with sessions.begin() as session:
        session.execute(delete(AllowanceDay))
    allowance.give_back(taken)
    allowance.take_write()
    allowance.give_back(taken)
    assert allowance.searches_left() == 100


def test_new_day_starts_full(allowance: Allowance, moment: Moment) -> None:
    for _ in range(100):
        allowance.take_search()
    for _ in range(196):
        allowance.take_write()
    moment.set("2026-12-24T08:05Z")  # five past midnight in Los Angeles
    assert allowance.searches_left() == 100
    assert allowance.writes_left() == 196
    allowance.take_search()
    allowance.take_write()


def test_unused_allowance_does_not_carry_over(allowance: Allowance, moment: Moment) -> None:
    moment.set("2026-12-23T12:00Z")
    allowance.take_search()
    moment.set("2026-12-24T12:00Z")
    assert allowance.searches_left() == 100
    assert allowance.writes_left() == 196


def test_charge_survives_restart(sessions, moment: Moment) -> None:  # type: ignore[no-untyped-def]
    first = Allowance(sessions, LIMITS, moment)
    for _ in range(3):
        first.take_write()
    assert Allowance(sessions, LIMITS, moment).writes_left() == 193


def test_mark_spent_stops_until_reset(allowance: Allowance, moment: Moment) -> None:
    allowance.mark_spent("units")
    refused(allowance.take_write)
    refused(allowance.take_read)
    assert allowance.writes_left() == 0
    allowance.take_search()
    moment.set("2026-12-24T08:04Z")  # YouTube's day may not have started yet
    refused(allowance.take_write)
    moment.set("2026-12-24T08:05Z")
    allowance.take_write()
    allowance.take_read()


def test_mark_spent_searches_leaves_writes_alone(allowance: Allowance) -> None:
    allowance.mark_spent("searches")
    refused(allowance.take_search)
    assert allowance.searches_left() == 0
    assert allowance.writes_left() == 196
    allowance.take_write()
    allowance.take_read()


def test_reads_past_the_reserve_reduce_writes_left(allowance: Allowance) -> None:
    for _ in range(250):
        allowance.take_read()
    assert allowance.writes_left() == (10_000 - 250) // 50
    for _ in range(195):
        allowance.take_write()
    assert allowance.writes_left() == 0
    refused(allowance.take_write)
    for _ in range(10_000 - 250 - 195 * 50):
        allowance.take_read()
    refused(allowance.take_read)


def test_refusal_names_the_allowance(allowance: Allowance) -> None:
    allowance.mark_spent("units")
    assert "YouTube" in refused(allowance.take_write).message


def test_two_threads_take_the_last_search(sessions, moment: Moment) -> None:  # type: ignore[no-untyped-def]
    allowance = Allowance(sessions, LIMITS, moment)
    for _ in range(99):
        allowance.take_search()
    results: list[bool] = []
    barrier = threading.Barrier(2)

    def attempt() -> None:
        mine = Allowance(sessions, LIMITS, moment)
        barrier.wait()
        try:
            mine.take_search()
            results.append(True)
        except ServiceError:
            results.append(False)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [False, True]
    with sessions() as session:
        assert session.scalars(select(AllowanceDay.searches)).one() == 100


@pytest.mark.parametrize(
    ("now", "reset"),
    [
        ("2026-12-23T07:59Z", "2026-12-23T08:05Z"),
        ("2026-12-23T08:04Z", "2026-12-23T08:05Z"),
        ("2026-12-23T08:05Z", "2026-12-24T08:05Z"),
        ("2027-03-14T07:30Z", "2027-03-14T08:05Z"),  # clocks change later that day
        ("2027-03-14T12:00Z", "2027-03-15T07:05Z"),
        ("2027-11-07T12:00Z", "2027-11-08T08:05Z"),
    ],
)
def test_next_reset(allowance: Allowance, moment: Moment, now: str, reset: str) -> None:
    moment.set(now)
    expected = datetime.strptime(reset, "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)
    assert allowance.next_reset() == expected


def test_today_around_midnight_in_los_angeles(allowance: Allowance, moment: Moment) -> None:
    moment.set("2026-12-23T08:04Z")
    assert allowance.today() == date(2026, 12, 22)
    moment.set("2026-12-23T08:05Z")
    assert allowance.today() == date(2026, 12, 23)


def test_day_start_is_utc(allowance: Allowance) -> None:
    start = allowance.day_start(date(2027, 7, 1))
    assert start == datetime(2027, 7, 1, 7, 5, tzinfo=UTC)
    assert start.utcoffset() == timedelta(0)


def test_an_early_refusal_after_midnight_costs_the_old_day(
    allowance: Allowance, moment: Moment
) -> None:
    moment.set("2026-12-24T08:01Z")  # here it is past midnight, for YouTube perhaps not
    allowance.mark_spent("searches")
    moment.set("2026-12-24T08:05Z")
    assert allowance.searches_left() == 100
