"""Search trial: how many of the owner's likes does official search plus our matching find?

Reads only. It never writes to YouTube or Spotify. Every search response is saved before the
next request, so a rerun (or a stop at the daily allowance) never repeats a search.
Output goes to trial/out/: review.csv (accepted, for the owner to check) and not_accepted.csv.
Nothing printed here contains a song title.
"""

import argparse
import csv
import html
import os
import re
import sys
from collections import Counter
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import common
from common import ApiError
from segue.matching.choose import ACCEPT, decide
from segue.matching.clean import search_query
from segue.matching.score import Song, Video

PACIFIC = ZoneInfo("America/Los_Angeles")
LIKE_PAGES = 2
PAGE_SIZE = 50
MIN_ACCEPTED = 80
MAX_WRONG = 1
WRONG = "wrong? (x)"
REVIEW_HEADER = ["number", "song", "artist", "chosen title", "channel", "link", "score", WRONG]
NOT_ACCEPTED_HEADER = ["number", "song", "artist", "best candidate title", "channel", "link", "score", "reason"]
CHANNEL_NAMES = {0: "Topic channel", 1: "artist's own channel", 2: "other channel"}
OUT_OF_QUOTA = ("quotaExceeded", "dailyLimitExceeded")
LINK = "https://music.youtube.com/watch?v={}"
DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


# ---- files -----------------------------------------------------------------

def likes_path():
    return common.OUT / "likes.json"


def videos_path():
    return common.OUT / "videos.json"


def search_path(song_id):
    return common.OUT / "search" / f"{song_id}.json"


def review_path():
    return common.OUT / "review.csv"


def not_accepted_path():
    return common.OUT / "not_accepted.csv"


# ---- reading likes ---------------------------------------------------------

def fetch_likes():
    """The newest likes, two pages. Local files and entries without a track are skipped."""
    likes = []
    for page in range(LIKE_PAGES):
        items = common.spotify("me/tracks", limit=PAGE_SIZE, offset=page * PAGE_SIZE).get("items", [])
        for item in items:
            track = item.get("track")
            if not track or track.get("is_local") or not track.get("id") or not track.get("artists"):
                continue
            likes.append({
                "id": track["id"],
                "title": track["name"],
                "artists": [a["name"] for a in track["artists"]],
                "duration_s": track["duration_ms"] / 1000,
            })
        if len(items) < PAGE_SIZE:
            break
    return likes


def load_likes(offline):
    saved = common.read_json(likes_path())
    if saved is not None:
        return saved
    if offline:
        return []
    likes = fetch_likes()
    common.write_json(likes_path(), likes)
    return likes


def song_of(like):
    return Song(title=like["title"], artists=tuple(like["artists"]), duration_s=like["duration_s"])


# ---- allowance -------------------------------------------------------------

def searches_left():
    """Searches still allowed today (the allowance counts per Pacific day)."""
    today = datetime.now(PACIFIC).date().isoformat()
    usage = common.read_json(common.OUT / "usage.json", {})
    used = usage.get("searches", 0) if usage.get("date") == today else 0
    return max(0, common.DAILY_SEARCHES - used)


def reset_time_local():
    """When the allowance resets (midnight Pacific), as a local time string."""
    tomorrow = datetime.now(PACIFIC).date() + timedelta(days=1)
    return datetime.combine(tomorrow, dtime(0), tzinfo=PACIFIC).astimezone().strftime("%Y-%m-%d %H:%M %Z")


# ---- searching -------------------------------------------------------------

def run_searches(likes):
    """Search every song without a saved response. Returns (searches used, songs still to do)."""
    todo = [like for like in likes if common.read_json(search_path(like["id"])) is None]
    used = 0
    for index, like in enumerate(todo):
        if searches_left() == 0:
            return used, len(todo) - index
        try:
            data = common.google(
                "GET", "search", part="snippet", q=search_query(song_of(like)),
                type="video", videoCategoryId="10", maxResults=50,
            )
        except ApiError as e:
            if e.reason in OUT_OF_QUOTA:
                return used, len(todo) - index
            raise
        common.write_json(search_path(like["id"]), data)
        used += 1
    return used, 0


def search_results(song_id):
    """(video id, title, channel) for each video in a saved search, entities decoded."""
    data = common.read_json(search_path(song_id))
    if data is None:
        return None
    found = []
    for item in data.get("items", []):
        video_id = (item.get("id") or {}).get("videoId")
        snippet = item.get("snippet") or {}
        if video_id:
            found.append((video_id, html.unescape(snippet.get("title", "")),
                          html.unescape(snippet.get("channelTitle", ""))))
    return found


