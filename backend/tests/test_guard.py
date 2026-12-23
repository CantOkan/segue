import asyncio
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.types import Message, Scope

from segue.guard import guard

PORT = 8321


async def hello(request: Request) -> PlainTextResponse:
    return PlainTextResponse("hi")


def make_app() -> Any:
    inner = Starlette(
        routes=[
            Route("/a/b", hello, methods=["GET", "HEAD", "POST", "OPTIONS"]),
        ]
    )
    return guard(inner, PORT)


def client(host: str = "127.0.0.1") -> TestClient:
    return TestClient(make_app(), base_url=f"http://{host}:{PORT}", follow_redirects=False)


@pytest.mark.parametrize(
    "host,status",
    [("127.0.0.1:8321", 200), ("localhost:8321", 307), ("evil.example", 400)],
)
def test_host(host: str, status: int) -> None:
    response = TestClient(make_app(), follow_redirects=False).get(
        "/a/b?x=1&y=%20z", headers={"host": host}
    )
    assert response.status_code == status
    if status == 307:
        assert response.headers["location"] == "http://127.0.0.1:8321/a/b?x=1&y=%20z"


def test_localhost_redirect_for_head_and_refusal_for_post() -> None:
    c = TestClient(make_app(), follow_redirects=False)
    assert c.head("/a/b", headers={"host": "localhost:8321"}).status_code == 307
    assert c.post("/a/b", headers={"host": "localhost:8321"}).status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:9999", "localhost", "localhost:1", ""])
def test_other_hosts_are_refused(host: str) -> None:
    assert client().get("/a/b", headers={"host": host}).status_code == 400


def run_asgi(app: Any, scope: Scope, incoming: list[Message]) -> list[Message]:
    sent: list[Message] = []
    queue = list(incoming)

    async def receive() -> Message:
        return queue.pop(0) if queue else {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent


def test_missing_host_is_refused() -> None:
    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": "/a/b",
        "raw_path": b"/a/b",
        "query_string": b"",
        "headers": [],
    }
    sent = run_asgi(make_app(), scope, [{"type": "http.request", "body": b""}])
    assert sent[0]["status"] == 400


def test_post_from_another_site_is_refused() -> None:
    c = client()
    assert c.post("/a/b", headers={"origin": "https://evil.example"}).status_code == 403
    assert c.post("/a/b", headers={"origin": "http://localhost:8321"}).status_code == 403
    assert c.post("/a/b", headers={"origin": "null"}).status_code == 403
    assert c.post("/a/b", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert c.post("/a/b", headers={"origin": "http://127.0.0.1:8321"}).status_code == 200
    assert c.post("/a/b").status_code == 200  # a command line tool sends neither header
    assert c.post("/a/b", headers={"sec-fetch-site": "same-origin"}).status_code == 200


def test_safe_methods_ignore_origin() -> None:
    c = client()
    assert c.get("/a/b", headers={"origin": "https://evil.example"}).status_code == 200
    assert c.options("/a/b", headers={"origin": "https://evil.example"}).status_code == 200


def test_websocket_checks_host_and_origin() -> None:
    def ws_scope(headers: list[tuple[bytes, bytes]]) -> Scope:
        return {
            "type": "websocket",
            "path": "/ws",
            "raw_path": b"/ws",
            "query_string": b"",
            "headers": headers,
        }

    app = make_app()
    for headers in (
        [(b"host", b"evil.example")],
        [(b"host", b"localhost:8321")],
        [(b"host", b"127.0.0.1:8321"), (b"origin", b"https://evil.example")],
    ):
        sent = run_asgi(app, ws_scope(headers), [{"type": "websocket.connect"}])
        assert sent[0]["type"] == "websocket.close"


def test_websocket_from_same_origin_reaches_the_app() -> None:
    from starlette.websockets import WebSocket

    async def echo(ws: WebSocket) -> None:
        await ws.accept()
        await ws.send_text("hello")
        await ws.close()

    app = guard(Starlette(routes=[WebSocketRoute("/ws", echo)]), PORT)
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    with c.websocket_connect(
        "/ws", headers={"host": "127.0.0.1:8321", "origin": "http://127.0.0.1:8321"}
    ) as ws:
        assert ws.receive_text() == "hello"


def test_lifespan_passes_through() -> None:
    started: list[str] = []

    async def inner(scope: Scope, receive: Any, send: Any) -> None:
        assert scope["type"] == "lifespan"
        started.append((await receive())["type"])
        await send({"type": "lifespan.startup.complete"})

    sent = run_asgi(guard(inner, PORT), {"type": "lifespan"}, [{"type": "lifespan.startup"}])
    assert started == ["lifespan.startup"]
    assert sent == [{"type": "lifespan.startup.complete"}]


@pytest.mark.parametrize(
    "first,second",
    [
        ((b"host", b"evil.example"), (b"host", b"127.0.0.1:8321")),
        ((b"host", b"127.0.0.1:8321"), (b"host", b"127.0.0.1:8321")),
        ((b"origin", b"https://evil.example"), (b"origin", b"http://127.0.0.1:8321")),
        ((b"sec-fetch-site", b"cross-site"), (b"sec-fetch-site", b"same-origin")),
    ],
)
def test_repeated_security_headers_are_refused(
    first: tuple[bytes, bytes], second: tuple[bytes, bytes]
) -> None:
    headers = [(b"host", b"127.0.0.1:8321")] if first[0] != b"host" else []
    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/a/b",
        "raw_path": b"/a/b",
        "query_string": b"",
        "headers": [*headers, first, second],
    }
    sent = run_asgi(make_app(), scope, [{"type": "http.request", "body": b""}])
    assert sent[0]["status"] == 400
