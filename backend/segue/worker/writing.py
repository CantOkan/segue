"""Sending a song's writes: the playlists it needs, its like, its playlist entries."""

from collections import Counter
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.orm import Session

from segue.errors import ErrorKind, ServiceError
from segue.models import Entry, Match, SourceList, Write, WriteKind, WriteState
from segue.ref_code import reference
from segue.worker.context import MAX_EQUAL_FAILURES, RETRY_DELAYS, Context, PassEnded
from segue.worker.recovery import (
    FINISHED_ENTRY,
    MAY_HAVE_LANDED,
    claimed_copies,
    find_landed,
    finished_copies,
    remember_made,
)
from segue.worker.status import UNFINISHED

_ENDS_THE_LIST: tuple[ErrorKind, ...] = ("playlist_full", "playlist_gone")
# After so many equal failures in a row, the rest of a list fails too. The songs in between that
# work would otherwise let one broken playlist use up every day's writes.
MAX_REFUSED_CREATIONS = 3
MAX_REFUSED_ENTRIES = 10
# "busy" is mostly an outage. That has to pause the move before it costs a list its other songs.
MAX_BUSY_SONGS = MAX_EQUAL_FAILURES + 1

# Sent before, and with the video that the song has now. It landed if a copy is found.
_WAS_SENT: ColumnElement[bool] = and_(Write.attempts > 0, Write.video_id == Match.video_id)


class _Outdated(Exception):
    """The job is not what is to be done any more: the user skipped the song, chose another video
    or gave the list another playlist, or the write turned out to be there already."""


@dataclass(frozen=True)
class _Job:
    """One unfinished write and everything it needs, as the database has it now."""

    write_id: int
    kind: WriteKind
    was_sent: bool  # sent before, and with the video the song has now (never for another one)
    track_id: int  # the song being moved, also when the write makes a playlist for it
    video_id: str
    list_id: int
    entry_id: int | None
    appends: bool  # to a playlist that was there before the move
    playlist_id: str | None  # the target playlist, once it exists


