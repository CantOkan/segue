import csv
import io
import logging
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from conftest import StepClock, connect_spotify
from fakes import Internet
from fakes.spotify import FakeSpotify, song
from sqlalchemy import select
from starlette.testclient import TestClient

from segue.config import Settings
from segue.main import create_app
from segue.models import Connection, Migration, SourceList


class Rig:
    def __init__(self, client: TestClient, spotify: FakeSpotify, app: Any) -> None:
        self.client = client
        self.spotify = spotify
        self.app = app
        self.sleeps: list[float] = []

    def library(self) -> dict[str, Any]:
        return self.client.get("/api/library").json()  # type: ignore[no-any-return]

    def wait(self) -> dict[str, Any]:
        """Wait until the read has ended and return the library."""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            body = self.library()
            if body["reading"] is None:
                return body
            time.sleep(0.01)
        raise AssertionError("the read did not end")

    def read(self) -> dict[str, Any]:
        assert self.client.post("/api/library/read").status_code == 202
        return self.wait()

    def set_state(self, state: str) -> None:
        with self.app.state.sessions.begin() as session:
            session.scalars(select(Migration)).one().state = state


@pytest.fixture
def rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake_spotify: FakeSpotify,
) -> Iterator[Rig]:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    app = create_app(settings, clock=clock, sleep=sleep, http=http)
    with TestClient(app, base_url="http://127.0.0.1:8321") as client:
        client.portal.call(connect_spotify, app.state.sign_ins, internet)  # type: ignore[union-attr]
        made = Rig(client, fake_spotify, app)
        made.sleeps = sleeps
        yield made


def test_reading_saves_the_library(rig: Rig) -> None:
    rig.spotify.add_like(song("t1", "Dreams"))
    rig.spotify.add_playlist("p1", "Road trip", [song("t1", "Dreams"), song("t2", "Africa")])
    rig.spotify.add_playlist("daily", "Daily Mix", owner_id="spotify")
    assert rig.library() == {
        "lists": [],
        "first": [],
        "country": None,
        "chosen": False,
        "reading": None,
        "problem": None,
    }
    body = rig.read()
    assert body["problem"] is None
    assert body["lists"] == [
        {
            "id": 1,
            "kind": "liked",
            "name": "Liked Songs",
            "songs": 1,
            "movable": "yes",
            "selected": True,
            "mode": "new",
            "same_name": None,  # YouTube is not connected
            "added_later": False,
        },
        {
            "id": 2,
            "kind": "playlist",
            "name": "Road trip",
            "songs": 2,
            "movable": "yes",
            "selected": True,
            "mode": "new",
            "same_name": None,  # YouTube is not connected
            "added_later": False,
        },
        {
            "id": 3,
            "kind": "playlist",
            "name": "Daily Mix",
            "songs": 0,
            "movable": "made_by_spotify",
            "selected": False,
            "mode": "new",
            "same_name": None,  # YouTube is not connected
            "added_later": False,
        },
    ]


def test_progress_is_shown_while_reading(rig: Rig) -> None:
    rig.spotify.reply_delay = 0.05
    for number in range(120):
        rig.spotify.add_like(song(f"t{number}", f"Song {number}"))
    assert rig.client.post("/api/library/read").status_code == 202
    seen = set()
    while (message := rig.library()["reading"]) is not None:
        seen.add(message)
        time.sleep(0.01)
    assert any(item.startswith("Reading liked songs: ") and " of 120" in item for item in seen)


def test_two_read_requests_at_once_start_one_read(rig: Rig) -> None:
    rig.spotify.reply_delay = 0.05
    rig.spotify.add_like(song("t1", "Dreams"))
    before = len(rig.spotify.requests_to("/v1/me"))
    assert rig.client.post("/api/library/read").status_code == 202
    assert rig.client.post("/api/library/read").status_code == 202
    rig.wait()
    assert len(rig.spotify.requests_to("/v1/me")) - before == 1
    assert len(rig.spotify.requests_to("/v1/me/tracks")) == 1


def test_reading_during_a_move_is_refused(rig: Rig) -> None:
    rig.set_state("running")
    before = len(rig.spotify.requests)
    response = rig.client.post("/api/library/read")
    assert response.status_code == 409
    assert "move" in response.json()["detail"].lower()
    assert len(rig.spotify.requests) == before


