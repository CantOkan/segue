import logging
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from conftest import StepClock, connect_spotify
from fakes import Internet
from fakes.spotify import FakeSpotify, episode, local_file, song
from sqlalchemy.orm import Session, sessionmaker

from segue.config import Settings
from segue.crypto import Vault
from segue.db import open_database
from segue.errors import ServiceError
from segue.signin import SignIns
from segue.sources.base import ByHand, Library, ReadList
from segue.sources.spotify import Spotify

pytestmark = pytest.mark.anyio


class Rig:
    def __init__(
        self, settings: Settings, clock: StepClock, http: httpx.AsyncClient, internet: Internet
    ) -> None:
        self.internet = internet
        self.sessions: sessionmaker[Session] = open_database(settings.data_dir / "segue.db")
        self.sign_ins = SignIns(settings, self.sessions, Vault(settings), http, clock)
        self.sleeps: list[float] = []
        self.messages: list[str] = []
        self.spotify = Spotify(settings, self.sign_ins, http, self.sleep)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    async def read(self) -> Library:
        return await self.spotify.read(self.messages.append)

    def by_hand(self, library: Library, kind: str) -> list[ByHand]:
        return [item for item in library.by_hand if item.kind == kind]


@pytest.fixture
async def rig(
    settings: Settings, clock: StepClock, http: httpx.AsyncClient, internet: Internet
) -> AsyncIterator[Rig]:
    made = Rig(settings, clock, http, internet)
    await connect_spotify(made.sign_ins, internet)
    yield made
    made.sessions.kw["bind"].dispose()


def playlist_named(library: Library, name: str) -> ReadList:
    return next(item for item in library.lists if item.name == name)


def titles(read_list: ReadList) -> list[str]:
    return [item.title for item in read_list.songs]


# ---- what is read ----------------------------------------------------------------------------


