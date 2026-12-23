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
from segue.targets.base import Target
from segue.worker.context import RETRY_DELAYS, Context

# An entry that put a copy of its video into the playlist, or found one that was there.
# A repeat that YouTube refused (already_there with an error_kind) added no copy.
FINISHED_ENTRY: ColumnElement[bool] = and_(
    Write.kind == "entry",
    or_(
        Write.state == "done",
        and_(Write.state == "already_there", Write.error_kind.is_(None)),
    ),
)


@dataclass(frozen=True)
class Landed:
    """A write that did reach the target."""

    playlist_id: str | None = None  # of a playlist that was created


def reference(ref_code: str) -> str:
    """The text that marks a playlist as made for one list of this move."""
    return f"(ref {ref_code})"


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


async def find_landed(
    sessions: sessionmaker[Session],
    target: Target,
    write_id: int,
    wanted: str | None = None,
) -> Landed | None:
    """Look for an unfinished write on the target. None: it is not there.

    It looks for the video that the write used. If `wanted` is given and the write used
    another video, nothing of what is wanted was sent.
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
    if video_id is None or (wanted is not None and video_id != wanted):
        return None  # nothing of this video was sent
    if write.kind == "like":
        return Landed() if video_id in await target.liked_among([video_id]) else None
    if source is None or source.target_id is None:
        return None
    copies = await target.count_in_playlist(source.target_id, video_id)
    return Landed() if copies > finished else None


async def recover(context: Context) -> None:
    """Settle every write that was being sent when the process died.

    Afterwards each of them is `done` or `waiting`, never `sending`: positions in new playlists
    count finished entries, so they must be right before anything is sent. Whatever ends the
    pass (the allowance, a signed-out account) comes out as `PassEnded` and leaves the rest
    as it is. A target that stays busy raises its `ServiceError`.
    """
    with context.sessions() as session:
        found = session.execute(
            select(Write.id, Write.kind).where(Write.state == "sending").order_by(Write.id)
        ).all()
    # Playlists first: entries need the playlist's ID.
    for write_id, kind in sorted(found, key=lambda row: row.kind != "playlist"):
        if kind == "like":
            _back_to_waiting(context.sessions, write_id)  # the worker asks before each like
        else:
            await _settle(context, write_id)


async def _settle(context: Context, write_id: int) -> None:
    with context.sessions() as session:
        write = session.get_one(Write, write_id)
        match = session.get(Match, write.track_id) if write.track_id is not None else None
        video_id = write.video_id
        is_stale = write.kind == "entry" and (
            video_id is None
            or match is None
            or match.state != "matched"
            or match.video_id != video_id
        )
        list_id = write.list_id
    if is_stale:  # the user chose another video: what was sent does not count
        _back_to_waiting(context.sessions, write_id, forget_video=True)
        return
    try:
        landed = await _look(context, write_id)
    except ServiceError as error:
        if error.kind != "playlist_gone":
            raise
        landed = None  # the normal flow fails the entry with the right reason
    if landed is None:
        _back_to_waiting(context.sessions, write_id)
        return
    with context.sessions.begin() as session:
        result = session.execute(
            update(Write)
            .where(Write.id == write_id, Write.state == "sending")
            .values(state="done", error_kind=None, done_on=context.allowance.today())
        )
        if landed.playlist_id is not None and result.rowcount == 1:  # type: ignore[attr-defined]
            session.execute(
                update(SourceList)
                .where(SourceList.id == list_id)
                .values(target_id=landed.playlist_id)
            )


async def _look(context: Context, write_id: int) -> Landed | None:
    """`find_landed`, with the worker's waits when the target is busy."""
    delays = iter(RETRY_DELAYS)
    while True:
        try:
            return await context.call(
                lambda: find_landed(context.sessions, context.target, write_id)
            )
        except ServiceError as error:
            delay = next(delays, None)
            if error.kind != "busy" or delay is None:
                raise
        await context.sleep(delay)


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