def test_a_read_that_fails_halfway_saves_nothing(rig: Rig) -> None:
    rig.spotify.add_like(song("t1", "Dreams"))
    rig.spotify.add_playlist("p1", "Road trip", [song("t2", "Africa")])
    rig.spotify.fail_next(400, {"error": "secret-detail"}, path="/v1/playlists/p1/items")
    body = rig.read()
    assert body["lists"] == []
    assert body["problem"] and "secret-detail" not in body["problem"]


def test_a_failed_read_keeps_the_library_saved_before(rig: Rig) -> None:
    rig.spotify.add_like(song("t1", "Dreams"))
    first = rig.read()
    assert first["problem"] is None and first["lists"][0]["songs"] == 1
    rig.spotify.add_like(song("t2", "Africa"))
    rig.spotify.fail_next(401, path="/v1/me/tracks")
    rig.spotify.fail_next(401, path="/v1/me/tracks")
    failed = rig.read()
    assert failed["lists"] == first["lists"]
    assert failed["problem"] and "sign in" in failed["problem"].lower()
    assert rig.read()["problem"] is None  # the problem goes away with the next good read


def test_a_retry_after_of_an_hour_says_so_plainly(rig: Rig) -> None:
    rig.spotify.fail_next(429, path="/v1/me/tracks", headers={"Retry-After": "3600"})
    body = rig.read()
    assert body["problem"] and "busy" in body["problem"].lower()
    assert rig.sleeps == []


def test_not_signed_in(rig: Rig) -> None:
    with rig.app.state.sessions.begin() as session:
        session.delete(session.get(Connection, "spotify"))
    body = rig.read()
    assert body["problem"] and "sign in" in body["problem"].lower()


def test_a_second_read_keeps_the_users_choices(rig: Rig) -> None:
    rig.spotify.add_playlist("p1", "Road trip", [song("t1", "Dreams")])
    rig.read()
    with rig.app.state.sessions.begin() as session:
        session.scalars(
            select(SourceList).where(SourceList.spotify_id == "p1")
        ).one().selected = False
    rig.spotify.playlists[0].items.append(song("t2", "Africa"))
    body = rig.read()
    road_trip = next(item for item in body["lists"] if item["name"] == "Road trip")
    assert (road_trip["songs"], road_trip["selected"]) == (2, False)


def test_an_empty_library(rig: Rig) -> None:
    body = rig.read()
    assert body["problem"] is None
    assert [(item["kind"], item["songs"]) for item in body["lists"]] == [("liked", 0)]


def test_shutting_down_during_a_read_ends_the_task(rig: Rig) -> None:
    rig.spotify.reply_delay = 2
    rig.spotify.add_like(song("t1", "Dreams"))
    assert rig.client.post("/api/library/read").status_code == 202
    started = time.monotonic()
    rig.client.__exit__(None, None, None)
    assert time.monotonic() - started < 1.5


# ---- export ----------------------------------------------------------------------------------


def test_exports(rig: Rig) -> None:
    rig.spotify.add_like(song("t1", "=Dreams", ("Fleetwood Mac",), "Rumours"))
    rig.spotify.add_album("al1", "Tusk", "Fleetwood Mac")
    rig.read()
    as_json = rig.client.get("/api/library/export", params={"format": "json"})
    assert as_json.status_code == 200
    assert 'filename="segue-library.json"' in as_json.headers["content-disposition"]
    body = as_json.json()
    assert body["lists"][0]["songs"][0]["title"] == "=Dreams"  # JSON is exact
    assert body["by_hand"][0]["name"] == "Tusk"
    as_csv = rig.client.get("/api/library/export", params={"format": "csv"})
    assert 'filename="segue-library.csv"' in as_csv.headers["content-disposition"]
    assert as_csv.headers["content-type"].startswith("text/csv")
    assert as_csv.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(as_csv.content.decode("utf-8-sig"))))
    assert rows[1][3] == "'=Dreams"


def test_unknown_export_format_is_refused(rig: Rig) -> None:
    assert rig.client.get("/api/library/export", params={"format": "xml"}).status_code == 422
    assert rig.client.get("/api/library/export").status_code == 422


def test_progress_and_names_are_never_logged(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    rig.spotify.add_playlist("p1", "Secret Playlist Name", [song("t1", "Dreams"), None])
    rig.spotify.add_playlist("p2", "Other", [song("t2", "Africa")])
    rig.spotify.fail_next(400, path="/v1/playlists/p2/items")
    with caplog.at_level(logging.DEBUG):
        body = rig.read()
    assert body["problem"]
    assert "Secret Playlist Name" not in caplog.text
    assert "Reading" not in caplog.text
