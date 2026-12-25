import asyncio
import logging
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from conftest import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    SPOTIFY_CLIENT_ID,
    StepClock,
)
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube, youtube_error
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from segue.api.connect import hide_callback_queries
from segue.config import Settings
from segue.crypto import Vault
from segue.db import open_database
from segue.errors import ServiceError
from segue.main import create_app
from segue.models import Connection, Migration
from segue.signin import (
    GOOGLE_SCOPE,
    SPOTIFY_SCOPE,
    InvalidSignInInput,
    Service,
    SignInProblem,
    SignIns,
)

pytestmark = pytest.mark.anyio

SPOTIFY_REDIRECT = "http://127.0.0.1:8321/api/connect/spotify/callback"
YOUTUBE_REDIRECT = "http://127.0.0.1:8321/api/connect/youtube/callback"


class Rig:
    def __init__(
        self,
        settings: Settings,
        clock: StepClock,
        http: httpx.AsyncClient,
        internet: Internet,
        spotify: FakeSpotify,
        youtube: FakeYouTube,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.http = http
        self.internet = internet
        self.spotify = spotify
        self.youtube = youtube
        self.sessions: sessionmaker[Session] = open_database(settings.data_dir / "segue.db")
        self.vault = Vault(settings)
        self.sign_ins = SignIns(settings, self.sessions, self.vault, http, clock)

    def start(self, service: Service) -> str:
        if service == "spotify":
            return self.sign_ins.begin("spotify", SPOTIFY_CLIENT_ID, None)
        return self.sign_ins.begin("youtube", GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET)

    async def approve(self, address: str) -> dict[str, str]:
        """Open the sign-in address like a browser and return the callback's query."""
        # Straight through the fake network, so this stand-in browser adds no log lines.
        response = await self.internet.handle_async_request(httpx.Request("GET", address))
        assert response.status_code == 302
        query = parse_qs(urlparse(response.headers["location"]).query)
        return {key: values[0] for key, values in query.items()}

    async def sign_in(self, service: Service) -> None:
        callback = await self.approve(self.start(service))
        await self.sign_ins.finish(service, callback["state"], callback["code"])

    def connection(self, service: Service) -> Connection | None:
        with self.sessions() as session:
            return session.get(Connection, service)

    def set_migration_state(self, state: str) -> None:
        with self.sessions.begin() as session:
            migration = session.scalars(select(Migration)).one()
            migration.state = state  # type: ignore[assignment]

    def fake(self, service: Service) -> FakeSpotify | FakeYouTube:
        return self.spotify if service == "spotify" else self.youtube


@pytest.fixture
def rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake_spotify: FakeSpotify,
    fake_youtube: FakeYouTube,
) -> Iterator[Rig]:
    made = Rig(settings, clock, http, internet, fake_spotify, fake_youtube)
    yield made
    made.sessions.kw["bind"].dispose()


def query_of(address: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlparse(address).query).items()}


def listed(rig: Rig, service: Service) -> dict[str, Any]:
    (found,) = [one for one in rig.sign_ins.connections() if one["service"] == service]
    return found


async def problem_of(rig: Rig, service: Service, state: str, code: str | None) -> str:
    with pytest.raises(SignInProblem) as caught:
        await rig.sign_ins.finish(service, state, code)
    return caught.value.code


# ---- signing in ----------------------------------------------------------------------------


async def test_spotify_sign_in_without_secret(rig: Rig) -> None:
    address = rig.start("spotify")
    query = query_of(address)
    assert address.startswith("https://accounts.spotify.com/authorize?")
    assert query["redirect_uri"] == SPOTIFY_REDIRECT
    assert query["scope"] == SPOTIFY_SCOPE
    assert SPOTIFY_SCOPE == (
        "user-library-read playlist-read-private playlist-read-collaborative user-follow-read"
    )
    assert query["code_challenge_method"] == "S256"
    assert query["client_id"] == SPOTIFY_CLIENT_ID
    assert len(query["state"]) >= 22  # at least 128 bits when base64 encoded

    callback = await rig.approve(address)
    await rig.sign_ins.finish("spotify", callback["state"], callback["code"])

    exchange = rig.spotify.requests_to("/api/token")[0]
    assert exchange.form["redirect_uri"] == SPOTIFY_REDIRECT
    assert (
        "client_secret" not in exchange.form
    )  # the fake checked the verifier against the challenge
    row = rig.connection("spotify")
    assert row is not None
    assert (row.account_id, row.account_name, row.status) == (
        "listener-1",
        "Test Listener",
        "connected",
    )
    assert row.client_id == SPOTIFY_CLIENT_ID
    me = rig.spotify.requests_to("/v1/me")[0]
    assert me.headers["authorization"].startswith("Bearer ")
    token = await rig.sign_ins.token("spotify")
    assert token in rig.spotify.access_tokens
    assert token.encode() not in row.sealed  # tokens are sealed


async def test_spotify_name_falls_back_to_the_id(rig: Rig) -> None:
    rig.spotify.account = {"id": "no-name-user", "display_name": None}  # type: ignore[dict-item]
    await rig.sign_in("spotify")
    row = rig.connection("spotify")
    assert row is not None and row.account_name == "no-name-user"


