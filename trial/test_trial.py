"""Offline tests: a fake Spotify and YouTube behind httpx.MockTransport. No network, no accounts."""

import json
import os
import stat
import time
from collections import Counter

import httpx
import pytest

import common
import signin
import writes

SECRETS = ["good-access", "refresh-secret", "client-secret", "client-id"]


class Fake:
    def __init__(self):
        self.ratings = {}
        self.playlists = {}  # id -> {"title", "privacy", "items": [{"id", "video"}]}
        self.calls = Counter()
        self.rate_log = []
        self.writes = []
        self.interrupt = None  # (method, route, nth): apply the change, then raise KeyboardInterrupt
        self.fail = {}  # (method, route) -> status
        self.seq = 0
        self.channel_id = "UC1"
        self.lag = 0  # list calls that still hide the newest playlist / item
        self.newest = None

    def next_id(self, prefix):
        self.seq += 1
        return f"{prefix}{self.seq}"

    def handle(self, req):
        if req.url.host == "api.spotify.com":
            tracks = [{"track": {"id": f"s{n}", "name": f"Song{n}", "artists": [{"name": f"Artist{n}"}]}} for n in range(1, 6)]
            return httpx.Response(200, json={"items": tracks})
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "new-access", "expires_in": 3600})
        assert req.headers["Authorization"] == "Bearer good-access"
        route = req.url.path.removeprefix("/youtube/v3/")
        key = (req.method, route)
        self.calls[key] += 1
        if key in self.fail:
            return httpx.Response(self.fail[key], json={"error": {"message": "nope", "errors": [{"reason": "quotaExceeded"}]}})
        resp = self.route(req, key)
        if req.method != "GET":
            self.writes.append(key)
        if self.interrupt == (*key, self.calls[key]):
            raise KeyboardInterrupt
        return resp

    def route(self, req, key):
        q = dict(req.url.params)
        body = json.loads(req.content) if req.content else None
        match key:
            case ("GET", "channels"):
                return httpx.Response(200, json={"items": [{"id": self.channel_id, "snippet": {"title": "Chan"}}]})
            case ("GET", "search"):
                n = q["q"].split()[0].removeprefix("Song")
                chans = [f"Artist{n} - Topic", "Random Channel", "Another Channel"]
                items = [{"id": {"videoId": f"v{n}{c}"}, "snippet": {"channelTitle": ch, "title": f"T{n}{c}"}} for c, ch in zip("abc", chans)]
                return httpx.Response(200, json={"items": items})
            case ("GET", "videos/getRating"):
                ids = q["id"].split(",")
                return httpx.Response(200, json={"items": [{"videoId": i, "rating": self.ratings.get(i, "none")} for i in ids]})
            case ("POST", "videos/rate"):
                self.ratings[q["id"]] = q["rating"]
                self.rate_log.append((q["id"], q["rating"]))
                return httpx.Response(204)
            case ("GET", "playlists"):
                hide = None
                if q.get("mine") and self.lag:
                    self.lag -= 1
                    hide = self.newest
                items = [{"id": i, "snippet": {"title": p["title"]}, "status": {"privacyStatus": p["privacy"]}}
                         for i, p in self.playlists.items() if (q.get("mine") or q.get("id") == i) and i != hide]
                page = int(q.get("pageToken") or 0)
                body = {"items": items[page * 50:(page + 1) * 50]}
                if len(items) > (page + 1) * 50:
                    body["nextPageToken"] = str(page + 1)
                return httpx.Response(200, json=body)
            case ("POST", "playlists"):
                pid = self.next_id("pl")
                self.newest = pid
                self.playlists[pid] = {"title": body["snippet"]["title"], "privacy": body["status"]["privacyStatus"], "items": []}
                return httpx.Response(200, json={"id": pid})
            case ("DELETE", "playlists"):
                del self.playlists[q["id"]]
                return httpx.Response(204)
            case ("GET", "playlistItems"):
                hide = None
                if self.lag:
                    self.lag -= 1
                    hide = self.newest
                items = [{"id": x["id"], "snippet": {"resourceId": {"videoId": x["video"]}}}
                         for x in self.playlists[q["playlistId"]]["items"] if x["id"] != hide]
                return httpx.Response(200, json={"items": items})
            case ("POST", "playlistItems"):
                sn = body["snippet"]
                lst = self.playlists[sn["playlistId"]]["items"]
                entry = {"id": self.next_id("pi"), "video": sn["resourceId"]["videoId"]}
                pos = sn.get("position", len(lst))
                lst.insert(pos, entry)
                self.newest = entry["id"]
                return httpx.Response(200, json={"id": entry["id"], "snippet": {"position": pos}})
        raise AssertionError(f"unexpected call {key}")

    def order(self):
        (pl,) = [p for p in self.playlists.values() if p["title"] == writes.TITLE]
        return [x["video"] for x in pl["items"]]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake()
    monkeypatch.setattr(common, "OUT", tmp_path / "out")
    monkeypatch.setattr(common, "ENV_FILE", tmp_path / "none.env")
    monkeypatch.setattr(common, "transport", httpx.MockTransport(f.handle))
    f.sleeps = []
    monkeypatch.setattr(writes, "sleep", f.sleeps.append)
    for name, val in [("GOOGLE_CLIENT_ID", "client-id"), ("GOOGLE_CLIENT_SECRET", "client-secret"), ("SPOTIFY_CLIENT_ID", "client-id")]:
        monkeypatch.setenv(name, val)
    for service in ("google", "spotify"):
        common.write_json(common.token_path(service), {"access_token": "good-access", "refresh_token": "refresh-secret", "expires_at": time.time() + 3600})
    return f


