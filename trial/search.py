"""Search trial: how many of the owner's likes does official search plus our matching find?

Reads only. It never writes to YouTube or Spotify. Every search response is saved before the
next request, so a rerun (or a stop at the daily allowance) never repeats a search.
Output goes to trial/out/: review.csv (accepted, for the owner to check) and not_accepted.csv.
Nothing printed here contains a song title.

--older tests likes 101 to 200 with the artist-first method (a search with the phrase
"Provided to YouTube by", then a plain search only when nothing was accepted). Its files live
in trial/out/older/; the allowance file stays shared. --older 201 tests likes 201 to 300 (files
in trial/out/older-201/), --older 301 likes 301 to 400, and so on.

For videos on Topic channels the artists YouTube lists in the description are saved in
credits.json next to videos.json; the matching uses them instead of the title.
"""

import argparse
import csv
import html
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import common
from common import ApiError
from segue.matching.choose import ACCEPT, ACCEPT_OTHER_CHANNEL, decide
from segue.matching.clean import artist_search_query, credits_from_description, search_query
from segue.matching.score import CHANNEL_OTHER, Song, Video, is_topic_channel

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
TEMPORARY = ("rateLimitExceeded", "userRateLimitExceeded")  # YouTube refuses for now, allowance is left
RETRY_WAITS = (5, 10, 20, 40)  # seconds before each retry of a refused search
SEARCH_GAP = 1  # seconds between searches in --older mode
OLDER_START = 101  # the first like of the --older sample: 101, 201, 301, ...
MIN_SHARE = 80  # percent of the scored songs, for the --older sample
sleep = time.sleep  # tests replace this
OLDER = False  # set by main() for --older
OTHER_CHANNEL_REASON = f"other channel below {ACCEPT_OTHER_CHANNEL:.2f}"
LINK = "https://music.youtube.com/watch?v={}"
DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


# ---- files -----------------------------------------------------------------

def older_name():
    return "older" if OLDER_START == 101 else f"older-{OLDER_START}"


def sample_dir():
    return common.OUT / older_name() if OLDER else common.OUT


def likes_path():
    return sample_dir() / "likes.json"


def videos_path():
    return sample_dir() / "videos.json"


def credits_path():
    return sample_dir() / "credits.json"


def search_path(song_id, kind=None):
    """The saved search of a song; kind is "artist" or "plain" in --older mode."""
    return sample_dir() / "search" / (f"{song_id}.json" if kind is None else f"{song_id}.{kind}.json")


def review_path():
    return sample_dir() / "review.csv"


def not_accepted_path():
    return sample_dir() / "not_accepted.csv"


# ---- reading likes ---------------------------------------------------------

def fetch_likes():
    """The newest likes (--older: the 100 likes from OLDER_START), two pages. Local files and entries without a track are skipped."""
    likes = []
    offsets = (OLDER_START - 1, OLDER_START + 49) if OLDER else [page * PAGE_SIZE for page in range(LIKE_PAGES)]
    for offset in offsets:
        items = common.spotify("me/tracks", limit=PAGE_SIZE, offset=offset).get("items", [])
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


class Stop(Exception):
    """The run stops here: "allowance" (used up), "refused" (YouTube says later) or "durations"."""

    def __init__(self, why, attempts=0):
        super().__init__(why)
        self.why = why
        self.attempts = attempts  # searches sent in the attempt that stopped


def is_temporary(error):
    return error.status == 429 or (error.status == 403 and error.reason in TEMPORARY)


def search_saved(path, query, first):
    """One search, saved at path. Waits between searches and retries temporary refusals.

    Every attempt counts against the allowance, and none is sent once it is used up.
    Returns the number of attempts made.
    """
    attempts = 0
    if not first:
        sleep(SEARCH_GAP)
    for wait in (*RETRY_WAITS, None):
        if searches_left() == 0:
            raise Stop("allowance", attempts)
        attempts += 1
        try:
            data = common.google("GET", "search", part="snippet", q=query, type="video",
                                 videoCategoryId="10", maxResults=50)
        except ApiError as e:
            if e.reason in OUT_OF_QUOTA:
                raise Stop("allowance", attempts) from e
            if not is_temporary(e):
                raise
            if wait is None:
                raise Stop("refused", attempts) from e
            sleep(wait)
            continue
        common.write_json(path, data)
        return attempts
    raise AssertionError("unreachable")


