"""Signing in to Spotify and Google, and keeping the tokens usable.

Each person brings their own Spotify app and Google project. Nothing here logs, returns
or redirects to a key, token, code or state value.
"""

import asyncio
import base64
import hashlib
import logging
import secrets
from collections import Counter, OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.clock import Clock
from segue.config import Settings
from segue.crypto import Vault
from segue.errors import CANNOT_CONNECT, NoConnection, ServiceError, VaultError
from segue.models import Connection, Migration
from segue.move.new_account import plan_for_new_channel

log = logging.getLogger(__name__)

Service = Literal["spotify", "youtube"]
SERVICES: tuple[Service, ...] = ("spotify", "youtube")
ProblemCode = Literal[
    "expired_link",
    "denied",
    "no_channel",
    "api_off",
    "other_account",
    "spotify_unreachable",
    "youtube_unreachable",
    "failed",
]

GOOGLE_SCOPE = "https://www.googleapis.com/auth/youtube"
SPOTIFY_SCOPE = (
    "user-library-read playlist-read-private playlist-read-collaborative user-follow-read"
)
_STATE_LIFETIME = timedelta(minutes=10)
_MAX_WAITING = 20
_REFRESH_MARGIN = 60  # seconds before expiry at which a new access token is fetched
_DEFAULT_LIFETIME = 3600
_NAMES = {"spotify": "Spotify", "youtube": "Google"}  # where one signs in
_SERVICES = {"spotify": "Spotify", "youtube": "YouTube"}  # what for
_UNREACHABLE: dict[Service, ProblemCode] = {
    "spotify": "spotify_unreachable",
    "youtube": "youtube_unreachable",
}
_NO_KEYS = {
    "spotify": "Segue doesn't know the client ID of your Spotify app. Paste it first.",
    "youtube": "Segue doesn't know the client ID and secret of your Google app. Paste them first.",
}
# What a service says when only signing in again will help.
_REJECTED = ("invalid_grant", "invalid_client", "unauthorized_client")


class SignInProblem(Exception):
    """A sign-in that did not work. `code` is one of ProblemCode and is all the user sees."""

    def __init__(self, code: ProblemCode) -> None:
        super().__init__(code)
        self.code: ProblemCode = code


class InvalidSignInInput(ValueError):
    """What the user typed cannot start a sign-in. The message is plain and safe to show."""


@dataclass(frozen=True)
class _Keys:
    """What a person's own app at Spotify or Google is known by."""

    client_id: str
    client_secret: str | None  # Spotify needs none


@dataclass
class _Waiting:
    state: str
    service: Service
    verifier: str
    keys: _Keys
    created_at: datetime


@dataclass(frozen=True)
class _Stored:
    client_id: str
    client_secret: str | None
    access_token: str
    refresh_token: str
    expires_at: float
    status: str


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _reason(response: httpx.Response) -> str:
    """The reason Google gives for an error, e.g. accessNotConfigured."""
    error = _json(response).get("error")
    if isinstance(error, dict):
        errors = error.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            return str(errors[0].get("reason", ""))
    return ""


def _oauth_error(response: httpx.Response) -> str:
    error = _json(response).get("error")
    return error if isinstance(error, str) else ""


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _typed_keys(service: Service, client_id: str, client_secret: str | None) -> _Keys:
    client_id = client_id.strip()
    secret = (client_secret or "").strip() or None
    if not client_id:
        raise InvalidSignInInput("Enter the client ID.")
    if service == "spotify":  # it signs in with PKCE alone; never keep a secret it does not use
        return _Keys(client_id, None)
    if secret is None:
        raise InvalidSignInInput("Enter the client secret.")
    return _Keys(client_id, secret)


