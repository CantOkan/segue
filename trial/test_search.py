"""Offline tests for search.py: a fake Spotify and YouTube behind httpx.MockTransport."""

import csv
import json
import time
from datetime import datetime

import httpx
import pytest

import common
import search

HEADER_BOM = b"\xef\xbb\xbf"


class Fake:
    def __init__(self, songs=5):
        self.songs = songs
        self.requests = []  # (method, route, params)
        self.duration = "PT3M20S"
        self.missing = set()  # video ids videos.list does not return
        self.descriptions = {}  # video id -> description videos.list returns
        self.search_status = None

    def handle(self, req):
        q = dict(req.url.params)
        if req.url.host == "api.spotify.com":
            self.requests.append((req.method, "spotify", q))
            start = int(q["offset"])
            items = [{"track": self.track(n)} for n in range(start + 1, min(start + 50, self.songs) + 1)]
            items.insert(0, {"track": None})
            items.insert(1, {"track": {"id": None, "is_local": True, "name": "x", "artists": [], "duration_ms": 1}})
            return httpx.Response(200, json={"items": items})
        route = req.url.path.removeprefix("/youtube/v3/")
        self.requests.append((req.method, route, q))
        if route == "search":
            if self.search_status:
                return httpx.Response(self.search_status, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
            n = q["q"].split()[0].removeprefix("Song")
            return httpx.Response(200, json=self.search_response(n))
        if route == "videos":
            ids = q["id"].split(",")
            assert len(ids) <= 50
            assert "snippet" in q["part"]
            items = [{"id": i, "contentDetails": {"duration": self.duration},
                      "snippet": {"description": self.descriptions.get(i, "")}} for i in ids if i not in self.missing]
            return httpx.Response(200, json={"items": items})
        raise AssertionError(f"unexpected call {route}")

    @staticmethod
    def track(n):
        return {"id": f"s{n}", "name": f"Song{n}", "artists": [{"name": f"Artist{n}"}], "duration_ms": 200_000}

    @staticmethod
    def search_response(n):
        return {"items": [
            {"id": {"videoId": f"good{n}"}, "snippet": {"title": f"Song{n}", "channelTitle": f"Artist{n} - Topic"}},
            {"id": {"videoId": f"other{n}"}, "snippet": {"title": f"Something Else {n}", "channelTitle": "Random"}},
            {"id": {"kind": "youtube#channel"}, "snippet": {"title": "a channel", "channelTitle": "x"}},
        ]}

    def methods(self):
        return {m for m, _, _ in self.requests}

    def count(self, route):
        return sum(1 for _, r, _ in self.requests if r == route)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake()
    monkeypatch.setattr(common, "OUT", tmp_path / "out")
    monkeypatch.setattr(common, "ENV_FILE", tmp_path / "none.env")
    monkeypatch.setattr(common, "transport", httpx.MockTransport(f.handle))
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "client-id")
    for service in ("google", "spotify"):
        common.write_json(common.token_path(service), {"access_token": "tok", "refresh_token": "r", "expires_at": time.time() + 3600})
    return f


def rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_full_run_accepts_and_writes_files(fake, capsys):
    search.main([])
    out = capsys.readouterr().out
    assert "accepted 5, review 0, searches used 5" in out
    assert "Topic channel 5" in out
    assert "Song" not in out and "Artist" not in out  # no titles are printed
    review = rows(common.OUT / "review.csv")
    assert [r["number"] for r in review] == ["1", "2", "3", "4", "5"]
    assert review[0]["link"].startswith("https://music.youtube.com/watch?v=good")
    assert review[0][search.WRONG] == ""
    assert (common.OUT / "review.csv").read_bytes().startswith(HEADER_BOM)
    assert json.loads((common.OUT / "likes.json").read_text())[0]["id"] == "s1"  # local file and null track skipped


def test_saved_searches_are_never_repeated(fake):
    common.write_json(common.OUT / "search" / "s1.json", fake.search_response("1"))  # e.g. saved by the write trial
    search.main([])
    assert fake.count("search") == 4
    fake.requests.clear()
    search.main([])
    assert fake.count("search") == 0 and fake.count("videos") == 0 and fake.count("spotify") == 0


