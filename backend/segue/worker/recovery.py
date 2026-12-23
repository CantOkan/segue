"""Finding out whether a write reached the target although nobody saw a good answer.

A timeout, an answer that could not be read or a crash hides what happened. A write that was
sent once is therefore looked for before it is sent again.
"""

from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from segue.models import Match, SourceList, Write
from segue.targets.base import Target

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

    Counted by video, because two songs can share one.
    """
    return session.scalars(
        select(func.count())
        .select_from(Write)
        .join(Match, Match.track_id == Write.track_id)
        .where(Write.list_id == list_id, Match.video_id == video_id, FINISHED_ENTRY)
    ).one()


async def find_landed(
    sessions: sessionmaker[Session], target: Target, write_id: int
) -> Landed | None:
    """Look for an unfinished write on the target. None: it is not there."""
    with sessions() as session:
        write = session.get_one(Write, write_id)
        source = session.get(SourceList, write.list_id) if write.list_id is not None else None
        match = session.get(Match, write.track_id) if write.track_id is not None else None
        video_id = match.video_id if match is not None else None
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
        return None  # without a match nothing was ever sent
    if write.kind == "like":
        return Landed() if video_id in await target.liked_among([video_id]) else None
    if source is None or source.target_id is None:
        return None
    copies = await target.count_in_playlist(source.target_id, video_id)
    return Landed() if copies > finished else None
