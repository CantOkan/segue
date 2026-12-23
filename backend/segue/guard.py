from urllib.parse import quote

from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

# A repeated copy could be read differently by this guard and by the app behind it.
_SINGLE_HEADERS = {"host", "origin", "sec-fetch-site"}
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class Guard:
    """Serves only requests addressed to 127.0.0.1 and refuses cross-site writes."""

    def __init__(self, app: ASGIApp, port: int) -> None:
        self.app = app
        self.host = f"127.0.0.1:{port}"
        self.local_name = f"localhost:{port}"
        self.origin = f"http://{self.host}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers: dict[str, str] = {}
        repeated = False
        for raw_name, raw_value in scope["headers"]:
            name = raw_name.decode("latin-1").lower()
            repeated = repeated or (name in headers and name in _SINGLE_HEADERS)
            headers[name] = raw_value.decode("latin-1")
        refusal = (
            PlainTextResponse("Repeated header refused", status_code=400)
            if repeated
            else self._refusal(scope, headers)
        )
        if refusal is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "http":
            await refusal(scope, receive, send)
        else:
            await receive()  # the connect message
            await send({"type": "websocket.close", "code": 1008})

    def _refusal(self, scope: Scope, headers: dict[str, str]) -> Response | None:
        method = scope.get("method", "WEBSOCKET")  # a websocket is checked like a write
        host = headers.get("host", "").lower()
        if host == self.local_name and method in ("GET", "HEAD"):
            path = scope.get("raw_path") or quote(scope["path"]).encode()
            target = f"http://{self.host}{path.decode('latin-1')}"
            if scope["query_string"]:
                target += "?" + scope["query_string"].decode("latin-1")
            return RedirectResponse(target, status_code=307)
        if host != self.host:
            return PlainTextResponse("Open Segue at " + self.origin, status_code=400)
        if method not in _SAFE_METHODS:
            origin = headers.get("origin")
            if (origin is not None and origin != self.origin) or (
                headers.get("sec-fetch-site", "").lower() == "cross-site"
            ):
                return PlainTextResponse("Cross-site request refused", status_code=403)
        return None


def guard(app: ASGIApp, port: int) -> ASGIApp:
    return Guard(app, port)
