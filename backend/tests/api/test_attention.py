"""What needs the user: choosing a video, skipping, retrying, and the by-hand list."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from app_rig import ARTIST, ITEMS, RATE, SEARCH, AppRig, open_app, tunes, until, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube
from sqlalchemy import update

from segue.config import Settings
from segue.models import Write

pytestmark = pytest.mark.anyio

LINK = "https://music.youtube.com/watch?v="
OTHER = "other-video"  # 11 characters, like a real ID


@pytest.fixture
async def rig(
    settings: Settings,
    clock: StepClock,
    http: httpx.AsyncClient,
    internet: Internet,
    fake_spotify: FakeSpotify,
    fake_youtube: FakeYouTube,
) -> AsyncIterator[AppRig]:
    async with open_app(settings, clock, http, internet, fake_spotify, fake_youtube) as made:
        yield made


async def test_review_with_link(rig: AppRig) -> None:
    rig.likes([*tunes(6), "Unknown"], videos=False)
    rig.videos(*tunes(6))
    rig.video("Somewhere else", OTHER)
    rig.video("Private", "priv-video1", privacy="private")
    await rig.finished()
    (song,) = await rig.get("/review")
    assert (song["title"], song["candidates"]) == ("Unknown", [])
    path = f"/review/{song['track_id']}"

    not_a_link = "That isn't a YouTube link."
    unusable = "This video can't be played or has been removed."
    assert await rig.refusal(path, {"link": "https://example.com/watch?v=x"}, 422) == not_a_link
    assert await rig.refusal(path, {"link": LINK + "priv-video1"}, 422) == unusable
    assert await rig.refusal(path, {"link": LINK + "gone-video1"}, 422) == unusable
    assert await rig.state() == "finished"

    answer = await rig.post(path, {"link": LINK + OTHER})
    assert answer == {"track_id": song["track_id"], "status": "waiting"}
    await rig.until_state("finished")
    assert rig.sent_likes()[-1] == OTHER
    assert await rig.get("/review") == []
    match = rig.match("Unknown")
    assert (match.state, match.decided_by, match.video_id) == ("matched", "user", OTHER)
    assert match.checked_at is not None  # so that it is refreshed after a month


async def test_choosing_another_match_replaces_failed_video(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", ["Tune 6", "Tune 2"])
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await rig.tested()
    # The first song failed, and it is only on the list of failures.
    (failed,) = await rig.get("/failures")
    assert (failed["title"], failed["artists"]) == ("Tune 1", [ARTIST])
    assert failed["reasons"] == [
        {"kind": "rating_disabled", "text": "The uploader has turned likes off."}
    ]
    assert (failed["duration_s"], failed["candidates"]) == (210, [])  # not that video again

    rig.video("Tune 1 again", "tune-1-new_")
    await rig.post(f"/review/{failed['track_id']}", {"link": "https://youtu.be/tune-1-new_"})
    write = rig.write("Tune 1", "like")
    assert (write.state, write.attempts, write.video_id, write.error_kind) == (
        "waiting",
        0,
        None,
        None,
    )
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert "tune-1-new_" in rig.youtube.likes
    assert video_id("Tune 1") not in rig.youtube.likes
    assert await rig.get("/failures") == []
    assert rig.on_youtube("Mix") == [video_id("Tune 6"), video_id("Tune 2")]


async def test_retry_sends_only_failed_parts(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", ["Tune 1", "Tune 2"])
    rig.playlist("Gym", ["Tune 1"])
    rig.youtube.fail_next_call("playlistItems.insert", 400, "somethingOdd")
    await rig.finished()
    (failed,) = await rig.get("/failures")
    assert failed["title"] == "Tune 1"
    assert [reason["kind"] for reason in failed["reasons"]] == ["unknown"]
    (reason,) = failed["reasons"]
    assert "“Mix”" in reason["text"] or "“Gym”" in reason["text"]
    assert (await rig.statuses())["Tune 1"] == "failed"

    likes, items, searches = len(rig.sent_likes()), rig.calls(ITEMS, "POST"), rig.calls(SEARCH)
    assert await rig.post("/failures/retry", {"track_ids": [failed["track_id"]]}) == {
        "songs": 1,
        "left_out": 0,
    }
    await rig.until_state("finished")
    assert (len(rig.sent_likes()), rig.calls(SEARCH)) == (likes, searches)
    assert rig.calls(ITEMS, "POST") == items + 1
    assert rig.on_youtube("Mix") == [video_id("Tune 1"), video_id("Tune 2")]
    assert rig.on_youtube("Gym") == [video_id("Tune 1")]
    assert await rig.get("/failures") == []


async def test_two_playlists_with_one_name(rig: AppRig) -> None:
    rig.playlist("Mix", ["Tune 1", "Tune 2"])
    rig.spotify.add_playlist("sp-mix-2", " mix", [rig.a_song("Tune 3")])
    rig.videos("Tune 3")
    there = rig.youtube.add_playlist("MIX", video_ids=(video_id("Tune 2"),))
    rig.youtube.add_playlist("Mix", video_ids=())  # the same name again: never used
    await rig.connect("spotify")
    await rig.connect("youtube")
    lists = (await rig.read_library())["lists"]
    assert [(one["name"], one["same_name"]) for one in lists] == [
        ("Liked Songs", False),
        ("Mix", True),
        (" mix", False),
    ]
    first, second = lists[1]["id"], lists[2]["id"]
    both = [{"id": first, "mode": "append"}, {"id": second, "mode": "append"}]
    await rig.refusal("/plan", {"lists": both, "first": [], "country": None}, 422)
    assert rig.source_list("Mix").target_id is None  # nothing of a refused plan is saved
    both[1]["mode"] = "new"
    plan = await rig.post("/plan", {"lists": both, "first": [], "country": None})
    assert (plan["new_playlists"], plan["existing_playlists"]) == (1, 1)
    assert rig.source_list("Mix").target_id == there.id

    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert [item.video_id for item in there.items] == [video_id("Tune 2"), video_id("Tune 1")]
    made = [p for p in rig.youtube.playlists.values() if "(ref " in p.description]
    assert [[item.video_id for item in p.items] for p in made] == [[video_id("Tune 3")]]


# ---- what can be chosen


async def test_review_lists_songs_in_the_order_of_the_move(rig: AppRig) -> None:
    rig.likes(["Fine", "Unsure", "Unknown"], videos=False)
    rig.playlist("Mix", ["Other", "Unsure"], videos=False)
    rig.videos("Fine")
    rig.unsure_video("Unsure")
    rig.unsure_video("Other")
    await rig.tested()
    songs = await rig.get("/review")
    assert [(one["title"], one.pop("liked")) for one in songs] == [
        ("Unsure", True),
        ("Unknown", True),
        ("Other", False),
    ]
    (candidate,) = songs[0].pop("candidates")
    score = candidate.pop("score")
    assert 0 < score < 1
    assert candidate == {
        "video_id": video_id("Unsure"),
        "title": "Unsure",
        "channel": f"{ARTIST} on file",
        "duration_s": 540,
    }
    assert songs[0] == {
        "track_id": rig.track_id("Unsure"),
        "title": "Unsure",
        "artists": [ARTIST],
        "duration_s": 210,
    }


async def test_only_one_clear_decision_is_accepted(rig: AppRig) -> None:
    rig.likes(["Fine", "Unsure", "Other"], videos=False)
    rig.videos("Fine")
    rig.unsure_video("Unsure")
    rig.unsure_video("Other")
    await rig.tested()
    path = f"/review/{rig.track_id('Unsure')}"
    mine = video_id("Unsure")
    bad: list[dict[str, Any]] = [
        {},
        {"video_id": mine, "skip": True},
        {"video_id": mine, "link": LINK + mine},
        {"skip": False},
        {"skip": "true"},
        {"video_id": None},
        {"video_id": video_id("Other")},  # of another song
        {"link": ""},
        {"link": "Unsure"},
    ]
    for body in bad:
        await rig.refusal(path, body, 422)
    assert rig.match("Unsure").state == "review"
    await rig.refusal("/review/999", {"skip": True}, 404)
    for row in (0, 2**70):
        await rig.refusal(f"/review/{row}", {"skip": True}, 422)
    await rig.refusal(f"/review/{rig.track_id('Fine')}", {"skip": True})  # nothing to decide


async def test_a_link_when_youtube_does_not_answer(rig: AppRig) -> None:
    rig.likes(["Unknown"], videos=False)
    await rig.tested()
    rig.youtube.fail_next_call("videos.list", 500, "backendError", times=50)
    path = f"/review/{rig.track_id('Unknown')}"
    assert "YouTube" in await rig.refusal(path, {"link": LINK + OTHER}, 503)
    assert rig.match("Unknown").state == "review"


async def test_a_link_when_the_day_is_used_up_says_when_the_next_one_begins(rig: AppRig) -> None:
    """The moment and not a time in words: only the browser knows what the user's clock shows."""
    rig.likes(["Unknown"], videos=False)
    await rig.tested()
    path = f"/review/{rig.track_id('Unknown')}"
    rig.youtube.fail_next_call("videos.list", 403, "quotaExceeded")
    ours = "Today's YouTube allowance for adding and reading songs is used up."
    for said in ("YouTube says today's allowance is used up.", ours):
        assert await rig.post(path, {"link": LINK + OTHER}, 503) == {
            "detail": said,
            "starts_again_at": "2026-12-24T08:05:00Z",
        }


