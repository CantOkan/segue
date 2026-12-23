"""What the fakes share: request records, queued errors, and the OAuth code flow."""

import asyncio
import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlencode

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send


@dataclass
class Recorded:
    method: str
    path: str
    query: dict[str, str]
    form: dict[str, str]
    headers: dict[str, str]
    json: Any = None  # the body, when it was sent as JSON


class _Recorder:
    """Records each request, and answers it with a queued error if one is waiting."""

    def __init__(self, app: Any, fake: "FakeService") -> None:
        self.app = app
        self.fake = fake

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        await asyncio.sleep(0.01)  # a real network takes time; callers can overlap
        recorded = self.fake.record(Request(scope), body)
        scope.setdefault("state", {})["form"] = recorded.form
        error = self.fake.next_error(recorded.path)
        if error is not None:
            await error(scope, receive, send)
            return
        replayed = False

        async def replay() -> dict[str, Any]:
            nonlocal replayed
            if replayed:
                return {"type": "http.disconnect"}
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def slow_send(message: Any) -> None:
            if message["type"] == "http.response.start" and self.fake.reply_delay:
                await asyncio.sleep(self.fake.reply_delay)  # the answer is on its way
            await send(message)

        await self.app(scope, replay, slow_send)


class FakeService:
    def __init__(self) -> None:
        self.requests: list[Recorded] = []
        self.reply_delay = 0.0  # seconds between handling a request and answering it
        self._errors: list[tuple[str | None, Response]] = []
        self._app = Starlette(routes=self.routes(), middleware=[Middleware(_Recorder, fake=self)])

    def routes(self) -> list[Route]:
        raise NotImplementedError

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._app(scope, receive, send)

    def record(self, request: Request, body: bytes) -> Recorded:
        is_json = request.headers.get("content-type", "").startswith("application/json")
        recorded = Recorded(
            method=request.method,
            path=request.url.path,
            query=dict(request.query_params),
            form=dict(parse_qsl(body.decode())) if body and not is_json else {},
            headers=dict(request.headers),
            json=json.loads(body) if body and is_json else None,
        )
        self.requests.append(recorded)
        return recorded

    def fail_next(
        self,
        status: int,
        body: Any = None,
        *,
        path: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Answer the next request (to `path`, if given) with this error instead."""
        response = JSONResponse(body if body is not None else {}, status, headers=headers)
        self._errors.append((path, response))

    def next_error(self, path: str) -> Response | None:
        for index, (wanted, response) in enumerate(self._errors):
            if wanted is None or wanted == path:
                del self._errors[index]
                return response
        return None

    def requests_to(self, path: str) -> list[Recorded]:
        return [r for r in self.requests if r.path == path]


@dataclass
class _Grant:
    client_id: str
    redirect_uri: str
    challenge: str
    scope: str
    refreshable: bool


class FakeOAuth(FakeService):
    requires_offline_consent = False  # Google gives a refresh token only to offline + consent

    def __init__(self, redirect_uri: str) -> None:
        self.redirect_uri = redirect_uri
        self.clients: dict[str, str | None] = {}  # client ID -> secret (None: PKCE only)
        self.codes: dict[str, _Grant] = {}
        self.refresh_tokens: dict[str, str] = {}  # refresh token -> client ID
        self.access_tokens: set[str] = set()
        self.issued: list[str] = []  # every code and token handed out, for leak checks
        self.rotate_refresh_tokens = False
        self.omit_refresh_token = False
        self.deny_next = False
        self.expires_in = 3600
        self._counter = 0
        super().__init__()

    def add_client(self, client_id: str, secret: str | None = None) -> None:
        self.clients[client_id] = secret

    def revoke_all_refresh_tokens(self) -> None:
        self.refresh_tokens.clear()

    def _new(self, kind: str) -> str:
        self._counter += 1
        value = f"{kind}-{self._counter}-{secrets.token_hex(4)}"
        self.issued.append(value)
        return value

    def bearer_ok(self, request: Request) -> bool:
        kind, _, token = request.headers.get("authorization", "").partition(" ")
        return kind == "Bearer" and token in self.access_tokens

    def scope_problem(self, scope: str) -> str | None:
        return None if scope else "no scope"

    async def authorize(self, request: Request) -> Response:
        query = request.query_params
        client_id = query.get("client_id", "")
        problem = None
        if client_id not in self.clients:
            problem = "unknown client"
        elif query.get("redirect_uri") != self.redirect_uri:
            problem = "redirect_uri mismatch"
        elif query.get("response_type") != "code":
            problem = "response_type must be code"
        elif query.get("code_challenge_method") != "S256" or not query.get("code_challenge"):
            problem = "PKCE S256 required"
        elif not query.get("state"):
            problem = "state required"
        else:
            problem = self.scope_problem(query.get("scope", ""))
        if problem:
            return PlainTextResponse(problem, status_code=400)
        state = query["state"]
        if self.deny_next:
            self.deny_next = False
            return RedirectResponse(
                f"{self.redirect_uri}?{urlencode({'error': 'access_denied', 'state': state})}", 302
            )
        code = self._new("code")
        self.codes[code] = _Grant(
            client_id,
            self.redirect_uri,
            query["code_challenge"],
            query.get("scope", ""),
            refreshable=not self.requires_offline_consent
            or (query.get("access_type") == "offline" and query.get("prompt") == "consent"),
        )
        return RedirectResponse(
            f"{self.redirect_uri}?{urlencode({'code': code, 'state': state})}", 302
        )

    async def token(self, request: Request) -> Response:
        form: dict[str, str] = request.state.form
        client_id = form.get("client_id", "")
        if client_id not in self.clients:
            return self._oauth_error("invalid_client", 401)
        secret = self.clients[client_id]
        if secret is not None and form.get("client_secret") != secret:
            return self._oauth_error("invalid_client", 401)
        grant_type = form.get("grant_type")
        if grant_type == "authorization_code":
            return self._from_code(form, client_id)
        if grant_type == "refresh_token":
            return self._from_refresh_token(form, client_id)
        return self._oauth_error("unsupported_grant_type", 400)

    def _from_code(self, form: dict[str, str], client_id: str) -> Response:
        grant = self.codes.pop(form.get("code", ""), None)  # a code works once
        if grant is None or grant.client_id != client_id:
            return self._oauth_error("invalid_grant", 400)
        if form.get("redirect_uri") != grant.redirect_uri:
            return self._oauth_error("invalid_grant", 400)
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != grant.challenge:
            return self._oauth_error("invalid_grant", 400)
        body = self._tokens(grant.scope)
        if grant.refreshable and not self.omit_refresh_token:
            body["refresh_token"] = self._remember_refresh_token(client_id)
        return JSONResponse(body)

    def _from_refresh_token(self, form: dict[str, str], client_id: str) -> Response:
        presented = form.get("refresh_token", "")
        if self.refresh_tokens.get(presented) != client_id:
            return self._oauth_error("invalid_grant", 400)
        body = self._tokens("")
        if self.rotate_refresh_tokens:
            del self.refresh_tokens[presented]
            body["refresh_token"] = self._remember_refresh_token(client_id)
        return JSONResponse(body)

    def _tokens(self, scope: str) -> dict[str, Any]:
        access = self._new("access")
        self.access_tokens.add(access)
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": self.expires_in,
            "scope": scope,
        }

    def _remember_refresh_token(self, client_id: str) -> str:
        refresh = self._new("refresh")
        self.refresh_tokens[refresh] = client_id
        return refresh

    @staticmethod
    def _oauth_error(error: str, status: int) -> Response:
        return JSONResponse({"error": error}, status)
