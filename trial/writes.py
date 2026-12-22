"""Write trial: like two videos and build a private playlist, safely and undoably.

Everything this script creates is recorded in trial/out/created.json before and after
each write, so a rerun continues where it stopped and --undo removes only those things.
"""

import argparse
import sys
import time

import common
from common import ApiError

TITLE = "Segue trial"
CHECKS = 3  # looks at the list before sending an interrupted write again
CHECK_WAIT = 5  # seconds between those looks
REJECTED_STATUSES = (400, 409)  # "already in this playlist" style answers
sleep = time.sleep  # tests replace this
SEQUENCE = [("A", None), ("B", None), ("C", 1), ("A", None)]  # video, position


def created_path():
    return common.OUT / "created.json"


def load_state():
    return common.read_json(created_path(), {"plan": None, "likes": {}, "playlist": None, "items": []})


def save(state):
    common.write_json(created_path(), state)


def look_again(check):
    """Run check() up to CHECKS times, waiting between looks; return the first truthy result."""
    for attempt in range(CHECKS):
        result = check()
        if result:
            return result
        if attempt < CHECKS - 1:
            sleep(CHECK_WAIT)
    return None


def confirm(yes):
    if yes:
        return
    if input('Type "yes" to continue: ').strip() != "yes":
        sys.exit("Cancelled. Nothing was written.")


# ---- reads -----------------------------------------------------------------

def check_channel(state, channel_id):
    recorded = state.get("channel_id")
    if recorded and recorded != channel_id:
        sys.exit("The signed-in YouTube channel is not the one that made the earlier writes. Sign in with the same account.")


def spotify_likes():
    items = common.spotify("me/tracks", limit=5)["items"]
    return [
        {"id": t["id"], "title": t["name"], "artist": t["artists"][0]["name"]}
        for t in (i["track"] for i in items) if t and t.get("id")
    ]


def search(track):
    """Saved responses in out/search/{spotify_id}.json are reused; a later script depends on them."""
    path = common.OUT / "search" / f"{track['id']}.json"
    cached = common.read_json(path)
    if cached is not None:
        return cached
    data = common.google(
        "GET", "search", part="snippet", q=f"{track['title']} {track['artist']}",
        type="video", videoCategoryId="10", maxResults=50,
    )
    common.write_json(path, data)
    return data


def ratings(ids):
    out = {}
    for i in range(0, len(ids), 50):
        data = common.google("GET", "videos/getRating", id=",".join(ids[i:i + 50]))
        out.update({r["videoId"]: r["rating"] for r in data.get("items", [])})
    return out


def rating(video_id):
    return ratings([video_id]).get(video_id, "none")


def my_playlists():
    out, token = [], None
    while True:
        data = common.google("GET", "playlists", mine="true", part="snippet,status", maxResults=50, pageToken=token)
        out += [
            {"id": p["id"], "title": p["snippet"]["title"], "privacy": p["status"]["privacyStatus"]}
            for p in data.get("items", [])
        ]
        token = data.get("nextPageToken")
        if not token:
            return out


def playlist_items(playlist_id):
    items = common.google("GET", "playlistItems", part="snippet", playlistId=playlist_id, maxResults=50).get("items", [])
    return [{"id": i["id"], "video": i["snippet"]["resourceId"]["videoId"]} for i in items]


def choose(candidates, rated):
    """A: a ' - Topic' channel. B: any other channel. C: any further video. All unrated."""
    free = [c for c in candidates if rated.get(c["id"]) == "none"]
    a = next((c for c in free if c["channel"].endswith(" - Topic")), None)
    b = next((c for c in free if not c["channel"].endswith(" - Topic")), None)
    c = next((c for c in free if c not in (a, b)), None)
    if not (a and b and c):
        sys.exit("Could not find an unrated ' - Topic' video, an unrated other video and a third. Nothing was written.")
    return {"A": a, "B": b, "C": c}


def make_plan():
    candidates, seen = [], set()
    for track in spotify_likes():
        for item in search(track).get("items", []):
            vid = item["id"].get("videoId")
            if vid and vid not in seen:
                seen.add(vid)
                candidates.append({"id": vid, "channel": item["snippet"]["channelTitle"], "title": item["snippet"]["title"]})
    return choose(candidates, ratings([c["id"] for c in candidates]))


# ---- writes ----------------------------------------------------------------

def do_likes(state):
    liked_now = False
    for key in ("A", "B"):
        vid = state["plan"][key]["id"]
        entry = state["likes"].get(vid)
        if entry and entry["status"] == "done":
            continue
        current = rating(vid)
        if entry and current == "like":  # interrupted after the like went through
            entry["status"] = "done"
            save(state)
            continue
        if current != "none":
            sys.exit(f"Video {key} now has a rating ({current}) that this script did not set. Not touching it.")
        entry = state["likes"][vid] = {"status": "pending"}
        save(state)
        if liked_now:
            sleep(2)
        common.google("POST", "videos/rate", id=vid, rating="like")
        entry["status"] = "done"
        liked_now = True
        save(state)
        print(f"  liked video {key}")


