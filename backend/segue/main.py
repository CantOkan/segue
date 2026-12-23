import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from segue.api import connect, library
from segue.api.connect import hide_callback_queries
from segue.clock import Clock, Sleep, utc_now
from segue.config import Settings
from segue.crypto import Vault
from segue.db import open_database
from segue.guard import Guard
from segue.reading import LibraryReading
from segue.signin import SignIns
from segue.sources.spotify import Spotify


def create_app(
    settings: Settings,
    *,
    clock: Clock = utc_now,
    sleep: Sleep = asyncio.sleep,
    http: httpx.AsyncClient | None = None,
) -> FastAPI:
    hide_callback_queries()
    vault = Vault(settings)
    sessions = open_database(settings.data_dir / "segue.db")
    own_http = http is None
    client = httpx.AsyncClient(timeout=30) if http is None else http

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await reading.aclose()
            await sign_ins.aclose()
            if own_http:
                await client.aclose()
            sessions.kw["bind"].dispose()

    sign_ins = SignIns(settings, sessions, vault, client, clock)
    reading = LibraryReading(sessions, Spotify(settings, sign_ins, client, sleep))
    app = FastAPI(title="Segue", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.vault = vault
    app.state.clock = clock
    app.state.sleep = sleep
    app.state.http = client
    app.state.sign_ins = sign_ins
    app.state.reading = reading
    app.add_middleware(Guard, port=settings.port)

    app.include_router(connect.router)
    app.include_router(library.router)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
        # FastAPI's default answer repeats the input it refused, which can be a client secret.
        return JSONResponse(
            {"detail": "Something in this request is missing or not valid."}, status_code=422
        )

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    return app
