"""Serves the built interface, and sets the headers that every answer of the app carries."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Styles may be inline because the width of a spine on the shelf is one.
SAFETY = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
# Not left to the computer, which can have other ideas: with nosniff, a wrong one breaks the page.
_KINDS = {
    ".js": "text/javascript",
    ".css": "text/css",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
}
_NOT_BUILT = """The interface of Segue is not built yet.

Run this in the folder "frontend", then reload this page:

    npm ci && npm run build
"""
_CRASH = "Something went wrong inside Segue. Try again. If it happens again, restart Segue."


def _is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _headers_for(path: str) -> dict[str, str]:
    return SAFETY | ({"Cache-Control": "no-store"} if _is_api(path) else {})


class AnswerHeaders:
    """Puts the headers on every answer, those of the guard included."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(_headers_for(scope["path"]))
            await send(message)

        await self.app(scope, receive, send_with_headers if scope["type"] == "http" else send)


async def crashed(request: Request, _error: Exception) -> JSONResponse:
    """For an error nobody expected. This answer does not pass through `AnswerHeaders`."""
    return JSONResponse({"detail": _CRASH}, 500, headers=_headers_for(request.scope["path"]))


def add_interface(app: FastAPI, folder: Path) -> None:
    """Serve the files in `folder/assets`, and `index.html` for every page of the interface.

    The folder is looked at on each request, so it can be built while the app runs.
    """

    def asset(name: str) -> FileResponse:
        assets = (folder / "assets").resolve()
        try:
            file = (assets / name).resolve(strict=True)
        except (OSError, ValueError):  # there is none, or it is no name for a file
            raise HTTPException(404) from None
        if not file.is_relative_to(assets) or not file.is_file():
            raise HTTPException(404)
        return FileResponse(
            file,
            media_type=_KINDS.get(file.suffix),
            headers={"Cache-Control": "public, max-age=31536000, immutable"},  # names have a hash
        )

    def page() -> Response:
        index = folder / "index.html"
        if not index.is_file():
            return PlainTextResponse(_NOT_BUILT, status_code=404)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    nothing_there = app.router.default

    async def everything_else(scope: Scope, receive: Receive, send: Send) -> None:
        is_page = scope["type"] == "http" and scope["method"] in ("GET", "HEAD")
        if is_page and not _is_api(scope["path"]):
            await page()(scope, receive, send)
        else:
            await nothing_there(scope, receive, send)

    app.add_api_route(
        "/assets/{name:path}", asset, methods=["GET", "HEAD"], include_in_schema=False
    )
    # Not a route: one for every path would also catch what the API answers with 404 or 405.
    app.router.default = everything_else