async def test_skipping(rig: AppRig) -> None:
    rig.likes(["Fine", "One", "Two"], videos=False)
    rig.videos("Fine")
    await rig.finished()
    path = f"/review/{rig.track_id('One')}"
    assert await rig.post(path, {"skip": True}) == {
        "track_id": rig.track_id("One"),
        "status": "skipped",
    }
    assert await rig.state() == "finished"  # there is nothing to do
    match = rig.match("One")
    assert (match.state, match.decided_by) == ("skipped", "user")
    assert [one["title"] for one in await rig.get("/review")] == ["Two"]
    assert (await rig.statuses())["One"] == "skipped"
    await rig.refusal(path, {"skip": True})  # decided


async def test_a_skipped_song_can_be_chosen_after_all(rig: AppRig) -> None:
    rig.likes(["Fine", "Unsure", "Unknown"], videos=False)
    rig.videos("Fine")
    rig.unsure_video("Unsure")
    rig.video("Somewhere else", OTHER)
    await rig.finished()
    before = {one["title"]: one for one in await rig.get("/review")}
    unsure, unknown = before["Unsure"], before["Unknown"]
    for song in (unknown, unsure):
        await rig.post(f"/review/{song['track_id']}", {"skip": True})
    assert await rig.get("/skipped") == [unsure, unknown]

    await rig.post(f"/review/{unsure['track_id']}", {"video_id": video_id("Unsure")})
    assert await rig.get("/skipped") == [unknown]
    await rig.post(f"/review/{unknown['track_id']}", {"link": LINK + OTHER})
    assert await rig.get("/skipped") == []
    await rig.until_state("finished")
    assert rig.youtube.likes == {video_id("Fine"), video_id("Unsure"), OTHER}


