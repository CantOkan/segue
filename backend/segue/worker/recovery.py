"""Finding out whether a write reached the target although nobody saw a good answer.

A timeout, an answer that could not be read or a crash hides what happened. A write that was
sent once is therefore looked for before it is sent again, and after a crash every write that
was being sent is settled first (`recover`).
"""

from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.errors import ServiceError
from segue.models import Match, SourceList, Write
from segue.ref_code import reference
from segue.targets.base import Target
from segue.worker.context import Context

# An entry that put a copy of its video into the playlist, or found one that was there.
# A repeat that YouTube refused (already_there with an error_kind) added no copy.
FINISHED_ENTRY: ColumnElement[bool] = and_(
    Write.kind == "entry",
    or_(
        Write.state == "done",
        and_(Write.state == "already_there", Write.error_kind.is_(None)),
    ),
)
# An entry that was sent and failed. It may have landed all the same, so a copy that is found
# may be its own: no other entry may count that one.
MAY_HAVE_LANDED: ColumnElement[bool] = and_(
    Write.kind == "entry", Write.state == "failed", Write.attempts > 0
)


@dataclass(frozen=True)
class Landed:
    """A write that did reach the target."""

    playlist_id: str | None = None  # of a playlist that was created


def finished_copies(session: Session, list_id: int, video_id: str) -> int:
    """How many copies of a video this list's finished entries stand for.

    Counted by video, because two songs can share one. The video is the one each write used,
    not the one its song has now: the user may have chosen another one since.
    """
    return session.scalars(
        select(func.count())
        .select_from(Write)
        .where(Write.list_id == list_id, Write.video_id == video_id, FINISHED_ENTRY)
    ).one()


def claimed_copies(session: Session, list_id: int, video_id: str) -> int:
    """The finished copies and those that may belong to failed entries."""
    return session.scalars(
        select(func.count())
        .select_from(Write)
        .where(
            Write.list_id == list_id,
            Write.video_id == video_id,
            or_(FINISHED_ENTRY, MAY_HAVE_LANDED),
        )
    ).one()


def remember_made(session: Session, list_id: int, playlist_id: str) -> None:
    """The move made this playlist for the list, whose songs go there from now on."""
    session.execute(
        update(SourceList)
        .where(SourceList.id == list_id)
        .values(target_id=playlist_id, made_id=playlist_id)
    )


async def find_landed(
    sessions: sessionmaker[Session], target: Target, write_id: int
) -> Landed | None:
    """Look for an unfinished write on the target. None: it is not there.

    It looks for the video that the write used, which may not be its song's video any more.
    """
    with sessions() as session:
        write = session.get_one(Write, write_id)
        source = session.get(SourceList, write.list_id) if write.list_id is not None else None
        video_id = write.video_id
        finished = (
            finished_copies(session, source.id, video_id)
            if write.kind == "entry" and source is not None and video_id is not None
            else 0
        )
    if write.kind == "playlist":
        if source is None:
            return None
        mark = reference(source.ref_code)
        for playlist in await target.playlists():
            if mark in playlist.description:
                return Landed(playlist.id)
        return None
    if video_id is None:
        return None  # nothing of this video was sent
    if write.kind == "like":
        return Landed() if video_id in await target.liked_among([video_id]) else None
    if source is None or source.target_id is None:
        return None
    copies = await target.count_in_playlist(source.target_id, video_id)
    return Landed() if copies > finished else None


async def recover(context: Context) -> set[str]:
    """Settle every write that was being sent when the process died.

    Afterwards each of them is `done` or `waiting`, never `sending`: positions in new playlists
    count finished entries, so they must be right before anything is sent. Whatever ends the
    pass (the allowance, a signed-out account, a pause) comes out as `PassEnded` and leaves the
    rest as it is. A target that stays busy raises its `ServiceError`. Any other failure of a
    lookup, also a single playlist that stays busy, puts the write back to `waiting`: the normal
    flow looks for it again, and fails it with the right reason.

    Returns the playlists that were found here, so that the worker knows that they are new.
    """
    with context.sessions() as session:
        found = session.execute(
            select(Write.id, Write.kind).where(Write.state == "sending").order_by(Write.id)
        ).all()
    created: set[str] = set()
    # Playlists first: entries need the playlist's ID.
    for write_id, kind in sorted(found, key=lambda row: row.kind != "playlist"):
        if kind == "like":
            _back_to_waiting(context.sessions, write_id)  # the worker asks before each like
        else:
            playlist_id = await _settle(context, write_id)
            if playlist_id is not None:
                created.add(playlist_id)
    return created


async def _settle(context: Context, write_id: int) -> str | None:
    """Returns the playlist if the write was its creation, and that turned out to be done."""
    with context.sessions() as session:
        write = session.get_one(Write, write_id)
        match = session.get(Match, write.track_id) if write.track_id is not None else None
        source = session.get(SourceList, write.list_id) if write.list_id is not None else None
        playlist_id = source.target_id if source is not None else None
        video_id = write.video_id
        list_id = write.list_id
        is_entry = write.kind == "entry"
        # The user chose another video: what was sent does not count for the song.
        is_stale = is_entry and (video_id is None or match is None or match.video_id != video_id)
    if is_stale:
        _back_to_waiting(context.sessions, write_id, forget_video=True)
        return None
    try:
        landed = await context.retry_while_busy(
            lambda: context.call(
                lambda: find_landed(context.sessions, context.target, write_id),
                playlist_id=playlist_id,
            )
        )
    except ServiceError as error:
        if error.kind == "busy" and (not is_entry or await _is_outage(context)):
            raise
        landed = None  # the normal flow fails the write with the right reason
    if landed is None:
        _back_to_waiting(context.sessions, write_id)
        return None
    with context.sessions.begin() as session:
        result = session.execute(  # first, for the lock: nobody can change the match meanwhile
            update(Write)
            .where(Write.id == write_id, Write.state == "sending")
            .values(state="done", error_kind=None, done_on=context.allowance.today())
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            return None
        match = session.get(Match, match.track_id) if match is not None else None
        if is_entry and (match is None or match.video_id != video_id):
            # Chosen again while the target was asked: that video has to be sent.
            session.execute(
                update(Write).where(Write.id == write_id).values(state="waiting", video_id=None)
            )
            return None
        if landed.playlist_id is not None and list_id is not None:
            remember_made(session, list_id, landed.playlist_id)
    return landed.playlist_id


async def _is_outage(context: Context) -> bool:
    """Whether the target is busy with everything, and not only with one playlist."""
    try:
        await context.call(context.target.playlists)
    except ServiceError as error:
        return error.kind == "busy"
    return False


def _back_to_waiting(
    sessions: sessionmaker[Session], write_id: int, *, forget_video: bool = False
) -> None:
    values: dict[str, object] = {"state": "waiting"}
    if forget_video:
        values["video_id"] = None
    with sessions.begin() as session:
        session.execute(
            update(Write).where(Write.id == write_id, Write.state == "sending").values(values)
        )
