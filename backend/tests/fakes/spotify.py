"""Spotify's sign-in, token endpoint and library endpoints, backed by plain Python lists.

To extend: add data to the lists below (or with the `add_*` helpers) and routes in `routes()`.
Every answer follows Spotify's shapes, and a request above a page-size maximum is refused, so a
test also proves that the app asks for pages of the right size.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from fakes.base import FakeOAuth

API = "/v1"
NULL_ROW = object()  # in `likes` or a playlist's `items`: the whole row is null, not just its song
DEFAULT_ADDED_AT = "2024-05-06T07:08:09Z"


def song(
    spotify_id: str,
    title: str,
    artists: tuple[str, ...] = ("Test Artist",),
    album: str = "Test Album",
    duration_ms: int = 200_000,
) -> dict[str, Any]:
    """A track as Spotify writes it inside a like or a playlist entry."""
    return {
        "type": "track",
        "id": spotify_id,
        "name": title,
        "artists": [{"name": name} for name in artists],
        "album": {"name": album},
        "duration_ms": duration_ms,
        "is_local": False,
    }


def local_file(title: str, artist: str = "Home Recording") -> dict[str, Any]:
    """A file from the user's own computer: no ID."""
    return {
        "type": "track",
        "id": None,
        "name": title,
        "artists": [{"name": artist}],
        "album": {"name": ""},
        "duration_ms": 180_000,
        "is_local": True,
    }


def episode(spotify_id: str, title: str) -> dict[str, Any]:
    return {"type": "episode", "id": spotify_id, "name": title, "duration_ms": 1_800_000}


@dataclass
class FakePlaylist:
    id: str
    name: str
    owner_id: str
    description: str = ""
    owner_name: str | None = None
    # What each entry's `item` holds: a dict from `song`, `local_file` or `episode`, or None
    # for an entry whose song is no longer on Spotify.
    items: list[Any] = field(default_factory=list)
    items_status: int = 200  # set to 403 or 404 to refuse opening the songs