def saved_found(like, kinds):
    """The videos of the saved searches of a song, each video once."""
    found, seen = [], set()
    for kind in kinds:
        for video in search_results(like["id"], kind) or []:
            if video[0] not in seen:
                seen.add(video[0])
                found.append(video)
    return found


def search_older(likes):
    """Artist-first search, one song completely before the next.

    Returns (searches used, why it stopped: None, "allowance", "refused" or "durations").
    """
    used, first, why = 0, True, None
    try:
        for like in likes:
            for kind, query in (("artist", artist_search_query), ("plain", search_query)):
                path = search_path(like["id"], kind)
                if not path.exists():
                    used += search_saved(path, query(song_of(like)), first)
                    first = False
                kinds = ("artist",) if kind == "artist" else ("artist", "plain")
                try:
                    found = saved_found(like, kinds)
                    durations = fetch_durations({i for i, _, _ in found}, topic_ids_of(found))
                except ApiError as e:
                    if e.reason not in OUT_OF_QUOTA:
                        raise
                    raise Stop("durations") from e
                if kind == "artist":
                    result = judge(like, durations, saved_found(like, ("artist",)),
                                   common.read_json(credits_path(), {}))
                    if result and result[0] == "accepted":
                        break
    except Stop as stop:
        used += stop.attempts
        why = stop.why
    return used, why


def search_results(song_id, kind=None):
    """(video id, title, channel) for each video in a saved search, entities decoded."""
    data = common.read_json(search_path(song_id, kind))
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


def fetch_durations(ids, topic_ids=()):
    """Fetch what videos.json and credits.json lack, 50 videos a call.

    A video not in videos.json gets its duration (null when it is missing from the answer) and
    its credits. A video in topic_ids that has a duration but no saved credits (saved before
    credits existed) gets its credits only. Returns the durations.
    """
    videos = common.read_json(videos_path(), {})
    credits = common.read_json(credits_path(), {})
    new = set(ids) - set(videos)
    wanted = sorted(new | {i for i in set(topic_ids) - set(credits) if videos.get(i) is not None})
    for start in range(0, len(wanted), 50):
        batch = wanted[start:start + 50]
        data = common.google("GET", "videos", part="contentDetails,snippet,status", id=",".join(batch))
        items = {item["id"]: item for item in data.get("items", [])}
        for video_id in batch:
            item = items.get(video_id)
            if video_id in new:
                videos[video_id] = parse_duration(item["contentDetails"]["duration"]) if item else None
            credits[video_id] = list(credits_from_description((item or {}).get("snippet", {}).get("description", "")))
        common.write_json(videos_path(), videos)
        common.write_json(credits_path(), credits)
    return videos


def topic_ids_of(found):
    """The ids of the videos on Topic channels among (id, title, channel) triples."""
    return {i for i, _, channel in found if is_topic_channel(channel)}


def all_found(likes, kinds=(None,)):
    return [video for like in likes for kind in kinds for video in (search_results(like["id"], kind) or [])]


# ---- deciding --------------------------------------------------------------

def judge(like, durations, found=None, credits=None):
    """('accepted' | 'rejected', Scored | None, reason) for one song.

    None when it cannot be scored yet: not searched, or some durations are not fetched.
    A video saved as null is known to be gone and is left out. credits maps video ids to the
    artists YouTube lists (Topic channels only; missing means none).
    """
    credits = credits or {}
    if found is None:
        found = search_results(like["id"])
    if found is None or any(i not in durations for i, _, _ in found):
        return None
    videos = [Video(id=i, title=t, channel=c, duration_s=durations[i], credits=tuple(credits.get(i) or ()))
              for i, t, c in found if durations.get(i) is not None]
    decision = decide(song_of(like), videos)
    if decision.accepted:
        return "accepted", decision.accepted, ""
    if not decision.candidates:
        return "rejected", None, "no results"
    best = decision.candidates[0]
    if best.score < ACCEPT:
        reason = "score below 0.80"
    elif not best.version_differs and best.channel_rank == CHANNEL_OTHER:
        reason = OTHER_CHANNEL_REASON  # only its channel kept it out
    else:
        reason = "version words differ"
    return "rejected", best, reason


