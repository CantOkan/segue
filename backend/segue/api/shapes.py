"""The shapes of everything the API takes and gives.

`python -m segue.schema` prints them, and the interface gets its types from that. Unknown fields
are refused in both directions.
"""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from segue.errors import ErrorKind
from segue.models import (
    ByHandCause,
    ByHandKind,
    ConnectionStatus,
    ListKind,
    ListMode,
    MigrationState,
    Movable,
)
from segue.signin import Service
from segue.worker.context import WaitingFor
from segue.worker.status import SongStatus

LimitedBy = Literal["searches", "writes"]
BoardKind = Literal["past", "today", "planned"]


# The ID of a row. SQLite cannot even look for one that does not fit in 64 bits.
RowId = Annotated[int, Field(ge=1, le=2**53)]


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Body(BaseModel):
    """What the interface sends. Strict, so that "false" or 0 is not taken for a decision."""

    model_config = ConfigDict(extra="forbid", strict=True)


class Problem(Answer):
    """Every refusal. The sentence is meant for the user."""

    detail: str
    # Only when YouTube's daily limit is the reason: when its next day begins.
    starts_again_at: datetime | None = None


class Health(Answer):
    ok: bool


# ---- signing in


class SignInStart(Body):
    """The keys of the person's own app, or nothing, to use those that the server knows."""

    client_id: str | None = None
    client_secret: str | None = None

    @model_validator(mode="after")
    def _no_secret_alone(self) -> Self:
        if self.client_id is None and self.client_secret is not None:
            raise ValueError("a client secret without a client ID")
        return self


class SignInAddress(Answer):
    open: str  # the page of Spotify or Google where the user goes on


class ConnectionInfo(Answer):
    service: Service
    account_name: str | None
    status: ConnectionStatus | None  # null: never connected
    has_keys: bool  # whether a sign-in can start without typing the keys


# ---- the library and the plan


class LibraryList(Answer):
    id: int
    kind: ListKind
    name: str
    songs: int
    movable: Movable  # "yes", or who made it, which is why it cannot be moved
    selected: bool
    mode: ListMode
    same_name: bool | None  # whether "append" is possible; null: YouTube was not asked
    # It came after the user had chosen, and stays behind. So it is on the by-hand list.
    added_later: bool


class LibraryInfo(Answer):
    lists: list[LibraryList]  # empty until the library of this Spotify account was read
    first: list[int]  # the lists whose songs are moved before all others, in this order
    country: str | None
    chosen: bool  # whether a choice was ever saved; otherwise `selected` and `mode` say nothing
    reading: str | None  # what the running read does now
    problem: str | None  # why the last read failed


class ReadingStarted(Answer):
    reading: Literal[True] = True


class DailyLimits(Answer):
    searches_per_day: int
    writes_per_day: int
    songs_per_day: int  # new songs, when the searches are the limit
    searches_left: int
    writes_left: int
    next_reset: datetime
    list_size: int  # how many songs of a list YouTube Music shows


class ListChoice(Body):
    id: int
    mode: ListMode


class PlanRequest(Body):
    lists: list[ListChoice]  # every other list stays behind
    first: list[int] = []  # lists whose songs are moved before all others
    country: Annotated[str, Field(pattern="^[A-Z]{2}$")] | None = None


class Plan(Answer):
    days: int
    finishes_at: datetime | None  # when the last day starts; null: nothing is left to do
    limited_by: LimitedBy
    songs: int
    likes: int
    new_playlists: int
    existing_playlists: int
    test_songs: int  # those that the tests have added so far, also if they are not chosen any more
    version: str  # of what would be added. The start has to carry it.


# ---- the move


class FinalReport(Answer):
    songs_moved: int
    songs_total: int
    new_from_spotify: int  # songs that this check has added to the move
    spotify_checked: bool  # all of it was read, at `spotify_read_at`
    youtube_checked: bool
    missing: int
    repeats_refused: int
    access_revoked: bool | None  # null before the clean-up, and if there was no access to end
    songs_skipped: int  # by the user; they are not in `songs_moved`
    new_by_hand: int  # things that this check has put on the by-hand list
    # Of these kinds of things, Spotify did not show all. Playlists stand for the likes too.
    read_in_part: list[ByHandKind]
    spotify_read_at: datetime | None  # the last time that a check has read all of Spotify
    spotify_not_read_at: datetime | None  # the last one that could not do it again, after that
    lists_checked_by_user: int  # which Spotify did not show in full