async def test_decisions_at_the_same_time(rig: AppRig) -> None:
    rig.likes(["Fine", "Unsure"], videos=False)
    rig.videos("Fine")
    rig.unsure_video("Unsure")
    rig.video("Somewhere else", OTHER)
    await rig.finished()
    path = f"/review/{rig.track_id('Unsure')}"
    answers = await rig.at_once(
        (path, {"link": LINK + OTHER}),
        (path, {"video_id": video_id("Unsure")}),
        (path, {"skip": True}),
        (path, {"video_id": video_id("Unsure")}),
    )
    chosen = [status for status, answer in answers if answer.get("status") == "waiting"]
    assert chosen == [200]  # also if the skip came first
    assert {status for status, _ in answers} == {200, 409}
    await rig.until_state("finished")
    match = rig.match("Unsure")
    assert match.state == "matched"
    assert rig.sent_likes()[1:] == [match.video_id]


async def test_a_choice_while_the_worker_saves_another_song(rig: AppRig) -> None:
    titles = tunes(12)
    rig.likes(titles, videos=False)
    rig.videos(*titles[1:])
    rig.unsure_video("Tune 1")
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    path = f"/review/{rig.track_id('Tune 1')}"
    rig.at_next(RATE, lambda: rig.post(path, {"video_id": video_id("Tune 1")}), "POST")
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert sorted(rig.sent_likes()) == sorted(video_id(title) for title in titles)
    assert set((await rig.statuses()).values()) == {"moved"}


