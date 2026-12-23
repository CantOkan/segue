import httpx
from starlette.testclient import TestClient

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


def test_own_http_client_is_closed_but_a_given_one_is_not(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8321"):
        pass
    assert app.state.http.is_closed

    given = httpx.AsyncClient()
    app2 = create_app(settings, http=given)
    with TestClient(app2, base_url="http://127.0.0.1:8321"):
        pass
    assert app2.state.http is given and not given.is_closed
