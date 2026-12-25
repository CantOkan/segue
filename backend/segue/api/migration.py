"""The move: its state, its shelf, its end, and everything that starts or stops it."""

import asyncio
from collections.abc import AsyncIterable

from fastapi import APIRouter
from fastapi.sse import EventSourceResponse
from pydantic import TypeAdapter

from segue.api.deps import (
    AllowanceDep,
    CleanUpsDep,
    ClockDep,
    EventsDep,
    ExistingDep,
    ForecasterDep,
    RunnerDep,
    SessionsDep,
    refusals,
)
from segue.api.shapes import (
    AppearedAnswer,
    Consent,
    FinishResult,
    MoveEvent,
    MoveInfo,
    Shelf,
    SongTest,
    StateEvent,
)
from segue.errors import NotPossible
from segue.move import state
from segue.move.info import move_info
from segue.move.shelf import read_shelf
from segue.move.song_test import read_song_test
from segue.worker.clean_up import MoveUnderWay, RestartNeeded

IDLE_WITHIN = 20  # seconds that the worker gets for its last step before the clean-up
_STILL_BUSY = "The worker is still finishing its last step. Try again in a minute."

router = APIRouter(prefix="/api")
_event: TypeAdapter[MoveEvent] = TypeAdapter(MoveEvent)


@router.get("/migration")
async def migration(sessions: SessionsDep, runner: RunnerDep) -> MoveInfo:
    return move_info(sessions, runner.waiting_for, runner.latest)


@router.get("/migration/shelf")
def shelf(sessions: SessionsDep, allowance: AllowanceDep, forecaster: ForecasterDep) -> Shelf:
    return read_shelf(sessions, allowance, forecaster)


@router.get("/migration/test")
def song_test(sessions: SessionsDep) -> SongTest:
    return read_song_test(sessions)


@router.post("/migration/test", responses=refusals(409, 422))
async def test(body: Consent, sessions: SessionsDep, runner: RunnerDep) -> MoveInfo:
    state.start_test(sessions, body.version)
    return _changed(sessions, runner)


@router.post("/migration/test/answer", responses=refusals(409, 422))
async def answer(body: AppearedAnswer, sessions: SessionsDep, runner: RunnerDep) -> MoveInfo:
    state.answer_test(sessions, body.appeared)
    return _changed(sessions, runner)


@router.post("/migration/start", responses=refusals(409, 422))
async def start(
    sessions: SessionsDep, runner: RunnerDep, clock: ClockDep, body: Consent | None = None
) -> MoveInfo:
    """Start the move, or check a finished one again. For that, nothing has to be sent.

    The check adds what is new on Spotify since the move: songs in the lists that were moved, and
    whole playlists if every playlist was chosen.
    """
    state.start(sessions, clock(), body.version if body else None)
    return _changed(sessions, runner)


@router.post("/migration/pause", responses=refusals(409))
async def pause(sessions: SessionsDep, runner: RunnerDep) -> MoveInfo:
    state.pause(sessions)
    return _changed(sessions, runner)


@router.post("/migration/resume", responses=refusals(409))
async def resume(sessions: SessionsDep, runner: RunnerDep) -> MoveInfo:
    state.resume(sessions)
    return _changed(sessions, runner)


def _changed(sessions: SessionsDep, runner: RunnerDep) -> MoveInfo:
    """Tell the worker and every open page. A pause, too, ends the worker's wait for tomorrow."""
    runner.announce()
    runner.wake()
    return move_info(sessions, runner.waiting_for, runner.latest)


@router.get("/migration/events", response_class=EventSourceResponse)
async def watch(
    events: EventsDep, sessions: SessionsDep, runner: RunnerDep
) -> AsyncIterable[MoveEvent]:
    """The state as it is now, and then everything that changes.

    FastAPI adds a comment line whenever nothing was sent for 15 seconds.
    """
    changes = events.subscribe()  # before the state is read, so that no change is missed
    now = move_info(sessions, runner.waiting_for, runner.latest)
    yield StateEvent(type="state", state=now.state, reason=now.pause_reason)
    async for change in changes:
        yield _event.validate_python(change)


@router.post("/finish", responses=refusals(409))
async def finish(
    sessions: SessionsDep, runner: RunnerDep, clean_ups: CleanUpsDep, existing: ExistingDep
) -> FinishResult:
    """End the move, take back the access to Google and delete everything from YouTube."""
    state.refuse_while_active(sessions)
    try:
        async with asyncio.timeout(IDLE_WITHIN):  # after a pause it can still be saving
            await runner.idle()
    except TimeoutError:
        raise NotPossible(_STILL_BUSY) from None
    restart_needed = False
    try:
        was_revoked = await clean_ups.run()
    except MoveUnderWay:  # started again meanwhile
        raise NotPossible(state.PAUSE_FIRST) from None
    except RestartNeeded as done:
        was_revoked, restart_needed = done.access_revoked, True
    existing.forget()
    runner.announce()
    return FinishResult(google_access_revoked=was_revoked, restart_needed=restart_needed)