async def test_a_choice_while_the_song_itself_is_sent(rig: AppRig) -> None:
    """Its like failed, and it is being added to a playlist when the user picks another video.
    What was sent of the old one stays there, because Segue never removes anything."""
    rig.likes(["One", "Two"])
    rig.playlist("Mix", ["One"])
    rig.video("Somewhere else", OTHER)
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await rig.ready_to_choose()
    rig.at_next(ITEMS, lambda: rig.post(path, {"link": LINK + OTHER}), "POST")
    path = f"/review/{rig.track_id('One')}"
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert sorted(rig.on_youtube("Mix")) == sorted([video_id("One"), OTHER])
    assert sorted(rig.youtube.like_order) == sorted([OTHER, video_id("Two")])


async def test_choosing_the_same_video_again_looks_before_it_sends(rig: AppRig) -> None:
    """The answer to the first try was lost, so the like may have landed."""
    rig.likes(tunes(6))
    rig.playlist("Mix", ["Tune 1"])
    rig.youtube.fail_next_call("playlistItems.insert", 400, "somethingOdd")
    await rig.finished()
    attempts = rig.write("Tune 1", "entry").attempts
    assert attempts > 0
    await rig.post("/migration/start")  # so that the choice comes in the final check
    await rig.post(f"/review/{rig.track_id('Tune 1')}", {"video_id": video_id("Tune 1")})
    write = rig.write("Tune 1", "entry")
    assert (write.state, write.attempts) == ("waiting", attempts)
    assert rig.match("Tune 1").decided_by == "user"
    await rig.until_state("finished")
    assert rig.on_youtube("Mix") == [video_id("Tune 1")]


async def test_a_choice_in_the_test_does_not_begin_a_sixth_song(rig: AppRig) -> None:
    rig.likes(tunes(12))
    rig.video("Somewhere else", OTHER)
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await rig.ready_to_choose()
    await rig.post("/migration/test")
    await until(lambda: len(rig.sent_likes()) == 2)
    path = f"/review/{rig.track_id('Tune 1')}"
    assert (await rig.post(path, {"link": LINK + OTHER}))["status"] == "waiting"
    await rig.until_state("test_check")
    assert rig.sent_likes() == [video_id(title) for title in tunes(5)]
    assert (await rig.statuses())["Tune 1"] == "waiting"  # for the full move
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert rig.youtube.likes == {OTHER, *(video_id(title) for title in tunes(12)[1:])}


# ---- trying again


async def test_a_missing_copy_is_named_as_one(rig: AppRig) -> None:
    rig.likes(["Fine"])
    rig.playlist("Mix", ["Twice", "Twice"])
    await rig.ready_to_choose()
    rig.at_next(ITEMS, lambda: _fail_items(rig), "POST")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    (failed,) = await rig.get("/failures")
    assert [one["text"] for one in failed["reasons"]] == [
        "YouTube answered in a way Segue does not understand. One more copy is not in “Mix” yet."
    ]