async def test_google_sign_in(rig: Rig) -> None:
    address = rig.start("youtube")
    query = query_of(address)
    assert address.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert query["access_type"] == "offline"
    assert query["prompt"] == "consent"
    assert query["scope"] == GOOGLE_SCOPE == "https://www.googleapis.com/auth/youtube"
    assert query["redirect_uri"] == YOUTUBE_REDIRECT
    assert query["code_challenge_method"] == "S256"

    callback = await rig.approve(address)
    await rig.sign_ins.finish("youtube", callback["state"], callback["code"])

    exchange = rig.youtube.requests_to("/token")[0]
    assert exchange.form["client_secret"] == GOOGLE_CLIENT_SECRET
    assert exchange.form["redirect_uri"] == YOUTUBE_REDIRECT
    channels = rig.youtube.requests_to("/youtube/v3/channels")[0]
    assert channels.query == {"mine": "true", "part": "snippet"}
    row = rig.connection("youtube")
    assert row is not None
    assert (row.account_id, row.account_name) == ("UC-test-channel", "Test Channel")
    assert GOOGLE_CLIENT_SECRET.encode() not in row.sealed
    assert row.client_id == GOOGLE_CLIENT_ID


async def test_client_values_are_trimmed_and_required(rig: Rig) -> None:
    address = rig.sign_ins.begin("youtube", f"  {GOOGLE_CLIENT_ID}\n", f" {GOOGLE_CLIENT_SECRET} ")
    assert query_of(address)["client_id"] == GOOGLE_CLIENT_ID
    callback = await rig.approve(address)
    await rig.sign_ins.finish("youtube", callback["state"], callback["code"])  # secret matched
    with pytest.raises(InvalidSignInInput):
        rig.sign_ins.begin("spotify", "   ", None)
    with pytest.raises(InvalidSignInInput):
        rig.sign_ins.begin("youtube", GOOGLE_CLIENT_ID, None)
    with pytest.raises(InvalidSignInInput):
        rig.sign_ins.begin("youtube", GOOGLE_CLIENT_ID, "  ")


# ---- states --------------------------------------------------------------------------------


async def test_wrong_or_reused_state_is_refused(rig: Rig) -> None:
    callback = await rig.approve(rig.start("spotify"))
    assert await problem_of(rig, "spotify", "not-the-state", callback["code"]) == "expired_link"
    assert rig.spotify.requests_to("/api/token") == []

    await rig.sign_ins.finish("spotify", callback["state"], callback["code"])
    sent = len(rig.spotify.requests)
    assert await problem_of(rig, "spotify", callback["state"], callback["code"]) == "expired_link"
    assert len(rig.spotify.requests) == sent


async def test_a_state_belongs_to_its_service(rig: Rig) -> None:
    callback = await rig.approve(rig.start("spotify"))
    assert await problem_of(rig, "youtube", callback["state"], callback["code"]) == "expired_link"
    assert rig.youtube.requests_to("/token") == []
    await rig.sign_ins.finish("spotify", callback["state"], callback["code"])  # still good


@pytest.mark.parametrize(("seconds", "works"), [(599, True), (601, False)])
async def test_state_expires_after_10_minutes(rig: Rig, seconds: int, works: bool) -> None:
    callback = await rig.approve(rig.start("spotify"))
    rig.clock.advance(seconds)
    if works:
        await rig.sign_ins.finish("spotify", callback["state"], callback["code"])
    else:
        assert (
            await problem_of(rig, "spotify", callback["state"], callback["code"]) == "expired_link"
        )
        assert rig.spotify.requests_to("/api/token") == []


async def test_only_20_sign_ins_wait_and_the_oldest_goes_first(rig: Rig) -> None:
    states = [query_of(rig.start("spotify"))["state"] for _ in range(21)]
    assert len(set(states)) == 21
    assert await problem_of(rig, "spotify", states[0], "x") == "expired_link"
    # The second oldest is still waiting: it gets as far as the (refused) token request.
    assert await problem_of(rig, "spotify", states[1], "x") == "failed"


# ---- problems ------------------------------------------------------------------------------


async def test_denied(rig: Rig) -> None:
    rig.spotify.deny_next = True
    callback = await rig.approve(rig.start("spotify"))
    assert "code" not in callback
    with pytest.raises(SignInProblem) as caught:
        await rig.sign_ins.finish("spotify", callback["state"], None, callback["error"])
    assert caught.value.code == "denied"
    assert rig.connection("spotify") is None


async def test_other_service_errors_and_missing_code_fail(rig: Rig) -> None:
    for error in ("server_error", None):
        state = query_of(rig.start("spotify"))["state"]
        with pytest.raises(SignInProblem) as caught:
            await rig.sign_ins.finish("spotify", state, None, error)
        assert caught.value.code == "failed"


async def test_google_account_without_a_channel(rig: Rig) -> None:
    rig.youtube.channel = None
    assert await finish_problem(rig, "youtube") == "no_channel"
    assert rig.connection("youtube") is None


