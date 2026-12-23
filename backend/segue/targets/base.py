from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from segue.matching.score import Video


@dataclass(frozen=True)
class Limits:
    """What a target allows each day. The numbers belong to the target, not to this class."""

    searches_per_day: int
    units_per_day: int
    units_for_reads: int  # kept back so that writes cannot use up every unit
    write_cost: int
    read_cost: int
    timezone: str  # its days start a few minutes after midnight here: see allowance/ledger.py
    list_size: int

    @property
    def writes_per_day(self) -> int:
        return (self.units_per_day - self.units_for_reads) // self.write_cost


@dataclass(frozen=True)
class TargetPlaylist:
    id: str
    title: str
    description: str
    count: int  # how many entries it holds, repeats included


class Target(Protocol):
    """The music service the songs move to."""

    limits: Limits

    async def search(self, query: str) -> list[Video]: ...

    async def videos(self, ids: Sequence[str]) -> list[Video]:
        """The usable ones among these, in the order asked for."""
        ...

    async def liked_among(self, ids: Sequence[str]) -> set[str]:
        """Which of these the user already likes."""
        ...

    async def playlists(self) -> list[TargetPlaylist]: ...

    async def playlist_video_ids(self, playlist_id: str) -> list[str]:
        """In playlist order, repeats included."""
        ...

    async def count_in_playlist(self, playlist_id: str, video_id: str) -> int: ...

    async def like(self, video_id: str) -> None: ...

    async def create_playlist(self, title: str, description: str) -> str:
        """A private playlist; returns its ID."""
        ...

    async def add_to_playlist(
        self, playlist_id: str, video_id: str, position: int | None
    ) -> None: ...
