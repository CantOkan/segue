"""Reads the signed-in user's Spotify library: likes, playlists, albums, podcasts, artists."""

import hashlib
import html
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from segue.clock import Sleep
from segue.config import Settings
from segue.errors import ServiceError
from segue.signin import SignIns
from segue.sources.base import ByHand, Library, ReadList, Source, SourceSong

log = logging.getLogger(__name__)

LIKES_PAGE = 50
PLAYLISTS_PAGE = 50
ITEMS_PAGE = 100
OTHER_PAGE = 50
MAX_TRIES = 5
LONGEST_WAIT = 120  # seconds of Retry-After beyond which the read stops
DEFAULT_WAIT = 2
LIKED_ID = "liked"
LIKED_NAME = "Liked Songs"


class _NotOpenable(Exception):
    """Spotify refused (403) or does not know (404) one playlist's songs."""


def _busy() -> ServiceError:
    return ServiceError("busy", "Spotify is busy right now. Try again in a little while.")


def _unknown() -> ServiceError:
    return ServiceError("unknown", "Spotify answered in a way this app does not understand.")


def _key(*parts: object) -> str:
    """A stable key from what identifies an item. Never changes between reads."""
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
    return f"{parts[0]}:{digest[:32]}"


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _objects(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _names(value: Any) -> tuple[str, ...]:
    return tuple(name for item in _objects(value) if (name := _text(item.get("name"))))


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


class Spotify(Source):
    def __init__(
        self, settings: Settings, sign_ins: SignIns, http: httpx.AsyncClient, sleep: Sleep
    ) -> None:
        self._base = settings.spotify_api_url
        self._sign_ins = sign_ins
        self._http = http
        self._sleep = sleep

    async def read(self, progress: Callable[[str], None]) -> Library:
        account = await self._json(await self._get("/me", {}))
        account_id = _text(account.get("id"))
        if account_id is None:
            raise _unknown()
        lists: list[ReadList] = []
        by_hand: dict[str, ByHand] = {}

        def add_by_hand(items: list[ByHand]) -> None:
            for item in items:
                by_hand.setdefault(item.key, item)

        liked, gone = await self._read_likes(progress)
        lists.append(liked)
        add_by_hand(gone)
        await self._read_playlists(progress, account_id, lists, add_by_hand)
        add_by_hand(await self._read_albums(progress))
        add_by_hand(await self._read_shows(progress))
        add_by_hand(await self._read_artists(progress))
        return Library(tuple(lists), tuple(by_hand.values()))

    # ---- likes and playlists

    async def _read_likes(self, progress: Callable[[str], None]) -> tuple[ReadList, list[ByHand]]:
        items: list[dict[str, Any]] = []
        async for page in self._pages("/me/tracks", {}, LIKES_PAGE):
            items.extend(_objects(page.get("items")))
            progress(f"Reading liked songs: {len(items):,} of {_total(page, len(items)):,}")
        songs, by_hand = self._sort_items(LIKED_ID, LIKED_NAME, items, "track")
        # Spotify lists the newest like first, and a like can move to the next page while the
        # read is going on: keep the first time each one was seen.
        unique = {song.spotify_id: song for song in songs}
        return ReadList(
            "liked", LIKED_ID, LIKED_NAME, "", "yes", tuple(reversed(unique.values()))
        ), by_hand

    async def _read_playlists(
        self,
        progress: Callable[[str], None],
        account_id: str,
        lists: list[ReadList],
        add_by_hand: Callable[[list[ByHand]], None],
    ) -> None:
        found: dict[str, dict[str, Any]] = {}
        async for page in self._pages("/me/playlists", {}, PLAYLISTS_PAGE):
            for row in _objects(page.get("items")):
                if (playlist_id := _text(row.get("id"))) is not None:
                    found.setdefault(playlist_id, row)
            progress(f"Finding your playlists: {len(found):,} of {_total(page, len(found)):,}")
        for number, (playlist_id, row) in enumerate(found.items(), start=1):
            name = _text(row.get("name")) or "Untitled playlist"
            description = html.unescape(row.get("description") or "")
            owner: dict[str, Any] = row["owner"] if isinstance(row.get("owner"), dict) else {}
            owner_id = _text(owner.get("id"))
            if owner_id == account_id:
                movable = "yes"
            elif owner_id == "spotify":
                movable = "made_by_spotify"
            else:
                movable = "made_by_other"
            if movable != "yes":
                who = (
                    "Spotify"
                    if movable == "made_by_spotify"
                    else (_text(owner.get("display_name")) or owner_id or "someone else")
                )
                add_by_hand(
                    [ByHand("playlist", name, f"Made by {who}", _key("playlist", playlist_id))]
                )
                lists.append(ReadList("playlist", playlist_id, name, description, movable, ()))
                continue
            label = f"playlist {number} of {len(found)}"
            try:
                items = await self._read_playlist_items(progress, playlist_id, name, label)
            except _NotOpenable:
                add_by_hand(
                    [
                        ByHand(
                            "playlist",
                            name,
                            "This playlist could not be opened",
                            _key("playlist", playlist_id),
                        )
                    ]
                )
                continue
            songs, by_hand = self._sort_items(playlist_id, name, items, "item", progress)
            add_by_hand(by_hand)
            lists.append(
                ReadList("playlist", playlist_id, name, description, movable, tuple(songs))
            )

    async def _read_playlist_items(
        self, progress: Callable[[str], None], playlist_id: str, name: str, label: str
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        path = f"/playlists/{playlist_id}/items"
        async for page in self._pages(path, {}, ITEMS_PAGE, openable=True):
            items.extend(_objects(page.get("items")))
            progress(f"Reading {name} ({label}): {len(items):,} of {_total(page, len(items)):,}")
        return items

    def _sort_items(
        self,
        list_id: str,
        list_name: str,
        items: list[dict[str, Any]],
        field: str,
        progress: Callable[[str], None] | None = None,
    ) -> tuple[list[SourceSong], list[ByHand]]:
        """Songs to move, and whatever else was in the list goes to the by-hand list."""
        songs: list[SourceSong] = []
        by_hand: list[ByHand] = []
        seen: dict[tuple[str, ...], int] = {}  # how many times this was seen in this list
        gone = local = episodes = 0

        def nth(*what: str) -> int:
            seen[what] = seen.get(what, 0) + 1
            return seen[what]

        for row in items:
            thing = row.get(field)
            added_at = _moment(row.get("added_at"))
            if isinstance(thing, dict) and thing.get("type") == "episode":
                title = _text(thing.get("name")) or "An episode"
                episode_id = _text(thing.get("id")) or title
                key = _key("episode", list_id, episode_id, nth("episode", episode_id))
                by_hand.append(ByHand("episode", title, f"Podcast episode in {list_name}", key))
                episodes += 1
            elif isinstance(thing, dict) and thing.get("is_local") is True:
                title = _text(thing.get("name")) or "A local file"
                artists = _names(thing.get("artists"))
                key = _key("local", list_id, title, artists, nth("local", title, *artists))
                by_hand.append(ByHand("song", title, f"Local file in {list_name}", key))
                local += 1
            elif isinstance(thing, dict) and _text(thing.get("id")) and _text(thing.get("name")):
                album = thing.get("album")
                duration = thing.get("duration_ms")
                songs.append(
                    SourceSong(
                        str(thing["id"]),
                        str(thing["name"]),
                        _names(thing.get("artists")),
                        (_text(album.get("name")) or "") if isinstance(album, dict) else "",
                        duration if isinstance(duration, int) else 0,
                        added_at,
                    )
                )
            else:
                gone += 1
                key = _key("song", list_id, "gone", gone)
                by_hand.append(
                    ByHand("song", "A song that is no longer on Spotify", f"In {list_name}", key)
                )
        if progress is not None:
            if gone:
                progress(
                    f"{_plural(gone, 'entry', 'entries')} in {list_name} "
                    f"{'is' if gone == 1 else 'are'} no longer on Spotify"
                )
            if local:
                what = _plural(local, "local file", "local files")
                progress(f"{what} in {list_name} must be moved by hand")
            if episodes:
                what = _plural(episodes, "podcast episode", "podcast episodes")
                progress(f"{what} in {list_name} must be moved by hand")
        return songs, by_hand

    # ---- things that are always moved by hand

    async def _read_albums(self, progress: Callable[[str], None]) -> list[ByHand]:
        found: list[ByHand] = []
        async for page in self._pages("/me/albums", {}, OTHER_PAGE):
            for row in _objects(page.get("items")):
                album = row.get("album")
                if isinstance(album, dict) and (album_id := _text(album.get("id"))):
                    name = _text(album.get("name")) or "An album"
                    artists = ", ".join(_names(album.get("artists")))
                    found.append(ByHand("album", name, artists, _key("album", album_id)))
            progress(f"Reading saved albums: {len(found):,} of {_total(page, len(found)):,}")
        return found

    async def _read_shows(self, progress: Callable[[str], None]) -> list[ByHand]:
        found: list[ByHand] = []
        async for page in self._pages("/me/shows", {}, OTHER_PAGE):
            for row in _objects(page.get("items")):
                show = row.get("show")
                if isinstance(show, dict) and (show_id := _text(show.get("id"))):
                    name = _text(show.get("name")) or "A podcast"
                    found.append(
                        ByHand(
                            "podcast",
                            name,
                            _text(show.get("publisher")) or "",
                            _key("podcast", show_id),
                        )
                    )
            progress(f"Reading saved podcasts: {len(found):,} of {_total(page, len(found)):,}")
        return found

    async def _read_artists(self, progress: Callable[[str], None]) -> list[ByHand]:
        """Followed artists page by a cursor (`after`), not by offset."""
        found: list[ByHand] = []
        after: str | None = None
        while True:
            params: dict[str, Any] = {"type": "artist", "limit": OTHER_PAGE}
            if after:
                params["after"] = after
            body = await self._json(await self._get("/me/following", params))
            artists = body.get("artists")
            if not isinstance(artists, dict):
                raise _unknown()
            for artist in _objects(artists.get("items")):
                if artist_id := _text(artist.get("id")):
                    name = _text(artist.get("name")) or "An artist"
                    found.append(
                        ByHand("artist", name, "Followed artist", _key("artist", artist_id))
                    )
            progress(f"Reading followed artists: {len(found):,} of {_total(artists, len(found)):,}")
            cursors = artists.get("cursors")
            next_after = _text(cursors.get("after")) if isinstance(cursors, dict) else None
            if not artists.get("next") or next_after is None or next_after == after:
                return found
            after = next_after

    # ---- talking to Spotify

    async def _pages(
        self, path: str, params: dict[str, Any], limit: int, *, openable: bool = False
    ) -> AsyncIterator[dict[str, Any]]:
        offset = 0
        while True:
            response = await self._get(path, {**params, "limit": limit, "offset": offset})
            if openable and response.status_code in (403, 404):
                raise _NotOpenable
            page = await self._json(response)
            yield page
            if not page.get("next"):
                return
            if not _objects(page.get("items")):
                raise _unknown()  # a next page promised but nothing given: never loop forever
            offset += limit

    async def _json(self, response: httpx.Response) -> dict[str, Any]:
        if response.status_code != 200:
            log.warning("Spotify answered %s", response.status_code)
            raise _unknown()
        try:
            body = response.json()
        except ValueError:
            raise _unknown() from None
        if not isinstance(body, dict):
            raise _unknown()
        return body

    async def _get(self, path: str, params: dict[str, Any]) -> httpx.Response:
        """One request, with the waiting and trying again the task calls for."""
        token = await self._sign_ins.token("spotify")
        refreshed = False
        failures = 0
        while True:
            try:
                response = await self._http.get(
                    f"{self._base}{path}",
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TransportError:  # includes timeouts
                failures += 1
                await self._wait_or_give_up(failures, 2**failures)
                continue
            except httpx.HTTPError:
                raise _unknown() from None
            status = response.status_code
            if status == 401:
                if refreshed:
                    raise ServiceError("signed_out", "Sign in to Spotify again.")
                refreshed = True
                token = await self._sign_ins.token("spotify")
            elif status == 429:
                wait = self._retry_after(response)
                if wait > LONGEST_WAIT:
                    raise _busy()
                failures += 1
                await self._wait_or_give_up(failures, wait)
            elif status >= 500:
                failures += 1
                await self._wait_or_give_up(failures, 2**failures)
            else:
                return response

    async def _wait_or_give_up(self, failures: int, seconds: float) -> None:
        if failures >= MAX_TRIES:
            raise _busy()
        await self._sleep(seconds)

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        try:
            return max(0.0, float(response.headers.get("retry-after", DEFAULT_WAIT)))
        except ValueError:
            return float(DEFAULT_WAIT)


def _total(page: dict[str, Any], seen: int) -> int:
    total = page.get("total")
    return max(total, seen) if isinstance(total, int) else seen