async def test_signup_required_means_no_channel(rig: Rig) -> None:
    rig.youtube.fail_next(
        401, youtube_error(401, "youtubeSignupRequired"), path="/youtube/v3/channels"
    )
    assert await finish_problem(rig, "youtube") == "no_channel"
    rig.youtube.fail_next(404, youtube_error(404, "channelNotFound"), path="/youtube/v3/channels")
    assert await finish_problem(rig, "youtube") == "no_channel"
    assert rig.connection("youtube") is None


async def test_api_not_enabled(rig: Rig) -> None:
    rig.youtube.api_enabled = False
    assert await finish_problem(rig, "youtube") == "api_off"
    assert rig.connection("youtube") is None


async def test_no_refresh_token_in_the_answer_fails(rig: Rig) -> None:
    rig.youtube.omit_refresh_token = True
    assert await finish_problem(rig, "youtube") == "failed"
    assert rig.connection("youtube") is None


async def test_a_refused_token_request_fails(rig: Rig) -> None:
    rig.spotify.fail_next(500, {"error": "server_error"}, path="/api/token")
    assert await finish_problem(rig, "spotify") == "failed"
    assert rig.connection("spotify") is None


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.RemoteProtocolError])
async def test_a_service_without_an_answer_fails_cleanly(
    rig: Rig, error: type[httpx.TransportError]
) -> None:
    callback = await rig.approve(rig.start("spotify"))
    rig.internet.break_host("accounts.spotify.com", error)
    assert await problem_of(rig, "spotify", callback["state"], callback["code"]) == "failed"


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
@pytest.mark.parametrize("host", ["accounts.spotify.com", "api.spotify.com"])
async def test_no_way_to_the_service(
    rig: Rig, host: str, error: type[httpx.TransportError]
) -> None:
    callback = await rig.approve(rig.start("spotify"))
    rig.internet.break_host(host, error)
    problem = await problem_of(rig, "spotify", callback["state"], callback["code"])
    assert problem == "spotify_unreachable"
    assert rig.connection("spotify") is None


async def finish_problem(rig: Rig, service: Service) -> str:
    callback = await rig.approve(rig.start(service))
    return await problem_of(rig, service, callback["state"], callback["code"])


async def test_a_failed_new_sign_in_keeps_the_old_connection(rig: Rig) -> None:
    await rig.sign_in("youtube")
    before = rig.connection("youtube")
    assert before is not None
    old_sealed = before.sealed
    rig.youtube.channel = None
    assert await finish_problem(rig, "youtube") == "no_channel"
    rig.youtube.channel = {"id": "UC-test-channel", "title": "Test Channel"}
    rig.youtube.api_enabled = False
    assert await finish_problem(rig, "youtube") == "api_off"
    after = rig.connection("youtube")
    assert after is not None and after.sealed == old_sealed and after.status == "connected"
    rig.youtube.api_enabled = True
    assert await rig.sign_ins.token("youtube") in rig.youtube.access_tokens


# ---- a different account -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "allowed"),
    [
        ("choosing", True),
        ("test_check", False),
        ("ready", False),
        ("finished", False),
        ("testing", False),
        ("running", False),
        ("paused", False),
        ("checking", False),
    ],
)
async def test_other_account_refused_during_a_move(rig: Rig, state: str, allowed: bool) -> None:
    await rig.sign_in("youtube")
    rig.set_migration_state(state)
    rig.youtube.channel = {"id": "UC-someone-else", "title": "Someone Else"}
    if allowed:
        await rig.sign_in("youtube")
        row = rig.connection("youtube")
        assert row is not None and row.account_id == "UC-someone-else"
    else:
        assert await finish_problem(rig, "youtube") == "other_account"
        row = rig.connection("youtube")
        assert row is not None and row.account_id == "UC-test-channel"


async def test_the_same_account_restores_an_expired_connection_during_a_move(rig: Rig) -> None:
    await rig.sign_in("spotify")
    rig.set_migration_state("running")
    rig.clock.advance(7200)
    rig.spotify.revoke_all_refresh_tokens()
    with pytest.raises(ServiceError):
        await rig.sign_ins.token("spotify")
    row = rig.connection("spotify")
    assert row is not None and row.status == "expired"

    await rig.sign_in("spotify")
    row = rig.connection("spotify")
    assert row is not None and row.status == "connected"
    assert await rig.sign_ins.token("spotify") in rig.spotify.access_tokens


# ---- tokens --------------------------------------------------------------------------------


async def test_token_refreshes_and_keeps_old_refresh_token(rig: Rig) -> None:
    await rig.sign_in("youtube")
    first = await rig.sign_ins.token("youtube")
    rig.clock.advance(3600 - 61)  # not yet within the last minute
    assert await rig.sign_ins.token("youtube") == first
    assert len(rig.youtube.requests_to("/token")) == 1

    rig.clock.advance(2)
    second = await rig.sign_ins.token("youtube")
    assert second != first and second in rig.youtube.access_tokens
    refresh = rig.youtube.requests_to("/token")[1]
    assert refresh.form["grant_type"] == "refresh_token"
    assert refresh.form["client_secret"] == GOOGLE_CLIENT_SECRET
    # Google sent no new refresh token, so the old one is still used and still works.
    rig.clock.advance(3600)
    assert await rig.sign_ins.token("youtube") not in (first, second)
    first_refresh = rig.youtube.requests_to("/token")[0]
    assert first_refresh.form["grant_type"] == "authorization_code"
    assert (
        rig.youtube.requests_to("/token")[2].form["refresh_token"] == refresh.form["refresh_token"]
    )


