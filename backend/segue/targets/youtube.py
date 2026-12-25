"""YouTube Music through the YouTube Data API.

Every request goes through `YouTube._call`, which charges the daily allowance before it sends
and turns each failure into a `ServiceError`. The charge comes back only if there was no way to
YouTube at all (`NoConnection`). Apart from one more try after a rejected token, nothing is retried
here: the worker waits and tries again.
"""

import logging
import re
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

import httpx

from segue.allowance.ledger import Allowance, Charge
from segue.config import Settings
from segue.errors import CANNOT_CONNECT, ErrorKind, NoConnection, ServiceError
from segue.matching.clean import credits_from_description
from segue.matching.score import Video
from segue.signin import SignIns
from segue.targets.base import Limits, Target, TargetPlaylist

log = logging.getLogger(__name__)

YOUTUBE_LIMITS = Limits(100, 10_000, 200, 50, 1, "America/Los_Angeles", 5_000)

MUSIC_CATEGORY = "10"
SEARCH_RESULTS = 50
IDS_PER_CALL = 50
PAGE = 50
MAX_PAGES = 200  # a playlist holds at most 5,000 videos: 100 pages
MAX_TITLE = 150
MAX_DESCRIPTION_BYTES = 5_000  # YouTube counts bytes
UNTITLED = "Untitled playlist"

Use = Literal["search", "read", "write"]  # of the allowance

_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_REASON = re.compile(r"[A-Za-z]{1,60}")
_ERROR_INFO = "type.googleapis.com/google.rpc.ErrorInfo"
_PER_DAY = "1/d/"  # how the unit of a daily limit starts
_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
_LINK_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
_LINK_PATHS = ("shorts", "live", "embed")
_SHORT_HOST = "youtu.be"

_BUSY = "YouTube is busy right now. Try again in a little while."
_UNKNOWN = "YouTube answered in a way this app does not understand."
_ALLOWANCE = "YouTube says today's allowance is used up. It starts again at {reset} UTC."
_SEARCH_LIMIT = "YouTube refused the search, because today's searches are running out."
_BY_REASON: dict[str, tuple[ErrorKind, str]] = {
    "authError": ("signed_out", "Sign in to YouTube again."),
    "accessNotConfigured": (
        "signed_out",
        "YouTube refused the sign-in. Turn on the YouTube Data API v3 for your Google "
        "project, then sign in again.",
    ),
    "youtubeSignupRequired": (
        "no_channel",
        "This Google account has no YouTube channel. Create one on YouTube, then try again.",
    ),
    "videoNotFound": ("video_removed", "This video is no longer available on YouTube."),
    "videoRatingDisabled": ("rating_disabled", "Likes are turned off for this video."),
    "playlistContainsMaximumNumberOfVideos": ("playlist_full", "This playlist is full."),
    "playlistNotFound": ("playlist_gone", "This playlist no longer exists on YouTube."),
    "videoAlreadyInPlaylist": ("already_there", "This video is already in the playlist."),
}


