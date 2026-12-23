from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from fakes.base import FakeOAuth


class FakeSpotify(FakeOAuth):
    """Spotify's sign-in pages, token endpoint and `/v1/me`. Task 7 adds library data."""

    def __init__(self, redirect_uri: str) -> None:
        self.account = {"id": "listener-1", "display_name": "Test Listener"}
        super().__init__(redirect_uri)

    def routes(self) -> list[Route]:
        return [
            Route("/authorize", self.authorize),
            Route("/api/token", self.token, methods=["POST"]),
            Route("/v1/me", self.me),
        ]

    async def me(self, request: Request) -> Response:
        if not self.bearer_ok(request):
            return JSONResponse({"error": {"status": 401, "message": "Invalid access token"}}, 401)
        return JSONResponse(self.account)