def judge_older(like, durations, credits=None):
    """Like judge, for the artist-first method: the result and the search that decided it (1 or 2).

    None while search 2 is still to do (search 1 accepted nothing and no plain search is saved).
    """
    if search_results(like["id"], "artist") is None:
        return None
    first = judge(like, durations, saved_found(like, ("artist",)), credits)
    if first is None or first[0] == "accepted":
        return first and (*first, 1)
    if search_results(like["id"], "plain") is None:
        return None
    second = judge(like, durations, saved_found(like, ("artist", "plain")), credits)
    return second and (*second, 2)


def searches_still_to_do(like, durations, credits=None):
    """Whether a song still lacks a search: search 1, or search 2 after search 1 accepted nothing."""
    if search_results(like["id"], "artist") is None:
        return True
    first = judge(like, durations, saved_found(like, ("artist",)), credits)
    return bool(first and first[0] != "accepted" and search_results(like["id"], "plain") is None)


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
    old = {r["number"]: r for r in read_csv(review_path())}
    review, rejected = [], []
    for number, (like, result) in enumerate(zip(likes, results), start=1):
        if result is None:  # not scored in this run: keep the owner's earlier row as it was
            if str(number) in old:
                r = old[str(number)]
                review.append([r.get(h, "") for h in REVIEW_HEADER])
            continue
        kind, scored, reason = result[:3]
        link = LINK.format(scored.video.id) if scored else ""
        row = [*song_cells(number, like), safe(scored.video.title) if scored else "",
               safe(scored.video.channel) if scored else "", link, scored.score if scored else ""]
        if kind == "accepted":
            review.append([*row, marks.get((str(number), link), "")])
        else:
            rejected.append([*row, reason])
    review.sort(key=lambda r: float(r[6] or 0))
    write_csv(review_path(), REVIEW_HEADER, review)
    write_csv(not_accepted_path(), NOT_ACCEPTED_HEADER, rejected)


# ---- main ------------------------------------------------------------------

def print_counts(judged, used):
    accepted = [r for r in judged if r[0] == "accepted"]
    print(f"accepted {len(accepted)}, review {len(judged) - len(accepted)}, searches used {used}")
    reasons = Counter(r[2] for r in judged if r[0] == "rejected")
    print("not accepted: " + ", ".join(f"{k} {reasons.get(k, 0)}" for k in ("score below 0.80", OTHER_CHANNEL_REASON, "version words differ", "no results")))
    ranks = Counter(r[1].channel_rank for r in accepted)
    print("accepted by channel: " + ", ".join(f"{name} {ranks.get(rank, 0)}" for rank, name in CHANNEL_NAMES.items()))


def print_older_counts(likes, results):
    judged = [(like, r) for like, r in zip(likes, results) if r]
    accepted = [r for _, r in judged if r[0] == "accepted"]
    first = sum(1 for r in accepted if r[3] == 1)
    print(f"accepted from search 1: {first}, needed search 2: {len(accepted) - first}")
    saved = sum(1 for like, _ in judged for kind in ("artist", "plain") if search_path(like["id"], kind).exists())
    print(f"average searches per scored song: {saved / len(judged) if judged else 0:.2f}")