class FakeSpotify(FakeOAuth):
    def __init__(self, redirect_uri: str) -> None:
        self.account = {"id": "listener-1", "display_name": "Test Listener"}
        self.likes: list[tuple[str, Any]] = []  # (added_at, track), oldest first
        self.playlists: list[FakePlaylist] = []
        self.albums: list[dict[str, Any]] = []  # {"id", "name", "artists": [names]}
        self.shows: list[dict[str, Any]] = []  # {"id", "name", "publisher"}
        self.followed_artists: list[dict[str, Any]] = []  # {"id", "name"}
        # Called before each page of a list is answered, with the path and the offset asked
        # for. A test can change the data here to make it shift while it is being read.
        self.on_page: Callable[[str, int], None] | None = None
        self.total_error = 0  # added to every `total` it reports, to make it wrong
        self.break_artist_cursor = False  # says there is more but gives no cursor to follow
        self.refuses_everything = False  # as when the owner of the app has no Premium any more
        super().__init__(redirect_uri)

    # ---- data helpers

    def add_like(
        self, track: dict[str, Any] | None | object, added_at: str = DEFAULT_ADDED_AT
    ) -> Any:
        self.likes.append((added_at, track))
        return track

    def add_playlist(
        self,
        playlist_id: str,
        name: str,
        items: list[Any] | None = None,
        *,
        owner_id: str | None = None,
        description: str = "",
        owner_name: str | None = None,
    ) -> FakePlaylist:
        playlist = FakePlaylist(
            playlist_id,
            name,
            owner_id or self.account["id"],
            description,
            owner_name,
            list(items or []),
        )
        self.playlists.append(playlist)
        return playlist

    def add_album(self, album_id: str | None, name: str, *artists: str) -> None:
        self.albums.append({"id": album_id, "name": name, "artists": list(artists)})

    def add_show(self, show_id: str | None, name: str | None, publisher: str = "") -> None:
        self.shows.append({"id": show_id, "name": name, "publisher": publisher})

    def add_followed_artist(self, artist_id: str | None, name: str) -> None:
        self.followed_artists.append({"id": artist_id, "name": name})

    # ---- routes

    def routes(self) -> list[Route]:
        return [
            Route("/authorize", self.authorize),
            Route("/api/token", self.token, methods=["POST"]),
            Route(f"{API}/me", self.me),
            Route(f"{API}/me/tracks", self.liked),
            Route(f"{API}/me/playlists", self.playlist_list),
            Route(API + "/playlists/{playlist_id}/items", self.playlist_items),
            Route(f"{API}/me/albums", self.saved_albums),
            Route(f"{API}/me/shows", self.saved_shows),
            Route(f"{API}/me/following", self.following),
        ]

    @staticmethod
    def _unauthorized() -> Response:
        return JSONResponse({"error": {"status": 401, "message": "Invalid access token"}}, 401)

    def next_error(self, path: str) -> Response | None:
        if self.refuses_everything and path.startswith("/v1/"):
            message = "Active premium subscription required for the owner of the app."
            return JSONResponse({"error": {"status": 403, "message": message}}, 403)
        return super().next_error(path)

    async def me(self, request: Request) -> Response:
        if not self.bearer_ok(request):
            return self._unauthorized()
        return JSONResponse(self.account)

    def _page(self, request: Request, rows: list[Any], maximum: int) -> Response | dict[str, Any]:
        """One page of `rows` by offset and limit, in Spotify's paging object."""
        if not self.bearer_ok(request):
            return self._unauthorized()
        limit = int(request.query_params.get("limit", "20"))
        offset = int(request.query_params.get("offset", "0"))
        if not 1 <= limit <= maximum:
            return JSONResponse({"error": {"status": 400, "message": "Invalid limit"}}, 400)
        more = offset + limit < len(rows)
        return {
            "items": rows[offset : offset + limit],
            "limit": limit,
            "offset": offset,
            "total": len(rows) + self.total_error,
            "next": f"{request.url.path}?offset={offset + limit}&limit={limit}" if more else None,
        }

    def _before_page(self, request: Request) -> None:
        """Let a test change the data just before a page is built."""
        if self.on_page is not None:
            self.on_page(request.url.path, int(request.query_params.get("offset", "0")))

    def _paged(self, request: Request, rows: list[Any], maximum: int) -> Response:
        page = self._page(request, rows, maximum)
        return page if isinstance(page, Response) else JSONResponse(page)

    async def liked(self, request: Request) -> Response:
        self._before_page(request)
        newest_first = [
            None if track is NULL_ROW else {"added_at": added_at, "track": track}
            for added_at, track in reversed(self.likes)
        ]
        return self._paged(request, newest_first, 50)

    async def playlist_list(self, request: Request) -> Response:
        self._before_page(request)
        rows = [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "owner": {"id": p.owner_id, "display_name": p.owner_name},
                "items": {"total": len(p.items)},
            }
            for p in self.playlists
        ]
        return self._paged(request, rows, 50)

    async def playlist_items(self, request: Request) -> Response:
        if not self.bearer_ok(request):
            return self._unauthorized()
        playlist = next(
            (p for p in self.playlists if p.id == request.path_params["playlist_id"]), None
        )
        if playlist is None:
            return JSONResponse({"error": {"status": 404, "message": "Not found"}}, 404)
        if playlist.items_status != 200:
            status = playlist.items_status
            return JSONResponse({"error": {"status": status, "message": "Refused"}}, status)
        self._before_page(request)
        rows = [
            None
            if item is NULL_ROW
            else {"added_at": DEFAULT_ADDED_AT, "added_by": {"id": playlist.owner_id}, "item": item}
            for item in playlist.items
        ]
        return self._paged(request, rows, 100)

    async def saved_albums(self, request: Request) -> Response:
        self._before_page(request)
        rows = [
            {
                "added_at": DEFAULT_ADDED_AT,
                "album": {
                    "id": a["id"],
                    "name": a["name"],
                    "artists": [{"name": name} for name in a["artists"]],
                },
            }
            for a in self.albums
        ]
        return self._paged(request, rows, 50)

    async def saved_shows(self, request: Request) -> Response:
        self._before_page(request)
        rows = [{"added_at": DEFAULT_ADDED_AT, "show": dict(show)} for show in self.shows]
        return self._paged(request, rows, 50)

    async def following(self, request: Request) -> Response:
        """Followed artists use a cursor (`after`), not an offset."""
        if not self.bearer_ok(request):
            return self._unauthorized()
        query = request.query_params
        limit = int(query.get("limit", "20"))
        if query.get("type") != "artist" or not 1 <= limit <= 50:
            return JSONResponse({"error": {"status": 400, "message": "Bad request"}}, 400)
        ids = [a["id"] for a in self.followed_artists]
        after_id = query.get("after")
        start = ids.index(after_id) + 1 if after_id is not None and after_id in ids else 0
        rows = self.followed_artists[start : start + limit]
        more = start + limit < len(ids)
        after = rows[-1]["id"] if rows else None
        return JSONResponse(
            {
                "artists": {
                    "items": [dict(row) for row in rows],
                    "limit": limit,
                    "total": len(ids) + self.total_error,
                    "cursors": {"after": after if more and not self.break_artist_cursor else None},
                    "next": f"{request.url.path}?type=artist&after={after}" if more else None,
                }
            }
        )