async def _fail_items(rig: AppRig) -> None:
    rig.youtube.fail_next_call("playlistItems.insert", 400, "somethingOdd")


async def test_retry_finds_out_what_landed(rig: AppRig) -> None:
    """A write that failed after a lost answer is looked for, and not sent twice."""
    rig.likes(tunes(6))
    rig.playlist("Mix", ["Tune 1"])
    await rig.finished()
    with rig.sessions.begin() as session:  # as after an answer that made no sense
        session.execute(
            update(Write).where(Write.kind == "entry").values(state="failed", error_kind="unknown")
        )
    sent = rig.calls(ITEMS, "POST")
    assert await rig.post("/failures/retry", {"track_ids": []}) == {"songs": 1, "left_out": 0}
    await rig.until_state("finished")
    assert rig.calls(ITEMS, "POST") == sent
    assert rig.on_youtube("Mix") == [video_id("Tune 1")]
    assert await rig.get("/failures") == []


async def test_retry_of_a_failed_search_keeps_its_count(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.youtube.fail_next_call("search.list", 400, "somethingOdd")
    await rig.tested()
    (failed,) = await rig.get("/failures")
    assert (failed["title"], rig.match("Tune 1").state) == ("Tune 1", "failed")
    searches_done = rig.match("Tune 1").searches_done
    await rig.post("/failures/retry", {"track_ids": [rig.track_id("Tune 1")]})
    match = rig.match("Tune 1")
    assert (match.state, match.searches_done, match.error_kind) == ("waiting", searches_done, None)
    assert await rig.state() == "test_check"  # the user goes on when they want


async def test_retry_makes_a_lost_playlist_again_with_all_songs(rig: AppRig) -> None:
    titles = tunes(8)
    rig.playlist("Mix", titles)
    there = rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix", Mix="append")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": True})
    del rig.youtube.playlists[there.id]
    await rig.post("/migration/start")
    await rig.until_state("finished")
    failures = await rig.get("/failures")
    assert {one["kind"] for song in failures for one in song["reasons"]} == {"playlist_gone"}

    assert (await rig.post("/failures/retry", {"track_ids": []}))["songs"] == len(failures)
    mix = rig.source_list("Mix")
    assert (mix.mode, mix.target_id) == ("new", None)
    await rig.until_state("finished")
    assert rig.on_youtube("Mix") == [video_id(title) for title in titles]
    assert await rig.get("/failures") == []


async def test_retry_in_a_paused_test_does_not_begin_other_songs(rig: AppRig) -> None:
    """Some songs were begun, and nothing of them is left with the playlist."""
    rig.playlist("Mix", tunes(8))
    await rig.ready_to_choose()
    await rig.post("/migration/test")
    await until(lambda: len(rig.youtube.playlists) == 1 and len(rig.on_youtube("Mix")) == 2)
    await rig.post("/migration/pause")
    await rig.app.state.runner.idle()
    begun = len([one for one in rig.writes(kind="entry") if one.attempts > 0])
    assert 2 <= begun < 5
    rig.youtube.playlists.clear()
    with rig.sessions.begin() as session:
        session.execute(
            update(Write)
            .where(Write.kind == "entry", Write.state == "waiting")
            .values(state="failed", error_kind="playlist_gone")
        )
    assert rig.migration().test_goal == 5
    assert await rig.post("/failures/retry", {"track_ids": []}) == {
        "songs": 8 - begun,
        "left_out": 0,
    }
    assert rig.migration().test_goal == 5 - begun
    await rig.post("/migration/resume")
    await rig.until_state("test_check")
    assert rig.on_youtube("Mix") == [video_id(title) for title in tunes(5 - begun)]
    assert rig.calls(ITEMS, "POST") == 5


