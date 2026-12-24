"""What to move, how long that takes, and the limits it depends on."""

from fastapi import APIRouter

from segue.api.deps import (
    AllowanceDep,
    ExistingDep,
    ForecasterDep,
    SessionsDep,
    YouTubeDep,
    refusals,
)
from segue.api.shapes import DailyLimits, Plan, PlanRequest
from segue.errors import NotPossible
from segue.move.choice import save_choice
from segue.move.state import SIGN_IN, refuse_after_the_start
from segue.planner.estimate import songs_per_day

router = APIRouter(prefix="/api")


@router.get("/limits")
def limits(youtube: YouTubeDep, allowance: AllowanceDep) -> DailyLimits:
    return DailyLimits(
        searches_per_day=youtube.limits.searches_per_day,
        writes_per_day=youtube.limits.writes_per_day,
        songs_per_day=songs_per_day(youtube.limits),
        searches_left=allowance.searches_left(),
        writes_left=allowance.writes_left(),
        next_reset=allowance.next_reset(),
        list_size=youtube.limits.list_size,
    )


@router.post("/plan", responses=refusals(409, 422, 503))
async def plan(
    body: PlanRequest,
    sessions: SessionsDep,
    existing: ExistingDep,
    forecaster: ForecasterDep,
    youtube: YouTubeDep,
) -> Plan:
    """Save the choice and tell what it means."""
    refuse_after_the_start(sessions)
    playlists = None
    if any(one.mode == "append" for one in body.lists):
        playlists = await existing.read()
        if playlists is None:
            raise NotPossible(SIGN_IN["youtube"])
    saved = save_choice(sessions, body, playlists or [], forecaster)
    youtube.country = body.country
    return saved
