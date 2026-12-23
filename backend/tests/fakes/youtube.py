from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from fakes.base import FakeOAuth

YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube"


def youtube_error(status: int, reason: str) -> dict[str, Any]:
    """The body Google's APIs send with an error."""
    return {
        "error": {
            "code": status,
            "message": "The request failed.",
            "errors": [{"reason": reason, "domain": "youtube.api"}],
        }
    }


class FakeYouTube(FakeOAuth):
    """Google's sign-in, token and revoke endpoints and `channels.list`.

    Task 8 adds searches, likes and playlists.
    """

    requires_offline_consent = True

    def __init__(self, redirect_uri: str) -> None:
        self.channel: dict[str, str] | None = {"id": "UC-test-channel", "title": "Test Channel"}
        self.api_enabled = True
        super().__init__(redirect_uri)

    def routes(self) -> list[Route]:
        return [
            Route("/o/oauth2/v2/auth", self.authorize),
            Route("/token", self.token, methods=["POST"]),
            Route("/revoke", self.revoke, methods=["POST"]),
            Route("/youtube/v3/channels", self.channels),
        ]

    def scope_problem(self, scope: str) -> str | None:
        return None if YOUTUBE_SCOPE in scope.split() else "invalid_scope"

    async def revoke(self, request: Request) -> Response:
        form: dict[str, str] = request.state.form
        if self.refresh_tokens.pop(form.get("token", ""), None) is None:
            return JSONResponse({"error": "invalid_token"}, 400)
        return JSONResponse({})

    async def channels(self, request: Request) -> Response:
        if not self.bearer_ok(request):
            return JSONResponse(youtube_error(401, "authError"), 401)
        if not self.api_enabled:
            return JSONResponse(youtube_error(403, "accessNotConfigured"), 403)
        if self.channel is None:
            return JSONResponse({"items": []})
        snippet = {"title": self.channel["title"]}
        return JSONResponse({"items": [{"id": self.channel["id"], "snippet": snippet}]})