def test_stop_at_allowance_and_continue(fake, monkeypatch, capsys):
    today = datetime.now(search.PACIFIC).date().isoformat()
    common.write_json(common.OUT / "usage.json", {"date": today, "units": 0, "searches": common.DAILY_SEARCHES - 3})
    search.main([])
    out = capsys.readouterr().out
    assert fake.count("search") == 3
    assert "accepted 3, review 0, searches used 3" in out
    assert "2 searches still to do" in out and "resets at" in out
    assert len(list((common.OUT / "search").glob("*.json"))) == 3
    # next day: the rest is searched, the first three are not repeated
    common.write_json(common.OUT / "usage.json", {"date": "2000-01-01", "units": 0, "searches": 100})
    fake.requests.clear()
    search.main([])
    assert fake.count("search") == 2
    assert len(rows(common.OUT / "review.csv")) == 5


def test_google_quota_error_stops_cleanly(fake, capsys):
    fake.search_status = 403
    search.main([])
    out = capsys.readouterr().out
    assert "5 searches still to do" in out
    assert not list((common.OUT / "search").glob("*.json"))


def test_offline_makes_no_request_and_names_what_is_missing(fake, capsys):
    search.main([])
    (common.OUT / "search" / "s5.json").unlink()
    videos = json.loads((common.OUT / "videos.json").read_text())
    del videos["good1"]
    common.write_json(common.OUT / "videos.json", videos)
    fake.requests.clear()
    capsys.readouterr()
    search.main(["--offline"])
    out = capsys.readouterr().out
    assert fake.requests == []
    assert "1 songs have no saved search" in out
    assert "1 videos have no saved duration" in out
    assert "accepted 3, review 0" in out  # song 1 has a missing duration and song 5 was not searched: neither is scored


# ---- credits of Topic videos ---------------------------------------------------

PROVIDED = "Provided to YouTube by Some Label\n\nSong{n} \u00b7 Artist{n}\n\nAlbum\n"


def put_old_videos(ids):
    """A videos.json saved before credits existed: durations only."""
    common.write_json(common.OUT / "videos.json", {i: 200 for i in ids})


def all_ids(n=5):
    return [f"{kind}{k}" for k in range(1, n + 1) for kind in ("good", "other")]


def test_credits_are_saved_next_to_the_durations_and_reused(fake):
    fake.descriptions = {"good1": PROVIDED.format(n=1), "other1": "Song1 \u00b7 Someone\n"}
    search.main([])
    credits = json.loads((common.OUT / "credits.json").read_text())
    assert credits["good1"] == ["Artist1"]
    assert credits["other1"] == []  # not a YouTube description: nothing is trusted
    assert set(credits) == set(all_ids())
    fake.requests.clear()
    search.main([])
    assert fake.requests == []


def test_credits_decide_the_artist_of_a_topic_video(fake):
    fake.descriptions = {"wrong1": "Provided to YouTube by Label\n\nSong1 \u00b7 Zed Band\n"}
    common.write_json(common.OUT / "search" / "s1.json", {"items": [
        {"id": {"videoId": "wrong1"}, "snippet": {"title": "Artist1 - Song1", "channelTitle": "Zed Band - Topic"}}]})
    search.main([])
    (row,) = [r for r in rows(common.OUT / "not_accepted.csv") if r["number"] == "1"]
    assert row["reason"] == "score below 0.80"
    fake.descriptions = {}
    common.write_json(common.OUT / "credits.json", {"wrong1": []})  # without credits the title counts
    search.main(["--offline"])
    assert [r["link"] for r in rows(common.OUT / "review.csv") if r["number"] == "1"] == [
        "https://music.youtube.com/watch?v=wrong1"]


