"""Copies in a playlist that no write of its list stands for, because the list was elsewhere.

Before the move has begun, the user can send a list to another playlist and back. Its entries start
over each time, so when the list is back, each of them has to find the copy it added before.
"""

from collections import Counter
from collections.abc import Collection, Sequence
from datetime import date
from itertools import batched

from sqlalchemy import ColumnElement, and_, delete, insert, literal, or_, select, update
from sqlalchemy.orm import Session

from segue.models import Entry, LeftCopy, Match, SourceList, Write
from segue.worker.recovery import FINISHED_ENTRY, MAY_HAVE_LANDED
from segue.worker.status import UNFINISHED

_CHUNK = 500
# Sent before, and with the video that the song has now. It landed if a copy is found.
_WAS_SENT: ColumnElement[bool] = and_(Write.attempts > 0, Write.video_id == Match.video_id)


def remember_copies(session: Session, list_id: int, playlist_id: str) -> None:
    """The list leaves this playlist: note the video that each entry put or found there, or tried
    to. Its song may have another one by the time the list is back.
    """
    copies = select(Write.entry_id, literal(playlist_id), Write.video_id).where(
        Write.list_id == list_id, Write.kind == "entry", Write.video_id.is_not(None)
    )
    session.execute(
        insert(LeftCopy)
        .prefix_with("OR REPLACE")
        .from_select(["entry_id", "playlist_id", "video_id"], copies)
    )


def forget_removed_videos(session: Session, video_ids: Collection[str]) -> None:
    """YouTube goes on listing these, but they are copies of nothing any more."""
    for chunk in batched(sorted(video_ids), _CHUNK):
        session.execute(delete(LeftCopy).where(LeftCopy.video_id.in_(chunk)))


def finish_what_is_there(
    session: Session, list_id: int, playlist_id: str, contents: Sequence[str], today: date
) -> set[int]:
    """Finish the entries whose copy this playlist, the target of their list, holds already.

    First what was noted when the list left it. Then, if the move made it for this list, any copy of
    the right video. What the user's own playlists hold is found entry by entry instead, because
    all songs that are finished here count as begun. Returns these songs.
    """
    left = Counter(contents)
    of_list = Write.list_id == list_id
    claimed = or_(FINISHED_ENTRY, MAY_HAVE_LANDED)
    left.subtract(session.scalars(select(Write.video_id).where(of_list, claimed)))
    found: dict[int, dict[str, object]] = {}
    songs: set[int] = set()

    def finish(write_id: int, track_id: int | None, video_id: str | None, was_sent: bool) -> bool:
        if write_id in found or track_id is None or video_id is None or left[video_id] <= 0:
            return False
        left[video_id] -= 1
        songs.add(track_id)
        found[write_id] = {
            "id": write_id,
            "state": "done" if was_sent else "already_there",
            "video_id": video_id,
            "error_kind": None,
            "done_on": today,
        }
        return True

    waiting = (
        select(Write.id, Write.track_id)
        .join(Entry, Entry.id == Write.entry_id)
        .where(of_list, Write.state.in_(UNFINISHED))
        .order_by(Entry.position)
    )
    noted = waiting.join(LeftCopy, LeftCopy.entry_id == Entry.id).where(
        LeftCopy.playlist_id == playlist_id
    )
    used = [
        entry_id
        for write_id, track_id, entry_id, video_id in session.execute(
            noted.add_columns(LeftCopy.entry_id, LeftCopy.video_id)
        )
        if finish(write_id, track_id, video_id, False)
    ]
    if session.get_one(SourceList, list_id).made_id == playlist_id:
        matched = waiting.join(Match, Match.track_id == Write.track_id).where(
            Match.state == "matched"
        )
        for write_id, track_id, video_id, was_sent in session.execute(
            matched.add_columns(Match.video_id, _WAS_SENT)
        ):
            finish(write_id, track_id, video_id, bool(was_sent))
    if found:
        session.execute(update(Write), list(found.values()))
    # Now the write tells it. If that copy is lost, the entry must not find the same note again.
    for chunk in batched(used, _CHUNK):
        session.execute(
            delete(LeftCopy).where(
                LeftCopy.playlist_id == playlist_id, LeftCopy.entry_id.in_(chunk)
            )
        )
    return songs