def run(args):
    likes = load_likes(args.offline)
    if not likes:
        sys.exit(f"No saved likes in trial/out/{older_name() + '/' if OLDER else ''}likes.json. Run without --offline first.")
    used, why = 0, None
    if OLDER:
        if not args.offline:
            used, why = search_older(likes)
        found = all_found(likes, ("artist", "plain"))
        durations = common.read_json(videos_path(), {})
        credits = common.read_json(credits_path(), {})
        results = [judge_older(like, durations, credits) for like in likes]
        pending = sum(1 for like in likes if searches_still_to_do(like, durations, credits))
        out_of_quota = why == "durations"
    else:
        pending = sum(1 for like in likes if not search_path(like["id"]).exists())
        if not args.offline:
            used, pending = run_searches(likes)
        found = all_found(likes)
        out_of_quota = False
        if args.offline:
            durations = common.read_json(videos_path(), {})
        else:
            try:
                durations = fetch_durations({i for i, _, _ in found}, topic_ids_of(found))
            except ApiError as e:
                if e.reason not in OUT_OF_QUOTA:
                    raise
                durations = common.read_json(videos_path(), {})
                out_of_quota = True
        credits = common.read_json(credits_path(), {})
        results = [judge(like, durations, credits=credits) for like in likes]
    ids = {i for i, _, _ in found}
    unknown = len(ids - set(durations))
    no_credits = sum(1 for i in topic_ids_of(found) if durations.get(i) is not None and i not in credits)
    write_outputs(likes, results)

    judged = [r for r in results if r]
    print_counts(judged, used)
    if OLDER:
        print_older_counts(likes, results)
    unit = "songs" if OLDER else "searches"
    if why == "refused":
        print(f"YouTube is refusing searches for now: {pending} songs still to do. "
              "Run this again later; saved searches are not repeated.")
    elif pending:
        if args.offline:
            print(f"Missing: {pending} songs have no saved search, so they are not scored.")
        else:
            print(f"Allowance used up: {pending} {unit} still to do. It resets at {reset_time_local()}. "
                  "Run this again then; saved searches are not repeated.")
    if unknown:
        print(f"Missing: {unknown} videos have no saved duration, so songs that need them are not scored." + (
            " Run without --offline to fetch them." if args.offline else ""))
    if no_credits:
        print(f"Missing: {no_credits} Topic videos have no saved credits, so they are scored without them." + (
            " Run without --offline to fetch them." if args.offline else ""))
    if out_of_quota:
        print(f"Allowance used up while fetching durations. It resets at {reset_time_local()}. "
              "Run this again then; saved searches are not repeated.")
    print(f"scored {len(judged)} of {len(likes)} songs")


def result():
    rows = read_csv(review_path())
    if not rows:
        sys.exit(f"No accepted songs in trial/out/{older_name() + '/' if OLDER else ''}review.csv. Run search.py first.")
    wrong = sum(1 for r in rows if r.get(WRONG, "").strip())  # any mark counts as wrong
    not_accepted = len(read_csv(not_accepted_path()))
    print(f"accepted {len(rows)}, wrong {wrong}, not accepted {not_accepted}")
    total = len(common.read_json(likes_path(), []))
    if total != len(rows) + not_accepted:
        print(f"{abs(total - len(rows) - not_accepted)} songs are not scored yet (likes {total}). "
              "No pass or fail until every song is scored; run search.py again.")
        return
    if wrong == 0:
        print("No row is marked. This result only holds if every link has been opened.")
    if OLDER:  # a share of the scored songs, whatever their number
        passed = len(rows) * 100 >= MIN_SHARE * total and wrong <= MAX_WRONG
        need = f"at least {MIN_SHARE}% of the scored songs accepted and at most {MAX_WRONG} wrong"
    else:
        passed = len(rows) >= MIN_ACCEPTED and wrong <= MAX_WRONG
        need = f"at least {MIN_ACCEPTED} accepted and at most {MAX_WRONG} wrong"
    print(f"test {'passed' if passed else 'not passed'} (needs {need})")


def main(argv=None):
    global OLDER, OLDER_START
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--offline", action="store_true", help="use only saved files; make no request")
    ap.add_argument("--result", action="store_true", help="count the owner's marks in review.csv")
    ap.add_argument("--older", nargs="?", type=int, const=101, default=None, metavar="START",
                    help="test 100 likes artist-first, from like START (101, 201, 301, ...; default 101); "
                         "files in trial/out/older/ (101) or trial/out/older-START/")
    args = ap.parse_args(argv)
    if args.older is not None and (args.older < 101 or (args.older - 1) % 100):
        ap.error(f"--older starts at 101, 201, 301 and so on, not {args.older}")
    OLDER = args.older is not None
    OLDER_START = args.older or 101
    try:
        result() if args.result else run(args)
    except ApiError as e:
        sys.exit(str(e))
    finally:
        OLDER, OLDER_START = False, 101


if __name__ == "__main__":
    main()