def test_missing_credits_are_fetched_for_topic_videos_only(fake):
    for n in range(1, 6):
        common.write_json(common.OUT / "search" / f"s{n}.json", Fake.search_response(str(n)))
    common.write_json(common.OUT / "likes.json", [Fake.track(n) | {"title": f"Song{n}", "artists": [f"Artist{n}"],
                                                                   "duration_s": 200} for n in range(1, 6)])
    put_old_videos(all_ids())
    fake.descriptions = {f"good{n}": PROVIDED.format(n=n) for n in range(1, 6)}
    search.main([])
    asked = [i for _, r, q in fake.requests if r == "videos" for i in q["id"].split(",")]
    assert sorted(asked) == sorted(i for i in all_ids() if i.startswith("good"))
    credits = json.loads((common.OUT / "credits.json").read_text())
    assert credits == {f"good{n}": [f"Artist{n}"] for n in range(1, 6)}
    assert json.loads((common.OUT / "videos.json").read_text()) == {i: 200 for i in all_ids()}
    fake.requests.clear()
    search.main([])
    assert fake.requests == []


def test_offline_makes_no_request_and_counts_topic_videos_without_credits(fake, capsys):
    for n in range(1, 6):
        common.write_json(common.OUT / "search" / f"s{n}.json", Fake.search_response(str(n)))
    common.write_json(common.OUT / "likes.json", [Fake.track(n) | {"title": f"Song{n}", "artists": [f"Artist{n}"],
                                                                   "duration_s": 200} for n in range(1, 6)])
    put_old_videos(all_ids())
    common.write_json(common.OUT / "credits.json", {"good1": ["Artist1"]})
    search.main(["--offline"])
    out = capsys.readouterr().out
    assert fake.requests == []
    assert "4 Topic videos have no saved credits" in out
    assert "accepted 5" in out


def test_other_channel_below_point_nine_reason(fake, capsys):
    fake.duration = "PT3M32S"  # 12 s off: 0.85 with the artist in the title
    common.write_json(common.OUT / "search" / "s1.json", {"items": [
        {"id": {"videoId": "up1"}, "snippet": {"title": "Artist1 - Song1", "channelTitle": "Random Uploader"}}]})
    search.main([])
    (row,) = [r for r in rows(common.OUT / "not_accepted.csv") if r["number"] == "1"]
    assert row["reason"] == "other channel below 0.90"
    assert 0.80 <= float(row["score"]) < 0.90
    assert "other channel below 0.90 1" in capsys.readouterr().out


def test_html_entities_are_decoded(fake):
    common.write_json(common.OUT / "search" / "s1.json", {"items": [
        {"id": {"videoId": "v1"}, "snippet": {"title": "Don&#39;t Stop &amp; Go", "channelTitle": "A &amp; B"}}]})
    assert search.search_results("s1") == [("v1", "Don't Stop & Go", "A & B")]


@pytest.mark.parametrize("text,seconds", [
    ("PT3M20S", 200), ("PT1H2M3S", 3723), ("PT45S", 45), ("P1DT2H", 93600), ("P0D", 0), ("PT1H", 3600), ("nonsense", 0),
])
def test_durations(text, seconds):
    assert search.parse_duration(text) == seconds


def test_durations_come_in_full_batches_and_missing_video_is_left_out(fake):
    ids = [f"id{n:03d}" for n in range(120)]
    fake.missing = {"id007"}
    videos = search.fetch_durations(ids)
    assert fake.count("videos") == 3
    assert videos["id007"] is None and videos["id000"] == 200
    fake.requests.clear()
    search.fetch_durations(ids)
    assert fake.requests == []  # including the missing one: not asked again


def test_live_stream_duration_is_saved_as_zero(fake):
    fake.duration = "P0D"
    search.main([])
    assert set(json.loads((common.OUT / "videos.json").read_text()).values()) == {0}


def test_no_results_reason(fake):
    common.write_json(common.OUT / "search" / "s1.json", {"items": []})
    search.main([])
    (row,) = [r for r in rows(common.OUT / "not_accepted.csv") if r["number"] == "1"]
    assert row["reason"] == "no results" and row["link"] == ""