def do_playlist(state):
    pl = state["playlist"]
    if not pl or pl["status"] != "done":
        def titled():
            return [p for p in my_playlists() if p["title"] == TITLE]

        found = (look_again(titled) or []) if pl else titled()
        if not pl and found:
            sys.exit(f'A playlist called "{TITLE}" already exists and this script did not create it. Rename or delete it first.')
        if len(found) > 1 or (found and found[0]["privacy"] != "private"):
            sys.exit(f'Found more than one "{TITLE}" or a non-private one. Sort that out on YouTube first.')
        if not pl:
            pl = state["playlist"] = {"status": "pending", "title": TITLE}
            save(state)
        if found:  # interrupted after the playlist was created
            pl.update(id=found[0]["id"], status="done")
        else:
            made = common.google(
                "POST", "playlists", part="snippet,status",
                body={"snippet": {"title": TITLE}, "status": {"privacyStatus": "private"}},
            )
            pl.update(id=made["id"], status="done")
        save(state)
        print("  playlist ready")

    items = state["items"]
    for i, (key, position) in enumerate(SEQUENCE):
        if i < len(items) and items[i]["status"] in ("done", "rejected"):
            continue
        video = state["plan"][key]["id"]
        if i < len(items):  # pending: did the insert go through?
            known = {x.get("item_id") for x in items[:i]}

            def appeared():
                return [x for x in playlist_items(pl["id"]) if x["id"] not in known]

            new = look_again(appeared)
            if new:
                items[i].update(status="done", item_id=new[0]["id"])
                save(state)
                continue
        else:
            items.append({"key": key, "video": video, "position": position, "status": "pending"})
            save(state)
        snippet = {"playlistId": pl["id"], "resourceId": {"kind": "youtube#video", "videoId": video}}
        if position is not None:
            snippet["position"] = position
        try:
            resp = common.google("POST", "playlistItems", part="snippet", body={"snippet": snippet})
            items[i].update(status="done", item_id=resp["id"], response_position=resp["snippet"].get("position"))
        except ApiError as e:
            if i != len(SEQUENCE) - 1 or e.status not in REJECTED_STATUSES:
                raise  # not an "already there" answer: leave it pending so a rerun tries again
            items[i].update(status="rejected", reason=f"HTTP {e.status} {e.reason}")
        save(state)
        print(f"  added {key}" + (f" at position {position}" if position is not None else ""))


def report(state):
    letters = {v["id"]: k for k, v in state["plan"].items()}
    order = [letters[x["video"]] for x in playlist_items(state["playlist"]["id"])]
    print("Playlist order:", ", ".join(order))
    last = state["items"][-1]
    if last["status"] == "rejected":
        print(f"Repeated A: rejected ({last['reason']})")
    else:
        print(f"Repeated A: accepted, item {last['item_id']}, API position {last.get('response_position')}")


# ---- undo ------------------------------------------------------------------

def undo(args):
    state = common.read_json(created_path())
    if not state:
        sys.exit("trial/out/created.json does not exist: nothing recorded, nothing to undo.")
    check_channel(state, common.my_channel()[0])
    likes = [v for v, e in state["likes"].items() if e["status"] != "undone"]
    pl = state["playlist"] if state["playlist"] and state["playlist"].get("id") and state["playlist"]["status"] != "undone" else None
    print(f"Will remove {len(likes)} like(s) and {'1 playlist' if pl else 'no playlist'}, only what this script recorded.")
    if args.dry_run:
        return
    confirm(args.yes)
    for vid in likes:
        current = rating(vid)
        if current == "like":
            common.google("POST", "videos/rate", id=vid, rating="none")
            print("  like removed")
        else:
            print(f"  skipped a video: its rating is now '{current}', not 'like'")
        state["likes"][vid]["status"] = "undone"
        save(state)
    if pl:
        found = common.google("GET", "playlists", id=pl["id"], part="snippet").get("items", [])
        if not found:
            print("  playlist already gone")
        elif found[0]["snippet"]["title"] != TITLE:
            print(f'  playlist not deleted: its title is no longer "{TITLE}"')
            return
        else:
            common.google("DELETE", "playlists", id=pl["id"])
            print("  playlist deleted")
        pl["status"] = "undone"
        save(state)
    if state["playlist"] and not state["playlist"].get("id"):
        print("  A playlist creation was interrupted before its id was recorded. Check YouTube for a stray one.")


# ---- main ------------------------------------------------------------------

def run(args):
    channel_id, channel = common.my_channel()
    state = load_state()
    check_channel(state, channel_id)
    if any(e["status"] == "undone" for e in state["likes"].values()):
        sys.exit("This trial was already undone. Delete trial/out/created.json to start over.")
    fresh = state["plan"] is None
    plan = make_plan() if fresh else state["plan"]
    print(f'Channel: "{channel}"')
    for key, v in plan.items():
        print(f"  {key}: {v['title']} ({v['channel']})")
    print(f'Will like A and B, then create a private playlist "{TITLE}" with A, B, C at position 1, A again.')
    if not fresh:
        print("Continuing an earlier run; finished steps are skipped.")
    if args.dry_run:
        print("Dry run: nothing was written.")
        return
    confirm(args.yes)
    state["plan"] = plan
    state["channel_id"] = channel_id
    save(state)
    do_likes(state)
    do_playlist(state)
    report(state)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="read only, show what would be written")
    ap.add_argument("--undo", action="store_true", help="remove what this script created")
    ap.add_argument("--yes", action="store_true", help='skip the "yes" question')
    args = ap.parse_args(argv)
    try:
        (undo if args.undo else run)(args)
    except ApiError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