class SignIns:
    def __init__(
        self,
        settings: Settings,
        sessions: sessionmaker[Session],
        vault: Vault,
        http: httpx.AsyncClient,
        clock: Clock,
    ) -> None:
        self._settings = settings
        self._sessions = sessions
        self._vault = vault
        self._http = http
        self._clock = clock
        self._waiting: OrderedDict[str, _Waiting] = OrderedDict()  # oldest first
        # The last keys that were typed, until a sign-in works: people paste them only once.
        # From the start of the attempt on, because some errors are shown at Google and never
        # come back here. Only in memory.
        self._tried: dict[Service, _Keys] = {}
        self._refreshes: dict[str, asyncio.Task[str]] = {}
        self.completed: Counter[Service] = Counter()  # sign-ins that were saved since the start

    # ---- addresses -------------------------------------------------------------------------

    def _redirect_uri(self, service: Service) -> str:
        return f"http://127.0.0.1:{self._settings.port}/api/connect/{service}/callback"

    def _authorize_url(self, service: Service) -> str:
        if service == "spotify":
            return f"{self._settings.spotify_accounts_url}/authorize"
        return self._settings.google_authorize_url

    def _token_url(self, service: Service) -> str:
        if service == "spotify":
            return f"{self._settings.spotify_accounts_url}/api/token"
        return f"{self._settings.google_oauth_url}/token"

    # ---- beginning -------------------------------------------------------------------------

    def begin(
        self, service: Service, client_id: str | None = None, client_secret: str | None = None
    ) -> str:
        """Remember a sign-in in memory and return the address the user should open.

        Without a client ID it uses the keys it knows: those of the last attempt, which can belong
        to a newer app than the saved connection, or else those of the connection.
        """
        if client_id is None:
            keys = self._known_keys(service)
            if keys is None:
                raise InvalidSignInInput(_NO_KEYS[service])
        else:
            keys = _typed_keys(service, client_id, client_secret)
            self._tried[service] = keys

        now = self._clock()
        self._forget_old(now)
        while len(self._waiting) >= _MAX_WAITING:
            self._waiting.popitem(last=False)
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        state = secrets.token_urlsafe(32)
        self._waiting[state] = _Waiting(state, service, verifier, keys, now)

        query = {
            "client_id": keys.client_id,
            "redirect_uri": self._redirect_uri(service),
            "response_type": "code",
            "scope": SPOTIFY_SCOPE if service == "spotify" else GOOGLE_SCOPE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if service == "youtube":
            query.update(access_type="offline", prompt="consent")
        return f"{self._authorize_url(service)}?{urlencode(query)}"

    def _known_keys(self, service: Service) -> _Keys | None:
        tried = self._tried.get(service)  # one look: requests run in threads
        if tried is not None:
            return tried
        with self._sessions() as session:
            row = session.get(Connection, service)
            if row is None:
                return None
            if service == "spotify":
                return _Keys(row.client_id, None)
            try:
                secret = self._vault.open(row.sealed).get("client_secret")
            except VaultError:
                return None
            return _Keys(row.client_id, secret) if secret else None

    def _forget_old(self, now: datetime) -> None:
        for state in [s for s, w in self._waiting.items() if now - w.created_at > _STATE_LIFETIME]:
            del self._waiting[state]

    def _take(self, service: Service, state: str) -> _Waiting:
        """Use up the matching waiting sign-in. Every one is compared, in constant time."""
        self._forget_old(self._clock())
        given = state.encode("utf-8", "replace")
        found: _Waiting | None = None
        for known, waiting in self._waiting.items():
            if secrets.compare_digest(known.encode(), given):
                found = waiting
        if found is None or found.service != service:
            raise SignInProblem("expired_link")
        del self._waiting[found.state]
        return found

    def forget_started(self) -> None:
        """Forget every sign-in that has not come back yet, and all keys that were typed."""
        self._waiting.clear()
        self._tried.clear()

    # ---- finishing -------------------------------------------------------------------------

    async def finish(
        self, service: Service, state: str, code: str | None, error: str | None = None
    ) -> None:
        """Complete a sign-in from the callback. Raises SignInProblem; saves only on success."""
        try:
            await self._finish(service, state, code, error)
        except SignInProblem as problem:
            log.warning("%s sign-in did not complete: %s", _NAMES[service], problem.code)
            raise
        except Exception as unexpected:  # e.g. the database is locked; CancelledError passes
            # Only the type is logged: the text can hold account details.
            log.error("%s sign-in failed: %s", _NAMES[service], type(unexpected).__name__)
            raise SignInProblem("failed") from None
        log.info("%s sign-in completed", _NAMES[service])

    async def _finish(
        self, service: Service, state: str, code: str | None, error: str | None
    ) -> None:
        waiting = self._take(service, state)
        if error is not None:
            raise SignInProblem("denied" if error == "access_denied" else "failed")
        if not code:
            raise SignInProblem("failed")
        tokens = await self._exchange(service, waiting, code)
        account_id, account_name = await self._identify(service, tokens["access_token"])
        sealed = self._vault.seal(
            {
                "client_secret": waiting.keys.client_secret,
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "expires_at": self._expiry(tokens),
            }
        )
        self._save(service, waiting.keys.client_id, sealed, account_id, account_name)
        if self._tried.get(service) == waiting.keys:  # not newer ones from another tab
            self._tried.pop(service, None)

    async def _exchange(self, service: Service, waiting: _Waiting, code: str) -> dict[str, Any]:
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._redirect_uri(service),
            "client_id": waiting.keys.client_id,
            "code_verifier": waiting.verifier,
        }
        if waiting.keys.client_secret is not None:
            data["client_secret"] = waiting.keys.client_secret
        try:
            response = await self._http.post(self._token_url(service), data=data)
        except CANNOT_CONNECT:
            raise SignInProblem(_UNREACHABLE[service]) from None
        except httpx.HTTPError:
            raise SignInProblem("failed") from None
        body = _json(response)
        if (
            response.status_code != 200
            or _text(body.get("access_token")) is None
            or _text(body.get("refresh_token")) is None
        ):
            raise SignInProblem("failed")
        return body

    async def _identify(self, service: Service, access_token: str) -> tuple[str, str]:
        """The account's ID and name, from Spotify's /me or the signed-in YouTube channel."""
        if service == "spotify":
            url, params = f"{self._settings.spotify_api_url}/me", {}
        else:
            url = f"{self._settings.youtube_api_url}/channels"
            params = {"mine": "true", "part": "snippet"}
        try:
            response = await self._http.get(
                url, params=params, headers={"Authorization": f"Bearer {access_token}"}
            )
        except CANNOT_CONNECT:
            raise SignInProblem(_UNREACHABLE[service]) from None
        except httpx.HTTPError:
            raise SignInProblem("failed") from None
        if service == "youtube":
            reason = _reason(response)
            if reason == "accessNotConfigured":
                raise SignInProblem("api_off")
            if reason in ("youtubeSignupRequired", "channelNotFound"):
                raise SignInProblem("no_channel")
        if response.status_code != 200:
            raise SignInProblem("failed")
        body = _json(response)
        if service == "spotify":
            account_id = _text(body.get("id"))
            if account_id is None:
                raise SignInProblem("failed")
            return account_id, _text(body.get("display_name")) or account_id
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise SignInProblem("no_channel")
        channel = items[0] if isinstance(items[0], dict) else {}
        snippet = channel.get("snippet")
        channel_id = _text(channel.get("id"))
        title = _text(snippet.get("title")) if isinstance(snippet, dict) else None
        if channel_id is None or title is None:
            raise SignInProblem("failed")
        return channel_id, title

    def _expiry(self, tokens: dict[str, Any]) -> float:
        lifetime = tokens.get("expires_in")
        seconds = lifetime if isinstance(lifetime, int | float) else _DEFAULT_LIFETIME
        return self._clock().timestamp() + seconds

    def _save(
        self, service: Service, client_id: str, sealed: bytes, account_id: str, account_name: str
    ) -> None:
        with self._sessions.begin() as session:
            # First, for the lock: a clean-up that ends while the service answers is final.
            result = session.execute(
                update(Migration)
                .where(Migration.id == 1, Migration.cleaned_up_at.is_(None))
                .values(cleaned_up_at=None)
            )
            if result.rowcount != 1:  # type: ignore[attr-defined]
                raise SignInProblem("expired_link")
            row = session.get(Connection, service)
            if row is not None and row.account_id != account_id:
                if session.scalar(select(Migration.state)) != "choosing":
                    raise SignInProblem("other_account")
                if service == "youtube":  # after another Spotify account, the library is unread
                    plan_for_new_channel(session)
            if row is None:
                row = Connection(service=service)
                session.add(row)
            row.client_id = client_id
            row.sealed = sealed
            row.account_id = account_id
            row.account_name = account_name
            row.status = "connected"
            row.updated_at = self._clock()
        self.completed[service] += 1

    # ---- using the tokens ------------------------------------------------------------------

    def connections(self) -> list[dict[str, Any]]:
        """Both services, connected before or not. `has_keys`: signing in needs no typing.

        Never a key or another credential.
        """
        with self._sessions() as session:
            rows = {row.service: row for row in session.scalars(select(Connection))}
        return [
            {
                "service": service,
                "account_name": rows[service].account_name if service in rows else None,
                "status": rows[service].status if service in rows else None,
                "has_keys": self._known_keys(service) is not None,
            }
            for service in SERVICES
        ]

    def _load(self, service: Service) -> _Stored | None:
        with self._sessions() as session:
            row = session.get(Connection, service)
            if row is None:
                return None
            sealed = self._vault.open(row.sealed)
            return _Stored(
                client_id=row.client_id,
                client_secret=sealed.get("client_secret"),
                access_token=sealed["access_token"],
                refresh_token=sealed["refresh_token"],
                expires_at=sealed["expires_at"],
                status=row.status,
            )

    def _is_fresh(self, stored: _Stored) -> bool:
        return stored.expires_at - _REFRESH_MARGIN > self._clock().timestamp()

    def _connected(self, service: Service) -> _Stored:
        """The saved connection, or ServiceError "signed_out" (also if it cannot be opened)."""
        signed_out = ServiceError("signed_out", f"Sign in to {_NAMES[service]} again.")
        try:
            stored = self._load(service)
        except VaultError:
            self._expire(service)  # only signing in again helps
            raise signed_out from None
        if stored is None or stored.status != "connected":
            raise signed_out
        return stored

    def _expire(self, service: Service) -> None:
        with self._sessions.begin() as session:
            row = session.get(Connection, service)
            if row is not None and row.status != "expired":
                row.status = "expired"
                row.updated_at = self._clock()
        log.warning("%s needs a new sign-in", _NAMES[service])

    async def token(self, service: Service, *, rejected: str | None = None) -> str:
        """A working access token. Raises ServiceError "signed_out" or "busy", or NoConnection.

        Pass `rejected` when the service refused a token: if it is still the saved one it is
        renewed whatever its expiry, otherwise the saved (newer) one is returned.
        """
        stored = self._connected(service)
        if self._is_fresh(stored) and stored.access_token != rejected:
            return stored.access_token
        # One refresh per service at a time, as its own task: if this caller is cancelled
        # after the service replaced the refresh token, the new one is still saved.
        task = self._refreshes.get(service)
        if task is None:
            task = asyncio.create_task(self._refresh_once(service, rejected))
            self._refreshes[service] = task
            task.add_done_callback(lambda done: self._refresh_ended(service, done))
        return await asyncio.shield(task)

    def _refresh_ended(self, service: Service, task: "asyncio.Task[str]") -> None:
        if self._refreshes.get(service) is task:
            del self._refreshes[service]
        if not task.cancelled():
            task.exception()  # looked at, so a caller that left cannot cause a warning

    async def _refresh_once(self, service: Service, rejected: str | None) -> str:
        stored = self._connected(service)
        if (
            self._is_fresh(stored) and stored.access_token != rejected
        ):  # someone refreshed between the caller's check and now
            return stored.access_token
        return await self._refresh(service, stored)

    async def aclose(self, timeout: float = 5) -> None:
        """Let a running refresh finish (for a limited time) before the HTTP client closes."""
        running = list(self._refreshes.values())
        if not running:
            return
        _, stuck = await asyncio.wait(running, timeout=timeout)
        for task in stuck:
            task.cancel()

    async def _refresh(self, service: Service, stored: _Stored) -> str:
        data = {
            "grant_type": "refresh_token",
            "refresh_token": stored.refresh_token,
            "client_id": stored.client_id,
        }
        if stored.client_secret is not None:
            data["client_secret"] = stored.client_secret
        busy = ServiceError("busy", f"{_NAMES[service]} is busy. Try again in a moment.")
        try:
            response = await self._http.post(self._token_url(service), data=data)
        except CANNOT_CONNECT:
            raise NoConnection(_SERVICES[service]) from None
        except httpx.HTTPError:
            raise busy from None
        if response.status_code == 429 or response.status_code >= 500:
            raise busy
        if _oauth_error(response) in _REJECTED:
            self._update_if_unchanged(service, stored.refresh_token, self._mark_expired)
            log.warning("%s no longer accepts the saved sign-in", _NAMES[service])
            raise ServiceError("signed_out", f"Sign in to {_NAMES[service]} again.")
        body = _json(response)
        access_token = _text(body.get("access_token"))
        if response.status_code != 200 or access_token is None:
            raise ServiceError("unknown", f"{_NAMES[service]} refused to renew the sign-in.")
        # Spotify may replace the refresh token on every refresh; Google usually does not.
        new_refresh = _text(body.get("refresh_token")) or stored.refresh_token
        expires_at = self._expiry(body)

        def renew(row: Connection, sealed: dict[str, Any]) -> None:
            row.sealed = self._vault.seal(
                {
                    **sealed,
                    "access_token": access_token,
                    "refresh_token": new_refresh,
                    "expires_at": expires_at,
                }
            )

        if self._update_if_unchanged(service, stored.refresh_token, renew):
            return access_token
        # The connection was replaced or removed while the refresh ran.
        current = self._load(service)
        if current is None or current.status != "connected":
            raise ServiceError("signed_out", f"Sign in to {_NAMES[service]} again.")
        if not self._is_fresh(current):
            raise busy
        return current.access_token

    @staticmethod
    def _mark_expired(row: Connection, _sealed: dict[str, Any]) -> None:
        row.status = "expired"

    def _update_if_unchanged(
        self,
        service: Service,
        old_refresh_token: str,
        change: Callable[[Connection, dict[str, Any]], None],
    ) -> bool:
        """Apply `change` only if the saved connection still holds the refresh token we used."""
        with self._sessions.begin() as session:
            row = session.get(Connection, service)
            if row is None:
                return False
            sealed = self._vault.open(row.sealed)
            if sealed.get("refresh_token") != old_refresh_token:
                return False
            change(row, sealed)
            row.updated_at = self._clock()
            return True

    # ---- signing out -----------------------------------------------------------------------

    async def revoke(self, service: Service) -> bool:
        """Delete the connection. True if the service confirmed (Spotify has nothing to confirm).

        The row is deleted even if Google cannot be reached or the saved tokens cannot be opened.
        """
        confirmed = True
        if service == "youtube":
            try:
                stored = self._load(service)
            except VaultError:
                stored, confirmed = None, False
            if stored is not None:
                confirmed = await self._revoke_at_google(stored.refresh_token)
        with self._sessions.begin() as session:
            row = session.get(Connection, service)
            if row is not None:
                session.delete(row)
        return confirmed

    async def _revoke_at_google(self, refresh_token: str) -> bool:
        try:
            response = await self._http.post(
                f"{self._settings.google_oauth_url}/revoke", data={"token": refresh_token}
            )
        except httpx.HTTPError:
            log.warning("Google could not be reached to revoke access")
            return False
        # "invalid_token" means Google already does not honour it, which is what was asked for.
        return response.status_code == 200 or (
            response.status_code == 400 and _oauth_error(response) == "invalid_token"
        )