def test_version_words_reason(fake):
    common.write_json(common.OUT / "search" / "s1.json", {"items": [
        {"id": {"videoId": "live1"}, "snippet": {"title": "Song1 (Live)", "channelTitle": "Artist1 - Topic"}}]})
    search.main([])
    (row,) = [r for r in rows(common.OUT / "not_accepted.csv") if r["number"] == "1"]
    assert row["reason"] == "version words differ"


def test_marks_are_kept_when_the_chosen_video_is_unchanged(fake):
    search.main([])
    review = rows(common.OUT / "review.csv")
    with open(common.OUT / "review.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(search.REVIEW_HEADER)
        for r in review:
            mark = "x" if r["number"] in ("2", "3") else ""
            link = "https://music.youtube.com/watch?v=changed" if r["number"] == "3" else r["link"]
            w.writerow([r["number"], r["song"], r["artist"], r["chosen title"], r["channel"], link, r["score"], mark])
    search.main(["--offline"])
    marks = {r["number"]: r[search.WRONG] for r in rows(common.OUT / "review.csv")}
    assert marks == {"1": "", "2": "x", "3": "", "4": "", "5": ""}  # song 3's video changed, so its mark is dropped


def test_review_is_sorted_lowest_score_first(fake):
    common.write_json(common.OUT / "search" / "s3.json", {"items": [
        {"id": {"videoId": "meh"}, "snippet": {"title": "Song3 official audio", "channelTitle": "Random"}}]})
    search.main([])
    scores = [float(r["score"]) for r in rows(common.OUT / "review.csv")]
    assert scores == sorted(scores)


def test_formula_cells_are_marked_as_text():
    assert search.safe("=SUM(1)") == "'=SUM(1)"
    assert search.safe("-bad") == "'-bad" and search.safe("+1") == "'+1" and search.safe("@x") == "'@x"
    assert search.safe("Ağlama") == "Ağlama"


def test_turkish_text_survives_the_csv(fake):
    likes = [{"id": "t1", "title": "Ağlama Yar", "artists": ["Şebnem Ferah"], "duration_s": 200}]
    common.write_json(common.OUT / "likes.json", likes)
    common.write_json(common.OUT / "search" / "t1.json", {"items": [
        {"id": {"videoId": "tv"}, "snippet": {"title": "Ağlama Yar", "channelTitle": "Şebnem Ferah - Topic"}}]})
    search.main([])
    (row,) = rows(common.OUT / "review.csv")
    assert row["song"] == "Ağlama Yar" and row["artist"] == "Şebnem Ferah"


def test_result_counts_marks(fake, capsys):
    common.write_json(common.OUT / "likes.json", [{}] * 100)
    review = [[n, "s", "a", "t", "c", f"l{n}", 0.9, "x" if n == 1 else ""] for n in range(1, 91)]
    search.write_csv(common.OUT / "review.csv", search.REVIEW_HEADER, review)
    search.write_csv(common.OUT / "not_accepted.csv", search.NOT_ACCEPTED_HEADER, [[n, "s", "a", "", "", "", "", "no results"] for n in range(10)])
    search.main(["--result"])
    assert capsys.readouterr().out.splitlines() == [
        "accepted 90, wrong 1, not accepted 10",
        "test passed (needs at least 80 accepted and at most 1 wrong)",
    ]
    review[1][7] = "X"
    search.write_csv(common.OUT / "review.csv", search.REVIEW_HEADER, review)
    search.main(["--result"])
    lines = capsys.readouterr().out.splitlines()
    assert "wrong 2" in lines[0] and lines[1].startswith("test not passed")


def test_only_get_requests_are_ever_sent(fake):
    search.main([])
    search.main([])
    assert fake.methods() == {"GET"}
    source = open(search.__file__).read()
    for word in ("POST", "PUT", "DELETE", "PATCH", "videos/rate", "playlistItems"):
        assert word not in source


# ---- fix round 1 -----------------------------------------------------------

def put_review(review, not_accepted=()):
    search.write_csv(common.OUT / "review.csv", search.REVIEW_HEADER, review)
    search.write_csv(common.OUT / "not_accepted.csv", search.NOT_ACCEPTED_HEADER, list(not_accepted))


def review_rows(n, marks=None):
    marks = marks or {}
    return [[i, "s", "a", "t", "c", f"l{i}", 0.9, marks.get(i, "")] for i in range(1, n + 1)]


def test_result_counts_any_nonblank_mark_as_wrong(fake, capsys):
    common.write_json(common.OUT / "likes.json", [{}] * 90)
    put_review(review_rows(90, {1: "wrong", 2: "\u2717"}))
    search.main(["--result"])
    lines = capsys.readouterr().out.splitlines()
    assert "wrong 2" in lines[0] and lines[1].startswith("test not passed")


def test_result_with_missing_songs_is_not_a_verdict(fake, capsys):
    common.write_json(common.OUT / "likes.json", [{}] * 100)
    put_review(review_rows(85, {1: "x"}))
    search.main(["--result"])
    out = capsys.readouterr().out
    assert "15 songs are not scored yet" in out
    assert "passed" not in out


def test_result_without_any_mark_warns(fake, capsys):
    common.write_json(common.OUT / "likes.json", [{}] * 90)
    put_review(review_rows(90))
    search.main(["--result"])
    out = capsys.readouterr().out
    assert "only holds if every link has been opened" in out


def test_song_with_missing_durations_is_not_scored_but_gone_videos_are_left_out(fake):
    # song 1: one video has no saved duration yet -> not scored at all
    # song 2: all videos known to be gone -> no results
    common.write_json(common.OUT / "likes.json", [Fake.track(1) | {"title": "Song1", "artists": ["Artist1"], "duration_s": 200},
                                                  Fake.track(2) | {"title": "Song2", "artists": ["Artist2"], "duration_s": 200}])
    common.write_json(common.OUT / "search" / "s1.json", Fake.search_response("1"))
    common.write_json(common.OUT / "search" / "s2.json", Fake.search_response("2"))
    common.write_json(common.OUT / "videos.json", {"other1": None, "good2": None, "other2": None})
    search.main(["--offline"])
    assert rows(common.OUT / "review.csv") == []
    (row,) = rows(common.OUT / "not_accepted.csv")
    assert row["number"] == "2" and row["reason"] == "no results"


def test_quota_error_while_fetching_durations_still_writes_outputs(fake, capsys, monkeypatch):
    original = fake.handle

    def handle(req):
        if req.url.path.endswith("/videos"):
            return httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
        return original(req)

    monkeypatch.setattr(common, "transport", httpx.MockTransport(handle))
    search.main([])
    out = capsys.readouterr().out
    assert "resets at" in out and "scored 0 of 5 songs" in out
    assert (common.OUT / "review.csv").exists() and (common.OUT / "not_accepted.csv").exists()


def test_marked_row_of_an_unscored_song_is_kept(fake):
    search.main([])
    review = rows(common.OUT / "review.csv")
    put_review([[r["number"], r["song"], r["artist"], r["chosen title"], r["channel"], r["link"], r["score"],
                 "x" if r["number"] == "5" else ""] for r in review])
    (common.OUT / "search" / "s5.json").unlink()
    search.main(["--offline"])
    kept = [r for r in rows(common.OUT / "review.csv") if r["number"] == "5"]
    assert len(kept) == 1 and kept[0][search.WRONG] == "x" and kept[0]["link"].endswith("good5")


# ---- --older: likes 101 to 200, artist-first ---------------------------------

PHRASE = '"Provided to YouTube by"'
OLDER_OUT = lambda: common.OUT / "older"  # noqa: E731


class OlderFake(Fake):
    """Spotify answers by offset (100 and 150). The artist-first search of the songs in
    `plain_only` finds nothing useful; their plain search finds the song."""

    def __init__(self, songs=5):
        super().__init__(songs)
        self.plain_only = set()
        self.base = 100  # the first offset the sample asks for
        self.refusals = []  # (status, reason) answers given to the next searches, in order
        self.queries = []

    def handle(self, req):
        q = dict(req.url.params)
        if req.url.host == "api.spotify.com":
            self.requests.append((req.method, "spotify", q))
            start = int(q["offset"]) - self.base
            items = [{"track": self.track(n)} for n in range(start + 1, min(start + 50, self.songs) + 1)]
            return httpx.Response(200, json={"items": items})
        route = req.url.path.removeprefix("/youtube/v3/")
        if route == "search":
            self.requests.append((req.method, route, q))
            self.queries.append(q["q"])
            if self.refusals:
                status, reason = self.refusals.pop(0)
                return httpx.Response(status, json={"error": {"errors": [{"reason": reason}]}})
            n = q["q"].split()[0].removeprefix("Song")
            response = self.search_response(n)
            if PHRASE in q["q"] and n in self.plain_only:
                response["items"] = response["items"][1:]
            return httpx.Response(200, json=response)
        return super().handle(req)


@pytest.fixture
def older(tmp_path, monkeypatch):
    f = OlderFake()
    monkeypatch.setattr(common, "OUT", tmp_path / "out")
    monkeypatch.setattr(common, "ENV_FILE", tmp_path / "none.env")
    monkeypatch.setattr(common, "transport", httpx.MockTransport(f.handle))
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "client-id")
    for service in ("google", "spotify"):
        common.write_json(common.token_path(service), {"access_token": "tok", "refresh_token": "r", "expires_at": time.time() + 3600})
    f.sleeps = []
    monkeypatch.setattr(search, "sleep", f.sleeps.append)
    return f


