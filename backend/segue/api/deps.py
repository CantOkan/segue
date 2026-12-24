"""Objects that API routes take from `app.state`."""

from typing import Annotated, Any, cast

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from segue.allowance.ledger import Allowance
from segue.api.shapes import Problem
from segue.clock import Clock
from segue.move.existing import ExistingPlaylists
from segue.move.forecast import Forecaster
from segue.reading import LibraryReading
from segue.signin import SignIns
from segue.targets.youtube import YouTube
from segue.worker.clean_up import CleanUps
from segue.worker.events import Events
from segue.worker.runner import Runner


def refusals(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """For the OpenAPI document: what a route can answer apart from its result."""
    return {status: {"model": Problem} for status in statuses}


def get_sign_ins(request: Request) -> SignIns:
    return cast(SignIns, request.app.state.sign_ins)


def get_sessions(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.sessions)


def get_reading(request: Request) -> LibraryReading:
    return cast(LibraryReading, request.app.state.reading)


def get_clock(request: Request) -> Clock:
    return cast(Clock, request.app.state.clock)


def get_allowance(request: Request) -> Allowance:
    return cast(Allowance, request.app.state.allowance)


def get_youtube(request: Request) -> YouTube:
    return cast(YouTube, request.app.state.youtube)


def get_events(request: Request) -> Events:
    return cast(Events, request.app.state.events)


def get_runner(request: Request) -> Runner:
    return cast(Runner, request.app.state.runner)


def get_clean_ups(request: Request) -> CleanUps:
    return cast(CleanUps, request.app.state.clean_ups)


def get_existing(request: Request) -> ExistingPlaylists:
    return cast(ExistingPlaylists, request.app.state.existing)


def get_forecaster(request: Request) -> Forecaster:
    return cast(Forecaster, request.app.state.forecaster)


SignInsDep = Annotated[SignIns, Depends(get_sign_ins)]
SessionsDep = Annotated[sessionmaker[Session], Depends(get_sessions)]
ReadingDep = Annotated[LibraryReading, Depends(get_reading)]
ClockDep = Annotated[Clock, Depends(get_clock)]
AllowanceDep = Annotated[Allowance, Depends(get_allowance)]
YouTubeDep = Annotated[YouTube, Depends(get_youtube)]
EventsDep = Annotated[Events, Depends(get_events)]
RunnerDep = Annotated[Runner, Depends(get_runner)]
CleanUpsDep = Annotated[CleanUps, Depends(get_clean_ups)]
ExistingDep = Annotated[ExistingPlaylists, Depends(get_existing)]
ForecasterDep = Annotated[Forecaster, Depends(get_forecaster)]
