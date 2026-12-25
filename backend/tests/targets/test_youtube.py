import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from conftest import StepClock, connect_youtube
from fakes import Internet
from fakes.youtube import PROJECT_NUMBER, FakeVideo, FakeYouTube, daily_limit_error
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from segue.allowance.ledger import Allowance
from segue.config import Settings
from segue.crypto import Vault
from segue.db import open_database
from segue.errors import NoConnection, ServiceError
from segue.models import AllowanceDay
from segue.signin import SignIns
from segue.targets.youtube import (
    YOUTUBE_LIMITS,
    YouTube,
    playlist_description,
    playlist_title,
    video_id_from_link,
)

pytestmark = pytest.mark.anyio

SEARCH = "/youtube/v3/search"
VIDEOS = "/youtube/v3/videos"
RATINGS = "/youtube/v3/videos/getRating"
RATE = "/youtube/v3/videos/rate"
PLAYLISTS = "/youtube/v3/playlists"
ITEMS = "/youtube/v3/playlistItems"
TOPIC_DESCRIPTION = (
    "Provided to YouTube by Warner\n\nDreams · Fleetwood Mac · Lindsey Buckingham\n\n"
    "Released on: 1977-02-04"
)


class Rig:
    def __init__(
        self, settings: Settings, clock: StepClock, http: httpx.AsyncClient, internet: Internet
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.http = http
        self.internet = internet
        self.sessions: sessionmaker[Session] = open_database(settings.data_dir / "segue.db")
        self.sign_ins = SignIns(settings, self.sessions, Vault(settings), http, clock)
        self.allowance = Allowance(self.sessions, YOUTUBE_LIMITS, clock)
        self.youtube = self.youtube_in(None)

    def youtube_in(self, country: str | None) -> YouTube:
        return YouTube(self.settings, self.sign_ins, self.allowance, self.http, country)

    def row(self) -> AllowanceDay:
        with self.sessions() as session:
            row = session.get(AllowanceDay, self.allowance.today())
            assert row is not None
            session.expunge(row)
            return row

    def spent(self, fake: FakeYouTube) -> None:
        """What the allowance counted is what the fake YouTube counted."""
        row = self.row()
        assert (row.searches, row.read_units, row.write_units) == (
            fake.searches,
            fake.read_units,
            fake.write_units,
        )


@pytest.fixture
async def rig(
    settings: Settings, clock: StepClock, http: httpx.AsyncClient, internet: Internet
) -> AsyncIterator[Rig]:
    made = Rig(settings, clock, http, internet)
    await connect_youtube(made.sign_ins, internet)
    yield made
    made.sessions.kw["bind"].dispose()


def add(fake: FakeYouTube, video_id: str, title: str = "Dreams", **fields: Any) -> FakeVideo:
    return fake.add_video(FakeVideo(video_id, title, **fields))


async def failure_of(call: Any) -> ServiceError:
    with pytest.raises(ServiceError) as caught:
        await call
    return caught.value


# ---- searching -------------------------------------------------------------------------------


async def test_search_request(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "dQw4w9WgXcQ", "Dreams", channel="Fleetwood Mac - Topic")
    found = await rig.youtube_in("DE").search("Dreams Fleetwood Mac")
    query = fake_youtube.requests_to(SEARCH)[0].query
    assert query["q"] == "Dreams Fleetwood Mac"
    assert (query["type"], query["videoCategoryId"], query["maxResults"]) == ("video", "10", "50")
    assert query["regionCode"] == "DE"
    assert [(v.id, v.title, v.channel, v.duration_s) for v in found] == [
        ("dQw4w9WgXcQ", "Dreams", "Fleetwood Mac - Topic", 210)
    ]
    await rig.youtube.search("Dreams")
    assert "regionCode" not in fake_youtube.requests_to(SEARCH)[1].query


async def test_search_takes_text_from_the_details_not_from_the_results(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA", "Simon &amp; Garfunkel's Greatest", channel="Rock &amp; Co")
    add(fake_youtube, "BBBBBBBBBBB", "Rock & Roll", channel="AC&DC")
    found = await rig.youtube.search("greatest simon garfunkel amp")
    assert [(v.title, v.channel) for v in found] == [
        ("Simon &amp; Garfunkel's Greatest", "Rock &amp; Co")
    ]
    sent = fake_youtube.requests_to(SEARCH)[0]
    assert sent.query["q"] == "greatest simon garfunkel amp"
    assert [v.title for v in await rig.youtube.search("rock roll")] == ["Rock & Roll"]


async def test_search_costs_one_search_and_one_read(rig: Rig, fake_youtube: FakeYouTube) -> None:
    for number in range(3):
        add(fake_youtube, f"AAAAAAAAAA{number}")
    assert len(await rig.youtube.search("dreams")) == 3
    details = fake_youtube.requests_to(VIDEOS)
    assert len(details) == 1
    assert set(details[0].query["part"].split(",")) == {"snippet", "contentDetails", "status"}
    assert details[0].query["id"] == "AAAAAAAAAA0,AAAAAAAAAA1,AAAAAAAAAA2"
    assert (rig.row().searches, rig.row().read_units, rig.row().write_units) == (1, 1, 0)
    rig.spent(fake_youtube)


async def test_search_keeps_the_order_of_the_results(rig: Rig, fake_youtube: FakeYouTube) -> None:
    for video_id in ("ZZZZZZZZZZZ", "AAAAAAAAAAA", "MMMMMMMMMMM"):
        add(fake_youtube, video_id)
    found = await rig.youtube.search("dreams")
    assert [v.id for v in found] == ["ZZZZZZZZZZZ", "AAAAAAAAAAA", "MMMMMMMMMMM"]


async def test_topic_videos_carry_credits(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "AAAAAAAAAAA", channel="Fleetwood Mac - Topic", description=TOPIC_DESCRIPTION)
    add(fake_youtube, "BBBBBBBBBBB", description="Dreams · Someone · Else")
    found = await rig.youtube.search("dreams")
    assert [v.credits for v in found] == [("Fleetwood Mac", "Lindsey Buckingham"), ()]


async def test_blocked_videos_are_dropped(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "AAAAAAAAAAA", blocked={"DE", "FR"})
    add(fake_youtube, "BBBBBBBBBBB", allowed={"US"})
    add(fake_youtube, "CCCCCCCCCCC", allowed={"DE", "US"})
    add(fake_youtube, "DDDDDDDDDDD", blocked={"FR"})
    add(fake_youtube, "EEEEEEEEEEE")
    in_germany = await rig.youtube_in("DE").search("dreams")
    assert [v.id for v in in_germany] == ["CCCCCCCCCCC", "DDDDDDDDDDD", "EEEEEEEEEEE"]
    in_germany_lowercase = await rig.youtube_in("de").search("dreams")
    assert [v.id for v in in_germany_lowercase] == [v.id for v in in_germany]


async def test_region_rules_are_ignored_without_a_country(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA", blocked={"DE"})
    add(fake_youtube, "BBBBBBBBBBB", allowed={"US"})
    assert len(await rig.youtube.search("dreams")) == 2


async def test_private_live_unprocessed_and_missing_videos_are_dropped(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA", privacy="private")
    add(fake_youtube, "BBBBBBBBBBB", live="live", duration="P0D")
    add(fake_youtube, "CCCCCCCCCCC", live="upcoming", duration="P0D")
    add(fake_youtube, "DDDDDDDDDDD", upload_status="uploaded")
    add(fake_youtube, "EEEEEEEEEEE", privacy="unlisted")
    add(fake_youtube, "FFFFFFFFFFF", live="completed", duration="PT1H2M3S")
    found = await rig.youtube.search("dreams")
    assert [(v.id, v.duration_s) for v in found] == [("EEEEEEEEEEE", 210), ("FFFFFFFFFFF", 3723)]


async def test_a_search_without_results_sends_no_details_call(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    assert await rig.youtube.search("nothing matches") == []
    assert fake_youtube.requests_to(VIDEOS) == []
    assert (rig.row().searches, rig.row().read_units) == (1, 0)


async def test_failed_details_are_repeated_without_a_new_search(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.fail_next_call("videos.list", 503, "backendError")
    assert (await failure_of(rig.youtube.search("dreams"))).kind == "busy"
    found = await rig.youtube.search("dreams")
    assert [v.id for v in found] == ["AAAAAAAAAAA"]
    assert len(fake_youtube.requests_to(SEARCH)) == 1
    # the failed details call was charged before it was sent; the fake never saw it
    assert (rig.row().searches, rig.row().read_units) == (1, 2)
    assert (fake_youtube.searches, fake_youtube.read_units) == (1, 1)
    await rig.youtube.search("dreams")  # remembered once only: this one searches again
    assert len(fake_youtube.requests_to(SEARCH)) == 2


async def test_another_query_after_failed_details_searches_again(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA", "Dreams")
    add(fake_youtube, "BBBBBBBBBBB", "Gold Dust Woman")
    fake_youtube.fail_next_call("videos.list", 500, "backendError")
    await failure_of(rig.youtube.search("dreams"))
    assert [v.id for v in await rig.youtube.search("gold dust")] == ["BBBBBBBBBBB"]
    assert [v.id for v in await rig.youtube.search("dreams")] == ["AAAAAAAAAAA"]
    assert len(fake_youtube.requests_to(SEARCH)) == 3


# ---- details and likes -----------------------------------------------------------------------


async def test_videos_asks_50_at_a_time_and_keeps_the_order(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    ids = [f"V{number:010d}" for number in range(120)]
    for video_id in ids:
        add(fake_youtube, video_id)
    fake_youtube.videos[ids[7]].privacy = "private"
    asked = [*reversed(ids), "unknownvideo"]
    found = await rig.youtube.videos(asked)
    assert [v.id for v in found] == [i for i in reversed(ids) if i != ids[7]]
    assert [len(r.query["id"].split(",")) for r in fake_youtube.requests_to(VIDEOS)] == [50, 50, 21]
    rig.spent(fake_youtube)


async def test_empty_lists_send_nothing(rig: Rig, fake_youtube: FakeYouTube) -> None:
    sent = len(fake_youtube.requests)
    assert await rig.youtube.videos([]) == []
    assert await rig.youtube.liked_among([]) == set()
    assert len(fake_youtube.requests) == sent
    assert rig.allowance.writes_left() == YOUTUBE_LIMITS.writes_per_day


async def test_liked_among_asks_50_at_a_time(rig: Rig, fake_youtube: FakeYouTube) -> None:
    ids = [f"V{number:010d}" for number in range(120)]
    for video_id in ids:
        add(fake_youtube, video_id)
    fake_youtube.likes.update({ids[0], ids[60], ids[119], "V9999999999"})
    assert await rig.youtube.liked_among(ids) == {ids[0], ids[60], ids[119]}
    assert [len(r.query["id"].split(",")) for r in fake_youtube.requests_to(RATINGS)] == [
        50,
        50,
        20,
    ]
    assert rig.row().read_units == 3
    rig.spent(fake_youtube)


# ---- playlists -------------------------------------------------------------------------------


async def test_playlists_and_their_videos_read_every_page(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    fake_youtube.page_size = 2
    add(fake_youtube, "AAAAAAAAAAA")
    add(fake_youtube, "BBBBBBBBBBB")
    for number in range(5):
        fake_youtube.add_playlist(f"List {number}", f"About {number}", ("AAAAAAAAAAA",) * number)
    found = await rig.youtube.playlists()
    assert [(p.title, p.description, p.count) for p in found] == [
        (f"List {n}", f"About {n}", n) for n in range(5)
    ]
    assert len(fake_youtube.requests_to(PLAYLISTS)) == 3
    assert {r.query["maxResults"] for r in fake_youtube.requests_to(PLAYLISTS)} == {"50"}
    mixed = fake_youtube.add_playlist("Mixed", "", ("BBBBBBBBBBB", "AAAAAAAAAAA", "BBBBBBBBBBB"))
    assert await rig.youtube.playlist_video_ids(mixed.id) == [
        "BBBBBBBBBBB",
        "AAAAAAAAAAA",
        "BBBBBBBBBBB",
    ]
    assert len(fake_youtube.requests_to(ITEMS)) == 2
    rig.spent(fake_youtube)


async def test_count_in_playlist_counts_repeats(rig: Rig, fake_youtube: FakeYouTube) -> None:
    fake_youtube.page_size = 2
    add(fake_youtube, "AAAAAAAAAAA")
    add(fake_youtube, "BBBBBBBBBBB")
    playlist = fake_youtube.add_playlist("Mixed", "", ("AAAAAAAAAAA", "BBBBBBBBBBB") * 3)
    assert await rig.youtube.count_in_playlist(playlist.id, "AAAAAAAAAAA") == 3
    assert fake_youtube.requests_to(ITEMS)[0].query["videoId"] == "AAAAAAAAAAA"
    assert await rig.youtube.count_in_playlist(playlist.id, "CCCCCCCCCCC") == 0


async def test_a_missing_playlist_is_playlist_gone(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    for call in (
        rig.youtube.playlist_video_ids("PLnone"),
        rig.youtube.count_in_playlist("PLnone", "AAAAAAAAAAA"),
        rig.youtube.add_to_playlist("PLnone", "AAAAAAAAAAA", None),
    ):
        assert (await failure_of(call)).kind == "playlist_gone"


async def test_create_playlist_is_private_and_clean(rig: Rig, fake_youtube: FakeYouTube) -> None:
    playlist_id = await rig.youtube.create_playlist("  Road <trip>  ", "Songs <b>for</b> driving")
    made = fake_youtube.playlists[playlist_id]
    assert (made.title, made.description, made.privacy) == (
        "Road trip",
        "Songs bfor/b driving",
        "private",
    )
    sent = fake_youtube.requests_to(PLAYLISTS)[0]
    assert sent.method == "POST"
    assert sent.query["part"] == "snippet,status"
    assert sent.json["status"] == {"privacyStatus": "private"}
    rig.spent(fake_youtube)
    assert rig.row().write_units == 50


async def test_a_long_description_is_cut_but_keeps_its_last_line(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    last = "Segue reference: 7K3M-Q9XZ"
    text = "Moved from Spotify. " * 400 + "\n" + last
    playlist_id = await rig.youtube.create_playlist("Long", text)
    made = fake_youtube.playlists[playlist_id].description
    assert len(made) <= 5_000
    assert made.endswith("\n" + last)
    assert made.startswith("Moved from Spotify.")
    short = await rig.youtube.create_playlist("Short", "one\ntwo")
    assert fake_youtube.playlists[short].description == "one\ntwo"


def test_playlist_description_rules() -> None:
    last = "ref: ABC"
    wide = "é" * 4_000 + "\n" + last  # 2 bytes each: YouTube counts bytes
    cut = playlist_description(wide)
    assert len(cut.encode()) <= 5_000
    assert cut.endswith("\n" + last)
    assert playlist_description("a<b>c") == "abc"
    assert playlist_description("") == ""
    only_line = playlist_description("x" * 9_000)
    assert only_line == "x" * 5_000
    long_last = playlist_description("first\n" + "y" * 9_000)
    assert long_last == "y" * 5_000  # a last line that cannot fit is cut, not the lines before it
    assert "<" not in playlist_description("<" * 6_000 + "\nok")


async def test_position_is_sent_only_when_given(rig: Rig, fake_youtube: FakeYouTube) -> None:
    for video_id in ("AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"):
        add(fake_youtube, video_id)
    playlist = fake_youtube.add_playlist("Mine")
    await rig.youtube.add_to_playlist(playlist.id, "AAAAAAAAAAA", None)
    await rig.youtube.add_to_playlist(playlist.id, "BBBBBBBBBBB", None)
    await rig.youtube.add_to_playlist(playlist.id, "CCCCCCCCCCC", 1)
    await rig.youtube.add_to_playlist(playlist.id, "AAAAAAAAAAA", 0)  # again: repeats are fine
    posts = [r for r in fake_youtube.requests_to(ITEMS) if r.method == "POST"]
    assert [r.query["part"] for r in posts] == ["snippet"] * 4
    assert ["position" in r.json["snippet"] for r in posts] == [False, False, True, True]
    assert posts[0].json["snippet"]["resourceId"] == {
        "kind": "youtube#video",
        "videoId": "AAAAAAAAAAA",
    }
    assert [i.video_id for i in playlist.items] == [
        "AAAAAAAAAAA",
        "AAAAAAAAAAA",
        "CCCCCCCCCCC",
        "BBBBBBBBBBB",
    ]
    assert rig.row().write_units == 200


async def test_like(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    await rig.youtube.like("AAAAAAAAAAA")
    assert fake_youtube.likes == {"AAAAAAAAAAA"}
    sent = fake_youtube.requests_to(RATE)[0]
    assert (sent.method, sent.query) == ("POST", {"id": "AAAAAAAAAAA", "rating": "like"})
    assert (await failure_of(rig.youtube.like("unknownvideo"))).kind == "video_removed"
    rig.spent(fake_youtube)


# ---- the allowance ---------------------------------------------------------------------------


def calls(rig: Rig) -> list[Awaitable[object]]:
    """One for each charge."""
    youtube = rig.youtube
    return [
        youtube.search("dreams"),
        youtube.like("AAAAAAAAAAA"),
        youtube.liked_among(["AAAAAAAAAAA"]),
    ]


@pytest.mark.parametrize(
    "error", [httpx.ReadTimeout, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError]
)
async def test_charges_before_sending(
    rig: Rig, fake_youtube: FakeYouTube, internet: Internet, error: type[httpx.TransportError]
) -> None:
    internet.break_host("www.googleapis.com", error)
    for call in calls(rig):
        failure = await failure_of(call)
        assert failure.kind == "busy"
        assert not isinstance(failure, NoConnection)  # it may have arrived
    row = rig.row()
    assert (row.searches, row.write_units, row.read_units) == (1, 50, 1)
    assert fake_youtube.requests_to(SEARCH) == []


@pytest.mark.parametrize("host", ["www.googleapis.com", "oauth2.googleapis.com"])
@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
async def test_what_cannot_have_arrived_is_not_charged(
    rig: Rig, internet: Internet, clock: StepClock, host: str, error: type[httpx.TransportError]
) -> None:
    clock.advance(2 * 3600)  # so that a new token is needed
    internet.break_host(host, error)
    for call in calls(rig):
        failure = await failure_of(call)
        assert isinstance(failure, NoConnection)
        assert failure.message == (
            "Segue can't reach YouTube right now. Check this computer's internet connection."
        )
    assert (rig.allowance.searches_left(), rig.allowance.writes_left()) == (100, 196)
    with rig.sessions() as session:
        assert sum(day.read_units for day in session.scalars(select(AllowanceDay))) == 0


async def test_nothing_is_sent_when_the_allowance_refuses(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    sent = len(fake_youtube.requests)
    rig.allowance.mark_spent("searches")
    assert (await failure_of(rig.youtube.search("dreams"))).kind == "allowance"
    rig.allowance.mark_spent("units")
    for call in (
        rig.youtube.like("AAAAAAAAAAA"),
        rig.youtube.liked_among(["AAAAAAAAAAA"]),
        rig.youtube.videos(["AAAAAAAAAAA"]),
        rig.youtube.playlists(),
        rig.youtube.create_playlist("A", ""),
    ):
        assert (await failure_of(call)).kind == "allowance"
    assert len(fake_youtube.requests) == sent


async def test_quota_error_marks_the_right_bucket_spent(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    fake_youtube.fail_next_call("search.list", 403, "quotaExceeded")
    assert (await failure_of(rig.youtube.search("dreams"))).kind == "allowance"
    assert rig.allowance.searches_left() == 0
    assert rig.allowance.writes_left() > 0
    fake_youtube.fail_next_call("videos.rate", 403, "dailyLimitExceeded")
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "allowance"
    assert rig.allowance.writes_left() == 0


async def test_quota_error_on_a_read_spends_the_units(rig: Rig, fake_youtube: FakeYouTube) -> None:
    fake_youtube.fail_next_call("playlists.list", 403, "quotaExceeded")
    assert (await failure_of(rig.youtube.playlists())).kind == "allowance"
    assert rig.allowance.writes_left() == 0
    assert rig.allowance.searches_left() == 100


# ---- the daily limit, as YouTube really reports it -------------------------------------------


async def test_the_daily_search_limit_is_busy_and_marked_as_the_daily_limit(
    rig: Rig, fake_youtube: FakeYouTube, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_youtube.limit_searches(0)
    error = await failure_of(rig.youtube.search("dreams"))
    assert (error.kind, error.daily_limit) == ("busy", True)
    assert rig.allowance.searches_left() == 99  # charged, but not marked as spent
    assert "429 rateLimitExceeded" in caplog.text
    assert PROJECT_NUMBER not in caplog.text + str(error) + error.message
    assert (error.__cause__, error.__context__) == (None, None)


@pytest.mark.parametrize(
    "endpoint,call",
    [
        ("playlists.list", lambda youtube: youtube.playlists()),
        ("videos.rate", lambda youtube: youtube.like("AAAAAAAAAAA")),
    ],
)
async def test_a_daily_limit_on_a_read_or_a_write_spends_the_units(
    rig: Rig,
    fake_youtube: FakeYouTube,
    caplog: pytest.LogCaptureFixture,
    endpoint: str,
    call: Callable[[YouTube], Any],
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_youtube.answer_next_call(endpoint, daily_limit_error(), status=429)
    error = await failure_of(call(rig.youtube))
    assert (error.kind, error.daily_limit) == ("allowance", False)
    assert (rig.allowance.writes_left(), rig.allowance.searches_left()) == (0, 100)
    assert PROJECT_NUMBER not in caplog.text + error.message


@pytest.mark.parametrize("status", [403, 429, 503])
@pytest.mark.parametrize("errors", [[{"reason": "videoNotFound"}], [{"reason": "new"}], [], None])
async def test_the_details_count_whatever_the_reason_code_says(
    rig: Rig, fake_youtube: FakeYouTube, status: int, errors: Any
) -> None:
    body = daily_limit_error()
    body["error"]["errors"] = errors
    fake_youtube.answer_next_call("search.list", body, status=status)
    error = await failure_of(rig.youtube.search("dreams"))
    assert (error.kind, error.daily_limit) == ("busy", True)


@pytest.mark.parametrize("reason", ["quotaExceeded", "dailyLimitExceeded"])
async def test_quota_exceeded_with_details_still_ends_the_searches_at_once(
    rig: Rig, fake_youtube: FakeYouTube, reason: str
) -> None:
    body = daily_limit_error()
    body["error"]["errors"][0]["reason"] = reason
    fake_youtube.answer_next_call("search.list", body, status=403)
    error = await failure_of(rig.youtube.search("dreams"))
    assert (error.kind, error.daily_limit) == ("allowance", False)
    assert rig.allowance.searches_left() == 0


ERROR_INFO = "type.googleapis.com/google.rpc.ErrorInfo"
DAILY = {"quota_unit": "1/d/{project}"}


@pytest.mark.parametrize(
    "details",
    [
        None,
        {},
        {"@type": ERROR_INFO, "metadata": DAILY},
        "1/d/{project}",
        7,
        [],
        [None, 7, "1/d/{project}", [], {}],
        [{"@type": "type.googleapis.com/google.rpc.Help", "metadata": DAILY}],
        [{"@type": 7, "metadata": DAILY}],
        [{"@type": ERROR_INFO}],
        [{"@type": ERROR_INFO, "metadata": None}],
        [{"@type": ERROR_INFO, "metadata": "1/d/{project}"}],
        [{"@type": ERROR_INFO, "metadata": [DAILY]}],
        [{"@type": ERROR_INFO, "metadata": {"quota_unit": None}}],
        [{"@type": ERROR_INFO, "metadata": {"quota_unit": ["1/d/{project}"]}}],
        [{"@type": ERROR_INFO, "metadata": {"quota_unit": "1/min/{project}"}}],
        [{"@type": ERROR_INFO, "metadata": {"quota_unit": "10/d/{project}"}}],
    ],
    ids=lambda details: repr(details)[:60],
)
async def test_a_429_that_does_not_name_a_daily_limit_is_only_busy(
    rig: Rig, fake_youtube: FakeYouTube, details: Any
) -> None:
    body = daily_limit_error()
    body["error"]["details"] = details
    fake_youtube.answer_next_call("search.list", body, status=429)
    fake_youtube.answer_next_call("videos.rate", body, status=429)
    for call in (rig.youtube.search("dreams"), rig.youtube.like("AAAAAAAAAAA")):
        error = await failure_of(call)
        assert (error.kind, error.daily_limit) == ("busy", False)
    assert (rig.allowance.searches_left(), rig.allowance.writes_left()) == (99, 195)


async def test_the_daily_limit_can_be_any_of_the_details(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    body = daily_limit_error()
    a_minute = {"@type": ERROR_INFO, "metadata": {"quota_unit": "1/min/{project}"}}
    body["error"]["details"].insert(0, a_minute)
    fake_youtube.answer_next_call("search.list", body, status=429)
    assert (await failure_of(rig.youtube.search("dreams"))).daily_limit


# ---- errors ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status,reason,kind",
    [
        (429, "tooManyRequests", "busy"),
        (500, "backendError", "busy"),
        (503, "backendError", "busy"),
        (403, "rateLimitExceeded", "busy"),
        (403, "userRateLimitExceeded", "busy"),
        (429, "rateLimitExceeded", "busy"),
        (403, "quotaExceeded", "allowance"),
        (403, "dailyLimitExceeded", "allowance"),
        (429, "quotaExceeded", "allowance"),
        (401, "authError", "signed_out"),
        (401, "youtubeSignupRequired", "no_channel"),
        (404, "videoNotFound", "video_removed"),
        (403, "videoRatingDisabled", "rating_disabled"),
        (403, "playlistContainsMaximumNumberOfVideos", "playlist_full"),
        (404, "playlistNotFound", "playlist_gone"),
        (403, "accessNotConfigured", "signed_out"),
        (409, "videoAlreadyInPlaylist", "already_there"),
        (400, "somethingNew", "unknown"),
    ],
)
async def test_errors(
    rig: Rig, fake_youtube: FakeYouTube, status: int, reason: str, kind: str
) -> None:
    fake_youtube.fail_next_call(
        "videos.rate", status, reason, times=2, message="YouTube's own words"
    )
    error = await failure_of(rig.youtube.like("AAAAAAAAAAA"))
    assert error.kind == kind
    assert "YouTube's own words" not in error.message
    assert error.message.endswith(".") and error.message[0].isupper()


async def test_an_unexpected_reason_is_only_in_the_log_and_only_when_it_is_plain(
    rig: Rig, fake_youtube: FakeYouTube, caplog: pytest.LogCaptureFixture
) -> None:
    for reason in ("somethingNew", "has spaces!", "x" * 61, "with-dash", "digits123", ""):
        caplog.clear()
        fake_youtube.fail_next_call("videos.rate", 400, reason)
        error = await failure_of(rig.youtube.like("AAAAAAAAAAA"))
        assert error.message == "YouTube refused the request."
        logged = [r.getMessage().strip() for r in caplog.records if r.name.startswith("segue")]
        named = " somethingNew" if reason == "somethingNew" else ""
        assert logged == [f"YouTube answered 400{named}"]


async def test_answers_that_are_not_json_are_still_handled(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    fake_youtube.fail_next(502, "<html>bad gateway</html>", path=RATE)
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "busy"
    fake_youtube.fail_next(400, "<html>nope</html>", path=RATE)
    error = await failure_of(rig.youtube.like("AAAAAAAAAAA"))
    assert (error.kind, error.message) == ("unknown", "YouTube refused the request.")


async def test_timeout_is_busy(rig: Rig, internet: Internet) -> None:
    internet.break_host("www.googleapis.com", httpx.ReadTimeout)
    assert (await failure_of(rig.youtube.playlists())).kind == "busy"
    assert (await failure_of(rig.youtube.search("dreams"))).kind == "busy"


async def test_the_adapter_does_not_retry_by_itself(rig: Rig, fake_youtube: FakeYouTube) -> None:
    fake_youtube.fail_next_call("playlists.list", 503, "backendError")
    await failure_of(rig.youtube.playlists())
    assert len(fake_youtube.requests_to(PLAYLISTS)) == 1


async def test_a_rejected_token_gets_one_more_try_that_is_charged_too(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.access_tokens.clear()  # YouTube no longer knows the token the app holds
    await rig.youtube.like("AAAAAAAAAAA")
    assert fake_youtube.likes == {"AAAAAAAAAAA"}
    sent = fake_youtube.requests_to(RATE)
    assert len(sent) == 2
    assert sent[0].headers["authorization"] != sent[1].headers["authorization"]
    assert len(fake_youtube.requests_to("/token")) == 2  # sign-in, then the renewal
    assert rig.row().write_units == 100
    assert fake_youtube.write_units == 50  # the first request was refused before it counted


async def test_a_second_401_is_signed_out(rig: Rig, fake_youtube: FakeYouTube) -> None:
    fake_youtube.fail_next_call("videos.rate", 401, "authError", times=2)
    error = await failure_of(rig.youtube.like("AAAAAAAAAAA"))
    assert error.kind == "signed_out"
    assert len(fake_youtube.requests_to(RATE)) == 2
    assert rig.row().write_units == 100
    fake_youtube.fail_next_call("videos.rate", 401, "authError", times=5)
    await failure_of(rig.youtube.like("AAAAAAAAAAA"))
    assert len(fake_youtube.requests_to(RATE)) == 4  # never a third try for one call


async def test_a_401_without_a_channel_is_not_retried(rig: Rig, fake_youtube: FakeYouTube) -> None:
    fake_youtube.fail_next_call("videos.rate", 401, "youtubeSignupRequired", times=2)
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "no_channel"
    assert len(fake_youtube.requests_to(RATE)) == 1


async def test_a_second_try_is_refused_when_the_allowance_is_gone(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    fake_youtube.fail_next_call("videos.rate", 401, "authError")
    fake_youtube.access_tokens.clear()
    # the first request is refused, and the retry finds the units spent
    original = rig.allowance.take_write
    taken = 0

    def take_once() -> None:
        nonlocal taken
        taken += 1
        if taken == 2:
            rig.allowance.mark_spent("units")
        original()

    rig.allowance.take_write = take_once  # type: ignore[method-assign]
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "allowance"
    assert len(fake_youtube.requests_to(RATE)) == 1


# ---- what the fake itself refuses ------------------------------------------------------------


async def raw(
    rig: Rig, fake: FakeYouTube, method: str, path: str, body: Any = None, **query: str
) -> httpx.Response:
    token = await rig.sign_ins.token("youtube")
    return await rig.http.request(
        method,
        f"https://www.googleapis.com/youtube/v3{path}",
        params=query,
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )


async def test_the_fake_refuses_what_youtube_refuses(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    playlist = fake_youtube.add_playlist("Mine", "", ("AAAAAAAAAAA",))
    many = ",".join(f"V{number:010d}" for number in range(51))
    refused = [
        await raw(rig, fake_youtube, "GET", "/videos", id=many, part="snippet"),
        await raw(rig, fake_youtube, "GET", "/videos/getRating", id=many),
        await raw(
            rig,
            fake_youtube,
            "GET",
            "/search",
            q="a",
            type="video",
            maxResults="51",
            part="snippet",
        ),
        await raw(
            rig, fake_youtube, "GET", "/playlists", mine="true", maxResults="51", part="snippet"
        ),
        await raw(rig, fake_youtube, "GET", "/playlistItems", playlistId="PLnone", part="snippet"),
        await raw(rig, fake_youtube, "POST", "/videos/rate", id="nope", rating="like"),
        await raw(rig, fake_youtube, "GET", "/videos", id="AAAAAAAAAAA", part="nonsense"),
        await raw(
            rig,
            fake_youtube,
            "POST",
            "/playlists",
            {"snippet": {"title": "x" * 151}},
            part="snippet",
        ),
        await raw(
            rig, fake_youtube, "POST", "/playlists", {"snippet": {"title": "a<b"}}, part="snippet"
        ),
        await raw(
            rig,
            fake_youtube,
            "POST",
            "/playlists",
            {"snippet": {"title": "a", "description": "<"}},
            part="snippet",
        ),
        await raw(
            rig,
            fake_youtube,
            "POST",
            "/playlists",
            {"snippet": {"title": "a", "description": "é" * 2_501}},
            part="snippet",
        ),
    ]
    assert [r.status_code for r in refused] == [
        400,
        400,
        400,
        400,
        404,
        404,
        400,
        400,
        400,
        400,
        400,
    ]
    for position in (-1, 2, "1", 1.5):
        item = {
            "snippet": {
                "playlistId": playlist.id,
                "resourceId": {"kind": "youtube#video", "videoId": "AAAAAAAAAAA"},
                "position": position,
            }
        }
        assert (
            await raw(rig, fake_youtube, "POST", "/playlistItems", item, part="snippet")
        ).status_code == 400
    unknown = {"snippet": {"playlistId": playlist.id, "resourceId": {"videoId": "nope"}}}
    assert (
        await raw(rig, fake_youtube, "POST", "/playlistItems", unknown, part="snippet")
    ).status_code == 404
    assert len(playlist.items) == 1


async def test_the_fake_wants_a_part_and_refuses_max_results_with_ids(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    playlist = fake_youtube.add_playlist("Mine", "", ("AAAAAAAAAAA",))
    item = {"snippet": {"playlistId": playlist.id, "resourceId": {"videoId": "AAAAAAAAAAA"}}}
    answers = [
        await raw(rig, fake_youtube, "GET", "/search", q="a", type="video"),
        await raw(rig, fake_youtube, "GET", "/videos", id="AAAAAAAAAAA"),
        await raw(rig, fake_youtube, "GET", "/playlists", mine="true"),
        await raw(rig, fake_youtube, "POST", "/playlists", {"snippet": {"title": "a"}}),
        await raw(rig, fake_youtube, "GET", "/playlistItems", playlistId=playlist.id),
        await raw(rig, fake_youtube, "POST", "/playlistItems", item),
        await raw(
            rig, fake_youtube, "GET", "/videos", id="AAAAAAAAAAA", part="snippet", maxResults="5"
        ),
    ]
    assert [r.status_code for r in answers] == [400] * 7
    assert len(playlist.items) == 1
    assert len(fake_youtube.playlists) == 1


async def test_the_fake_rates_every_id_it_is_asked_about(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.likes.add("AAAAAAAAAAA")
    answer = await raw(rig, fake_youtube, "GET", "/videos/getRating", id="AAAAAAAAAAA,unknownvideo")
    assert answer.json()["items"] == [
        {"videoId": "AAAAAAAAAAA", "rating": "like"},
        {"videoId": "unknownvideo", "rating": "none"},
    ]


async def test_the_fake_has_a_size_limit_and_counts_usage(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.playlist_limit = 2
    playlist = fake_youtube.add_playlist("Small", "", ("AAAAAAAAAAA",))
    await rig.youtube.add_to_playlist(playlist.id, "AAAAAAAAAAA", None)
    error = await failure_of(rig.youtube.add_to_playlist(playlist.id, "AAAAAAAAAAA", None))
    assert error.kind == "playlist_full"
    assert len(playlist.items) == 2
    rig.spent(fake_youtube)
    assert (fake_youtube.searches, fake_youtube.read_units, fake_youtube.write_units) == (0, 0, 100)


async def test_the_fake_lets_searches_run_out_every_day(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    async def statuses(count: int) -> list[int]:
        query = {"q": "a", "type": "video", "part": "snippet"}
        answers = [await raw(rig, fake_youtube, "GET", "/search", **query) for _ in range(count)]
        return [answer.status_code for answer in answers]

    fake_youtube.limit_searches(2, [True, False])
    assert await statuses(6) == [200, 200, 429, 200, 429, 429]
    assert fake_youtube.searches == 6
    rig.clock.now = datetime(2026, 12, 24, 7, 59, tzinfo=UTC)  # a minute before midnight there
    assert await statuses(1) == [429]
    rig.clock.now = datetime(2026, 12, 24, 8, 0, tzinfo=UTC)
    assert await statuses(6) == [200, 200, 429, 200, 429, 429]


# ---- links and titles ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=x",
        "https://youtu.be/dQw4w9WgXcQ?t=3",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "dQw4w9WgXcQ",
        "youtube.com/watch?v=dQw4w9WgXcQ",
        "http://m.youtube.com/watch?feature=share&v=dQw4w9WgXcQ",
        "https://youtube.com/live/dQw4w9WgXcQ?si=abc",
        "https://www.youtube.com/embed/dQw4w9WgXcQ/",
        "youtu.be/dQw4w9WgXcQ",
        "  https://www.youtube.com/watch?v=dQw4w9WgXcQ\n",
        "HTTPS://WWW.YOUTUBE.COM/watch?v=dQw4w9WgXcQ",
    ],
)
def test_video_link(text: str) -> None:
    assert video_id_from_link(text) == "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com.example.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com@example.com/watch?v=dQw4w9WgXcQ",
        "https://notyoutube.com/watch?v=dQw4w9WgXcQ",
        "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQx",
        "https://www.youtube.com/watch?v=dQw4w9WgXc!",
        "https://www.youtube.com/watch",
        "https://www.youtube.com/playlist?list=PLabcdefghijk",
        "https://www.youtube.com/channel/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/",
        "https://youtu.be/",
        "dQw4w9WgXc",
        "dQw4w9WgXcQQ",
        "",
        "   ",
        "http://[",
        "https://[::1",
        "http://",
        "://",
        "\x00",
    ],
)
def test_not_a_video_link(text: str) -> None:
    assert video_id_from_link(text) is None


def test_playlist_title() -> None:
    assert playlist_title("a<b>c") == "abc"
    assert len(playlist_title("x" * 300)) == 150
    assert playlist_title("  <> ") == "Untitled playlist"
    assert playlist_title("") == "Untitled playlist"
    assert playlist_title("  Road   trip \n 2024 ") == "Road trip 2024"
    assert playlist_title("x" * 149 + " y") == "x" * 149


# ---- answers that cannot be trusted ----------------------------------------------------------

BAD_BODIES: list[Any] = [
    {},
    {"kind": "youtube#listResponse"},
    {"items": None},
    {"items": {}},
    {"items": "none"},
    [],
    "text",
    b"",
    b"not json",
]


def list_calls(rig: Rig) -> dict[str, tuple[str, Any]]:
    youtube = rig.youtube
    return {
        "search": ("search.list", lambda: youtube.search("dreams")),
        "videos": ("videos.list", lambda: youtube.videos(["AAAAAAAAAAA"])),
        "ratings": ("videos.getRating", lambda: youtube.liked_among(["AAAAAAAAAAA"])),
        "playlists": ("playlists.list", lambda: youtube.playlists()),
        "playlist items": ("playlistItems.list", lambda: youtube.playlist_video_ids("PLx")),
        "count": ("playlistItems.list", lambda: youtube.count_in_playlist("PLx", "AAAAAAAAAAA")),
    }


@pytest.mark.parametrize(
    "name", ["search", "videos", "ratings", "playlists", "playlist items", "count"]
)
@pytest.mark.parametrize("body", BAD_BODIES, ids=lambda body: repr(body)[:20])
async def test_a_list_answer_without_a_list_is_unknown_not_empty(
    rig: Rig, fake_youtube: FakeYouTube, name: str, body: Any
) -> None:
    endpoint, call = list_calls(rig)[name]
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.answer_next_call(endpoint, body)
    error = await failure_of(call())
    assert error.kind == "unknown"


async def test_only_rating_a_video_may_answer_with_nothing(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.answer_next_call(RATE_ENDPOINT, b"")
    await rig.youtube.like("AAAAAAAAAAA")  # a 200 without a body is accepted here
    for body in (b"not json", b"[]"):
        fake_youtube.answer_next_call(RATE_ENDPOINT, body)
        assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "unknown"


@pytest.mark.parametrize("status", [300, 301, 302, 304, 100])
async def test_a_status_outside_200_to_299_is_a_failure(
    rig: Rig, fake_youtube: FakeYouTube, status: int
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.answer_next_call(RATE_ENDPOINT, {}, status=status)
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "unknown"
    fake_youtube.answer_next_call("playlists.list", {"items": []}, status=status)
    assert (await failure_of(rig.youtube.playlists())).kind == "unknown"


async def test_an_id_missing_from_the_ratings_counts_as_not_liked(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    # On purpose: a video YouTube leaves out is gone, so it cannot be liked.
    fake_youtube.answer_next_call(
        "videos.getRating", {"items": [{"videoId": "AAAAAAAAAAA", "rating": "like"}]}
    )
    liked = await rig.youtube.liked_among(["AAAAAAAAAAA", "BBBBBBBBBBB"])
    assert liked == {"AAAAAAAAAAA"}


def an_item(number: int) -> dict[str, Any]:
    return {"id": f"PI{number}", "snippet": {"resourceId": {"videoId": "AAAAAAAAAAA"}}}


async def test_an_empty_page_that_promises_more_is_unknown(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    fake_youtube.answer_next_call("playlistItems.list", {"items": [], "nextPageToken": "more"})
    assert (await failure_of(rig.youtube.playlist_video_ids("PLx"))).kind == "unknown"
    assert len(fake_youtube.requests_to(ITEMS)) == 1


async def test_a_repeated_page_token_is_unknown(rig: Rig, fake_youtube: FakeYouTube) -> None:
    page = {"items": [an_item(1)], "nextPageToken": "same"}
    fake_youtube.answer_next_call("playlistItems.list", page, times=10)
    assert (await failure_of(rig.youtube.playlist_video_ids("PLx"))).kind == "unknown"
    assert len(fake_youtube.requests_to(ITEMS)) == 2


async def test_endless_pages_stop_at_200(rig: Rig, fake_youtube: FakeYouTube) -> None:
    fake_youtube.answer_next_call(
        "playlistItems.list",
        lambda number: {"items": [an_item(number)], "nextPageToken": f"t{number}"},
        times=1_000,
    )
    assert (await failure_of(rig.youtube.playlist_video_ids("PLx"))).kind == "unknown"
    assert len(fake_youtube.requests_to(ITEMS)) == 200


async def test_200_pages_are_still_read(rig: Rig, fake_youtube: FakeYouTube) -> None:
    def page(number: int) -> dict[str, Any]:
        body: dict[str, Any] = {"items": [an_item(number)]}
        if number < 199:
            body["nextPageToken"] = f"t{number}"
        return body

    fake_youtube.answer_next_call("playlistItems.list", page, times=200)
    assert len(await rig.youtube.playlist_video_ids("PLx")) == 200


async def test_a_created_playlist_without_an_id_is_unknown(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    for body in ({}, {"id": 7}, {"id": ""}, {"snippet": {}}):
        fake_youtube.answer_next_call("playlists.insert", body)
        assert (await failure_of(rig.youtube.create_playlist("A", ""))).kind == "unknown"


# ---- a write whose answer never arrives ------------------------------------------------------

RATE_ENDPOINT = "videos.rate"


async def test_a_garbled_answer_is_busy(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    garbled = {"content-encoding": "gzip"}
    fake_youtube.answer_next_call(RATE_ENDPOINT, b"not gzip at all", headers=garbled)
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "busy"
    fake_youtube.answer_next_call("playlists.insert", b"not gzip at all", headers=garbled)
    assert (await failure_of(rig.youtube.create_playlist("A", ""))).kind == "busy"
    fake_youtube.answer_next_call("playlists.list", b"not gzip at all", headers=garbled)
    assert (await failure_of(rig.youtube.playlists())).kind == "busy"


async def test_a_timeout_on_a_write_is_busy(
    rig: Rig, fake_youtube: FakeYouTube, internet: Internet
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    playlist = fake_youtube.add_playlist("Mine")
    internet.break_host("www.googleapis.com", httpx.ReadTimeout)
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "busy"
    assert (await failure_of(rig.youtube.create_playlist("A", ""))).kind == "busy"
    adding = rig.youtube.add_to_playlist(playlist.id, "AAAAAAAAAAA", None)
    assert (await failure_of(adding)).kind == "busy"
    assert rig.row().write_units == 150  # charged before sending


async def test_a_like_whose_answer_was_lost_is_busy_and_has_landed(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.lose_next_answer()
    assert (await failure_of(rig.youtube.like("AAAAAAAAAAA"))).kind == "busy"
    assert fake_youtube.likes == {"AAAAAAAAAAA"}
    rig.spent(fake_youtube)
    assert fake_youtube.write_units == 50


async def test_a_playlist_whose_answer_was_lost_is_busy_and_has_landed(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    fake_youtube.lose_next_answer()
    assert (await failure_of(rig.youtube.create_playlist("Lost", ""))).kind == "busy"
    assert [p.title for p in fake_youtube.playlists.values()] == ["Lost"]
    assert [p.title for p in await rig.youtube.playlists()] == ["Lost"]
    assert fake_youtube.write_units == 50


async def test_an_entry_whose_answer_was_lost_is_busy_and_has_landed(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    playlist = fake_youtube.add_playlist("Mine")
    fake_youtube.lose_next_answer()
    adding = rig.youtube.add_to_playlist(playlist.id, "AAAAAAAAAAA", None)
    assert (await failure_of(adding)).kind == "busy"
    assert await rig.youtube.count_in_playlist(playlist.id, "AAAAAAAAAAA") == 1
    assert fake_youtube.write_units == 50
    fake_youtube.lose_next_answer()  # a refused write loses nothing: the switch waits
    assert (await failure_of(rig.youtube.like("unknownvideo"))).kind == "video_removed"


async def test_a_remembered_query_expires_with_the_day(rig: Rig, fake_youtube: FakeYouTube) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.fail_next_call("videos.list", 503, "backendError")
    await failure_of(rig.youtube.search("dreams"))
    rig.clock.advance(24 * 3600)  # the next allowance day
    assert [v.id for v in await rig.youtube.search("dreams")] == ["AAAAAAAAAAA"]
    assert len(fake_youtube.requests_to(SEARCH)) == 2


async def test_a_remembered_query_is_reused_later_on_the_same_day(
    rig: Rig, fake_youtube: FakeYouTube
) -> None:
    add(fake_youtube, "AAAAAAAAAAA")
    fake_youtube.fail_next_call("videos.list", 503, "backendError")
    await failure_of(rig.youtube.search("dreams"))
    rig.clock.advance(3 * 3600)
    await rig.youtube.search("dreams")
    assert len(fake_youtube.requests_to(SEARCH)) == 1