async def _with_a_removed_video(rig: AppRig) -> None:
    """The like of the first song landed, but its video was gone for the playlist."""
    rig.likes(tunes(6))
    rig.playlist("Mix", ["Tune 1", "Tune 2"])
    rig.youtube.fail_next_call("playlistItems.insert", 404, "videoNotFound")
    await rig.tested()
    (failed,) = await rig.get("/failures")
    assert (failed["title"], failed["reasons"][0]["kind"]) == ("Tune 1", "video_removed")


async def test_retry_when_the_video_is_there_after_all(rig: AppRig) -> None:
    await _with_a_removed_video(rig)
    searches = rig.calls(SEARCH)
    await rig.post("/failures/retry", {"track_ids": []})
    match, entry = rig.match("Tune 1"), rig.write("Tune 1", "entry")
    assert (match.state, match.video_id) == ("matched", video_id("Tune 1"))
    assert (entry.state, entry.attempts > 0) == ("waiting", True)
    assert rig.write("Tune 1", "like").state == "done"
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert rig.calls(SEARCH) == searches + 1  # for the sixth song
    assert sorted(rig.on_youtube("Mix")) == [video_id("Tune 1"), video_id("Tune 2")]


async def test_retry_searches_again_when_the_video_is_gone(rig: AppRig) -> None:
    await _with_a_removed_video(rig)
    del rig.youtube.videos[video_id("Tune 1")]
    rig.youtube.likes.discard(video_id("Tune 1"))
    rig.video("Tune 1", OTHER)
    await rig.post("/failures/retry", {"track_ids": [rig.track_id("Tune 1")]})
    match = rig.match("Tune 1")
    assert (match.state, match.searches_done, match.video_id) == ("waiting", 0, None)
    assert [(one.state, one.attempts, one.video_id) for one in rig.writes("Tune 1")] == [
        ("waiting", 0, None)
    ] * 2
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert sorted(rig.on_youtube("Mix")) == sorted([OTHER, video_id("Tune 2")])
    assert OTHER in rig.youtube.likes


async def test_another_video_for_a_removed_one_is_liked_too(rig: AppRig) -> None:
    await _with_a_removed_video(rig)
    rig.video("Somewhere else", OTHER)
    await rig.post(f"/review/{rig.track_id('Tune 1')}", {"link": LINK + OTHER})
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert OTHER in rig.youtube.likes
    assert OTHER in rig.on_youtube("Mix")
    assert video_id("Tune 1") not in rig.on_youtube("Mix")


async def test_retry_when_youtube_cannot_be_asked_about_a_removed_video(rig: AppRig) -> None:
    """Only the songs with a removed video need that answer. All others are tried again."""
    rig.likes(tunes(4))
    await rig.ready_to_choose()
    rig.youtube.fail_next_call("videos.rate", 404, "videoNotFound")
    rig.youtube.fail_next_call("videos.rate", 400, "somethingNew")
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    removed, other, hopeless = (await rig.get("/failures"))[:3]
    assert [one["title"] for one in (removed, other, hopeless)] == tunes(3)

    rig.youtube.fail_next_call("videos.list", 500, "backendError")
    assert await rig.post("/failures/retry", {"track_ids": []}) == {
        "songs": 1,
        "left_out": 1,  # the removed one. Asking YouTube does not help the hopeless one.
    }
    assert await rig.get("/failures") == [removed, hopeless]
    busy = "YouTube is busy right now. Try again in a little while."
    for songs in ([], [removed["track_id"]], [removed["track_id"], hopeless["track_id"]]):
        rig.youtube.fail_next_call("videos.list", 500, "backendError")
        assert await rig.refusal("/failures/retry", {"track_ids": songs}, 503) == busy
        assert await rig.get("/failures") == [removed, hopeless]
    assert await rig.post("/failures/retry", {"track_ids": []}) == {"songs": 1, "left_out": 0}
    assert await rig.get("/failures") == [hopeless]
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.post("/migration/test")
    await rig.until_state("test_check")
    assert rig.youtube.likes == {video_id(title) for title in ("Tune 1", "Tune 2", "Tune 4")}


