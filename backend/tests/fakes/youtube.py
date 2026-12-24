import html
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from fakes.base import FakeOAuth

YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube"
API = "/youtube/v3"
MAX_IDS = 50
MAX_PAGE = 50
MAX_TITLE = 150
MAX_DESCRIPTION_BYTES = 5_000
SEARCH_COST = 100  # units on the real YouTube; Segue counts searches on their own
READ_COST = 1
WRITE_COST = 50
DAY_ZONE = ZoneInfo("America/Los_Angeles")  # YouTube's days start at midnight there
PROJECT_NUMBER = "000000000000"  # the user's Google project, which YouTube names in some errors
_WORD = re.compile(r"\w+")


class SimulatedCrash(BaseException):
    """The process dies here. A BaseException, so that no `except Exception` can swallow it."""


def youtube_error(status: int, reason: str) -> dict[str, Any]:
    """The body Google's APIs send with an error."""
    return {
        "error": {
            "code": status,
            "message": "The request failed.",
            "errors": [{"reason": reason, "domain": "youtube.api"}],
        }
    }


def daily_limit_error() -> dict[str, Any]:
    """The body YouTube sends, with status 429, when the day's searches run out."""
    message = (
        "Quota exceeded for quota metric 'Search Queries' and limit 'Search Queries per day' of "
        f"service 'youtube.googleapis.com' for consumer 'project_number:{PROJECT_NUMBER}'."
    )
    return {
        "error": {
            "code": 429,
            "message": message,
            "errors": [{"message": message, "domain": "global", "reason": "rateLimitExceeded"}],
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": "RATE_LIMIT_EXCEEDED",
                    "domain": "googleapis.com",
                    "metadata": {
                        "quota_metric": "youtube.googleapis.com/search_list",
                        "quota_limit": "defaultSearchListPerDayPerProject",
                        "quota_limit_value": "100",
                        "quota_unit": "1/d/{project}",
                        "quota_location": "global",
                        "window_start_time": "1798099200",
                        "service": "youtube.googleapis.com",
                        "consumer": f"projects/{PROJECT_NUMBER}",
                    },
                },
                {
                    "@type": "type.googleapis.com/google.rpc.Help",
                    "links": [
                        {
                            "description": "Request a higher quota limit.",
                            "url": "https://cloud.google.com/docs/quotas/help/request_increase",
                        }
                    ],
                },
            ],
        }
    }


@dataclass
class FakeVideo:
    """A video as YouTube knows it. Texts are plain; only search answers escape them."""

    id: str
    title: str
    channel: str = "Test Channel"
    description: str = ""
    duration: str = "PT3M30S"  # ISO 8601; "P0D" for a live stream
    privacy: str = "public"
    upload_status: str = "processed"
    live: str = "none"  # none, live, upcoming or completed
    allowed: set[str] | None = None  # watchable only in these countries
    blocked: set[str] | None = None  # watchable everywhere except these countries


@dataclass
class FakeItem:
    id: str
    video_id: str


@dataclass
class FakePlaylist:
    id: str
    title: str
    description: str = ""
    privacy: str = "private"
    items: list[FakeItem] = field(default_factory=list)  # in playlist order; repeats allowed


@dataclass
class _CannedAnswer:
    endpoint: str
    status: int
    content: (
        Any  # bytes are sent as they are; anything else as JSON; a function gets the call number
    )
    headers: dict[str, str]
    times: int
    calls: int = 0


@dataclass
class _QueuedError:
    endpoint: str
    status: int
    reason: str
    message: str
    times: int


@dataclass
class _SearchLimit:
    after: int
    refusals: Sequence[bool]
    day: date | None = None
    asked: int = 0  # searches on that day

    def refuses_next(self, today: date) -> bool:
        if today != self.day:
            self.day, self.asked = today, 0
        place = self.asked - self.after
        self.asked += 1
        return place >= 0 and (place >= len(self.refusals) or self.refusals[place])


