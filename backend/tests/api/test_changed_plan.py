"""Changing the plan after the test: nothing may be made or added twice, and nothing be missing."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
from app_rig import ITEMS, PLAYLISTS, AppRig, open_app, tunes, until, video_id
from conftest import StepClock
from fakes import Internet
from fakes.spotify import FakeSpotify
from fakes.youtube import FakeYouTube
from sqlalchemy import select

from segue.config import Settings
from segue.models import LeftCopy

pytestmark = pytest.mark.anyio

# Two songs are in the playlist twice; the second time one of them is far from the first.
MIX = ["Tune 1", "Tune 2", "Tune 1", "Tune 3", "Tune 4", "Tune 5", "Tune 6", "Tune 7", "Tune 2"]
OTHER = "other-video"  # as long as a real ID
TESTED = [title for title in MIX if title not in ("Tune 6", "Tune 7")]  # five songs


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


def videos(titles: list[str]) -> list[str]:
    return [video_id(title) for title in titles]


def on_youtube(rig: AppRig) -> list[tuple[str, list[str]]]:
    """Every playlist there is, in the order in which they were made."""
    return [
        (one.title, [item.video_id for item in one.items]) for one in rig.youtube.playlists.values()
    ]


async def run_the_test(rig: AppRig) -> None:
    await rig.post("/migration/test")
    await rig.until_state("test_check")


async def to_the_end(rig: AppRig) -> None:
    await rig.post("/migration/start")
    await rig.until_state("finished")
    report = (await rig.get("/migration"))["report"]
    assert (report["songs_moved"], report["missing"]) == (report["songs_total"], 0)


async def lose_the_creation(rig: AppRig) -> None:
    """Run the test. The playlist is made, but Segue never hears of it."""
    rig.youtube.lose_next_answer()
    rig.youtube.fail_next_call("playlists.list", 500, "backendError", times=10_000)
    await run_the_test(rig)
    rig.youtube._queued.clear()
    assert on_youtube(rig)[-1] == ("Mix", [])
    assert rig.source_list("Mix").target_id is None


# ---- a new playlist, an existing one, and the new one again


async def test_going_back_to_the_new_playlist(rig: AppRig) -> None:
    rig.playlist("Mix", MIX)
    rig.youtube.add_playlist("Mix", video_ids=(video_id("Tune 9"),))
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await run_the_test(rig)
    assert on_youtube(rig)[1] == ("Mix", videos(TESTED))
    await rig.post("/migration/test/answer", {"appeared": True})
    plan = await rig.choose("Mix", Mix="append")
    assert (plan["new_playlists"], plan["existing_playlists"]) == (0, 1)
    plan = await rig.choose("Mix")
    assert (plan["new_playlists"], plan["existing_playlists"]) == (0, 1)  # it is there already
    sent = rig.calls(ITEMS, "POST")
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", [video_id("Tune 9")]), ("Mix", videos(MIX))]
    assert rig.calls(ITEMS, "POST") == sent + 2


async def test_going_back_after_a_test_with_the_existing_one(rig: AppRig) -> None:
    rig.playlist("Mix", MIX)
    rig.youtube.add_playlist("Mix", video_ids=(video_id("Tune 2"),))
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("Mix", Mix="append")
    await run_the_test(rig)
    # One copy of Tune 2 was there, so only its second one is missing.
    first_five = videos(["Tune 2", "Tune 1", "Tune 1", "Tune 3", "Tune 4", "Tune 5"])
    assert sorted(on_youtube(rig)[0][1]) == sorted([*first_five, video_id("Tune 2")])
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.restart()
    await rig.choose("Mix")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    existing = on_youtube(rig)[0]
    await to_the_end(rig)
    assert on_youtube(rig) == [existing, ("Mix", videos(MIX))]


async def test_going_back_when_answers_are_lost(rig: AppRig) -> None:
    rig.playlist("Mix", MIX)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")
    rig.youtube.lose_next_answer()  # to the creation; Segue looks for it and finds it
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.choose("Mix", Mix="append")
    await rig.choose("Mix")
    rig.youtube.lose_next_answer()  # to the next entry
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", []), ("Mix", videos(MIX))]


async def test_going_back_to_a_playlist_segue_never_heard_of(rig: AppRig) -> None:
    rig.playlist("Mix", MIX)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await lose_the_creation(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    plan = await rig.choose("Mix", Mix="append")
    assert (plan["new_playlists"], plan["existing_playlists"]) == (0, 1)
    plan = await rig.choose("Mix")
    assert (plan["new_playlists"], plan["existing_playlists"]) == (1, 0)
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", []), ("Mix", videos(MIX))]


async def test_going_back_after_a_restart_during_the_creation(rig: AppRig) -> None:
    rig.playlist("Mix", MIX)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")
    is_made = asyncio.Event()

    async def hang() -> None:
        is_made.set()
        await asyncio.Event().wait()

    rig.at_next(PLAYLISTS, hang, "POST")
    await rig.post("/migration/test")
    await is_made.wait()
    await rig.restart()  # Segue sent it and did not get the answer
    await rig.until_state("test_check")
    assert on_youtube(rig) == [("Mix", []), ("Mix", videos(TESTED))]
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.choose("Mix", Mix="append")
    await rig.restart()
    await rig.choose("Mix")
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", []), ("Mix", videos(MIX))]


async def test_the_order_stays_when_other_songs_come_first(rig: AppRig) -> None:
    """Back at the new playlist, its next songs are ones that follow those of the test."""
    rig.playlist("Mix", tunes(7))
    rig.playlist("Gym", ["Tune 7", "Tune 6"])
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.choose("Gym", "Mix", first=["Gym"], Mix="append")
    await rig.choose("Gym", "Mix", first=["Gym"])
    await to_the_end(rig)
    assert on_youtube(rig) == [
        ("Mix", []),
        ("Mix", videos(tunes(7))),
        ("Gym", videos(["Tune 7", "Tune 6"])),
    ]


async def test_a_made_playlist_with_a_changed_description_is_not_an_existing_one(
    rig: AppRig,
) -> None:
    rig.playlist("Mix", tunes(6))
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    rig.youtube_playlist("Mix").description = "My own words"
    await rig.restart()  # so that the playlists are read again
    assert [one["same_name"] for one in (await rig.get("/library"))["lists"]] == [False, False]
    lists = [{"id": rig.list_id("Mix"), "mode": "append"}]
    await rig.refusal("/plan", {"lists": lists, "first": []}, 422)


async def test_what_the_user_added_by_hand_is_not_added_again(rig: AppRig) -> None:
    """After the test, the user puts one of the songs into the new playlist."""
    rig.playlist("Mix", tunes(7))
    await rig.tested()
    await rig.client.post("/api/migration/test/answer", json={"appeared": True})
    made = rig.youtube_playlist("Mix")
    made.items.append(type(made.items[0])("by-hand", video_id("Tune 7")))
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", videos(tunes(7)))]


async def test_the_order_stays_when_the_user_added_a_song_that_comes_later(rig: AppRig) -> None:
    """Tune 7 is added before Tune 1 is looked at. Its place counts Tune 1 all the same."""
    rig.likes(tunes(7)[1:])
    rig.playlist("Gym", ["Tune 1"])
    rig.playlist("Mix", tunes(7))
    await rig.ready_to_choose()
    await rig.choose("Gym")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix")
    await run_the_test(rig)
    made = rig.youtube_playlist("Mix")
    assert [item.video_id for item in made.items] == videos(tunes(6)[1:])
    made.items.insert(0, type(made.items[0])("by-hand", video_id("Tune 1")))
    await rig.post("/migration/test/answer", {"appeared": True})
    await to_the_end(rig)
    assert on_youtube(rig)[1] == ("Mix", videos(tunes(7)))


# ---- a song that has another video since it was added


async def choose_another_video(rig: AppRig) -> None:
    """Run the test, in which only the like of Tune 1 fails, and choose another video for it. The
    copies in the playlist are fine, so they stay."""
    rig.youtube.fail_next_call("videos.rate", 403, "videoRatingDisabled")
    await run_the_test(rig)
    (failed,) = await rig.get("/failures")
    assert (failed["title"], len(failed["reasons"])) == ("Tune 1", 1)
    rig.video("Another", OTHER)
    await rig.post(f"/review/{failed['track_id']}", {"link": f"https://youtu.be/{OTHER}"})
    await rig.post("/migration/test/answer", {"appeared": False})


async def start_after_a_test(rig: AppRig) -> None:
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await to_the_end(rig)


async def test_going_back_with_another_video(rig: AppRig) -> None:
    rig.likes(["Tune 1"])
    rig.playlist("Mix", MIX)  # with Tune 1 twice
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix", Mix="append")
    await rig.choose("likes", "Mix")
    await start_after_a_test(rig)
    assert on_youtube(rig) == [("Mix", []), ("Mix", videos(MIX))]
    assert rig.youtube.likes == {OTHER}


async def test_going_back_to_the_existing_one_with_another_video(rig: AppRig) -> None:
    titles = tunes(7)
    rig.likes(["Tune 1"])
    rig.playlist("Mix", titles)
    rig.youtube.add_playlist("Mix", video_ids=(video_id("Tune 9"),))
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix", Mix="append")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix")
    await run_the_test(rig)
    assert on_youtube(rig)[1] == ("Mix", [OTHER, *videos(titles[1:5])])
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix", Mix="append")
    await start_after_a_test(rig)
    assert on_youtube(rig) == [
        ("Mix", videos(["Tune 9", *titles])),
        ("Mix", [OTHER, *videos(titles[1:5])]),
    ]


async def test_going_back_when_the_existing_one_is_lost_with_another_video(rig: AppRig) -> None:
    rig.likes(["Tune 1"])
    rig.playlist("Mix", MIX)
    there = rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix", Mix="append")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    del rig.youtube.playlists[there.id]
    await rig.post("/migration/start")
    await rig.until_state("finished")
    await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("finished")
    assert on_youtube(rig) == [("Mix", videos(MIX))]
    assert await rig.get("/failures") == []


async def test_unticking_in_between_with_another_video(rig: AppRig) -> None:
    rig.likes(["Tune 1"])
    rig.playlist("Mix", MIX)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix", Mix="append")
    await rig.choose("likes")
    await rig.restart()
    await rig.choose("likes", "Mix")
    await start_after_a_test(rig)
    assert on_youtube(rig) == [("Mix", []), ("Mix", videos(MIX))]


async def test_an_entry_without_an_answer_with_another_video(rig: AppRig) -> None:
    """It landed and failed, because nobody could look. The list leaves before a retry."""
    rig.likes(["Tune 1"])
    rig.playlist("Mix", tunes(7))
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")

    async def nobody_can_look() -> None:
        rig.youtube.lose_next_answer()
        rig.youtube.fail_next_call("playlistItems.list", 500, "backendError", times=6)

    rig.at_next(PLAYLISTS, nobody_can_look, "POST")
    await run_the_test(rig)
    landed = on_youtube(rig)[1][1]
    assert sorted(landed) == videos(tunes(5))
    assert [one["title"] for one in await rig.get("/failures")] == ["Tune 1"]
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix", Mix="append")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix")
    await start_after_a_test(rig)
    assert on_youtube(rig)[1] == ("Mix", [*landed, *videos(["Tune 6", "Tune 7"])])


async def test_the_users_own_copy_of_the_first_video(rig: AppRig) -> None:
    """The entry put that video into another playlist, not into this one."""
    rig.likes(["Tune 1"])
    rig.playlist("Mix", tunes(6))
    rig.youtube.add_playlist("Mix", video_ids=(video_id("Tune 1"),))
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix", Mix="append")
    await start_after_a_test(rig)
    assert on_youtube(rig)[0] == ("Mix", [video_id("Tune 1"), OTHER, *videos(tunes(6)[1:])])


def noted(rig: AppRig) -> set[str]:
    """The playlists for which Segue has a note of what a list put there."""
    with rig.sessions() as session:
        return set(session.scalars(select(LeftCopy.playlist_id)))


async def test_a_note_goes_with_its_playlist(rig: AppRig) -> None:
    rig.playlist("Mix", tunes(7))
    there = rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    made = rig.source_list("Mix").made_id
    await rig.choose("Mix", Mix="append")
    assert noted(rig) == {made}
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("Mix")
    assert noted(rig) == {made, there.id}
    assert made is not None
    del rig.youtube.playlists[made]
    await run_the_test(rig)
    await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("test_check")
    assert noted(rig) == {there.id}
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/finish")
    assert noted(rig) == set()


@pytest.mark.parametrize("by", ["link", "search"])
async def test_a_removed_video_does_not_count_when_going_back(rig: AppRig, by: str) -> None:
    """YouTube goes on listing it in the playlist that the list left."""
    titles = tunes(7)
    rig.playlist("Mix", titles)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("Mix", Mix="append")
    del rig.youtube.videos[video_id("Tune 1")]
    await run_the_test(rig)
    (failed,) = await rig.get("/failures")
    assert (failed["title"], failed["reasons"][0]["kind"]) == ("Tune 1", "video_removed")
    rig.video("Tune 1", OTHER)
    if by == "link":
        await rig.post(f"/review/{failed['track_id']}", {"link": f"https://youtu.be/{OTHER}"})
    else:
        await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("test_check")
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("Mix")
    await start_after_a_test(rig)
    assert sorted(on_youtube(rig)[1][1]) == sorted([OTHER, *videos(titles)])


async def test_a_note_for_each_of_two_playlists(rig: AppRig) -> None:
    """The list was in both before the song got another video. Using one note leaves the other."""
    titles = tunes(5)
    rig.likes(["Tune 1"])
    rig.playlist("Mix", titles)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix", Mix="append")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix", Mix="append")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix")
    await start_after_a_test(rig)
    assert on_youtube(rig) == [("Mix", videos(titles)), ("Mix", videos(titles))]


@pytest.mark.parametrize("by", ["retry", "link"])
async def test_a_noted_video_that_was_removed_before_the_start(rig: AppRig, by: str) -> None:
    """Going back finds it, because YouTube goes on listing it. Then the final check does not."""
    titles = tunes(6)
    rig.likes(["Tune 1"])
    rig.playlist("Mix", titles)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("likes", "Mix")
    await choose_another_video(rig)
    await rig.choose("likes", "Mix", Mix="append")
    await rig.choose("likes", "Mix")
    del rig.youtube.videos[video_id("Tune 1")]
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.post("/migration/start")
    await rig.until_state("finished")
    (failed,) = await rig.get("/failures")
    assert [reason["kind"] for reason in failed["reasons"]] == ["video_removed"]
    if by == "retry":
        await rig.post("/failures/retry", {"track_ids": []})
    else:  # the same video as before
        await rig.post(f"/review/{failed['track_id']}", {"link": f"https://youtu.be/{OTHER}"})
    await rig.until_state("finished")
    assert await rig.get("/failures") == []
    assert on_youtube(rig)[1] == ("Mix", [OTHER, *videos(titles)])
    assert (await rig.get("/migration"))["report"]["missing"] == 0


async def test_a_noted_video_that_was_removed_long_ago(rig: AppRig) -> None:
    """After 29 days Segue asks YouTube once more about the videos, and searches again."""
    titles = tunes(7)
    rig.playlist("Mix", titles)
    rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("Mix", Mix="append")
    await rig.choose("Mix")
    del rig.youtube.videos[video_id("Tune 1")]
    rig.video("Tune 1", OTHER)
    rig.clock.now += timedelta(days=30)
    await start_after_a_test(rig)
    assert await rig.get("/failures") == []
    assert sorted(on_youtube(rig)[1][1]) == sorted([OTHER, *videos(titles)])


async def test_the_test_with_an_existing_playlist_that_has_the_songs(rig: AppRig) -> None:
    """Their videos are known from other tests. They must not all count as begun at once."""
    titles = tunes(15)
    rig.likes(titles)
    rig.playlist("Gym", titles)
    rig.playlist("Mix", titles)
    rig.youtube.add_playlist("Mix", video_ids=tuple(videos(titles)))
    await rig.ready_to_choose()
    for _ in range(3):
        await rig.choose("Gym")
        await run_the_test(rig)
        await rig.post("/migration/test/answer", {"appeared": False})
    await rig.choose("likes", "Mix", Mix="append")
    await run_the_test(rig)
    assert rig.sent_likes() == videos(titles[:5])


# ---- unticking and ticking


async def test_ticking_again_after_a_lost_creation(rig: AppRig) -> None:
    rig.likes(tunes(7))
    rig.playlist("Mix", MIX)
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await lose_the_creation(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.choose("likes")
    await rig.choose("likes", "Mix")
    await rig.post("/failures/retry", {"track_ids": []})
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", videos(MIX))]
    assert rig.calls(PLAYLISTS, "POST") == 1


async def test_a_lost_creation_of_a_list_that_stays_behind(rig: AppRig) -> None:
    rig.likes(tunes(7))
    rig.playlist("Mix", MIX)
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await lose_the_creation(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    plan = await rig.choose("likes")
    assert (plan["songs"], plan["new_playlists"], plan["existing_playlists"]) == (7, 0, 0)
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", [])]
    assert rig.youtube.like_order == videos(tunes(7))


async def test_ticking_again_goes_on_where_it_was(rig: AppRig) -> None:
    rig.likes(tunes(7))
    rig.playlist("Mix", MIX)
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.choose("likes")
    plan = await rig.choose("likes", "Mix")
    assert (plan["songs"], plan["likes"], plan["existing_playlists"]) == (2, 2, 1)
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", videos(MIX))]


# ---- a playlist that is lost


async def test_an_older_playlist_that_comes_back_is_not_taken_for_the_new_one(
    rig: AppRig,
) -> None:
    rig.playlist("Mix", tunes(7))
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    (old,) = rig.youtube.playlists.values()
    rig.youtube.playlists.clear()
    await rig.post("/migration/start")
    await rig.until_state("finished")
    assert len(await rig.get("/failures")) == 7

    rig.youtube.playlists[old.id] = old  # YouTube had only lost sight of it
    rig.youtube.lose_next_answer()  # to the creation
    await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("finished")
    assert on_youtube(rig) == [("Mix", videos(tunes(5))), ("Mix", videos(tunes(7)))]
    assert await rig.get("/failures") == []


async def test_a_lost_existing_playlist_gives_way_to_the_one_segue_made(rig: AppRig) -> None:
    rig.playlist("Mix", MIX)
    there = rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    await rig.choose("Mix", Mix="append")
    del rig.youtube.playlists[there.id]
    await rig.post("/migration/start")
    await rig.until_state("finished")
    await rig.post("/failures/retry", {"track_ids": []})
    await rig.until_state("finished")
    assert on_youtube(rig) == [("Mix", videos(MIX))]


# ---- what failed in a list that is not moved any more


async def test_failures_of_an_unticked_list_do_not_count(rig: AppRig) -> None:
    titles = tunes(12)
    rig.likes(titles)
    rig.playlist("Mix", [*titles, "Only here"])
    rig.youtube.fail_next_call("playlists.insert", 400, "somethingOdd", times=100)
    await rig.ready_to_choose()
    await run_the_test(rig)
    failed = {title for title, status in (await rig.statuses()).items() if status == "failed"}
    assert len(failed) >= 5
    await rig.post("/migration/test/answer", {"appeared": True})

    plan = await rig.choose("likes")
    assert plan["songs"] == 12 - 5
    assert "failed" not in (await rig.statuses()).values()
    assert await rig.get("/failures") == []
    await to_the_end(rig)
    assert rig.youtube.like_order == videos(titles)
    report = (await rig.get("/migration"))["report"]
    assert (report["songs_moved"], report["songs_total"]) == (12, 12)
    shelf = await rig.get("/migration/shelf")
    assert (shelf["moved"], shelf["total"]) == (12, 12)
    assert await rig.post("/failures/retry", {"track_ids": []}) == {"songs": 0, "left_out": 0}
    await rig.post("/finish")
    assert await rig.get("/by-hand") == []
    assert (await rig.get("/migration"))["report"]["songs_moved"] == 12


async def test_failures_count_again_when_the_list_is_ticked_again(rig: AppRig) -> None:
    rig.likes(tunes(6))
    rig.playlist("Mix", tunes(6))
    rig.youtube.fail_next_call("playlistItems.insert", 400, "somethingOdd")
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    (before,) = await rig.get("/failures")
    attempts = [one.attempts for one in rig.writes(before["title"], "entry")]
    await rig.choose("likes")
    assert await rig.get("/failures") == []
    path = f"/review/{before['track_id']}"
    await rig.refusal(path, {"skip": True})  # nothing is wrong with it now
    assert await rig.post("/failures/retry", {"track_ids": []}) == {"songs": 0, "left_out": 0}
    await rig.choose("likes", "Mix")
    assert await rig.get("/failures") == [before]
    assert [one.attempts for one in rig.writes(before["title"], "entry")] == attempts
    await rig.post("/failures/retry", {"track_ids": []})
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", videos(tunes(6)))]


async def test_a_retry_leaves_failures_of_an_unticked_list_alone(rig: AppRig) -> None:
    """The song failed in both lists. What was sent for the unticked one may have landed."""
    rig.playlist("Mix", tunes(6))
    rig.playlist("Gym", tunes(6))
    rig.youtube.fail_next_call("playlistItems.insert", 400, "somethingOdd", times=2)
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    gym = rig.list_id("Gym")

    def in_gym() -> list[tuple[str, bool]]:
        return [
            (one.state, one.attempts > 0)
            for one in rig.writes("Tune 1", "entry")
            if one.list_id == gym
        ]

    assert in_gym() == [("failed", True)]
    await rig.choose("Mix")
    assert await rig.post("/failures/retry", {"track_ids": []}) == {"songs": 1, "left_out": 0}
    assert in_gym() == [("failed", True)]
    await rig.choose("Mix", "Gym")
    await rig.post("/failures/retry", {"track_ids": []})
    await to_the_end(rig)
    assert on_youtube(rig) == [("Mix", videos(tunes(6))), ("Gym", videos(tunes(6)))]


async def test_a_retry_while_a_song_goes_to_the_old_playlist(rig: AppRig) -> None:
    """YouTube had lost sight of the playlist. The song that still landed there counts for that
    one, and not for the new one."""
    titles = tunes(8)
    rig.playlist("Mix", titles)
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    (old,) = rig.youtube.playlists.values()
    rig.youtube.playlists.clear()
    await rig.post("/migration/start")
    await rig.until_state("finished")
    rig.youtube.playlists[old.id] = old
    rig.video("Another", "other-video")
    rig.at_next(ITEMS, lambda: rig.post("/failures/retry", {"track_ids": []}), "POST")
    await rig.post(f"/review/{rig.track_id('Tune 6')}", {"link": "https://youtu.be/other-video"})
    await until(lambda: rig.migration().state != "finished")
    await rig.until_state("finished")
    before, after = on_youtube(rig)
    assert sorted(before[1]) == sorted([*videos(titles[:5]), "other-video"])
    assert after == ("Mix", [*videos(titles[:5]), "other-video", *videos(titles[6:])])
    assert (await rig.get("/migration"))["report"]["missing"] == 0
    assert await rig.get("/failures") == []


async def test_a_retry_while_the_old_playlist_is_read(rig: AppRig) -> None:
    """The same with an existing playlist: nothing more is sent to it after the retry."""
    titles = tunes(8)
    rig.playlist("Mix", titles)
    old = rig.youtube.add_playlist("Mix")
    await rig.ready_to_choose()
    await rig.choose("Mix", Mix="append")
    await run_the_test(rig)
    await rig.post("/migration/test/answer", {"appeared": True})
    rig.youtube.playlists.clear()
    await rig.post("/migration/start")
    await rig.until_state("finished")
    rig.youtube.playlists[old.id] = old
    rig.video("Another", "other-video")
    rig.at_next(ITEMS, lambda: rig.post("/failures/retry", {"track_ids": []}), "GET")
    await rig.post(f"/review/{rig.track_id('Tune 6')}", {"link": "https://youtu.be/other-video"})
    await until(lambda: rig.migration().state != "finished")
    await rig.until_state("finished")
    assert on_youtube(rig) == [
        ("Mix", videos(titles[:5])),
        ("Mix", [*videos(titles[:5]), "other-video", *videos(titles[6:])]),
    ]
    assert await rig.get("/failures") == []


async def test_a_retry_while_the_lost_playlist_is_still_being_used(rig: AppRig) -> None:
    """The answer about the old playlist comes after the retry. It says nothing about the new."""
    titles = tunes(12)
    rig.playlist("Mix", titles)
    await rig.tested()
    await rig.post("/migration/test/answer", {"appeared": True})
    rig.youtube.playlists.clear()
    await rig.post("/migration/start")
    await rig.until_state("finished")
    track = rig.track_id("Tune 1")
    rig.video("Another", "other-video")
    rig.at_next(ITEMS, lambda: rig.post("/failures/retry", {"track_ids": []}), "GET")
    await rig.post(f"/review/{track}", {"link": "https://youtu.be/other-video"})
    await until(lambda: rig.migration().state != "finished")
    await rig.until_state("finished")
    assert on_youtube(rig) == [("Mix", ["other-video", *videos(titles[1:])])]
    assert await rig.get("/failures") == []