async def test_likes_are_stored_oldest_first(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_like(
        song("t1", "Dreams", ("Fleetwood Mac",), "Rumours", 257_000), "2020-01-01T10:00:00Z"
    )
    fake_spotify.add_like(song("t2", "Gold Dust Woman"), "2021-02-03T04:05:06Z")
    fake_spotify.add_like(song("t3", "Go Your Own Way"), "2022-03-04T05:06:07Z")
    library = await rig.read()
    liked = library.lists[0]
    assert (liked.kind, liked.spotify_id, liked.movable) == ("liked", "liked", "yes")
    assert titles(liked) == ["Dreams", "Gold Dust Woman", "Go Your Own Way"]
    first = liked.songs[0]
    assert (first.spotify_id, first.artists, first.album, first.duration_ms) == (
        "t1",
        ("Fleetwood Mac",),
        "Rumours",
        257_000,
    )
    assert first.added_at is not None and first.added_at.isoformat() == "2020-01-01T10:00:00+00:00"


async def test_reads_every_page(rig: Rig, fake_spotify: FakeSpotify) -> None:
    for number in range(120):
        fake_spotify.add_like(song(f"like-{number}", f"Like {number}"))
    fake_spotify.add_playlist("big", "Big one", [song(f"p-{n}", f"Song {n}") for n in range(230)])
    library = await rig.read()
    assert len(library.lists[0].songs) == 120
    assert len(playlist_named(library, "Big one").songs) == 230
    likes = fake_spotify.requests_to("/v1/me/tracks")
    assert [(r.query["limit"], r.query["offset"]) for r in likes] == [
        ("50", "0"),
        ("50", "50"),
        ("50", "100"),
    ]
    items = fake_spotify.requests_to("/v1/playlists/big/items")
    assert [(r.query["limit"], r.query["offset"]) for r in items] == [
        ("100", "0"),
        ("100", "100"),
        ("100", "200"),
    ]


async def test_playlist_songs_come_from_item_field(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_playlist("p1", "Road trip", [song("a", "Africa"), song("b", "Roxanne")])
    library = await rig.read()
    road_trip = playlist_named(library, "Road trip")
    assert (road_trip.kind, road_trip.spotify_id, road_trip.movable) == ("playlist", "p1", "yes")
    assert titles(road_trip) == ["Africa", "Roxanne"]
    assert fake_spotify.requests_to("/v1/playlists/p1/tracks") == []


async def test_null_item_goes_to_by_hand(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_playlist("p1", "Road trip", [song("a", "Africa"), None, song("b", "Roxanne")])
    library = await rig.read()
    assert titles(playlist_named(library, "Road trip")) == ["Africa", "Roxanne"]
    [gone] = rig.by_hand(library, "song")
    assert "Road trip" in gone.detail
    assert "1 entry in Road trip is no longer on Spotify" in rig.messages


async def test_unmovable_playlists_go_to_by_hand(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_playlist("daily", "Daily Mix 1", owner_id="spotify")
    fake_spotify.add_playlist("friend", "Friend's mix", owner_id="someone", owner_name="Sam")
    library = await rig.read()
    items = {item.name: item for item in rig.by_hand(library, "playlist")}
    assert set(items) == {"Daily Mix 1", "Friend's mix"}
    assert "Sam" in items["Friend's mix"].detail
    assert len({item.key for item in items.values()}) == 2


async def test_local_files_and_episodes_go_to_by_hand(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_playlist(
        "p1",
        "Mixed",
        [
            song("a", "Africa"),
            local_file("My demo"),
            episode("e1", "Episode 1"),
            song("b", "Roxanne"),
        ],
    )
    library = await rig.read()
    assert titles(playlist_named(library, "Mixed")) == ["Africa", "Roxanne"]
    [local] = rig.by_hand(library, "song")
    [talk] = rig.by_hand(library, "episode")
    assert (local.name, talk.name) == ("My demo", "Episode 1")
    assert "Mixed" in local.detail and "Mixed" in talk.detail


async def test_playlist_ownership(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_playlist("own", "Mine")
    fake_spotify.add_playlist("daily", "Daily Mix", owner_id="spotify")
    fake_spotify.add_playlist("friend", "Theirs", owner_id="someone-else")
    library = await rig.read()
    assert {item.name: item.movable for item in library.lists if item.kind == "playlist"} == {
        "Mine": "yes",
        "Daily Mix": "made_by_spotify",
        "Theirs": "made_by_other",
    }


async def test_other_peoples_playlists_are_not_opened(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_playlist("daily", "Daily Mix", [song("a", "Africa")], owner_id="spotify")
    fake_spotify.add_playlist("friend", "Theirs", [song("b", "Roxanne")], owner_id="x")
    library = await rig.read()
    assert fake_spotify.requests_to("/v1/playlists/daily/items") == []
    assert fake_spotify.requests_to("/v1/playlists/friend/items") == []
    assert playlist_named(library, "Daily Mix").songs == ()
    assert playlist_named(library, "Theirs").songs == ()


async def test_albums_podcasts_and_artists_are_by_hand(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_album("al1", "Rumours", "Fleetwood Mac")
    fake_spotify.add_show("sh1", "Some Talk", "Radio Co")
    for number in range(60):  # more than one page of the cursor
        fake_spotify.add_followed_artist(f"ar{number}", f"Artist {number}")
    library = await rig.read()
    [album] = rig.by_hand(library, "album")
    [podcast] = rig.by_hand(library, "podcast")
    artists = rig.by_hand(library, "artist")
    assert (album.name, album.detail) == ("Rumours", "Fleetwood Mac")
    assert (podcast.name, podcast.detail) == ("Some Talk", "Radio Co")
    assert len(artists) == 60 and len({a.key for a in artists}) == 60
    assert fake_spotify.requests_to("/v1/me/following")[0].query["type"] == "artist"


async def test_waits_for_retry_after_on_429(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_like(song("t1", "Dreams"))
    fake_spotify.fail_next(429, path="/v1/me/tracks", headers={"Retry-After": "7"})
    library = await rig.read()
    assert rig.sleeps == [7]
    assert titles(library.lists[0]) == ["Dreams"]


# ---- decisions beyond the brief ----------------------------------------------------------------


async def test_a_429_without_retry_after_waits_two_seconds(
    rig: Rig, fake_spotify: FakeSpotify
) -> None:
    fake_spotify.fail_next(429, path="/v1/me/tracks")
    await rig.read()
    assert rig.sleeps == [2]


async def test_retry_after_of_an_hour_stops_at_once(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.fail_next(429, path="/v1/me/tracks", headers={"Retry-After": "3600"})
    with pytest.raises(ServiceError) as caught:
        await rig.read()
    assert caught.value.kind == "busy"
    assert rig.sleeps == []
    assert "3600" not in caught.value.message


async def test_five_server_errors_in_a_row_are_busy(rig: Rig, fake_spotify: FakeSpotify) -> None:
    for _ in range(5):
        fake_spotify.fail_next(503, path="/v1/me/tracks")
    with pytest.raises(ServiceError) as caught:
        await rig.read()
    assert caught.value.kind == "busy"
    assert rig.sleeps == [2, 4, 8, 16]


async def test_a_server_error_then_success(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_like(song("t1", "Dreams"))
    fake_spotify.fail_next(500, path="/v1/me/tracks")
    fake_spotify.fail_next(502, path="/v1/me/tracks")
    library = await rig.read()
    assert rig.sleeps == [2, 4]
    assert titles(library.lists[0]) == ["Dreams"]


async def test_five_429s_in_a_row_are_busy(rig: Rig, fake_spotify: FakeSpotify) -> None:
    for _ in range(5):
        fake_spotify.fail_next(429, path="/v1/me/tracks", headers={"Retry-After": "1"})
    with pytest.raises(ServiceError) as caught:
        await rig.read()
    assert caught.value.kind == "busy"
    assert rig.sleeps == [1, 1, 1, 1]


async def test_timeouts_are_retried_then_busy(rig: Rig) -> None:
    rig.internet.break_host("api.spotify.com", httpx.ReadTimeout)
    with pytest.raises(ServiceError) as caught:
        await rig.read()
    assert caught.value.kind == "busy"
    assert rig.sleeps == [2, 4, 8, 16]


async def test_a_401_gets_one_more_try(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_like(song("t1", "Dreams"))
    fake_spotify.fail_next(401, path="/v1/me/tracks")
    library = await rig.read()
    assert titles(library.lists[0]) == ["Dreams"]


async def test_a_401_twice_is_signed_out(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.fail_next(401, path="/v1/me/tracks")
    fake_spotify.fail_next(401, path="/v1/me/tracks")
    with pytest.raises(ServiceError) as caught:
        await rig.read()
    assert caught.value.kind == "signed_out"


async def test_not_signed_in_is_signed_out(
    settings: Settings, clock: StepClock, http: httpx.AsyncClient, tmp_path: Path
) -> None:
    sessions = open_database(tmp_path / "other.db")
    spotify = Spotify(
        settings, SignIns(settings, sessions, Vault(settings), http, clock), http, _no_sleep
    )
    with pytest.raises(ServiceError) as caught:
        await spotify.read(lambda _message: None)
    assert caught.value.kind == "signed_out"
    sessions.kw["bind"].dispose()


async def _no_sleep(_seconds: float) -> None:
    return None


async def test_an_unexpected_answer_is_unknown_without_its_text(
    rig: Rig, fake_spotify: FakeSpotify, caplog: pytest.LogCaptureFixture
) -> None:
    fake_spotify.fail_next(400, {"error": {"message": "secret-detail-xyz"}}, path="/v1/me/tracks")
    with caplog.at_level(logging.DEBUG), pytest.raises(ServiceError) as caught:
        await rig.read()
    assert caught.value.kind == "unknown"
    assert "secret-detail-xyz" not in caught.value.message
    assert "secret-detail-xyz" not in caplog.text


async def test_a_playlist_that_refuses_becomes_a_by_hand_item(
    rig: Rig, fake_spotify: FakeSpotify
) -> None:
    fake_spotify.add_playlist("p1", "Fine", [song("a", "Africa")])
    fake_spotify.add_playlist("p2", "Locked", [song("b", "Roxanne")]).items_status = 403
    fake_spotify.add_playlist("p3", "Gone", [song("c", "Dreams")]).items_status = 404
    library = await rig.read()
    assert titles(playlist_named(library, "Fine")) == ["Africa"]
    refused = {item.name: item for item in rig.by_hand(library, "playlist")}
    assert set(refused) == {"Locked", "Gone"}
    assert "could not be opened" in refused["Locked"].detail.lower()


async def test_a_like_that_shifts_to_the_next_page_is_read_once(
    rig: Rig, fake_spotify: FakeSpotify
) -> None:
    for number in range(60):
        fake_spotify.add_like(song(f"like-{number}", f"Like {number}"))
    added = False

    def new_like_arrives(path: str, offset: int) -> None:
        nonlocal added
        if path == "/v1/me/tracks" and offset == 50 and not added:
            added = True
            fake_spotify.add_like(song("fresh", "Fresh"))  # the newest first, so all move down one

    fake_spotify.on_page = new_like_arrives
    library = await rig.read()
    ids = [item.spotify_id for item in library.lists[0].songs]
    # The song at the page edge shows up twice and is kept once; the new like waits for next read.
    assert sorted(ids) == sorted(f"like-{n}" for n in range(60))


async def test_repeats_inside_a_playlist_are_kept(rig: Rig, fake_spotify: FakeSpotify) -> None:
    fake_spotify.add_playlist("p1", "Loop", [song("a", "Africa"), song("a", "Africa")])
    library = await rig.read()
    assert titles(playlist_named(library, "Loop")) == ["Africa", "Africa"]


async def test_same_named_local_files_in_two_playlists_get_different_keys(
    rig: Rig, fake_spotify: FakeSpotify
) -> None:
    fake_spotify.add_playlist("p1", "One", [local_file("Demo"), local_file("Demo")])
    fake_spotify.add_playlist("p2", "Two", [local_file("Demo")])
    library = await rig.read()
    keys = [item.key for item in rig.by_hand(library, "song")]
    assert len(keys) == 3 and len(set(keys)) == 3
    again = await rig.read()
    assert [item.key for item in rig.by_hand(again, "song")] == keys


async def test_descriptions_are_decoded_and_names_are_not(
    rig: Rig, fake_spotify: FakeSpotify
) -> None:
    fake_spotify.add_playlist(
        "p1", "Rock &amp; Roll", description="Dave&#x27;s &amp; Jo&#x27;s picks"
    )
    library = await rig.read()
    [read_list] = [item for item in library.lists if item.kind == "playlist"]
    assert read_list.description == "Dave's & Jo's picks"
    assert read_list.name == "Rock &amp; Roll"


async def test_an_empty_library(rig: Rig) -> None:
    library = await rig.read()
    assert [(item.kind, item.songs) for item in library.lists] == [("liked", ())]
    assert library.by_hand == ()


async def test_progress_is_specific(rig: Rig, fake_spotify: FakeSpotify) -> None:
    for number in range(1012):
        fake_spotify.add_like(song(f"like-{number}", f"Like {number}"))
    await rig.read()
    assert "Reading liked songs: 150 of 1,012" in rig.messages
    assert "Reading liked songs: 1,012 of 1,012" in rig.messages