async def test_retry_leaves_out_what_cannot_work(rig: AppRig) -> None:
    rig.likes(tunes(7))
    rig.playlist("Mix", ["Tune 1"])
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled", times=2)
    rig.youtube.fail_next_call("playlistItems.insert", 400, "somethingOdd")
    await rig.finished()
    assert [one["title"] for one in await rig.get("/failures")] == ["Tune 1", "Tune 2"]
    sent = len(rig.sent_likes())
    assert await rig.post("/failures/retry", {"track_ids": []}) == {"songs": 1, "left_out": 0}
    await rig.until_state("finished")
    assert len(rig.sent_likes()) == sent
    assert rig.on_youtube("Mix") == [video_id("Tune 1")]  # that part of the song could work
    failures = await rig.get("/failures")
    assert [one["title"] for one in failures] == ["Tune 1", "Tune 2"]
    assert {one["kind"] for song in failures for one in song["reasons"]} == {"rating_disabled"}

    assert await rig.post("/failures/retry", {"track_ids": []}) == {"songs": 0, "left_out": 0}
    assert await rig.state() == "finished"
    sentence = await rig.refusal("/failures/retry", {"track_ids": [failures[0]["track_id"]]})
    assert sentence == "The uploader has turned likes off. Choose another match instead."
    for ids in ([999], [2**70], [-1], ["1"], None):
        await rig.refusal("/failures/retry", {"track_ids": ids}, 422)


async def test_retries_at_the_same_time(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", ["Tune 1", "Tune 2"])
    rig.youtube.fail_next_call("playlistItems.insert", 404, "videoNotFound", times=2)
    await rig.finished()
    assert len(await rig.get("/failures")) == 2
    answers = await rig.at_once(*[("/failures/retry", {"track_ids": []})] * 4)
    assert {status for status, _ in answers} == {200}
    assert sum(answer["songs"] for _, answer in answers) == 2  # each song once
    await rig.until_state("finished")
    assert sorted(rig.on_youtube("Mix")) == [video_id("Tune 1"), video_id("Tune 2")]
    assert await rig.get("/failures") == []


# ---- by hand


async def test_by_hand(rig: AppRig) -> None:
    rig.spotify.add_followed_artist("ar1", "The Example Band")
    rig.spotify.add_show("sh1", "Example Talk", "Example Radio")
    await rig.connect("spotify")
    await rig.read_library()
    items = await rig.get("/by-hand")
    assert {(one["kind"], one["name"], one["done"]) for one in items} == {
        ("artist", "The Example Band", False),
        ("podcast", "Example Talk", False),
    }
    path = f"/by-hand/{items[0]['id']}"
    assert await rig.post(path, {"done": True}) == items[0] | {"done": True}
    assert [one["done"] for one in await rig.get("/by-hand")] == [True, False]
    assert (await rig.post(path, {"done": False}))["done"] is False
    assert {one["cause"] for one in items} == {None}
    await rig.refusal("/by-hand/999", {"done": True}, 404)
    for body in ({}, {"done": "yes"}, {"done": 1}, {"done": True, "more": 1}):
        await rig.refusal(path, body, 422)


async def test_the_by_hand_list_tells_what_is_not_like_the_others(rig: AppRig) -> None:
    rig.likes([*tunes(6), "Unknown", "Skipped"], videos=False)
    rig.videos(*tunes(6))
    rig.spotify.add_album("al1", "Example Album", ARTIST)
    rig.playlist("Closed", ["Tune 1"])
    rig.spotify.playlists[-1].items_status = 403
    await rig.finished()

    async def causes() -> dict[str, str | None]:
        return {one["name"]: one["cause"] for one in await rig.get("/by-hand")}

    before = {"Example Album": None, "Closed": "problem"}
    assert await causes() == before
    await rig.post(f"/review/{rig.track_id('Skipped')}", {"skip": True})
    await rig.post("/finish")
    assert await causes() == before | {"Unknown": "not_moved", "Skipped": "skipped"}