def set_used(n):
    today = datetime.now(search.PACIFIC).date().isoformat()
    common.write_json(common.OUT / "usage.json", {"date": today, "units": 0, "searches": n})


def used_now():
    return common.read_json(common.OUT / "usage.json")["searches"]


def test_older_reads_likes_101_to_200(older, capsys):
    older.songs = 60
    with pytest.raises(SystemExit):
        search.main(["--older", "--offline"])  # no saved likes yet: nothing is requested
    assert older.requests == []
    set_used(0)
    older.songs = 60
    search.main(["--older"])
    assert [q["offset"] for _, r, q in older.requests if r == "spotify"] == ["100", "150"]
    assert len(common.read_json(OLDER_OUT() / "likes.json")) == 60


def test_artist_search_accepted_means_no_second_search(older, capsys):
    search.main(["--older"])
    out = capsys.readouterr().out
    assert older.count("search") == 5
    assert all(q.endswith(PHRASE) for q in older.queries)
    assert sorted(p.name for p in (OLDER_OUT() / "search").glob("*.json")) == [f"s{n}.artist.json" for n in range(1, 6)]
    assert "accepted 5, review 0, searches used 5" in out
    assert "accepted from search 1: 5, needed search 2: 0" in out
    assert "average searches per scored song: 1.00" in out
    assert "Song" not in out and "Artist" not in out