async def test_a_replaced_refresh_token_is_saved_before_token_returns(rig: Rig) -> None:
    rig.spotify.rotate_refresh_tokens = True
    await rig.sign_in("spotify")
    rig.clock.advance(3600)
    await rig.sign_ins.token("spotify")
    rig.clock.advance(3600)
    await rig.sign_ins.token("spotify")  # works only if the replacement was kept
    assert len(rig.spotify.refresh_tokens) == 1


async def test_two_calls_at_once_cause_one_refresh(rig: Rig) -> None:
    await rig.sign_in("spotify")
    rig.clock.advance(3600)
    one, two = await asyncio.gather(rig.sign_ins.token("spotify"), rig.sign_ins.token("spotify"))
    assert one == two
    grants = [r.form["grant_type"] for r in rig.spotify.requests_to("/api/token")]
    assert grants == ["authorization_code", "refresh_token"]


async def test_a_rejected_token_is_renewed_before_it_expires(rig: Rig) -> None:
    await rig.sign_in("spotify")
    saved = await rig.sign_ins.token("spotify")
    renewed = await rig.sign_ins.token("spotify", rejected=saved)
    assert renewed != saved
    assert await rig.sign_ins.token("spotify") == renewed  # saved, fresh, no further refresh
    grants = [r.form["grant_type"] for r in rig.spotify.requests_to("/api/token")]
    assert grants == ["authorization_code", "refresh_token"]


async def test_a_rejected_token_that_is_already_replaced_is_not_renewed_again(rig: Rig) -> None:
    await rig.sign_in("spotify")
    saved = await rig.sign_ins.token("spotify")
    renewed = await rig.sign_ins.token("spotify", rejected=saved)
    again = await rig.sign_ins.token("spotify", rejected=saved)  # a late caller with the old one
    assert again == renewed
    assert len(rig.spotify.requests_to("/api/token")) == 2


async def test_callers_reporting_the_same_rejected_token_cause_one_refresh(rig: Rig) -> None:
    await rig.sign_in("spotify")
    saved = await rig.sign_ins.token("spotify")
    results = await asyncio.gather(
        *(rig.sign_ins.token("spotify", rejected=saved) for _ in range(3))
    )
    assert len(set(results)) == 1 and results[0] != saved
    grants = [r.form["grant_type"] for r in rig.spotify.requests_to("/api/token")]
    assert grants == ["authorization_code", "refresh_token"]


async def test_invalid_grant_marks_connection_expired(rig: Rig) -> None:
    await rig.sign_in("youtube")
    rig.clock.advance(3600)
    rig.youtube.revoke_all_refresh_tokens()
    with pytest.raises(ServiceError) as caught:
        await rig.sign_ins.token("youtube")
    assert caught.value.kind == "signed_out"
    row = rig.connection("youtube")
    assert row is not None and row.status == "expired"
    sent = len(rig.youtube.requests)
    with pytest.raises(ServiceError) as again:
        await rig.sign_ins.token("youtube")
    assert again.value.kind == "signed_out" and len(rig.youtube.requests) == sent


async def test_no_connection_means_signed_out(rig: Rig) -> None:
    with pytest.raises(ServiceError) as caught:
        await rig.sign_ins.token("spotify")
    assert caught.value.kind == "signed_out"


@pytest.mark.parametrize("failure", [429, 500, 503, "timeout"])
async def test_a_busy_service_changes_nothing(rig: Rig, failure: int | str) -> None:
    await rig.sign_in("spotify")
    before = rig.connection("spotify")
    assert before is not None
    sealed = before.sealed
    rig.clock.advance(3600)
    if failure == "timeout":
        rig.internet.break_host("accounts.spotify.com", httpx.ReadTimeout)
    else:
        assert isinstance(failure, int)
        rig.spotify.fail_next(failure, {"error": "x"}, path="/api/token")
    with pytest.raises(ServiceError) as caught:
        await rig.sign_ins.token("spotify")
    assert caught.value.kind == "busy"
    after = rig.connection("spotify")
    assert after is not None and after.status == "connected" and after.sealed == sealed
    rig.internet.mend_host("accounts.spotify.com")
    assert await rig.sign_ins.token("spotify") in rig.spotify.access_tokens


# ---- signing out ---------------------------------------------------------------------------


async def test_revoke_youtube_calls_google_then_deletes(rig: Rig) -> None:
    await rig.sign_in("youtube")
    refresh = next(iter(rig.youtube.refresh_tokens))
    assert await rig.sign_ins.revoke("youtube") is True
    assert rig.youtube.requests_to("/revoke")[0].form == {"token": refresh}
    assert rig.connection("youtube") is None
    assert rig.youtube.refresh_tokens == {}