def run(*args):
    writes.main(list(args))


def test_full_run_makes_expected_order(fake):
    run("--yes")
    assert fake.order() == ["v1a", "v1c", "v1b", "v1a"]
    assert fake.ratings == {"v1a": "like", "v1b": "like"}
    assert (common.OUT / "search" / "s1.json").exists()


def test_dry_run_writes_nothing(fake):
    run("--dry-run")
    assert fake.writes == []
    assert not (common.OUT / "created.json").exists()


@pytest.mark.parametrize("stop", [
    ("POST", "videos/rate", 1), ("POST", "videos/rate", 2),
    ("POST", "playlists", 1),
    ("POST", "playlistItems", 1), ("POST", "playlistItems", 2), ("POST", "playlistItems", 3), ("POST", "playlistItems", 4),
])
def test_rerun_after_interruption_creates_nothing_twice(fake, stop):
    fake.interrupt = stop
    with pytest.raises(KeyboardInterrupt):
        run("--yes")
    fake.interrupt = None
    run("--yes")
    assert len(fake.playlists) == 1
    assert fake.order() == ["v1a", "v1c", "v1b", "v1a"]
    assert sorted(fake.rate_log) == [("v1a", "like"), ("v1b", "like")]
    assert fake.calls[("POST", "playlists")] == 1


def test_already_rated_videos_are_skipped(fake):
    fake.ratings["v1a"] = "like"
    fake.ratings["v1b"] = "dislike"
    run("--yes")
    assert ("v1a", "none") not in fake.rate_log
    assert all(v not in ("v1a", "v1b") for v, _ in fake.rate_log)
    assert fake.ratings["v1a"] == "like" and fake.ratings["v1b"] == "dislike"
    assert fake.order()[0] == "v2a"


def test_rating_changed_by_owner_before_write_is_not_touched(fake):
    fake.interrupt = ("POST", "videos/rate", 1)
    with pytest.raises(KeyboardInterrupt):
        run("--yes")
    fake.ratings["v1a"] = "none"  # the like was undone by hand
    fake.ratings["v1b"] = "dislike"  # the owner rated B in between
    fake.interrupt = None
    with pytest.raises(SystemExit):
        run("--yes")
    assert fake.ratings["v1b"] == "dislike"


def test_undo_touches_only_recorded_items(fake):
    fake.ratings["other"] = "like"
    fake.playlists["keep"] = {"title": "Keep", "privacy": "private", "items": []}
    run("--yes")
    fake.rate_log.clear()
    run("--undo", "--yes")
    assert sorted(fake.rate_log) == [("v1a", "none"), ("v1b", "none")]
    assert fake.ratings["other"] == "like"
    assert list(fake.playlists) == ["keep"]


