"""How many days the move takes within the daily limits of a target."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from segue.targets.base import Limits

# From the trial (docs/trial-results.md): 1 song in 11 needed a second search, and 85 to 98 of a
# day's 100 searches got through.
SECOND_SEARCH_EVERY = 10
SEARCHES_REFUSED_PER_DAY = 8


@dataclass(frozen=True)
class SongCost:
    track_id: int
    needs_search: bool
    writes: int


@dataclass(frozen=True)
class Estimate:
    days: int
    boards: tuple[tuple[int, ...], ...]  # the songs finished on each day; the first is today
    limited_by: Literal["searches", "writes"]


def songs_per_day(limits: Limits) -> int:
    """How many new songs a full day finishes when the searches are the limit."""
    searches = limits.searches_per_day
    songs = [SongCost(number, needs_search=True, writes=0) for number in range(searches)]
    return len(estimate(songs, limits, searches, limits.writes_per_day).boards[0])


def _searches_needed(songs: Sequence[SongCost]) -> list[int]:
    needed: list[int] = []
    counted = 0
    for song in songs:
        if not song.needs_search:
            needed.append(0)
            continue
        counted += 1
        needed.append(2 if counted % SECOND_SEARCH_EVERY == 0 else 1)
    return needed


def _search(left: list[int], first: int, stop: int, searches: int) -> tuple[int, int]:
    """Spend searches on the songs from `first` up to `stop`; returns the new first and the rest."""
    while first < stop:
        used = min(left[first], searches)
        left[first] -= used
        searches -= used
        if left[first] > 0:
            break
        first += 1
    return first, searches


def estimate(
    songs: Sequence[SongCost], limits: Limits, searches_left: int, writes_left: int
) -> Estimate:
    """Simulate the days until every song is finished.

    Searches may run ahead of the writes: what is left of a day's searches goes to the next songs.
    A song joins the board of the day its last write is made.
    """
    searches_a_day = limits.searches_per_day - SEARCHES_REFUSED_PER_DAY
    if searches_a_day <= 0 or limits.writes_per_day <= 0:
        raise ValueError("a full day allows no searches or no writes, so the move would never end")
    searches = max(searches_left - SEARCHES_REFUSED_PER_DAY, 0)
    writes = max(writes_left, 0)
    search_left = _searches_needed(songs)
    write_left = [song.writes for song in songs]
    searching = 0  # the first song that still needs a search
    writing = 0  # the first song that still needs a write
    boards: list[tuple[int, ...]] = []
    ended_by = {"searches": 0, "writes": 0}
    while writing < len(songs):
        board: list[int] = []
        reason: Literal["searches", "writes"] = "writes"
        while writing < len(songs):
            if writes <= 0:
                reason = "writes"
                break
            searching, searches = _search(search_left, searching, writing + 1, searches)
            if searching <= writing:
                reason = "searches"
                break
            used = min(write_left[writing], writes)
            write_left[writing] -= used
            writes -= used
            if write_left[writing] > 0:
                reason = "writes"
                break
            board.append(songs[writing].track_id)
            writing += 1
        searching, searches = _search(search_left, searching, len(songs), searches)
        boards.append(tuple(board))
        if writing < len(songs):
            ended_by[reason] += 1
        searches, writes = searches_a_day, limits.writes_per_day
    limited_by: Literal["searches", "writes"] = (
        "writes" if ended_by["writes"] > ended_by["searches"] else "searches"
    )
    return Estimate(days=len(boards), boards=tuple(boards), limited_by=limited_by)