async def test_revoke_deletes_even_when_google_is_unreachable(rig: Rig) -> None:
    await rig.sign_in("youtube")
    rig.internet.break_host("oauth2.googleapis.com")
    assert await rig.sign_ins.revoke("youtube") is False
    assert rig.connection("youtube") is None


async def test_revoke_spotify_only_deletes_the_row(rig: Rig) -> None:
    await rig.sign_in("spotify")
    sent = len(rig.spotify.requests)
    assert await rig.sign_ins.revoke("spotify") is True
    assert rig.connection("spotify") is None
    assert len(rig.spotify.requests) == sent
    assert await rig.sign_ins.revoke("spotify") is True  # nothing left to remove


async def test_forgotten_sign_ins_cannot_be_finished(rig: Rig) -> None:
    services: tuple[Service, ...] = ("spotify", "youtube")
    callbacks = [(service, await rig.approve(rig.start(service))) for service in services]
    rig.sign_ins.forget_started()
    for service, callback in callbacks:
        problem = await problem_of(rig, service, callback["state"], callback["code"])
        assert problem == "expired_link"
    await rig.sign_in("youtube")  # a new one works
    assert rig.connection("youtube") is not None


async def test_nothing_is_saved_after_the_move_was_cleaned_up(rig: Rig) -> None:
    callback = await rig.approve(rig.start("youtube"))
    with rig.sessions.begin() as session:
        session.execute(update(Migration).values(cleaned_up_at=rig.clock()))
    problem = await problem_of(rig, "youtube", callback["state"], callback["code"])
    assert problem == "expired_link"
    assert rig.connection("youtube") is None


# ---- logs and the endpoints ----------------------------------------------------------------


def known_secrets(rig: Rig, extra: list[str]) -> list[str]:
    forms = [v for f in (rig.spotify, rig.youtube) for r in f.requests for v in r.form.values()]
    secrets_ = rig.spotify.issued + rig.youtube.issued + forms + extra
    return [s for s in secrets_ if len(s) > 8 and s not in (SPOTIFY_REDIRECT, YOUTUBE_REDIRECT)]


async def test_secrets_never_logged(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    spotify_state = query_of(rig.start("spotify"))["state"]
    await rig.sign_in("spotify")
    await rig.sign_in("youtube")
    rig.clock.advance(3600)
    await rig.sign_ins.token("spotify")
    await rig.sign_ins.token("youtube")
    rig.youtube.channel = None
    await finish_problem(rig, "youtube")
    rig.spotify.revoke_all_refresh_tokens()
    rig.clock.advance(3600)
    with pytest.raises(ServiceError):
        await rig.sign_ins.token("spotify")
    await rig.sign_ins.revoke("youtube")
    assert caplog.records  # something was logged, so the check below means something
    leaked = [
        s for s in known_secrets(rig, [spotify_state, GOOGLE_CLIENT_SECRET]) if s in caplog.text
    ]
    assert leaked == []


async def test_endpoints_hand_out_no_credentials(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    app = create_app(rig.settings, clock=rig.clock, http=rig.http)
    app_sessions = app.state.sessions
    seen: list[httpx.Response] = []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8321"
    ) as client:

        async def call(method: str, path: str, **kwargs: Any) -> httpx.Response:
            response = await client.request(method, path, **kwargs)
            seen.append(response)
            return response

        # Not signed in yet.
        nothing = {"account_name": None, "status": None, "has_keys": False}
        assert (await call("GET", "/api/connections")).json() == [
            {"service": "spotify", **nothing},
            {"service": "youtube", **nothing},
        ]

        for body in (
            {"client_id": "  "},
            {"client_id": GOOGLE_CLIENT_ID},
            {"client_id": GOOGLE_CLIENT_ID, "client_secret": " "},
        ):
            refused = await call("POST", "/api/connect/youtube", json=body)
            assert refused.status_code == 422
        assert (
            await call("POST", "/api/connect/spotify", json={"client_id": ""})
        ).status_code == 422
        assert (
            await call("POST", "/api/connect/nowhere", json={"client_id": "a"})
        ).status_code == 422

        # A full Google sign-in through the endpoints.
        opened = await call(
            "POST",
            "/api/connect/youtube",
            json={"client_id": f" {GOOGLE_CLIENT_ID} ", "client_secret": GOOGLE_CLIENT_SECRET},
        )
        assert opened.status_code == 200 and set(opened.json()) == {"open"}
        callback = await rig.approve(opened.json()["open"])
        done = await call("GET", "/api/connect/youtube/callback", params=callback)
        assert done.status_code == 303 and done.headers["location"] == "/setup"

        # Spotify: an unknown state, then the user saying no, then a service error text.
        for params, code in (
            ({"state": "unknown", "code": "abc"}, "expired_link"),
            ({}, "expired_link"),
        ):
            refused = await call("GET", "/api/connect/spotify/callback", params=params)
            assert refused.headers["location"] == f"/setup?problem={code}"
        rig.spotify.deny_next = True
        opened = await call("POST", "/api/connect/spotify", json={"client_id": SPOTIFY_CLIENT_ID})
        callback = await rig.approve(opened.json()["open"])
        denied = await call("GET", "/api/connect/spotify/callback", params=callback)
        assert denied.headers["location"] == "/setup?problem=denied"
        opened = await call("POST", "/api/connect/spotify", json={"client_id": SPOTIFY_CLIENT_ID})
        state = query_of(opened.json()["open"])["state"]
        odd = await call(
            "GET",
            "/api/connect/spotify/callback",
            params={"state": state, "error": "secret words from the service"},
        )
        assert odd.headers["location"] == "/setup?problem=failed"

        listed = await call("GET", "/api/connections")
        assert listed.json() == [
            {"service": "spotify", "account_name": None, "status": None, "has_keys": True},
            {
                "service": "youtube",
                "account_name": "Test Channel",
                "status": "connected",
                "has_keys": True,
            },
        ]
        for service in ("spotify", "youtube"):
            again = await call("POST", f"/api/connect/{service}", json={})
            assert again.status_code == 200 and set(again.json()) == {"open"}

    app_sessions.kw["bind"].dispose()
    # The sign-in address carries the client ID and its own state, but no secret or verifier.
    forbidden = [s for s in known_secrets(rig, [GOOGLE_CLIENT_SECRET]) if "-client" not in s]
    # Lines about this test's own calls into the app are the stand-in browser's, not the app's.
    app_log = "\n".join(m for m in caplog.messages if "http://127.0.0.1:8321/" not in m)
    texts = [r.text + str(dict(r.headers)) for r in seen] + [app_log]
    assert [s for s in forbidden for text in texts if s in text] == []


def test_the_access_log_hides_callback_queries() -> None:
    hide_callback_queries()
    hide_callback_queries()
    access = logging.getLogger("uvicorn.access")
    records = [
        logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:1", "GET", path, "1.1", 303),
            None,
        )
        for path in ("/api/connect/spotify/callback?code=abc&state=def", "/api/connections")
    ]
    for record in records:
        assert access.filter(record)
    first = records[0].getMessage()
    assert "abc" not in first and "def" not in first
    assert "/api/connect/spotify/callback" in first
    assert "/api/connections" in records[1].getMessage()
    assert len([f for f in access.filters if type(f).__name__ == "_HideCallbackQuery"]) == 1