def test_artist_search_not_accepted_leads_to_plain_search_and_joint_decision(older, capsys):
    older.plain_only = {"2", "4"}
    search.main(["--older"])
    out = capsys.readouterr().out
    assert older.count("search") == 7
    plain = [q for q in older.queries if not q.endswith(PHRASE)]
    assert sorted(plain) == ["Song2 Artist2", "Song4 Artist4"]
    assert (OLDER_OUT() / "search" / "s2.plain.json").exists() and not (OLDER_OUT() / "search" / "s1.plain.json").exists()
    assert "accepted 5, review 0, searches used 7" in out
    assert "accepted from search 1: 3, needed search 2: 2" in out
    assert "average searches per scored song: 1.40" in out
    assert len(rows(OLDER_OUT() / "review.csv")) == 5


def test_decision_uses_both_searches_each_video_once(older):
    older.plain_only = {"1"}
    common.write_json(common.OUT / "older" / "likes.json", [Fake.track(1) | {"title": "Song1", "artists": ["Artist1"], "duration_s": 200}])
    search.main(["--older"])
    # the video of the plain search is judged together with the artist search's
    assert [r["link"] for r in rows(OLDER_OUT() / "review.csv")] == ["https://music.youtube.com/watch?v=good1"]
    asked = [i for _, r, q in older.requests if r == "videos" for i in q["id"].split(",")]
    assert sorted(asked) == ["good1", "other1"] and len(asked) == len(set(asked))


