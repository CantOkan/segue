import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from segue.api import connect
from segue.api.connect import hide_callback_queries
from segue.clock import Clock, Sleep, utc_now
from segue.config import Settings
from segue.crypto import Vault
from segue.db import open_database
from segue.guard import Guard
from segue.signin import SignIns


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
    app.state.sign_ins = SignIns(settings, sessions, vault, client, clock)
    app.add_middleware(Guard, port=settings.port)

    app.include_router(connect.router)

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    return app