# ---- fix round 1 ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"client_secret": "TOP-SECRET-VALUE"},
        {"client_id": "abc", "client_secret": ["TOP-SECRET-VALUE"]},
        {"client_id": {"TOP-SECRET-VALUE": 1}},
        ["TOP-SECRET-VALUE"],
    ],
)
async def test_invalid_requests_get_a_plain_422_without_their_input(rig: Rig, body: Any) -> None:
    app = create_app(rig.settings, clock=rig.clock, http=rig.http)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8321"
    ) as client:
        response = await client.post("/api/connect/youtube", json=body)
    app.state.sessions.kw["bind"].dispose()
    assert response.status_code == 422
    assert "TOP-SECRET-VALUE" not in response.text and "input" not in response.text
    assert response.json() == {"detail": "Something in this request is missing or not valid."}


async def test_cancelling_a_refresh_keeps_the_replacement_token(rig: Rig) -> None:
    rig.spotify.rotate_refresh_tokens = True
    await rig.sign_in("spotify")
    rig.clock.advance(3600)
    rig.spotify.reply_delay = 0.05
    caller = asyncio.create_task(rig.sign_ins.token("spotify"))
    await asyncio.sleep(0.03)  # Spotify has replaced the token; the answer is not back yet
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    rig.spotify.reply_delay = 0
    await asyncio.sleep(0.1)
    assert await rig.sign_ins.token("spotify") in rig.spotify.access_tokens
    row = rig.connection("spotify")
    assert row is not None and row.status == "connected"
    grants = [r.form["grant_type"] for r in rig.spotify.requests_to("/api/token")]
    assert grants == ["authorization_code", "refresh_token"]


async def test_closing_waits_for_a_running_refresh(rig: Rig) -> None:
    rig.spotify.rotate_refresh_tokens = True
    await rig.sign_in("spotify")
    rig.clock.advance(3600)
    rig.spotify.reply_delay = 0.05
    caller = asyncio.create_task(rig.sign_ins.token("spotify"))
    await asyncio.sleep(0.03)
    caller.cancel()
    await rig.sign_ins.aclose(timeout=2)
    rig.spotify.reply_delay = 0
    assert await rig.sign_ins.token("spotify") in rig.spotify.access_tokens  # no refresh needed


async def test_closing_gives_up_on_a_stuck_refresh(rig: Rig) -> None:
    await rig.sign_in("spotify")
    rig.clock.advance(3600)
    rig.spotify.reply_delay = 5
    caller = asyncio.create_task(rig.sign_ins.token("spotify"))
    await asyncio.sleep(0.03)
    await rig.sign_ins.aclose(timeout=0.05)
    with pytest.raises(asyncio.CancelledError):
        await caller


