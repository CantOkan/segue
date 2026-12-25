import logging

import httpx
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from segue import __main__
from segue.config import Settings
from segue.main import create_app


def test_health_and_state(settings: Settings, fixed_clock) -> None:  # type: ignore[no-untyped-def]
    app = create_app(settings, clock=fixed_clock)
    assert app.state.clock is fixed_clock
    with TestClient(app, base_url="http://127.0.0.1:8321") as client:
        assert client.get("/api/health").json() == {"ok": True}
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
    assert (
        TestClient(app, base_url="http://localhost:8321", follow_redirects=False)
        .get("/api/health")
        .status_code
        == 307
    )


def test_own_http_client_is_closed_but_a_given_one_is_not(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    own, given = httpx.AsyncClient(), httpx.AsyncClient()
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: own)
    for app in (create_app(settings), create_app(settings, http=given)):
        with TestClient(app, base_url="http://127.0.0.1:8321"):
            pass
    assert own.is_closed and not given.is_closed


def test_the_server_listens_where_the_settings_say(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs = []
    monkeypatch.setattr(__main__, "start_log", lambda: None)
    monkeypatch.setattr(__main__.Server, "run", lambda self: configs.append(self.config))
    for host in ("127.0.0.1", "0.0.0.0"):
        chosen = settings.model_copy(update={"host": host})
        monkeypatch.setattr(__main__, "Settings", lambda chosen=chosen: chosen)
        __main__.main()
    assert [config.host for config in configs] == ["127.0.0.1", "0.0.0.0"]


@pytest.mark.parametrize(
    ("path", "status", "is_logged"),
    [
        ("/api/health", 200, False),
        ("/api/health", 500, True),
        ("/api/health?x=1", 200, True),
        ("/api/library", 200, True),
    ],
)
def test_the_log_leaves_out_that_segue_is_well(
    settings: Settings, path: str, status: int, is_logged: bool
) -> None:
    """Docker asks every minute, for days. What went wrong would be lost among the answers."""
    app: FastAPI = create_app(settings)
    assert create_app(settings) is not app  # a second one changes nothing
    access = logging.getLogger("uvicorn.access")
    record = access.makeRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:50000", "GET", path, "1.1", status),
        None,
    )
    assert bool(access.filter(record)) is is_logged
