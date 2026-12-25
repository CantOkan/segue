from datetime import UTC, date, datetime
from typing import Any, Literal, get_args

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    Dialect,
    ForeignKey,
    MetaData,
    String,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from segue.errors import ErrorKind

ConnectionStatus = Literal["connected", "expired"]
MigrationState = Literal[
    "choosing", "testing", "test_check", "ready", "running", "paused", "checking", "finished"
]
ListKind = Literal["liked", "playlist"]
Movable = Literal["yes", "made_by_spotify", "made_by_other"]
ListMode = Literal["new", "append"]
MatchState = Literal["waiting", "matched", "review", "skipped", "failed"]
DecidedBy = Literal["app", "user"]
ByHandKind = Literal["album", "podcast", "artist", "playlist", "song", "episode"]
# Something could not be read, or a song of the move was not moved. The user may have skipped it.
ByHandCause = Literal["problem", "not_moved", "skipped"]
WriteKind = Literal["playlist", "like", "entry"]
WriteState = Literal["waiting", "sending", "done", "failed", "already_there"]


class UtcDateTime(TypeDecorator[datetime]):
    """Stores UTC, refuses naive datetimes, and returns aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("a naive datetime cannot be stored; use an aware one")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


def _one_of(column: str, allowed: Any) -> CheckConstraint:
    values = ", ".join(f"'{v}'" for v in get_args(allowed))
    return CheckConstraint(f"{column} IN ({values})", name=f"{column}_allowed")


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class Connection(Base):
    __tablename__ = "connections"
    __table_args__ = (_one_of("status", ConnectionStatus),)

    service: Mapped[str] = mapped_column(String, primary_key=True)
    client_id: Mapped[str] = mapped_column(String)
    sealed: Mapped[bytes] = mapped_column()  # client secret and tokens, sealed by the Vault
    account_id: Mapped[str | None] = mapped_column(String)
    account_name: Mapped[str | None] = mapped_column(String)
    status: Mapped[ConnectionStatus] = mapped_column(String)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)


class Migration(Base):
    __tablename__ = "migrations"
    __table_args__ = (_one_of("state", MigrationState), CheckConstraint("id = 1", name="single"))

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    state: Mapped[MigrationState] = mapped_column(String, default="choosing")
    pause_reason: Mapped[ErrorKind | None] = mapped_column(String)
    test_passed: Mapped[bool] = mapped_column(default=False)
    # While the 5-song test is on: how many songs may have been begun, ever, before it ends.
    test_goal: Mapped[int | None] = mapped_column()
    first_lists: Mapped[list[int] | None] = mapped_column(JSON)
    country: Mapped[str | None] = mapped_column(String)
    # The Spotify account that the saved library was read from. None: nothing was read yet.
    library_account: Mapped[str | None] = mapped_column(String)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # When everything from YouTube was deleted. Nothing can be moved or signed in after it.
    cleaned_up_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # What was deleted can still be read in the file. The next start of the app changes that.
    restart_needed: Mapped[bool] = mapped_column(default=False)


class Track(Base):
    __tablename__ = "tracks"

    id: Mapped[int] = mapped_column(primary_key=True)
    spotify_id: Mapped[str] = mapped_column(String, unique=True)
    title: Mapped[str] = mapped_column(String)
    artists: Mapped[list[str]] = mapped_column(JSON)
    album: Mapped[str] = mapped_column(String)
    duration_ms: Mapped[int] = mapped_column()
    handled_on: Mapped[date | None] = mapped_column(Date)


class SourceList(Base):
    __tablename__ = "source_lists"
    __table_args__ = (
        _one_of("kind", ListKind),
        _one_of("movable", Movable),
        _one_of("mode", ListMode),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[ListKind] = mapped_column(String)
    spotify_id: Mapped[str] = mapped_column(String, unique=True)
    name: Mapped[str] = mapped_column(String)
    description: Mapped[str] = mapped_column(String, default="")
    movable: Mapped[Movable] = mapped_column(String)
    selected: Mapped[bool] = mapped_column(default=False)
    mode: Mapped[ListMode] = mapped_column(String, default="new")
    # The YouTube playlist that the songs go to, once it is known.
    target_id: Mapped[str | None] = mapped_column(String)
    # The one that this move made for the list. It is used again whenever the mode is "new".
    made_id: Mapped[str | None] = mapped_column(String)
    # Marks the playlist that is made for this list. Every planned creation gets a code of its own.
    ref_code: Mapped[str] = mapped_column(String)
    # False: of a Spotify account that the user left. Kept because something was sent for it.
    in_library: Mapped[bool] = mapped_column(default=True)


class Entry(Base):
    __tablename__ = "entries"
    __table_args__ = (UniqueConstraint("list_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("source_lists.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column()
    track_id: Mapped[int] = mapped_column(ForeignKey("tracks.id", ondelete="CASCADE"))
    occurrence: Mapped[int] = mapped_column()
    added_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (
        _one_of("state", MatchState),
        CheckConstraint("searches_done IN (0, 1, 2)", name="searches_done_allowed"),
        _one_of("decided_by", DecidedBy),
        _one_of("error_kind", ErrorKind),
    )

    track_id: Mapped[int] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[MatchState] = mapped_column(String, default="waiting")
    searches_done: Mapped[int] = mapped_column(default=0)
    video_id: Mapped[str | None] = mapped_column(String)
    score: Mapped[float | None] = mapped_column()
    decided_by: Mapped[DecidedBy | None] = mapped_column(String)
    error_kind: Mapped[ErrorKind | None] = mapped_column(String)
    checked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class Candidate(Base):
    __tablename__ = "candidates"

    track_id: Mapped[int] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True
    )
    rank: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    video_id: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    channel: Mapped[str] = mapped_column(String)
    duration_s: Mapped[int | None] = mapped_column()
    score: Mapped[float] = mapped_column()
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime)


class ByHandItem(Base):
    __tablename__ = "by_hand_items"
    __table_args__ = (_one_of("kind", ByHandKind), _one_of("cause", ByHandCause))

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String, unique=True)
    kind: Mapped[ByHandKind] = mapped_column(String)
    # Why it is on the list. None: it is something that Segue never moves.
    cause: Mapped[ByHandCause | None] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    detail: Mapped[str] = mapped_column(String, default="")
    url: Mapped[str | None] = mapped_column(String)
    done: Mapped[bool] = mapped_column(default=False)


class Write(Base):
    __tablename__ = "writes"
    __table_args__ = (
        _one_of("kind", WriteKind),
        _one_of("state", WriteState),
        _one_of("error_kind", ErrorKind),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String, unique=True)
    kind: Mapped[WriteKind] = mapped_column(String)
    track_id: Mapped[int | None] = mapped_column(ForeignKey("tracks.id", ondelete="CASCADE"))
    list_id: Mapped[int | None] = mapped_column(ForeignKey("source_lists.id", ondelete="CASCADE"))
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"))
    state: Mapped[WriteState] = mapped_column(String, default="waiting")
    attempts: Mapped[int] = mapped_column(default=0)
    video_id: Mapped[str | None] = mapped_column(String)  # the video this write sent or used
    error_kind: Mapped[ErrorKind | None] = mapped_column(String)
    done_on: Mapped[date | None] = mapped_column(Date)


class LeftCopy(Base):
    """What an entry put into a playlist that its list has left since, for when it comes back."""

    __tablename__ = "left_copies"

    entry_id: Mapped[int] = mapped_column(
        ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True
    )
    playlist_id: Mapped[str] = mapped_column(String, primary_key=True)
    video_id: Mapped[str] = mapped_column(String)


class AllowanceDay(Base):
    __tablename__ = "allowance_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    searches: Mapped[int] = mapped_column(default=0)
    write_units: Mapped[int] = mapped_column(default=0)
    read_units: Mapped[int] = mapped_column(default=0)
    searches_spent: Mapped[int] = mapped_column(default=0)
    units_spent: Mapped[int] = mapped_column(default=0)
