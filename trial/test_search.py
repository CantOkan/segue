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
            items = [{"id": i, "contentDetails": {"duration": self.duration}} for i in ids if i not in self.missing]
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