def _objects(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _items(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The items of a list answer. An answer without a list is not an empty list."""
    items = body.get("items")
    if not isinstance(items, list):
        raise _unknown()
    return _objects(items)


def _unknown() -> ServiceError:
    return ServiceError("unknown", _UNKNOWN)


def _distinct(ids: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(ids))


def _chunks(ids: Sequence[str]) -> list[list[str]]:
    wanted = _distinct(ids)
    return [wanted[start : start + IDS_PER_CALL] for start in range(0, len(wanted), IDS_PER_CALL)]


def _seconds(duration: Any) -> float | None:
    """ISO 8601 length in seconds; None if it is not one."""
    match = _DURATION.fullmatch(duration) if isinstance(duration, str) else None
    if match is None:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return float(((days * 24 + hours) * 60 + minutes) * 60 + seconds)


def _error(response: httpx.Response) -> dict[str, Any]:
    """The error in a refusal, or nothing if it holds none."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return _object(_object(body).get("error"))


def _reason(response: httpx.Response) -> str | None:
    """YouTube's reason code, if it is a plain word."""
    errors = _objects(_error(response).get("errors"))
    reason = errors[0].get("reason") if errors else None
    return reason if isinstance(reason, str) and _REASON.fullmatch(reason) else None


def _is_daily_limit(response: httpx.Response) -> bool:
    """Whether the details name a daily limit. The reason code is the same as for a short one."""
    for detail in _objects(_error(response).get("details")):
        if detail.get("@type") == _ERROR_INFO:
            unit = _text(_object(detail.get("metadata")).get("quota_unit"))
            if unit is not None and unit.startswith(_PER_DAY):
                return True
    return False


class YouTube(Target):
    limits = YOUTUBE_LIMITS

    def __init__(
        self,
        settings: Settings,
        signins: SignIns,
        allowance: Allowance,
        http: httpx.AsyncClient,
        country: str | None = None,
    ) -> None:
        self._base = settings.youtube_api_url
        self._signins = signins
        self._allowance = allowance
        self._http = http
        self.country = country.upper() if country else None  # the user can change it
        # The IDs a search found whose details could not be read, with the allowance day: the
        # next search for the same query that day reads only the details.
        self._found: tuple[str, date, list[str]] | None = None

    # ---- what the worker uses

    async def search(self, query: str) -> list[Video]:
        found = self._found
        if found is not None and found[0] == query and found[1] == self._allowance.today():
            ids = found[2]
        else:
            self._found = None
            params: dict[str, Any] = {
                "part": "snippet",
                "q": query,
                "type": "video",
                "videoCategoryId": MUSIC_CATEGORY,
                "maxResults": SEARCH_RESULTS,
            }
            if self.country:
                params["regionCode"] = self.country
            body = await self._call("GET", "/search", "search", params=params)
            ids = _distinct(
                video_id
                for item in _items(body)
                if (video_id := _text(_object(item.get("id")).get("videoId")))
            )
            if not ids:
                return []
            self._found = (query, self._allowance.today(), ids)
        videos = await self.videos(ids)
        self._found = None
        return videos

    async def videos(self, ids: Sequence[str]) -> list[Video]:
        found: dict[str, Video] = {}
        for chunk in _chunks(ids):
            body = await self._call(
                "GET",
                "/videos",
                "read",
                params={"part": "snippet,contentDetails,status", "id": ",".join(chunk)},
            )
            for item in _items(body):
                video = self._usable(item)
                if video is not None and video.id in chunk:
                    found[video.id] = video
        return [found[video_id] for video_id in _distinct(ids) if video_id in found]

    async def liked_among(self, ids: Sequence[str]) -> set[str]:
        liked: set[str] = set()
        for chunk in _chunks(ids):
            body = await self._call(
                "GET", "/videos/getRating", "read", params={"id": ",".join(chunk)}
            )
            # An ID that YouTube leaves out is a video that is gone: not liked, on purpose.
            for item in _items(body):
                video_id = _text(item.get("videoId"))
                if video_id in chunk and item.get("rating") == "like":
                    liked.add(video_id)
        return liked

    async def playlists(self) -> list[TargetPlaylist]:
        items = await self._all("/playlists", {"part": "snippet,contentDetails", "mine": "true"})
        found: list[TargetPlaylist] = []
        for item in items:
            playlist_id = _text(item.get("id"))
            if playlist_id is None:
                continue
            snippet = _object(item.get("snippet"))
            count = _object(item.get("contentDetails")).get("itemCount")
            found.append(
                TargetPlaylist(
                    playlist_id,
                    _text(snippet.get("title")) or "",
                    _text(snippet.get("description")) or "",
                    count if isinstance(count, int) else 0,
                )
            )
        return found

    async def playlist_video_ids(self, playlist_id: str) -> list[str]:
        return await self._video_ids(playlist_id, None)

    async def count_in_playlist(self, playlist_id: str, video_id: str) -> int:
        found = await self._video_ids(playlist_id, video_id)
        return sum(1 for found_id in found if found_id == video_id)

    async def like(self, video_id: str) -> None:
        await self._call(
            "POST",
            "/videos/rate",
            "write",
            params={"id": video_id, "rating": "like"},
            empty_ok=True,
        )

    async def create_playlist(self, title: str, description: str) -> str:
        body = await self._call(
            "POST",
            "/playlists",
            "write",
            params={"part": "snippet,status"},
            body={
                "snippet": {
                    "title": playlist_title(title),
                    "description": playlist_description(description),
                },
                "status": {"privacyStatus": "private"},
            },
        )
        playlist_id = _text(body.get("id"))
        if playlist_id is None:
            raise _unknown()
        return playlist_id

    async def add_to_playlist(self, playlist_id: str, video_id: str, position: int | None) -> None:
        snippet: dict[str, Any] = {
            "playlistId": playlist_id,
            "resourceId": {"kind": "youtube#video", "videoId": video_id},
        }
        if position is not None:
            snippet["position"] = position
        await self._call(
            "POST", "/playlistItems", "write", params={"part": "snippet"}, body={"snippet": snippet}
        )

    # ---- reading answers

    def _usable(self, item: dict[str, Any]) -> Video | None:
        """The video, unless nobody could play it for this user now."""
        video_id = _text(item.get("id"))
        snippet = _object(item.get("snippet"))
        details = _object(item.get("contentDetails"))
        status = _object(item.get("status"))
        title = _text(snippet.get("title"))
        duration = _seconds(details.get("duration"))
        if video_id is None or title is None or not duration:  # no length: a live stream
            return None
        if status.get("privacyStatus") == "private" or status.get("uploadStatus") != "processed":
            return None
        if snippet.get("liveBroadcastContent") in ("live", "upcoming"):
            return None
        if self.country and self._blocked_here(_object(details.get("regionRestriction"))):
            return None
        description = _text(snippet.get("description")) or ""
        return Video(
            video_id,
            title,
            _text(snippet.get("channelTitle")) or "",
            duration,
            credits_from_description(description),
        )

    def _blocked_here(self, rule: dict[str, Any]) -> bool:
        allowed, blocked = rule.get("allowed"), rule.get("blocked")
        if isinstance(allowed, list) and self.country not in allowed:
            return True
        return isinstance(blocked, list) and self.country in blocked

    async def _video_ids(self, playlist_id: str, only: str | None) -> list[str]:
        params = {"part": "snippet", "playlistId": playlist_id}
        if only is not None:
            params["videoId"] = only
        items = await self._all("/playlistItems", params)
        return [
            video_id
            for item in items
            if (
                video_id := _text(
                    _object(_object(item.get("snippet")).get("resourceId")).get("videoId")
                )
            )
        ]

    async def _all(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Every item of a list, page after page."""
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        token: str | None = None
        for _ in range(MAX_PAGES):
            asked = {**params, "maxResults": PAGE}
            if token is not None:
                asked["pageToken"] = token
            body = await self._call("GET", path, "read", params=asked)
            page = _items(body)
            items.extend(page)
            token = _text(body.get("nextPageToken"))
            if token is None:
                return items
            if not page or token in seen:
                raise _unknown()  # more was promised but there is no way to ask for it
            seen.add(token)
        raise _unknown()  # pages without end

    # ---- the one place that talks to YouTube

    async def _call(
        self,
        method: str,
        path: str,
        use: Use,
        *,
        params: dict[str, Any],
        body: dict[str, Any] | None = None,
        empty_ok: bool = False,
    ) -> dict[str, Any]:
        token = await self._signins.token("youtube")
        retried = False
        while True:
            charge = self._take(use)
            try:
                response = await self._http.request(
                    method,
                    f"{self._base}{path}",
                    params=params,
                    json=body,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except CANNOT_CONNECT:
                self._allowance.give_back(charge)
                raise NoConnection("YouTube") from None
            except (httpx.TransportError, httpx.DecodingError):  # includes timeouts
                # A write may have landed: "busy" makes the worker look before it writes again.
                raise ServiceError("busy", _BUSY) from None
            except httpx.HTTPError:
                raise _unknown() from None
            if (
                response.status_code != 401
                or retried
                or _reason(response) == "youtubeSignupRequired"
            ):
                break
            retried = True
            token = await self._signins.token("youtube", rejected=token)
        if not 200 <= response.status_code < 300:
            raise self._failure(response, use)
        return self._parsed(response, empty_ok)

    def _take(self, use: Use) -> Charge:
        if use == "search":
            return self._allowance.take_search()
        if use == "read":
            return self._allowance.take_read()
        return self._allowance.take_write()

    @staticmethod
    def _parsed(response: httpx.Response, empty_ok: bool) -> dict[str, Any]:
        if not response.content:
            if empty_ok:  # videos/rate answers without a body
                return {}
            raise _unknown()
        try:
            body = response.json()
        except ValueError:
            raise _unknown() from None
        if not isinstance(body, dict):
            raise _unknown()
        return body

    def _failure(self, response: httpx.Response, use: Use) -> ServiceError:
        """What a refused request means. YouTube's own words are never passed on."""
        status = response.status_code
        reason = _reason(response)
        log.warning("YouTube answered %s %s", status, reason or "")
        is_quota = reason in ("quotaExceeded", "dailyLimitExceeded")
        is_daily_limit = _is_daily_limit(response)
        if is_daily_limit and use == "search" and not is_quota:
            # Some searches still get through after this, so the worker decides when it is over.
            return ServiceError("busy", _SEARCH_LIMIT, daily_limit=True)
        if is_quota or is_daily_limit:
            self._allowance.mark_spent("searches" if use == "search" else "units")
            reset = self._allowance.next_reset().strftime("%Y-%m-%d %H:%M")
            return ServiceError("allowance", _ALLOWANCE.format(reset=reset))
        if (
            reason in ("rateLimitExceeded", "userRateLimitExceeded")
            or status == 429
            or status >= 500
        ):
            return ServiceError("busy", _BUSY)
        if reason in _BY_REASON:
            kind, message = _BY_REASON[reason]
            return ServiceError(kind, message)
        if status == 401:
            return ServiceError("signed_out", _BY_REASON["authError"][1])
        return ServiceError("unknown", "YouTube refused the request.")


def video_id_from_link(text: str) -> str | None:
    """The video ID in a YouTube or YouTube Music link, or in a bare ID."""
    text = text.strip()
    if _ID.fullmatch(text):
        return text
    try:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        host = (parts.hostname or "").lower()
        path = [segment for segment in parts.path.split("/") if segment]
        if parts.scheme.lower() not in ("http", "https"):
            return None
        if host == _SHORT_HOST:
            candidate = path[0] if path else ""
        elif host in _LINK_HOSTS and path == ["watch"]:
            candidate = parse_qs(parts.query).get("v", [""])[0]
        elif host in _LINK_HOSTS and len(path) >= 2 and path[0] in _LINK_PATHS:
            candidate = path[1]
        else:
            return None
    except ValueError:
        return None
    return candidate if _ID.fullmatch(candidate) else None


def playlist_title(name: str) -> str:
    """A title YouTube accepts: no angle brackets, one line, at most 150 characters."""
    words = name.replace("<", "").replace(">", "").split()
    return " ".join(words)[:MAX_TITLE].strip() or UNTITLED


def playlist_description(text: str) -> str:
    """A description YouTube accepts: no angle brackets, at most 5,000 bytes.

    When it has to be cut, the last line stays whole (it holds a reference code); the
    start is what loses text.
    """
    text = text.replace("<", "").replace(">", "")
    if len(text.encode()) <= MAX_DESCRIPTION_BYTES:
        return text
    head, newline, last = text.rstrip().rpartition("\n")
    room = MAX_DESCRIPTION_BYTES - len(last.encode()) - 1
    if not newline or room < 0:
        return _cut(last if newline else text, MAX_DESCRIPTION_BYTES)
    return _cut(head, room) + "\n" + last


def _cut(text: str, size: int) -> str:
    return text.encode()[:size].decode(errors="ignore")