class Writer:
    """Lives for one pass, and remembers for that long what the target playlists hold."""

    def __init__(self, context: Context, created: Collection[str] = ()) -> None:
        self._context = context
        # Both by playlist ID. Of the contents only the numbers matter, not the order.
        self._contents: dict[str | None, list[str]] = {}
        self._untouched: set[str | None] = set()  # new ones to which no entry was added yet
        # By list ID and kind of write: the songs that failed in a row, and the kind of all these
        # failures.
        self._failures: dict[tuple[int, WriteKind], tuple[ErrorKind, list[int]]] = {}
        for playlist_id in created:  # that recovery found: new, and perhaps not visible yet
            self._remember_created(playlist_id)

    async def write_song(self, track_id: int) -> set[ErrorKind]:
        """Send everything the song still needs. Returns the kinds of the failures."""
        failures: set[ErrorKind] = set()
        while (job := self._next(track_id)) is not None:
            if self._context.allowance.writes_left() == 0:
                raise PassEnded("allowance", "allowance")  # before looking anything up
            try:
                kind = await self._write(job)
            except _Outdated:
                continue  # with what is to be done now
            if kind is not None:
                failures.add(kind)
        return failures

    # ---- what comes next

    def _next(self, track_id: int) -> _Job | None:
        """The missing playlists first, then the like, then the entries.

        Read fresh every time, because the user can skip the song or change its match.
        """
        with self._context.sessions() as session:
            match = session.get(Match, track_id)
            if match is None or match.state != "matched":
                return None
            if match.video_id is None:
                raise RuntimeError("a matched song has no video")
            rows = session.execute(
                select(Write, SourceList)
                .join(SourceList, SourceList.id == Write.list_id)
                .outerjoin(Entry, Entry.id == Write.entry_id)
                .where(Write.track_id == track_id, Write.state.in_(UNFINISHED))
                .order_by(Write.kind != "like", Write.list_id, Entry.position)
            ).all()
            if not rows:
                return None
            write, source = rows[0]
            for entry, entry_list in rows:
                if entry.kind == "entry" and entry_list.target_id is None:
                    creation = self._creation(session, entry_list.id)
                    if creation is not None:
                        write, source = creation, entry_list
                        break
            return _Job(
                write_id=write.id,
                kind=write.kind,
                was_sent=write.attempts > 0
                and (write.kind == "playlist" or write.video_id == match.video_id),
                track_id=track_id,
                video_id=match.video_id,
                list_id=source.id,
                entry_id=write.entry_id,
                appends=source.mode == "append",
                playlist_id=source.target_id,
            )

    @staticmethod
    def _creation(session: Session, list_id: int) -> Write | None:
        return session.scalars(
            select(Write).where(
                Write.kind == "playlist", Write.list_id == list_id, Write.state.in_(UNFINISHED)
            )
        ).one_or_none()

    # ---- one write, until it is finished or has failed

    async def _write(self, job: _Job) -> ErrorKind | None:
        """Returns why the write failed, or None if it did not."""
        for delay in RETRY_DELAYS:
            kind = await self._try(job)
            if kind != "busy":
                break
            await self._context.sleep(delay)
            now = self._next(job.track_id)
            if now is None or now.write_id != job.write_id:
                return None  # the user changed something: start again from there
            job = now
        else:
            kind = await self._try(job)
        if kind in ("busy", "unknown"):
            kind = await self._look_once_more(job, kind)
        return kind if kind is not None and self._fail(job, kind) else None

    async def _try(self, job: _Job) -> ErrorKind | None:
        """Send the write, unless it is there already."""
        try:
            if job.was_sent and await self._landed(job):
                return None
            if job.kind == "playlist":
                await self._create_playlist(job)
            elif job.kind == "like":
                await self._like(job)
            else:
                await self._add_entry(job)
        except ServiceError as error:
            if error.kind == "already_there" and job.kind != "playlist":
                self._finish(job, "already_there", refused=True)
                return None
            return self._meaning(job, error)
        return None

    def _meaning(self, job: _Job, error: ServiceError) -> ErrorKind:
        """A playlist that was created just now may not be found or listed for a moment."""
        is_too_early = job.kind == "entry" and job.playlist_id in self._untouched
        return "busy" if error.kind == "playlist_gone" and is_too_early else error.kind

    async def _landed(self, job: _Job) -> bool:
        """Whether an earlier try reached the target after all; if so, the write is done."""
        context = self._context
        landed = await context.call(
            lambda: find_landed(context.sessions, context.target, job.write_id),
            playlist_id=job.playlist_id,
        )
        if landed is None:
            return False
        if job.kind == "entry":
            self._remember_landed(job)
        elif landed.playlist_id is not None:
            self._remember_created(landed.playlist_id)
        self._finish(job, "done", made=landed.playlist_id)
        return True

    async def _look_once_more(self, job: _Job, kind: ErrorKind) -> ErrorKind | None:
        """No good answer came to the last try, but the write may have landed all the same."""
        try:
            return None if await self._landed(job) else kind
        except ServiceError as error:
            found = self._meaning(job, error)
            return found if found in _ENDS_THE_LIST else kind

    # ---- the three kinds

    async def _create_playlist(self, job: _Job) -> None:
        with self._context.sessions() as session:
            source = session.get_one(SourceList, job.list_id)
        line = f"Moved with Segue {reference(source.ref_code)}"
        description = f"{source.description}\n\n{line}" if source.description.strip() else line
        target = self._context.target
        playlist_id = await self._send(
            job, lambda: target.create_playlist(source.name, description)
        )
        self._remember_created(playlist_id)
        self._finish(job, "done", made=playlist_id)

    async def _like(self, job: _Job) -> None:
        context, target = self._context, self._context.target
        if not job.was_sent:  # otherwise this was just asked
            liked = await context.call(lambda: target.liked_among([job.video_id]))
            if job.video_id in liked:
                self._finish(job, "already_there")
                return
        await self._send(job, lambda: target.like(job.video_id))
        self._finish(job, "done")

    async def _add_entry(self, job: _Job) -> None:
        playlist_id = job.playlist_id
        if playlist_id is None:
            raise ServiceError("playlist_gone", "This list has no playlist on YouTube.")
        contents = await self._contents_of(job, playlist_id)
        if not job.was_sent and contents.count(job.video_id) > self._claimed_copies(job):
            self._finish(job, "already_there")
            return
        position: int | None = None
        if not job.appends:
            # The user may have removed songs by hand: never beyond the end.
            position = min(self._finished_before(job), len(contents))
        target = self._context.target
        await self._send(job, lambda: target.add_to_playlist(playlist_id, job.video_id, position))
        self._finish(job, "done")
        contents.append(job.video_id)

    async def _send[T](self, job: _Job, request: Callable[[], Awaitable[T]]) -> T:
        try:
            return await self._context.call(
                request, playlist_id=job.playlist_id, before=lambda: self._mark_sending(job)
            )
        except (ServiceError, PassEnded):
            with self._context.sessions.begin() as session:
                _put_back(session, job)
            raise

    # ---- what the target playlists hold

    async def _contents_of(self, job: _Job, playlist_id: str) -> list[str]:
        if playlist_id not in self._contents:
            target = self._context.target
            self._contents[playlist_id] = await self._context.call(
                lambda: target.playlist_video_ids(playlist_id), playlist_id=playlist_id
            )
            if not job.appends and self._accept_what_is_there(job.list_id, playlist_id):
                raise _Outdated  # this entry may be among them
        return self._contents[playlist_id]

    def _accept_what_is_there(self, list_id: int, playlist_id: str) -> bool:
        """Finish all entries of a list that its own playlist holds without Segue knowing it: the
        list went to another playlist for a while. Returns whether there are any.

        All at once, because the position of an entry follows from those before it.
        """
        left = Counter(self._contents[playlist_id])
        with self._context.sessions.begin() as session:
            result = session.execute(  # first, for the lock (see _put_back)
                update(SourceList)
                .where(SourceList.id == list_id, SourceList.target_id == playlist_id)
                .values(target_id=playlist_id)
            )
            if result.rowcount != 1:  # type: ignore[attr-defined]
                raise _Outdated
            of_list = Write.list_id == list_id
            claimed = or_(FINISHED_ENTRY, MAY_HAVE_LANDED)
            left.subtract(session.scalars(select(Write.video_id).where(of_list, claimed)))
            waiting = session.execute(
                select(Write.id, Write.track_id, Match.video_id, _WAS_SENT)
                .join(Match, Match.track_id == Write.track_id)
                .join(Entry, Entry.id == Write.entry_id)
                .where(of_list, Write.state.in_(UNFINISHED), Match.state == "matched")
                .order_by(Entry.position)
            )
            found: list[dict[str, object]] = []
            songs: set[int] = set()
            for write_id, track_id, video_id, was_sent in waiting:
                if track_id is None or video_id is None or left[video_id] <= 0:
                    continue
                left[video_id] -= 1
                songs.add(track_id)
                found.append(
                    {
                        "id": write_id,
                        "state": "done" if was_sent else "already_there",
                        "video_id": video_id,
                        "error_kind": None,
                        "done_on": self._context.allowance.today(),
                    }
                )
            if found:
                session.execute(update(Write), found)
        self._context.settle(sorted(songs))
        return bool(found)

    def _remember_created(self, playlist_id: str) -> None:
        """A new playlist holds nothing of its list yet, so there is no need to read it."""
        self._contents[playlist_id] = []
        self._untouched.add(playlist_id)

    def _remember_landed(self, job: _Job) -> None:
        """Add the copy that landed unseen, unless the contents were read after it did."""
        contents = self._contents.get(job.playlist_id)
        if contents is not None and contents.count(job.video_id) <= self._finished_copies(job):
            contents.append(job.video_id)

    def _finished_copies(self, job: _Job) -> int:
        with self._context.sessions() as session:
            return finished_copies(session, job.list_id, job.video_id)

    def _claimed_copies(self, job: _Job) -> int:
        with self._context.sessions() as session:
            return claimed_copies(session, job.list_id, job.video_id)

    def _finished_before(self, job: _Job) -> int:
        """How many entries before this one are in the playlist."""
        with self._context.sessions() as session:
            place = select(Entry.position).where(Entry.id == job.entry_id).scalar_subquery()
            return session.scalars(
                select(func.count())
                .select_from(Write)
                .join(Entry, Entry.id == Write.entry_id)
                .where(Write.list_id == job.list_id, Entry.position < place, FINISHED_ENTRY)
            ).one()

    # ---- saving

    def _mark_sending(self, job: _Job) -> None:
        """The last look at what the user decided: an outdated job is not sent."""
        with self._context.sessions.begin() as session:
            session.execute(  # first, for the lock (see _put_back)
                update(Write)
                .where(Write.id == job.write_id)
                .values(
                    state="sending",
                    attempts=Write.attempts + 1,
                    video_id=None if job.kind == "playlist" else job.video_id,
                )
            )
            match = session.get(Match, job.track_id)
            if match is None or match.state != "matched" or _is_outdated(session, job):
                raise _Outdated  # which undoes the change

    def _finish(
        self,
        job: _Job,
        state: WriteState,
        *,
        refused: bool = False,
        made: str | None = None,
    ) -> None:
        """Save a good end, unless the user chose another video or playlist meanwhile: then that
        is still to be sent. `made`: the playlist that this write created."""
        if job.kind == "entry":
            self._untouched.discard(job.playlist_id)
            self._failures.pop((job.list_id, "entry"), None)
        with self._context.sessions.begin() as session:
            _put_back(session, job)
            if job.kind != "playlist" and _is_outdated(session, job):
                _forget_video(session, job)
                return
            session.execute(
                update(Write)
                .where(Write.id == job.write_id)
                .values(
                    state=state,
                    video_id=None if job.kind == "playlist" else job.video_id,
                    error_kind="already_there" if refused else None,
                    done_on=self._context.allowance.today(),
                )
            )
            if made is not None:
                remember_made(session, job.list_id, made)

    def _fail(self, job: _Job, kind: ErrorKind) -> bool:
        """Mark what cannot be moved because of this failure.

        False if the user chose another video or playlist meanwhile: then it has not failed yet.
        """
        if job.kind == "entry" and kind == "unknown":
            # Perhaps a position beyond the end, because the user removed songs just now.
            # Read the playlist again, or every later entry fails in the same way.
            self._contents.pop(job.playlist_id, None)
        failed = update(Write).where(Write.state.in_(UNFINISHED))
        with self._context.sessions.begin() as session:
            _put_back(session, job)
            if _is_outdated(session, job):
                _forget_video(session, job)
                return False
            if job.kind == "like":
                failed = failed.where(Write.id == job.write_id)
            elif self._ends_the_list(job, kind):
                failed = failed.where(Write.kind == "entry", Write.list_id == job.list_id)
            elif job.kind == "entry":
                failed = failed.where(Write.id == job.write_id)
            else:
                failed = failed.where(
                    Write.kind == "entry",
                    Write.list_id == job.list_id,
                    Write.track_id == job.track_id,
                )
            # A playlist that could not be created stays waiting: the next song of its list, or
            # Retry, tries again.
            songs = set(
                session.scalars(
                    failed.values(state="failed", error_kind=kind).returning(Write.track_id)
                )
            )
        others = sorted(track_id for track_id in songs if track_id not in (None, job.track_id))
        if others:
            self._context.settle(others)
        return True

    def _ends_the_list(self, job: _Job, kind: ErrorKind) -> bool:
        """Count a failed entry or creation. True if the rest of its list fails with it."""
        if kind in _ENDS_THE_LIST:
            return True
        last, songs = self._failures.pop((job.list_id, job.kind), (kind, []))
        songs = [*songs, job.track_id] if last == kind else [job.track_id]
        if kind == "busy":  # a repeated song counts once, as it does for the pause
            is_over = len(set(songs)) >= MAX_BUSY_SONGS
        elif job.kind == "playlist":
            is_over = len(songs) >= MAX_REFUSED_CREATIONS
        else:
            is_over = len(songs) >= MAX_REFUSED_ENTRIES
        if not is_over:
            self._failures[job.list_id, job.kind] = (kind, songs)
        return is_over


def _put_back(session: Session, job: _Job) -> None:
    """Back to waiting. Writing first takes SQLite's write lock, so that nobody can change the
    match between a look at it and the commit."""
    session.execute(update(Write).where(Write.id == job.write_id).values(state="waiting"))


def _forget_video(session: Session, job: _Job) -> None:
    """What this write sent is not what the song needs now, so it does not count for it."""
    session.execute(update(Write).where(Write.id == job.write_id).values(video_id=None))


def _is_outdated(session: Session, job: _Job) -> bool:
    """Whether the song has another video now, or its list another playlist."""
    match = session.get(Match, job.track_id)
    source = session.get_one(SourceList, job.list_id)
    has_other_video = match is None or match.video_id != job.video_id
    return has_other_video or source.target_id != job.playlist_id