class SongAt(Answer):
    title: str
    artist: str
    at: datetime


class LatestSongs(Answer):
    """Since the app started. It does not remember them."""

    moving: SongAt | None  # now, and since when
    moved: SongAt | None  # the last one, and when it arrived


class MoveInfo(Answer):
    state: MigrationState
    pause_reason: ErrorKind | None
    waiting_for: WaitingFor | None  # why nothing moves now, while the move is on
    latest: LatestSongs
    account_name: str | None  # of the YouTube channel
    test_passed: bool
    report: FinalReport | None  # only when the move is finished
    finished_at: datetime | None  # the end of its last check, or of a move without one
    cleaned_up: bool
    restart_needed: bool  # the next start of the app finishes the clean-up


class TestPlace(Answer):
    kind: ListKind
    name: str
    playlist_id: str | None  # on YouTube; null for the likes and for one that is still to be made
    songs: list[int]


class SongTest(Answer):
    """What the 5-song test adds next or, in the state "test_check", what it has added."""

    songs: list[int]  # the IDs that the shelf uses, in the order in which they are moved
    places: list[TestPlace]  # a song can be in several
    version: str  # of all this. The start of the test has to carry it.


class Consent(Body):
    """Checking a finished move again needs none, although that can add songs: see `/start`."""

    version: str  # of what the user has read: a `Plan` or a `SongTest`


class AppearedAnswer(Body):
    appeared: bool


class ShelfSong(Answer):
    id: int
    title: str
    artist: str
    duration_s: int
    status: SongStatus
    reason: str | None  # why it failed


class Board(Answer):
    starts_at: datetime
    kind: BoardKind
    songs: list[ShelfSong]


class NextDay(Answer):
    starts_at: datetime
    songs: int  # those that were approved or are tried again count, too


class Shelf(Answer):
    moved: int
    total: int
    next: NextDay | None  # the first day after today that moves something
    finishes_at: datetime | None  # when the last day starts; null: nothing is left to do
    limited_by: LimitedBy
    boards: list[Board]


class StateEvent(Answer):
    type: Literal["state"]
    state: MigrationState
    reason: ErrorKind | None


class SongEvent(Answer):
    type: Literal["song"]
    id: int
    status: SongStatus


class AllowanceEvent(Answer):
    type: Literal["allowance"]


class LatestEvent(Answer):
    type: Literal["latest"]
    latest: LatestSongs


MoveEvent = Annotated[
    StateEvent | SongEvent | AllowanceEvent | LatestEvent, Field(discriminator="type")
]


class FinishResult(Answer):
    google_access_revoked: bool
    restart_needed: bool


# ---- what needs the user


class VideoChoice(Answer):
    video_id: str
    title: str
    channel: str
    duration_s: int | None
    score: float


class ReviewSong(Answer):
    track_id: int
    title: str
    artists: list[str]
    duration_s: int
    liked: bool  # whether it is moved to the likes, which are in the order of adding
    candidates: list[VideoChoice]


class UseCandidate(Body):
    video_id: str


class UseLink(Body):
    link: str


class SkipSong(Body):
    skip: Literal[True]


class SongDecided(Answer):
    track_id: int
    status: SongStatus


class FailureReason(Answer):
    kind: ErrorKind
    text: str


class FailedSong(Answer):
    track_id: int
    title: str
    artists: list[str]
    duration_s: int
    reasons: list[FailureReason]
    candidates: list[VideoChoice]  # without the videos that are the reason


class RetryRequest(Body):
    track_ids: list[RowId]  # empty: all of them


class RetryResult(Answer):
    songs: int  # how many are tried again
    left_out: int  # their videos were removed, and YouTube could not be asked about those now


class ByHandEntry(Answer):
    id: int
    kind: ByHandKind
    # What could not be read or, after the clean-up, a song that was not moved. The rest: null.
    cause: ByHandCause | None
    # With "problem": Spotify says that the list is longer than what it returns. For the next check,
    # a tick says that the user has compared it.
    tick_settles: bool
    name: str
    detail: str
    url: str | None
    done: bool


class ByHandDone(Body):
    done: bool
