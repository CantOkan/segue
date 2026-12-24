"""The built interface, the headers of every answer, and that no path leaves the folder."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
from starlette.testclient import TestClient
from starlette.types import Message, Scope

from segue.config import Settings
from segue.main import create_app

ADDRESS = "http://127.0.0.1:8321"
PAGE = "<!doctype html><title>Segue</title>"
SECRET = "nobody may read this"
POLICY = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A built interface, with a file next to it that must stay out of reach."""
    built = tmp_path / "dist"
    (built / "assets").mkdir(parents=True)
    (built / "index.html").write_text(PAGE)
    (built / "assets" / "index-a1b2.js").write_text("let x")
    (built / "assets" / "index-c3d4.css").write_text("p{}")
    (built / "assets" / "sofia-e5f6.woff2").write_bytes(b"wOF2")
    (built / "assets" / "logo-a7b8.svg").write_text("<svg/>")
    (tmp_path / "secret.key").write_text(SECRET)
    return built


@pytest.fixture
def client(settings: Settings, folder: Path) -> Iterator[TestClient]:
    app = create_app(settings.model_copy(update={"interface_dir": folder}))
    with TestClient(app, base_url=ADDRESS, follow_redirects=False) as made:
        yield made


@pytest.mark.parametrize("path", ["/", "/needs-you", "/setup?problem=failed", "/a/b/c.html"])
def test_every_page_is_the_interface(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert (response.status_code, response.text) == (200, PAGE)
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["cache-control"] == "no-cache"
    assert client.head(path).status_code == 200


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("index-a1b2.js", "text/javascript; charset=utf-8"),
        ("index-c3d4.css", "text/css; charset=utf-8"),
        ("sofia-e5f6.woff2", "font/woff2"),
        ("logo-a7b8.svg", "image/svg+xml"),
    ],
)
def test_assets_are_kept_for_long(client: TestClient, name: str, kind: str) -> None:
    response = client.get(f"/assets/{name}")
    assert response.status_code == 200
    assert response.headers["content-type"] == kind  # with nosniff, a wrong one breaks the page
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.parametrize("path", ["/assets/gone-0000.js", "/assets/", "/assets/a%00b"])
def test_a_missing_asset_is_not_the_page(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})
    assert "immutable" not in response.headers.get("cache-control", "")


def test_the_api_keeps_its_own_errors(client: TestClient) -> None:
    for method, path, status in [
        ("GET", "/api/nothing", 404),
        ("POST", "/api/nothing", 404),
        ("GET", "/api", 404),
        ("GET", "/api/", 404),
        ("GET", "/%61pi/nothing", 404),
        ("GET", "/api/finish", 405),
    ]:
        response = client.request(method, path)
        assert response.status_code == status, path
        assert set(response.json()) == {"detail"}, path
    assert client.post("/needs-you").status_code == 404


def raw_get(app: Any, raw_path: str) -> tuple[int, bytes]:
    """A request as it can come over the wire. HTTP clients tidy up such paths themselves."""
    scope: Scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": unquote(raw_path),  # what uvicorn does
        "raw_path": raw_path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:8321")],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 8321),
    }
    sent: list[Message] = []
    request: list[Message] = [{"type": "http.request", "body": b""}]

    async def receive() -> Message:
        if not request:
            await asyncio.Event().wait()  # the client stays connected and says nothing more
        return request.pop()

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent[0]["status"], b"".join(one.get("body", b"") for one in sent[1:])


@pytest.mark.parametrize(
    "path",
    [
        "/assets/../../secret.key",
        "/assets/%2e%2e/%2e%2e/secret.key",
        "/assets/..%2f..%2fsecret.key",
        "/assets/%2e%2e%2f%2e%2e%2fsecret.key",
        "/assets/..%5c..%5csecret.key",
        "/assets/%252e%252e/%252e%252e/secret.key",
        "/assets/../index.html",
        "/assets/{outside}",
        "/assets//{outside}",
        "/assets/link.key",
        "/../secret.key",
        "/%2e%2e/secret.key",
        "//{outside}",
    ],
)
def test_no_path_leaves_the_folder(settings: Settings, folder: Path, path: str) -> None:
    outside = folder.parent / "secret.key"
    (folder / "assets" / "link.key").symlink_to(outside)
    app = create_app(settings.model_copy(update={"interface_dir": folder}))
    status, body = raw_get(app, path.format(outside=outside))
    assert SECRET.encode() not in body
    assert status == 404 if path.startswith("/assets/") else body == PAGE.encode()


def test_without_a_build_the_page_says_how_to_make_one(settings: Settings, tmp_path: Path) -> None:
    app = create_app(settings.model_copy(update={"interface_dir": tmp_path / "missing"}))
    with TestClient(app, base_url=ADDRESS) as client:
        response = client.get("/")
        assert response.status_code == 404
        assert response.headers["content-type"] == "text/plain; charset=utf-8"
        assert "npm ci && npm run build" in response.text
        assert client.get("/assets/index-a1b2.js").status_code == 404
        assert client.get("/api/health").json() == {"ok": True}


def test_the_interface_is_looked_for_next_to_the_backend() -> None:
    assert Settings().interface_dir == Path(__file__).parents[2] / "frontend" / "dist"


def test_every_answer_has_the_safety_headers(settings: Settings, folder: Path) -> None:
    app = create_app(settings.model_copy(update={"interface_dir": folder}))

    @app.get("/api/broken")
    def broken() -> None:
        raise RuntimeError("Tune 1 of jane@example.com")

    client = TestClient(
        app, base_url=ADDRESS, follow_redirects=False, raise_server_exceptions=False
    )
    answers = {
        "page": (client.get("/"), 200),
        "asset": (client.get("/assets/index-a1b2.js"), 200),
        "api": (client.get("/api/health"), 200),
        "unknown": (client.get("/api/nothing"), 404),
        "invalid": (client.post("/api/connect/spotify", json={}), 422),
        "sign-in that failed": (client.get("/api/connect/spotify/callback"), 303),
        "wrong host": (client.get("/api/health", headers={"host": "evil.example"}), 400),
        "other name": (client.get("/", headers={"host": "localhost:8321"}), 307),
        "crash": (client.get("/api/broken"), 500),
    }
    for name, (response, status) in answers.items():
        assert response.status_code == status, name
        assert response.headers["content-security-policy"] == POLICY, name
        assert response.headers["x-content-type-options"] == "nosniff", name
        assert response.headers["referrer-policy"] == "no-referrer", name
        is_api = response.request.url.path.startswith("/api")
        assert (response.headers.get("cache-control") == "no-store") == is_api, name
    crash = answers["crash"][0].json()
    assert set(crash) == {"detail"}
    assert "jane" not in crash["detail"]