class FakeYouTube(FakeOAuth):
    """Google's sign-in endpoints plus a small YouTube Data API in memory.

    Fill it with `add_video`, `add_playlist` and `likes`; read back `playlists`, `likes`
    and the usage counters. It refuses what the real API refuses: more than 50 IDs or
    results, a bad position, a title over 150 characters, `<` or `>` in a title or description,
    an unknown video or playlist, a full playlist.

    Usage is counted the way the allowance counts it: `searches` for `search.list`,
    `read_units` (1 each) for other reads, `write_units` (50 each) for writes. A request that
    is refused for a queued error, a bad token or a disabled API costs nothing here.

    Search matches every word of the query in title, channel and description, in the order
    the videos were added, and shows a video whatever its privacy, region or state (the real
    search lags behind `videos.list`). Its texts have HTML entities; `videos.list` has none.

    `fail_next_call("playlistItems.insert", 500, "backendError")` queues an error for the next
    call of one endpoint. Endpoints: search.list, videos.list, videos.getRating, videos.rate,
    playlists.list, playlists.insert, playlistItems.list, playlistItems.insert.

    `limit_searches` makes the searches of each day run out the way they really do.
    """

    requires_offline_consent = True

    def __init__(self, redirect_uri: str, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self.channel: dict[str, str] | None = {"id": "UC-test-channel", "title": "Test Channel"}
        self.api_enabled = True
        self.videos: dict[str, FakeVideo] = {}
        self.likes: set[str] = set()
        self.like_order: list[str] = []  # in the order they were first liked
        self.playlists: dict[str, FakePlaylist] = {}
        self.playlist_limit = 5_000
        self.page_size = MAX_PAGE  # lower it to make short lists take several pages
        self.searches = 0
        self.read_units = 0
        self.write_units = 0
        self._queued: list[_QueuedError] = []
        self._canned: list[_CannedAnswer] = []
        self._search_limit: _SearchLimit | None = None
        self._lose_answer = False
        self._crash: tuple[int, Literal["before", "after"]] | None = None
        self._crash_after = False
        self.writes_applied = 0  # accepted writes of all three kinds
        self._counter = 0
        super().__init__(redirect_uri)

    def add_video(self, video: FakeVideo) -> FakeVideo:
        self.videos[video.id] = video
        return video

    def add_playlist(
        self, title: str, description: str = "", video_ids: tuple[str, ...] = ()
    ) -> FakePlaylist:
        playlist = FakePlaylist(self._new_id("PL"), title, description)
        playlist.items = [FakeItem(self._new_id("PI"), video_id) for video_id in video_ids]
        self.playlists[playlist.id] = playlist
        return playlist

    def fail_next_call(
        self,
        endpoint: str,
        status: int,
        reason: str,
        *,
        times: int = 1,
        message: str = "The request failed.",
    ) -> None:
        """Answer the next `times` calls of this endpoint with this error."""
        self._queued.append(_QueuedError(endpoint, status, reason, message, times))

    def answer_next_call(
        self,
        endpoint: str,
        content: Any,
        *,
        status: int = 200,
        times: int = 1,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Answer the next `times` calls of this endpoint with this body instead of the real one.

        The call is counted as a normal one. `content` is sent as JSON, unless it is bytes
        (sent as they are, for bodies that are not JSON) or a function of the call number
        (0, 1, ...) that returns the JSON body.
        """
        self._canned.append(_CannedAnswer(endpoint, status, content, headers or {}, times))

    def limit_searches(self, after: int, refusals: Sequence[bool] = ()) -> None:
        """Let the searches of every day run out bit by bit.

        On each day the first `after` searches get through. Then `refusals` tells for one search
        after the other whether it is refused, and after that all are, until midnight in
        California. A refused search is counted in `searches`, as the real YouTube seems to do.
        """
        self._search_limit = _SearchLimit(after, refusals)

    def lose_next_answer(self) -> None:
        """Apply the next write that is accepted, then fail the call with a read timeout.

        The write is in the fake's state and its cost is counted, as when YouTube did the
        work but the answer never arrived.
        """
        self._lose_answer = True

    def crash_on(self, write_number: int, when: Literal["before", "after"]) -> None:
        """Raise SimulatedCrash once, at the given accepted write (1, 2, ...).

        Likes, playlists and playlist entries are counted together. "before" raises before the
        write changes anything; "after" raises when the change is stored, before any answer.
        """
        self._crash = (write_number, when)

    def _accepting(self) -> None:
        """Called by each write that is accepted, just before it changes something."""
        self.writes_applied += 1
        if self._crash is not None and self._crash[0] == self.writes_applied:
            when = self._crash[1]
            self._crash = None
            if when == "before":
                self.writes_applied -= 1  # it did not happen
                raise SimulatedCrash
            self._crash_after = True

    def _landed(self) -> None:
        if self._crash_after:
            self._crash_after = False
            raise SimulatedCrash
        if self._lose_answer:
            self._lose_answer = False
            raise httpx.ReadTimeout("the answer was lost")

    def _new_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter:06d}"

    def routes(self) -> list[Route]:
        return [
            Route("/o/oauth2/v2/auth", self.authorize),
            Route("/token", self.token, methods=["POST"]),
            Route("/revoke", self.revoke, methods=["POST"]),
            Route(f"{API}/channels", self.channels),
            Route(f"{API}/search", self.search),
            Route(f"{API}/videos", self.videos_list),
            Route(f"{API}/videos/getRating", self.get_rating),
            Route(f"{API}/videos/rate", self.rate, methods=["POST"]),
            Route(f"{API}/playlists", self.playlists_route, methods=["GET", "POST"]),
            Route(f"{API}/playlistItems", self.playlist_items_route, methods=["GET", "POST"]),
        ]

    def scope_problem(self, scope: str) -> str | None:
        return None if YOUTUBE_SCOPE in scope.split() else "invalid_scope"

    async def revoke(self, request: Request) -> Response:
        form: dict[str, str] = request.state.form
        if self.refresh_tokens.pop(form.get("token", ""), None) is None:
            return JSONResponse({"error": "invalid_token"}, 400)
        return JSONResponse({})

    async def channels(self, request: Request) -> Response:
        if not self.bearer_ok(request):
            return JSONResponse(youtube_error(401, "authError"), 401)
        if not self.api_enabled:
            return JSONResponse(youtube_error(403, "accessNotConfigured"), 403)
        if self.channel is None:
            return JSONResponse({"items": []})
        snippet = {"title": self.channel["title"]}
        return JSONResponse({"items": [{"id": self.channel["id"], "snippet": snippet}]})

    # ---- the Data API ------------------------------------------------------------------

    def _begin(self, request: Request, endpoint: str, kind: str) -> Response | None:
        """The token, API and queued-error checks; then the call is counted."""
        if not self.bearer_ok(request):
            return _refuse(401, "authError")
        if not self.api_enabled:
            return _refuse(403, "accessNotConfigured")
        for queued in self._queued:
            if queued.endpoint == endpoint:
                queued.times -= 1
                if queued.times <= 0:
                    self._queued.remove(queued)
                return _refuse(queued.status, queued.reason, queued.message)
        if kind == "search":
            self.searches += 1
        elif kind == "read":
            self.read_units += READ_COST
        else:
            self.write_units += WRITE_COST
        for canned in self._canned:
            if canned.endpoint == endpoint:
                number = canned.calls
                canned.calls += 1
                if canned.calls >= canned.times:
                    self._canned.remove(canned)
                content = canned.content
                if callable(content):
                    content = content(number)
                body = content if isinstance(content, bytes) else json.dumps(content).encode()
                headers = {"content-type": "application/json", **canned.headers}
                return Response(body, canned.status, headers)
        return None

    @staticmethod
    def _parts(request: Request, allowed: set[str]) -> set[str] | Response:
        """`part` is required, and names only parts this endpoint has."""
        parts = {part for part in request.query_params.get("part", "").split(",") if part}
        if not parts or not parts <= allowed:
            return _refuse(400, "badRequest", "part is missing or wrong.")
        return parts

    def _page(
        self, request: Request, rows: list[Any]
    ) -> tuple[list[Any], dict[str, Any]] | Response:
        """One page of `rows` and the paging fields of the answer."""
        query = request.query_params
        size = _whole(query.get("maxResults", "5"))
        if size is None or not 0 <= size <= MAX_PAGE:
            return _refuse(400, "badRequest", "maxResults must be 0 to 50.")
        size = min(size, self.page_size)
        token = query.get("pageToken")
        start = 0
        if token is not None:
            offset = _whole(token.removeprefix("p")) if token.startswith("p") else None
            if offset is None or offset > len(rows):
                return _refuse(400, "invalidPageToken")
            start = offset
        page = rows[start : start + size]
        paging: dict[str, Any] = {"pageInfo": {"totalResults": len(rows), "resultsPerPage": size}}
        if start + size < len(rows):
            paging["nextPageToken"] = f"p{start + size}"
        return page, paging

    async def search(self, request: Request) -> Response:
        if (refused := self._begin(request, "search.list", "search")) is not None:
            return refused
        today = self._clock().astimezone(DAY_ZONE).date()
        if self._search_limit is not None and self._search_limit.refuses_next(today):
            return JSONResponse(daily_limit_error(), 429)
        if isinstance(self._parts(request, {"snippet"}), Response):
            return _refuse(400, "badRequest", "part is missing or wrong.")
        query = request.query_params
        if query.get("type") != "video":
            return _refuse(400, "badRequest", "Only videos can be searched here.")
        wanted = set(_WORD.findall(query.get("q", "").lower()))
        found = [
            video
            for video in self.videos.values()
            if wanted
            <= set(_WORD.findall(f"{video.title} {video.channel} {video.description}".lower()))
        ]
        paged = self._page(request, found)
        if isinstance(paged, Response):
            return paged
        page, paging = paged
        items = [
            {
                "id": {"kind": "youtube#video", "videoId": video.id},
                "snippet": {
                    "title": _entities(video.title),
                    "channelTitle": _entities(video.channel),
                    "description": _entities(video.description),
                },
            }
            for video in page
        ]
        return JSONResponse({"kind": "youtube#searchListResponse", **paging, "items": items})

    def _ids(self, request: Request) -> list[str] | Response:
        ids = [part for part in request.query_params.get("id", "").split(",") if part]
        if not ids:
            return _refuse(400, "badRequest", "id is required.")
        if len(ids) > MAX_IDS:
            return _refuse(400, "badRequest", "At most 50 ids.")
        return ids

    async def videos_list(self, request: Request) -> Response:
        if (refused := self._begin(request, "videos.list", "read")) is not None:
            return refused
        parts = self._parts(request, {"id", "snippet", "contentDetails", "status"})
        if isinstance(parts, Response):
            return parts
        if "maxResults" in request.query_params:
            return _refuse(400, "badRequest", "maxResults cannot be used with id.")
        ids = self._ids(request)
        if isinstance(ids, Response):
            return ids
        items = [_video_item(self.videos[i], parts) for i in ids if i in self.videos]
        return JSONResponse({"kind": "youtube#videoListResponse", "items": items})

    async def get_rating(self, request: Request) -> Response:
        if (refused := self._begin(request, "videos.getRating", "read")) is not None:
            return refused
        ids = self._ids(request)
        if isinstance(ids, Response):
            return ids
        items = [
            {"videoId": i, "rating": "like" if i in self.likes else "none"} for i in ids
        ]  # one item per ID asked for, "none" for a video that does not exist
        return JSONResponse({"kind": "youtube#videoGetRatingResponse", "items": items})

    async def rate(self, request: Request) -> Response:
        if (refused := self._begin(request, "videos.rate", "write")) is not None:
            return refused
        video_id = request.query_params.get("id", "")
        rating = request.query_params.get("rating")
        if rating not in ("like", "dislike", "none"):
            return _refuse(400, "badRequest", "rating is wrong.")
        if video_id not in self.videos:
            return _refuse(404, "videoNotFound")
        self._accepting()
        if rating == "like":
            if video_id not in self.likes:
                self.like_order.append(video_id)
            self.likes.add(video_id)
        else:
            self.likes.discard(video_id)
        self._landed()
        return Response(status_code=204)

    async def playlists_route(self, request: Request) -> Response:
        if request.method == "POST":
            return await self._insert_playlist(request)
        if (refused := self._begin(request, "playlists.list", "read")) is not None:
            return refused
        parts = self._parts(request, {"id", "snippet", "contentDetails", "status"})
        if isinstance(parts, Response):
            return parts
        if request.query_params.get("mine") != "true":
            return _refuse(400, "badRequest", "Only mine=true is supported.")
        paged = self._page(request, list(self.playlists.values()))
        if isinstance(paged, Response):
            return paged
        page, paging = paged
        everything = {
            "snippet": lambda p: {"title": p.title, "description": p.description},
            "contentDetails": lambda p: {"itemCount": len(p.items)},
            "status": lambda p: {"privacyStatus": p.privacy},
        }
        items = [
            {
                "id": playlist.id,
                **{n: make(playlist) for n, make in everything.items() if n in parts},
            }
            for playlist in page
        ]
        return JSONResponse({"kind": "youtube#playlistListResponse", **paging, "items": items})

    async def _insert_playlist(self, request: Request) -> Response:
        if (refused := self._begin(request, "playlists.insert", "write")) is not None:
            return refused
        if isinstance(self._parts(request, {"snippet", "status"}), Response):
            return _refuse(400, "badRequest", "part is missing or wrong.")
        body = await request.json()
        snippet = body.get("snippet") or {}
        title = snippet.get("title")
        description = snippet.get("description", "")
        privacy = (body.get("status") or {}).get("privacyStatus", "private")
        if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
            return _refuse(400, "invalidPlaylistSnippet", "The title is wrong.")
        if not isinstance(description, str) or len(description.encode()) > MAX_DESCRIPTION_BYTES:
            return _refuse(400, "invalidPlaylistSnippet", "The description is too long.")
        if any(mark in title + description for mark in "<>"):
            return _refuse(400, "invalidPlaylistSnippet", "Brackets are not allowed.")
        if privacy not in ("private", "public", "unlisted"):
            return _refuse(400, "badRequest", "privacyStatus is wrong.")
        self._accepting()
        playlist = FakePlaylist(self._new_id("PL"), title, description, privacy)
        self.playlists[playlist.id] = playlist
        self._landed()
        return JSONResponse(
            {"id": playlist.id, "snippet": {"title": title, "description": description}}
        )

    async def playlist_items_route(self, request: Request) -> Response:
        if request.method == "POST":
            return await self._insert_item(request)
        if (refused := self._begin(request, "playlistItems.list", "read")) is not None:
            return refused
        parts = self._parts(request, {"id", "snippet", "contentDetails", "status"})
        if isinstance(parts, Response):
            return parts
        playlist = self.playlists.get(request.query_params.get("playlistId", ""))
        if playlist is None:
            return _refuse(404, "playlistNotFound")
        only = request.query_params.get("videoId")
        rows = [
            (position, item)
            for position, item in enumerate(playlist.items)
            if only is None or item.video_id == only
        ]
        paged = self._page(request, rows)
        if isinstance(paged, Response):
            return paged
        page, paging = paged
        items = [_item_json(playlist, item, position, parts) for position, item in page]
        return JSONResponse({"kind": "youtube#playlistItemListResponse", **paging, "items": items})

    async def _insert_item(self, request: Request) -> Response:
        if (refused := self._begin(request, "playlistItems.insert", "write")) is not None:
            return refused
        if isinstance(self._parts(request, {"snippet", "contentDetails", "status"}), Response):
            return _refuse(400, "badRequest", "part is missing or wrong.")
        snippet = (await request.json()).get("snippet") or {}
        playlist = self.playlists.get(snippet.get("playlistId", ""))
        if playlist is None:
            return _refuse(404, "playlistNotFound")
        video_id = (snippet.get("resourceId") or {}).get("videoId")
        if video_id not in self.videos:
            return _refuse(404, "videoNotFound")
        position = snippet.get("position", len(playlist.items))
        if (
            isinstance(position, bool)
            or not isinstance(position, int)
            or not 0 <= position <= len(playlist.items)
        ):
            return _refuse(400, "invalidValue", "The position is wrong.")
        if len(playlist.items) >= self.playlist_limit:
            return _refuse(403, "playlistContainsMaximumNumberOfVideos")
        self._accepting()
        item = FakeItem(self._new_id("PI"), video_id)
        playlist.items.insert(position, item)  # the same video may be there already
        self._landed()
        return JSONResponse(_item_json(playlist, item, position, {"snippet"}))


def _refuse(status: int, reason: str, message: str = "The request failed.") -> Response:
    body = youtube_error(status, reason)
    body["error"]["message"] = message
    return JSONResponse(body, status)


def _whole(text: str) -> int | None:
    return int(text) if text.isascii() and text.isdigit() else None


def _entities(text: str) -> str:
    return html.escape(text).replace("&#x27;", "&#39;")


def _item_json(
    playlist: FakePlaylist, item: FakeItem, position: int, parts: set[str]
) -> dict[str, Any]:
    out: dict[str, Any] = {"id": item.id}
    if "snippet" in parts:
        out["snippet"] = {
            "playlistId": playlist.id,
            "position": position,
            "resourceId": {"kind": "youtube#video", "videoId": item.video_id},
        }
    if "contentDetails" in parts:
        out["contentDetails"] = {"videoId": item.video_id}
    return out


def _video_item(video: FakeVideo, parts: set[str]) -> dict[str, Any]:
    item: dict[str, Any] = {"kind": "youtube#video", "id": video.id}
    if "snippet" in parts:
        item["snippet"] = {
            "title": video.title,
            "channelTitle": video.channel,
            "description": video.description,
            "liveBroadcastContent": video.live,
        }
    if "contentDetails" in parts:
        details: dict[str, Any] = {"duration": video.duration}
        if video.allowed is not None:
            details["regionRestriction"] = {"allowed": sorted(video.allowed)}
        elif video.blocked is not None:
            details["regionRestriction"] = {"blocked": sorted(video.blocked)}
        item["contentDetails"] = details
    if "status" in parts:
        item["status"] = {"privacyStatus": video.privacy, "uploadStatus": video.upload_status}
    return item