def test_undo_refuses_to_delete_renamed_playlist(fake):
    run("--yes")
    (pid,) = [i for i, p in fake.playlists.items() if p["title"] == writes.TITLE]
    fake.playlists[pid]["title"] = "My music"
    run("--undo", "--yes")
    assert pid in fake.playlists
    assert fake.ratings["v1a"] == "none"


def test_undo_skips_like_that_is_no_longer_a_like(fake):
    run("--yes")
    fake.ratings["v1b"] = "dislike"
    run("--undo", "--yes")
    assert fake.ratings["v1b"] == "dislike"


def test_existing_unrecorded_playlist_is_not_adopted(fake):
    fake.playlists["old"] = {"title": writes.TITLE, "privacy": "private", "items": []}
    with pytest.raises(SystemExit):
        run("--yes")
    assert fake.calls[("POST", "playlists")] == 0


def test_wrong_state_is_refused():
    with pytest.raises(SystemExit, match="state"):
        signin.check_state({"state": ["evil"], "code": ["c"]}, "expected")
    assert signin.check_state({"state": ["ok"], "code": ["c"]}, "ok") == "c"


def test_error_shows_status_and_reason_but_no_secrets(fake, capsys):
    fake.fail[("GET", "videos/getRating")] = 403
    with pytest.raises(SystemExit) as e:
        run("--yes")
    seen = str(e.value.code) + "".join(capsys.readouterr())
    assert "403" in seen and "quotaExceeded" in seen
    assert not any(s in seen for s in SECRETS)


