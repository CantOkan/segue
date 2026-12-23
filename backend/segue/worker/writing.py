"""Sending a song's writes: the playlists it needs, its like, its playlist entries."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from segue.errors import ErrorKind, ServiceError
from segue.models import Entry, Match, SourceList, Write, WriteKind, WriteState
from segue.worker.context import RETRY_DELAYS, Context, PassEnded
from segue.worker.recovery import FINISHED_ENTRY, find_landed, finished_copies, reference
from segue.worker.status import UNFINISHED

_ENDS_THE_LIST: tuple[ErrorKind, ...] = ("playlist_full", "playlist_gone")


@dataclass(frozen=True)
class _Job:
    """One unfinished write and everything it needs, as the database has it now."""

    write_id: int
    kind: WriteKind
    attempts: int
    track_id: int  # the song being moved, also when the write makes a playlist for it
    video_id: str
    list_id: int
    entry_id: int | None
    appends: bool  # to a playlist that was there before the move
    playlist_id: str | None  # the target playlist, once it exists


class Writer:
    """Lives for one pass, and remembers for that long what the target playlists hold."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._contents: dict[int, list[str]] = {}  # by list ID; only the numbers matter

    async def write_song(self, track_id: int) -> set[ErrorKind]:
        """Send everything the song still needs. Returns the kinds of the failures."""
        failures: set[ErrorKind] = set()
        while (job := self._next(track_id)) is not None:
            kind = await self._write(job)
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
                attempts=write.attempts,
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
            if kind == "busy":
                kind = await self._look_once_more(job)
        if kind is not None:
            self._fail(job, kind)
        return kind

    async def _try(self, job: _Job) -> ErrorKind | None:
        """Send the write, unless it is there already."""
        try:
            if job.attempts > 0 and await self._landed(job):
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
            return error.kind
        return None

    async def _landed(self, job: _Job) -> bool:
        """Whether an earlier try reached the target after all; if so, the write is done."""
        context = self._context
        landed = await context.call(
            lambda: find_landed(context.sessions, context.target, job.write_id)
        )
        if landed is None:
            return False
        if job.kind == "entry":
            self._remember_landed(job)
        self._finish(job, "done", playlist_id=landed.playlist_id)
        return True

    async def _look_once_more(self, job: _Job) -> ErrorKind | None:
        """The last answer was "busy" as well, but the write may have landed all the same."""
        try:
            return None if await self._landed(job) else "busy"
        except ServiceError as error:
            return error.kind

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
        self._finish(job, "done", playlist_id=playlist_id)

    async def _like(self, job: _Job) -> None:
        context, target = self._context, self._context.target
        if job.attempts == 0:  # otherwise this was just asked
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
        contents = await self._contents_of(job.list_id, playlist_id)
        position: int | None = None
        if not job.appends:
            # The user may have removed songs by hand: never beyond the end.
            position = min(self._finished_before(job), len(contents))
        elif job.attempts == 0 and contents.count(job.video_id) > self._finished_copies(job):
            self._finish(job, "already_there")
            return
        target = self._context.target
        await self._send(job, lambda: target.add_to_playlist(playlist_id, job.video_id, position))
        self._finish(job, "done")
        contents.append(job.video_id)

    async def _send[T](self, job: _Job, request: Callable[[], Awaitable[T]]) -> T:
        try:
            return await self._context.call(request, before=lambda: self._mark_sending(job))
        except (ServiceError, PassEnded):
            self._set_state(job, "waiting")
            raise

    # ---- what the target playlists hold

    async def _contents_of(self, list_id: int, playlist_id: str) -> list[str]:
        if list_id not in self._contents:
            target = self._context.target
            self._contents[list_id] = await self._context.call(
                lambda: target.playlist_video_ids(playlist_id)
            )
        return self._contents[list_id]

    def _remember_landed(self, job: _Job) -> None:
        """Add the copy that landed unseen, unless the contents were read after it did."""
        contents = self._contents.get(job.list_id)
        if contents is not None and contents.count(job.video_id) <= self._finished_copies(job):
            contents.append(job.video_id)

    def _finished_copies(self, job: _Job) -> int:
        with self._context.sessions() as session:
            return finished_copies(session, job.list_id, job.video_id)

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
        with self._context.sessions.begin() as session:
            session.execute(
                update(Write)
                .where(Write.id == job.write_id)
                .values(state="sending", attempts=Write.attempts + 1)
            )

    def _set_state(self, job: _Job, state: WriteState) -> None:
        with self._context.sessions.begin() as session:
            session.execute(update(Write).where(Write.id == job.write_id).values(state=state))

    def _finish(
        self,
        job: _Job,
        state: WriteState,
        *,
        refused: bool = False,
        playlist_id: str | None = None,
    ) -> None:
        with self._context.sessions.begin() as session:
            session.execute(
                update(Write)
                .where(Write.id == job.write_id)
                .values(
                    state=state,
                    error_kind="already_there" if refused else None,
                    done_on=self._context.allowance.today(),
                )
            )
            if playlist_id is not None:
                session.execute(
                    update(SourceList)
                    .where(SourceList.id == job.list_id)
                    .values(target_id=playlist_id)
                )

    def _fail(self, job: _Job, kind: ErrorKind) -> None:
        """Mark what cannot be moved because of this failure."""
        if job.kind == "entry" and kind == "unknown":
            # Perhaps a position beyond the end, because the user removed songs just now.
            # Read the playlist again, or every later entry fails in the same way.
            self._contents.pop(job.list_id, None)
        failed = update(Write).where(Write.state.in_(UNFINISHED))
        if job.kind == "playlist":
            # The playlist itself stays waiting: the next song of the list tries again.
            failed = failed.where(
                Write.kind == "entry",
                Write.list_id == job.list_id,
                Write.track_id == job.track_id,
            )
        elif job.kind == "entry" and kind in _ENDS_THE_LIST:
            failed = failed.where(Write.kind == "entry", Write.list_id == job.list_id)
        else:
            failed = failed.where(Write.id == job.write_id)
        with self._context.sessions.begin() as session:
            songs = set(
                session.scalars(
                    failed.values(state="failed", error_kind=kind).returning(Write.track_id)
                )
            )
        others = sorted(track_id for track_id in songs if track_id not in (None, job.track_id))
        if others:
            self._context.settle(others)