def test_older_stop_between_search_1_and_search_2_continues_without_repeating(older, capsys):
    older.plain_only = {"1"}
    set_used(common.DAILY_SEARCHES - 1)
    search.main(["--older"])
    out = capsys.readouterr().out
    assert older.count("search") == 1
    assert (OLDER_OUT() / "search" / "s1.artist.json").exists()
    assert "accepted 0, review 0, searches used 1" in out  # song 1 is not scored yet
    assert "scored 0 of 5 songs" in out and "5 songs still to do" in out and "resets at" in out
    assert rows(OLDER_OUT() / "review.csv") == [] and rows(OLDER_OUT() / "not_accepted.csv") == []
    common.write_json(common.OUT / "usage.json", {"date": "2000-01-01", "units": 0, "searches": 100})
    older.requests.clear()
    older.queries.clear()
    search.main(["--older"])
    assert older.queries == ["Song1 Artist1", *[f"Song{n} Artist{n} {PHRASE}" for n in range(2, 6)]]
    assert len(rows(OLDER_OUT() / "review.csv")) == 5
    older.requests.clear()
    search.main(["--older"])
    assert older.count("search") == 0 and older.count("videos") == 0 and older.count("spotify") == 0


def test_older_never_touches_the_first_samples_files(older):
    first = {"likes.json": [1], "videos.json": {"v": 1}, "search/s1.json": {"items": []}}
    for name, data in first.items():
        common.write_json(common.OUT / name, data)
    search.write_csv(common.OUT / "review.csv", search.REVIEW_HEADER, [[1, "a", "b", "c", "d", "e", 1, ""]])
    search.write_csv(common.OUT / "not_accepted.csv", search.NOT_ACCEPTED_HEADER, [])
    before = {p: p.read_bytes() for p in common.OUT.rglob("*") if p.is_file()}
    search.main(["--older"])
    for p, content in before.items():
        assert p.read_bytes() == content, p
    names = {p.relative_to(OLDER_OUT()).as_posix() for p in OLDER_OUT().rglob("*") if p.is_file()}
    assert {"likes.json", "videos.json", "review.csv", "not_accepted.csv"} <= names
    assert used_now() == 5  # the allowance file is shared
    assert not (common.OUT / "older" / "usage.json").exists()


def test_older_with_a_later_start_reads_those_likes_into_its_own_folder(older):
    older.base = 200
    older.songs = 60  # base + 60 likes: a full first page and ten more
    search.main(["--older", "201"])
    assert [q["offset"] for _, r, q in older.requests if r == "spotify"] == ["200", "250"]
    out = common.OUT / "older-201"
    assert len(common.read_json(out / "likes.json")) == 60
    assert len(rows(out / "review.csv")) == 60
    assert (out / "credits.json").exists()
    assert not (common.OUT / "older").exists()
    older.requests.clear()
    search.main(["--older", "201", "--offline"])
    assert older.requests == []


def test_older_alone_still_means_likes_101_to_200(older):
    older.songs = 60
    search.main(["--older"])
    assert [q["offset"] for _, r, q in older.requests if r == "spotify"] == ["100", "150"]
    assert (common.OUT / "older" / "likes.json").exists()
    assert not (common.OUT / "older-101").exists()


@pytest.mark.parametrize("start", ["0", "100", "102", "150", "250", "-101"])
def test_older_refuses_any_start_that_is_not_101_201_301(older, capsys, start):
    with pytest.raises(SystemExit):
        search.main(["--older", start])
    assert "101, 201, 301" in capsys.readouterr().err
    assert older.requests == []


def test_older_offline_makes_no_request(older, capsys):
    search.main(["--older"])
    (OLDER_OUT() / "search" / "s5.artist.json").unlink()
    older.requests.clear()
    capsys.readouterr()
    search.main(["--older", "--offline"])
    out = capsys.readouterr().out
    assert older.requests == []
    assert "accepted 4, review 0" in out and "scored 4 of 5 songs" in out