def test_missing_setting_is_named_not_valued(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(common, "ENV_FILE", tmp_path / "none.env")
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    with pytest.raises(SystemExit, match="GOOGLE_CLIENT_SECRET"):
        common.setting("GOOGLE_CLIENT_SECRET")


def test_env_file_is_read_and_environment_wins(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("# c\nSPOTIFY_CLIENT_ID='from-file'\nGOOGLE_CLIENT_ID=file-google\n")
    monkeypatch.setattr(common, "ENV_FILE", env)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "from-env")
    monkeypatch.delenv("SPOTIFY_CLIENT_ID", raising=False)
    assert common.setting("SPOTIFY_CLIENT_ID") == "from-file"
    assert common.setting("GOOGLE_CLIENT_ID") == "from-env"


def test_expired_token_refreshes_and_keeps_refresh_token_with_mode_0600(fake):
    common.write_json(common.token_path("google"), {"access_token": "old", "refresh_token": "refresh-secret", "expires_at": 0})
    assert common.access_token("google") == "new-access"
    path = common.token_path("google")
    assert json.loads(path.read_text())["refresh_token"] == "refresh-secret"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_usage_is_counted_and_saved(fake):
    run("--dry-run")
    usage = json.loads((common.OUT / "usage.json").read_text())
    assert usage["searches"] == 5
    assert usage["units"] == 2  # channel list + one rating read


def test_more_than_50_playlists_are_all_read(fake):
    for n in range(120):
        fake.playlists[f"x{n}"] = {"title": f"P{n}", "privacy": "private", "items": []}
    fake.playlists["x119"]["title"] = writes.TITLE  # last page
    assert [p["id"] for p in writes.my_playlists() if p["title"] == writes.TITLE] == ["x119"]
    with pytest.raises(SystemExit):  # found on the last page, so it is not created a second time
        run("--yes")
    assert fake.calls[("POST", "playlists")] == 0


def test_rerun_finds_recorded_playlist_among_many(fake):
    for n in range(60):
        fake.playlists[f"x{n}"] = {"title": f"P{n}", "privacy": "private", "items": []}
    fake.interrupt = ("POST", "playlists", 1)
    with pytest.raises(KeyboardInterrupt):
        run("--yes")
    fake.interrupt = None
    run("--yes")
    assert fake.calls[("POST", "playlists")] == 1


def test_idle_connection_does_not_block_the_callback(monkeypatch):
    import socket
    import threading

    monkeypatch.setattr(signin, "CONN_TIMEOUT", 0.3)
    idle = []

    def fake_browser(url):
        s = socket.create_connection(("127.0.0.1", signin.PORT))  # connects, sends nothing
        idle.append(s)

        def callback():
            time.sleep(0.2)
            httpx.get(f"http://127.0.0.1:{signin.PORT}/api/connect/youtube/callback?code=c&state=s", timeout=5)

        threading.Thread(target=callback, daemon=True).start()

    monkeypatch.setattr(signin.webbrowser, "open", fake_browser)
    got = signin.capture(signin.redirect_uri("google"), "http://example.invalid/auth", wait=10)
    idle[0].close()
    assert got == {"code": ["c"], "state": ["s"]}


def test_repeated_video_rejected_only_for_already_there_answers(fake):
    fake.fail[("POST", "playlistItems")] = 409
    # fail only the 4th insert: let the first three through
    real = fake.handle

    def handle(req):
        if req.method == "POST" and req.url.path.endswith("playlistItems") and fake.calls[("POST", "playlistItems")] < 3:
            fake.fail.pop(("POST", "playlistItems"), None)
        else:
            fake.fail.setdefault(("POST", "playlistItems"), 409)
        return real(req)

    fake.handle = handle
    common.transport = httpx.MockTransport(handle)
    run("--yes")
    last = json.loads((common.OUT / "created.json").read_text())["items"][-1]
    assert last["status"] == "rejected"
    assert "409" in last["reason"] and "quotaExceeded" in last["reason"]


@pytest.mark.parametrize("status", [401, 403, 500])
def test_repeated_video_other_errors_are_raised_and_retried(fake, status):
    real = fake.handle

    def failing(req):
        if req.method == "POST" and req.url.path.endswith("playlistItems") and fake.calls[("POST", "playlistItems")] == 3:
            fake.calls[("POST", "playlistItems")] += 1
            return httpx.Response(status, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
        return real(req)

    common.transport = httpx.MockTransport(failing)
    with pytest.raises(SystemExit):
        run("--yes")
    items = json.loads((common.OUT / "created.json").read_text())["items"]
    assert items[-1]["status"] == "pending"
    common.transport = httpx.MockTransport(real)
    run("--yes")
    assert fake.order() == ["v1a", "v1c", "v1b", "v1a"]


def test_other_channel_is_refused_on_rerun_and_undo(fake):
    run("--yes")
    fake.channel_id = "UC2"
    fake.writes.clear()
    with pytest.raises(SystemExit, match="not the one"):
        run("--yes")
    with pytest.raises(SystemExit, match="not the one"):
        run("--undo", "--yes")
    assert fake.writes == []
    assert len(fake.playlists) == 1


@pytest.mark.parametrize("reason", ["youtubeSignupRequired", "channelNotFound"])
def test_no_channel_error_reasons_are_explained(fake, reason):
    real = fake.handle

    def handle(req):
        if req.url.path.endswith("/channels"):
            return httpx.Response(404, json={"error": {"errors": [{"reason": reason}]}})
        return real(req)

    common.transport = httpx.MockTransport(handle)
    with pytest.raises(SystemExit, match="no YouTube channel"):
        run("--dry-run")


def test_slow_playlist_is_waited_for_not_created_twice(fake):
    fake.interrupt = ("POST", "playlists", 1)
    with pytest.raises(KeyboardInterrupt):
        run("--yes")
    fake.interrupt = None
    fake.lag = 2
    run("--yes")
    assert fake.calls[("POST", "playlists")] == 1
    assert fake.sleeps.count(writes.CHECK_WAIT) == 2


def test_slow_playlist_item_is_waited_for_not_inserted_twice(fake):
    fake.interrupt = ("POST", "playlistItems", 2)
    with pytest.raises(KeyboardInterrupt):
        run("--yes")
    fake.interrupt = None
    fake.lag = 2
    run("--yes")
    assert fake.order() == ["v1a", "v1c", "v1b", "v1a"]
    assert fake.calls[("POST", "playlistItems")] == 4  # two before the interruption, two after
    assert fake.sleeps.count(writes.CHECK_WAIT) == 2