async def test_a_database_failure_while_saving_is_a_failed_sign_in(
    rig: Rig, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise OperationalError("INSERT ... VALUES (?)", ("Test Listener",), Exception("locked"))

    monkeypatch.setattr(rig.sign_ins, "_save", broken)
    caplog.set_level(logging.DEBUG)
    assert await finish_problem(rig, "spotify") == "failed"
    assert "OperationalError" in caplog.text
    assert "Test Listener" not in caplog.text and SPOTIFY_CLIENT_ID not in caplog.text


async def test_cancelling_finish_is_not_turned_into_a_problem(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def cancelled(*_args: Any, **_kwargs: Any) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(rig.sign_ins, "_exchange", cancelled)
    callback = await rig.approve(rig.start("spotify"))
    with pytest.raises(asyncio.CancelledError):
        await rig.sign_ins.finish("spotify", callback["state"], callback["code"])


def test_database_errors_hide_their_parameters(rig: Rig) -> None:
    assert rig.sessions.kw["bind"].hide_parameters is True


@pytest.mark.parametrize("error", ["invalid_client", "unauthorized_client"])
async def test_a_refusal_that_only_signing_in_again_fixes_expires_the_connection(
    rig: Rig, error: str
) -> None:
    await rig.sign_in("spotify")
    rig.clock.advance(3600)
    rig.spotify.fail_next(400, {"error": error}, path="/api/token")
    with pytest.raises(ServiceError) as caught:
        await rig.sign_ins.token("spotify")
    assert caught.value.kind == "signed_out"
    row = rig.connection("spotify")
    assert row is not None and row.status == "expired"


def break_the_seal(rig: Rig, service: Service) -> None:
    with rig.sessions.begin() as session:
        row = session.get(Connection, service)
        assert row is not None
        row.sealed = b"sealed with another key"


async def test_unreadable_credentials_expire_the_connection(rig: Rig) -> None:
    await rig.sign_in("youtube")
    break_the_seal(rig, "youtube")
    for _ in range(2):
        with pytest.raises(ServiceError) as caught:
            await rig.sign_ins.token("youtube")
        assert caught.value.kind == "signed_out"
    row = rig.connection("youtube")
    assert row is not None and row.status == "expired"
    assert listed(rig, "youtube")["status"] == "expired"


async def test_sign_in_rules_still_apply_to_unreadable_credentials(rig: Rig) -> None:
    await rig.sign_in("youtube")
    break_the_seal(rig, "youtube")
    rig.set_migration_state("running")
    rig.youtube.channel = {"id": "UC-someone-else", "title": "Someone Else"}
    assert await finish_problem(rig, "youtube") == "other_account"
    rig.youtube.channel = {"id": "UC-test-channel", "title": "Test Channel"}
    await rig.sign_in("youtube")
    assert await rig.sign_ins.token("youtube") in rig.youtube.access_tokens


# ---- keys are pasted once ------------------------------------------------------------------

SERVICES: tuple[Service, ...] = ("spotify", "youtube")


async def with_known_keys(rig: Rig, service: Service) -> None:
    callback = await rig.approve(rig.sign_ins.begin(service))
    await rig.sign_ins.finish(service, callback["state"], callback["code"])


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("status", ["connected", "expired"])
async def test_signing_in_again_needs_no_keys(rig: Rig, service: Service, status: str) -> None:
    await rig.sign_in(service)
    with rig.sessions.begin() as session:
        session.get_one(Connection, service).status = status  # type: ignore[assignment]
    assert listed(rig, service)["has_keys"] is True
    await with_known_keys(rig, service)  # the fake checks the client ID and the secret
    assert listed(rig, service)["status"] == "connected"
    assert await rig.sign_ins.token(service) in rig.fake(service).access_tokens


@pytest.mark.parametrize("service", SERVICES)
async def test_without_any_keys_there_is_nothing_to_sign_in_with(
    rig: Rig, service: Service
) -> None:
    assert listed(rig, service) == {
        "service": service,
        "account_name": None,
        "status": None,
        "has_keys": False,
    }
    with pytest.raises(InvalidSignInInput) as caught:
        rig.sign_ins.begin(service)
    assert "Paste" in str(caught.value)


async def test_a_failed_attempt_is_tried_again_without_its_keys(rig: Rig) -> None:
    rig.youtube.api_enabled = False
    assert await finish_problem(rig, "youtube") == "api_off"
    assert listed(rig, "youtube")["has_keys"] is True
    assert listed(rig, "youtube")["status"] is None
    assert listed(rig, "spotify")["has_keys"] is False
    rig.youtube.api_enabled = True
    await with_known_keys(rig, "youtube")
    assert listed(rig, "youtube")["status"] == "connected"


async def test_an_attempt_that_never_came_back_counts_too(rig: Rig) -> None:
    """Google shows some errors on its own page, such as a wrong redirect address."""
    rig.start("youtube")
    rig.clock.advance(3600)
    assert listed(rig, "youtube")["has_keys"] is True
    await with_known_keys(rig, "youtube")


async def test_keys_of_an_attempt_are_only_in_memory(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig.youtube.api_enabled = False
    await finish_problem(rig, "youtube")
    files = [one for one in rig.settings.data_dir.rglob("*") if one.is_file()]
    assert files
    for key in (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET):
        assert not any(key.encode() in one.read_bytes() for one in files)
        assert key not in caplog.text
    restarted = SignIns(rig.settings, rig.sessions, rig.vault, rig.http, rig.clock)
    assert [one["has_keys"] for one in restarted.connections()] == [False, False]
    with pytest.raises(InvalidSignInInput):
        restarted.begin("youtube")


async def test_a_success_forgets_the_keys_of_the_attempt(rig: Rig) -> None:
    await rig.sign_in("youtube")
    await rig.sign_ins.revoke("youtube")  # with the connection, its keys are gone
    assert listed(rig, "youtube")["has_keys"] is False


async def test_a_success_keeps_newer_keys_from_another_tab(rig: Rig) -> None:
    callback = await rig.approve(rig.start("youtube"))
    rig.youtube.add_client("another-client", "another-secret")
    rig.sign_ins.begin("youtube", "another-client", "another-secret")
    await rig.sign_ins.finish("youtube", callback["state"], callback["code"])
    row = rig.connection("youtube")
    assert row is not None and row.client_id == GOOGLE_CLIENT_ID
    await with_known_keys(rig, "youtube")
    row = rig.connection("youtube")
    assert row is not None and row.client_id == "another-client"


async def test_new_keys_replace_those_of_the_attempt_before(rig: Rig) -> None:
    rig.sign_ins.begin("youtube", "old-client", "old-secret")
    rig.start("youtube")
    assert query_of(rig.sign_ins.begin("youtube"))["client_id"] == GOOGLE_CLIENT_ID
    await with_known_keys(rig, "youtube")


async def test_the_last_attempt_goes_before_the_saved_connection(rig: Rig) -> None:
    """Someone who made another app and then has to fix something in it wants that app."""
    await rig.sign_in("youtube")
    rig.youtube.add_client("another-client", "another-secret")
    rig.youtube.api_enabled = False
    callback = await rig.approve(rig.sign_ins.begin("youtube", "another-client", "another-secret"))
    assert await problem_of(rig, "youtube", callback["state"], callback["code"]) == "api_off"
    rig.youtube.api_enabled = True
    await with_known_keys(rig, "youtube")
    row = rig.connection("youtube")
    assert row is not None and row.client_id == "another-client"


async def test_refused_input_replaces_no_keys(rig: Rig) -> None:
    rig.start("youtube")
    with pytest.raises(InvalidSignInInput):
        rig.sign_ins.begin("youtube", "another-client", " ")
    assert query_of(rig.sign_ins.begin("youtube"))["client_id"] == GOOGLE_CLIENT_ID


async def test_forgetting_what_was_started_forgets_its_keys(rig: Rig) -> None:
    rig.start("youtube")
    rig.sign_ins.forget_started()
    assert listed(rig, "youtube")["has_keys"] is False


async def test_a_secret_that_cannot_be_opened_is_not_known(rig: Rig) -> None:
    for service in SERVICES:
        await rig.sign_in(service)
        break_the_seal(rig, service)
    assert listed(rig, "youtube")["has_keys"] is False
    with pytest.raises(InvalidSignInInput):
        rig.sign_ins.begin("youtube")
    assert listed(rig, "spotify")["has_keys"] is True  # Spotify needs no secret
    await with_known_keys(rig, "spotify")


NO_KEYS = {
    "spotify": "Segue doesn't know the client ID of your Spotify app. Paste it first.",
    "youtube": "Segue doesn't know the client ID and secret of your Google app. Paste them first.",
}


async def post_connect(rig: Rig, service: Service, **request: Any) -> httpx.Response:
    """What the running app answers, with the sign-ins of `rig`."""
    app = create_app(rig.settings, clock=rig.clock, http=rig.http)
    app.state.sign_ins = rig.sign_ins
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8321"
    ) as client:
        response = await client.post(f"/api/connect/{service}", **request)
    app.state.sessions.kw["bind"].dispose()
    return response


WITHOUT_KEYS: list[dict[str, Any]] = [
    {},
    {"headers": {"Content-Type": "application/json"}},
    {"json": {}},
    {"json": {"client_id": None}},
    {"json": {"client_id": None, "client_secret": None}},
]


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("request_", WITHOUT_KEYS, ids=str)
async def test_a_request_without_keys_uses_the_known_ones(
    rig: Rig, service: Service, request_: dict[str, Any]
) -> None:
    refused = await post_connect(rig, service, **request_)
    assert (refused.status_code, refused.json()) == (422, {"detail": NO_KEYS[service]})
    started = query_of(rig.start(service))
    answer = await post_connect(rig, service, **request_)
    assert answer.status_code == 200
    assert query_of(answer.json()["open"])["client_id"] == started["client_id"]


@pytest.mark.parametrize("more", [{}, {"client_id": None}])
async def test_a_secret_without_an_id_is_refused_also_with_known_keys(
    rig: Rig, more: dict[str, Any]
) -> None:
    rig.start("youtube")
    answer = await post_connect(rig, "youtube", json={"client_secret": "TOP-SECRET-VALUE", **more})
    assert answer.status_code == 422
    assert answer.json() == {"detail": "Something in this request is missing or not valid."}
    assert query_of(rig.sign_ins.begin("youtube"))["client_id"] == GOOGLE_CLIENT_ID
