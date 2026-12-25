import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select

from segue.allowance.ledger import Allowance
from segue.api import attention, connect, library, migration, plan
from segue.api.connect import hide_callback_queries
from segue.api.shapes import Health, Problem
from segue.clock import Clock, Sleep, utc_now
from segue.config import Settings
from segue.crypto import Vault
from segue.db import open_database
from segue.errors import NotPossible, NotThere, ServiceError, Unusable
from segue.guard import Guard
from segue.interface import AnswerHeaders, add_interface, crashed
from segue.models import Migration
from segue.move.existing import ExistingPlaylists
from segue.move.forecast import Forecaster
from segue.reading import LibraryReading
from segue.signin import SignIns
from segue.sources.spotify import Spotify
from segue.targets.youtube import YOUTUBE_LIMITS, YouTube
from segue.worker.clean_up import CleanUps
from segue.worker.events import Events
from segue.worker.runner import Runner

# Errors with a message for the user, and the status that carries it.
_REFUSALS: dict[type[Exception], int] = {
    NotPossible: 409,
    NotThere: 404,
    Unusable: 422,
    ServiceError: 503,
}


def create_app(
    settings: Settings,
    *,
    clock: Clock = utc_now,
    sleep: Sleep = asyncio.sleep,
    http: httpx.AsyncClient | None = None,
) -> FastAPI:
    hide_callback_queries()
    hide_good_health()
    vault = Vault(settings)
    sessions = open_database(settings.data_dir / "segue.db")
    own_http = http is None
    client = httpx.AsyncClient(timeout=30) if http is None else http
    with sessions() as session:
        country = session.scalars(select(Migration.country)).one()

    sign_ins = SignIns(settings, sessions, vault, client, clock)
    spotify = Spotify(settings, sign_ins, client, sleep)
    allowance = Allowance(sessions, YOUTUBE_LIMITS, clock)
    youtube = YouTube(settings, sign_ins, allowance, client, country)
    existing = ExistingPlaylists(sessions, youtube, clock)
    reading = LibraryReading(sessions, spotify, sign_ins, existing)
    events = Events()
    runner = Runner(sessions, youtube, allowance, clock, sleep, events, source=spotify)
    clean_ups = CleanUps(sessions, sign_ins, clock)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        worker = asyncio.create_task(runner.run_forever())
        try:
            yield
        finally:
            events.close()
            worker.cancel()
            try:
                with contextlib.suppress(asyncio.CancelledError):
                    await worker
            finally:
                await reading.aclose()
                await clean_ups.aclose()  # it still needs the sign-ins and the client
                await sign_ins.aclose()
                if own_http:
                    await client.aclose()
                sessions.kw["bind"].dispose()

    app = FastAPI(title="Segue", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.vault = vault
    app.state.clock = clock
    app.state.sleep = sleep
    app.state.http = client
    app.state.sign_ins = sign_ins
    app.state.reading = reading
    app.state.allowance = allowance
    app.state.youtube = youtube
    app.state.events = events
    app.state.runner = runner
    app.state.existing = existing
    app.state.clean_ups = clean_ups
    app.state.forecaster = Forecaster(youtube.limits, allowance, clock)
    app.add_middleware(Guard, port=settings.port)
    app.add_middleware(AnswerHeaders)  # the last one added is the outermost
    add_routes(app)
    add_interface(app, settings.interface_dir)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(Exception, crashed)
    for error in _REFUSALS:
        app.add_exception_handler(error, _refused)
    return app


def add_routes(app: FastAPI) -> None:
    for router in (
        connect.router,
        library.router,
        plan.router,
        migration.router,
        attention.router,
    ):
        app.include_router(router)
    app.add_api_route("/api/health", health)


def health() -> Health:
    return Health(ok=True)


class _HideGoodHealth(logging.Filter):
    """Docker asks every minute, and what went wrong would be lost among the good answers."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        return not (isinstance(args, tuple) and args[2:3] + args[4:5] == ("/api/health", 200))


def hide_good_health() -> None:
    """Keep the answers of the health check out of uvicorn's access log. Safe to call again."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(one, _HideGoodHealth) for one in access.filters):
        access.addFilter(_HideGoodHealth())


async def _invalid_request(_request: Request, _error: Exception) -> JSONResponse:
    # FastAPI's default answer repeats the input it refused, which can be a client secret.
    return JSONResponse(
        {"detail": "Something in this request is missing or not valid."}, status_code=422
    )


async def _refused(_request: Request, error: Exception) -> JSONResponse:
    status = next(code for kind, code in _REFUSALS.items() if isinstance(error, kind))
    moment = error.starts_again_at if isinstance(error, ServiceError) else None
    problem = Problem(detail=str(error), starts_again_at=moment)
    return JSONResponse(problem.model_dump(mode="json", exclude_none=True), status_code=status)
