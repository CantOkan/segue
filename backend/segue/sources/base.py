from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


@dataclass(frozen=True)
class SourceSong:
    spotify_id: str
    title: str
    artists: tuple[str, ...]
    album: str
    duration_ms: int
    added_at: datetime | None


@dataclass(frozen=True)
class ReadList:
    kind: Literal["liked", "playlist"]
    spotify_id: str
    name: str
    description: str
    movable: str  # "yes", "made_by_spotify" or "made_by_other"
    songs: tuple[SourceSong, ...]


SHORT = "short"  # begins the key of the note on a list with less in it than Spotify says


def is_short(key: str) -> bool:
    """Whether this item of the by-hand list is such a note. Some totals of Spotify never fit, so
    the user can settle it: while both numbers, and with them the key, stay the same, a tick says
    that somebody has compared the list."""
    return key.startswith(f"{SHORT}:")


@dataclass(frozen=True)
class ByHand:
    """Something that cannot be moved and goes on the by-hand list."""

    kind: str  # album, podcast, artist, playlist, song or episode
    name: str
    detail: str  # where it was: the artist of an album, the playlist a song was in
    key: str  # stable and unique, so a second read adds nothing twice
    is_problem: bool = False  # something that could not be read, or not in full
    is_named: bool = True  # otherwise `name` only says what it is, and nobody can search for it


@dataclass(frozen=True)
class Library:
    lists: tuple[ReadList, ...]
    by_hand: tuple[ByHand, ...]
    complete: bool  # False if a list that can be moved could not be read in full


class Source(Protocol):
    async def read(self, progress: Callable[[str], None]) -> Library: ...