def test_a_429_is_retried_with_growing_waits(older):
    older.refusals = [(429, "rateLimitExceeded")] * 3
    search.main(["--older"])
    assert older.sleeps[:3] == [5, 10, 20]
    assert older.count("search") == 5 + 3
    assert used_now() == 8  # every attempt counts
    assert len(rows(OLDER_OUT() / "review.csv")) == 5
    assert older.sleeps.count(1) == 4  # one second between searches, none before the first


def test_a_403_rate_limit_is_also_retried(older):
    older.refusals = [(403, "userRateLimitExceeded"), (403, "rateLimitExceeded")]
    search.main(["--older"])
    assert older.sleeps[:2] == [5, 10]
    assert len(rows(OLDER_OUT() / "review.csv")) == 5


def test_after_the_fourth_retry_it_stops_cleanly(older, capsys):
    older.refusals = [(429, "rateLimitExceeded")] * 5
    search.main(["--older"])
    out = capsys.readouterr().out
    assert [s for s in older.sleeps if s != 1] == [5, 10, 20, 40]
    assert older.count("search") == 5 and used_now() == 5
    assert "YouTube is refusing searches for now" in out and "later" in out
    assert "searches used 5" in out  # failed attempts are counted
    assert "resets at" not in out
    assert "scored 0 of 5 songs" in out
    assert not list((OLDER_OUT() / "search").glob("*.json"))
    older.requests.clear()
    search.main(["--older"])  # a later run continues
    assert len(rows(OLDER_OUT() / "review.csv")) == 5


def test_local_limit_holds_during_retries(older, capsys):
    set_used(common.DAILY_SEARCHES - 2)
    older.refusals = [(429, "rateLimitExceeded")] * 5
    search.main(["--older"])
    out = capsys.readouterr().out
    assert older.count("search") == 2 and used_now() == common.DAILY_SEARCHES
    assert "resets at" in out
    older.refusals = [(429, "rateLimitExceeded")] * 5
    search.main(["--older"])  # still no allowance: no request, no overshoot
    assert older.count("search") == 2 and used_now() == common.DAILY_SEARCHES


@pytest.mark.parametrize("reason", ["quotaExceeded", "dailyLimitExceeded"])
def test_quota_errors_stop_at_once_in_older_mode(older, capsys, reason):
    older.refusals = [(403, reason)]
    search.main(["--older"])
    out = capsys.readouterr().out
    assert older.count("search") == 1 and 5 not in older.sleeps
    assert "resets at" in out and "refusing" not in out and "searches used 1" in out


def test_older_sends_only_get_requests(older):
    older.plain_only = {"1"}
    older.refusals = [(429, "rateLimitExceeded")]
    search.main(["--older"])
    search.main(["--older", "--offline"])
    assert older.methods() == {"GET"}


def test_older_result_uses_the_share_of_scored_songs(older, capsys):
    common.write_json(OLDER_OUT() / "likes.json", [{}] * 60)
    path = OLDER_OUT()
    search.write_csv(path / "review.csv", search.REVIEW_HEADER, review_rows(48, {1: "x"}))
    search.write_csv(path / "not_accepted.csv", search.NOT_ACCEPTED_HEADER, [[n, "s", "a", "", "", "", "", "no results"] for n in range(12)])
    search.main(["--older", "--result"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "accepted 48, wrong 1, not accepted 12"
    assert lines[1] == "test passed (needs at least 80% of the scored songs accepted and at most 1 wrong)"
    search.write_csv(path / "review.csv", search.REVIEW_HEADER, review_rows(47, {1: "x"}))
    search.write_csv(path / "not_accepted.csv", search.NOT_ACCEPTED_HEADER, [[n, "s", "a", "", "", "", "", "no results"] for n in range(13)])
    search.main(["--older", "--result"])
    assert "test not passed" in capsys.readouterr().out
    search.write_csv(path / "not_accepted.csv", search.NOT_ACCEPTED_HEADER, [])
    search.main(["--older", "--result"])
    out = capsys.readouterr().out
    assert "13 songs are not scored yet" in out and "passed" not in out