def parse_duration(text):
    """ISO 8601 duration in seconds. P0D (a live stream) and anything unreadable count as 0."""
    match = DURATION.match(text or "")
    if not match:
        return 0
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def fetch_durations(ids):
    """Fetch durations for ids not yet in videos.json. A video missing from the answer is saved as null."""
    videos = common.read_json(videos_path(), {})
    wanted = sorted(set(ids) - set(videos))
    for start in range(0, len(wanted), 50):
        batch = wanted[start:start + 50]
        data = common.google("GET", "videos", part="contentDetails,snippet,status", id=",".join(batch))
        found = {item["id"]: parse_duration(item["contentDetails"]["duration"]) for item in data.get("items", [])}
        videos.update({video_id: found.get(video_id) for video_id in batch})
        common.write_json(videos_path(), videos)
    return videos


# ---- deciding --------------------------------------------------------------

def judge(like, durations):
    """('accepted' | 'rejected', Scored | None, reason) for one song, or None if it was not searched."""
    found = search_results(like["id"])
    if found is None:
        return None
    videos = [Video(id=i, title=t, channel=c, duration_s=durations[i]) for i, t, c in found if durations.get(i) is not None]
    decision = decide(song_of(like), videos)
    if decision.accepted:
        return "accepted", decision.accepted, ""
    if not decision.candidates:
        return "rejected", None, "no results"
    best = decision.candidates[0]
    return "rejected", best, "version words differ" if best.score >= ACCEPT else "score below 0.80"


# ---- csv -------------------------------------------------------------------

def safe(value):
    """A spreadsheet would run a cell that starts with = + - or @, so mark it as text."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def write_csv(path, header, rows):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    os.replace(tmp, path)


def read_csv(path):
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def kept_marks():
    """The owner's marks from an earlier review.csv, keyed by song number and chosen link."""
    return {(r["number"], r["link"]): r.get(WRONG, "") for r in read_csv(review_path())}


def song_cells(number, like):
    return [number, safe(like["title"]), safe(", ".join(like["artists"]))]


def write_outputs(likes, results):
    marks = kept_marks()
    review, rejected = [], []
    for number, (like, result) in enumerate(zip(likes, results), start=1):
        if result is None:
            continue
        kind, scored, reason = result
        link = LINK.format(scored.video.id) if scored else ""
        row = [*song_cells(number, like), safe(scored.video.title) if scored else "",
               safe(scored.video.channel) if scored else "", link, scored.score if scored else ""]
        if kind == "accepted":
            review.append([*row, marks.get((str(number), link), "")])
        else:
            rejected.append([*row, reason])
    review.sort(key=lambda r: r[6])
    write_csv(review_path(), REVIEW_HEADER, review)
    write_csv(not_accepted_path(), NOT_ACCEPTED_HEADER, rejected)


# ---- main ------------------------------------------------------------------

def run(args):
    likes = load_likes(args.offline)
    if not likes:
        sys.exit("No saved likes in trial/out/likes.json. Run without --offline first.")
    used, pending = 0, sum(1 for like in likes if not search_path(like["id"]).exists())
    if not args.offline:
        used, pending = run_searches(likes)
    ids = {i for like in likes for i, _, _ in (search_results(like["id"]) or [])}
    if args.offline:
        durations = common.read_json(videos_path(), {})
    else:
        durations = fetch_durations(ids)
    unknown = len(ids - set(durations))

    results = [judge(like, durations) for like in likes]
    write_outputs(likes, results)

    judged = [r for r in results if r]
    accepted = [r for r in judged if r[0] == "accepted"]
    print(f"accepted {len(accepted)}, review {len(judged) - len(accepted)}, searches used {used}")
    reasons = Counter(r[2] for r in judged if r[0] == "rejected")
    print("not accepted: " + ", ".join(f"{k} {reasons.get(k, 0)}" for k in ("score below 0.80", "version words differ", "no results")))
    ranks = Counter(r[1].channel_rank for r in accepted)
    print("accepted by channel: " + ", ".join(f"{name} {ranks.get(rank, 0)}" for rank, name in CHANNEL_NAMES.items()))
    if pending:
        if args.offline:
            print(f"Missing: {pending} songs have no saved search, so they are not scored.")
        else:
            print(f"Allowance used up: {pending} searches still to do. It resets at {reset_time_local()}. "
                  "Run this again then; saved searches are not repeated.")
    if unknown:
        print(f"Missing: {unknown} videos have no saved duration, so they are left out." + (
            " Run without --offline to fetch them." if args.offline else ""))


def result():
    rows = read_csv(review_path())
    if not rows:
        sys.exit("No accepted songs in trial/out/review.csv. Run search.py first.")
    wrong = sum(1 for r in rows if r.get(WRONG, "").strip().lower() == "x")
    not_accepted = len(read_csv(not_accepted_path()))
    passed = len(rows) >= MIN_ACCEPTED and wrong <= MAX_WRONG
    print(f"accepted {len(rows)}, wrong {wrong}, not accepted {not_accepted}")
    print(f"test {'passed' if passed else 'not passed'} (needs at least {MIN_ACCEPTED} accepted and at most {MAX_WRONG} wrong)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--offline", action="store_true", help="use only saved files; make no request")
    ap.add_argument("--result", action="store_true", help="count the owner's marks in review.csv")
    args = ap.parse_args(argv)
    try:
        result() if args.result else run(args)
    except ApiError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
