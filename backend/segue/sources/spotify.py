"""Reads the signed-in user's Spotify library: likes, playlists, albums, podcasts, artists."""

import hashlib
import html
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import httpx

from segue.clock import Sleep
from segue.config import Settings
from segue.errors import CANNOT_CONNECT, NoConnection, ServiceError
from segue.signin import SignIns
from segue.sources.base import SHORT, ByHand, Library, ReadList, Source, SourceSong

log = logging.getLogger(__name__)

LIKES_PAGE = 50
PLAYLISTS_PAGE = 50
ITEMS_PAGE = 100
OTHER_PAGE = 50
MAX_TRIES = 5
MAX_READS = 3  # reads of one list when it moves while being read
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
        # Albums, podcasts and artists are moved by hand anyway.
        complete = not any(one.is_problem and one.kind == "playlist" for one in by_hand.values())
        return Library(tuple(lists), tuple(by_hand.values()), complete)

    # ---- likes and playlists

    async def _read_likes(self, progress: Callable[[str], None]) -> tuple[ReadList, list[ByHand]]:
        def show(count: int, total: int) -> None:
            progress(f"Reading liked songs: {count:,} of {total:,}")

        result = await self._stable(
            lambda: self._offset_rows("/me/tracks", LIKES_PAGE, show),
            LIKED_ID,
            LIKED_NAME,
            "playlist",
        )
        songs, by_hand = self._sort_items(LIKED_ID, LIKED_NAME, result.rows, "track")
        # Spotify lists the newest like first. Rows are checked for shifting above, before
        # a like seen twice is dropped here: the first time it was seen is kept.
        unique = {song.spotify_id: song for song in songs}
        liked = ReadList("liked", LIKED_ID, LIKED_NAME, "", "yes", tuple(reversed(unique.values())))
        return liked, by_hand + result.notes

    async def _read_playlists(
        self,
        progress: Callable[[str], None],
        account_id: str,
        lists: list[ReadList],
        add_by_hand: Callable[[list[ByHand]], None],
    ) -> None:
        def show(count: int, total: int) -> None:
            progress(f"Finding your playlists: {count:,} of {total:,}")

        result = await self._stable(
            lambda: self._offset_rows("/me/playlists", PLAYLISTS_PAGE, show),
            "playlists",
            "Your playlists",
            "playlist",
        )
        add_by_hand(result.notes)
        counts: dict[tuple[str, ...], int] = {}
        found: dict[str, dict[str, Any]] = {}
        for row in result.rows:
            if not isinstance(row, dict):
                add_by_hand([_without_id(None, counts)])
            elif (playlist_id := _text(row.get("id"))) is None:
                add_by_hand([_without_id(_text(row.get("name")), counts)])
            else:
                found.setdefault(playlist_id, row)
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
                            is_problem=True,
                        )
                    ]
                )
                continue
            songs, by_hand = self._sort_items(playlist_id, name, items.rows, "item", progress)
            add_by_hand(by_hand + items.notes)
            lists.append(
                ReadList("playlist", playlist_id, name, description, movable, tuple(songs))
            )

    async def _read_playlist_items(
        self, progress: Callable[[str], None], playlist_id: str, name: str, label: str
    ) -> "_Result":
        def show(count: int, total: int) -> None:
            progress(f"Reading {name} ({label}): {count:,} of {total:,}")

        path = f"/playlists/{playlist_id}/items"
        return await self._stable(
            lambda: self._offset_rows(path, ITEMS_PAGE, show, openable=True),
            playlist_id,
            name,
            "playlist",
        )

    def _sort_items(
        self,
        list_id: str,
        list_name: str,
        rows: list[Any],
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

        for row in rows:
            thing = row.get(field) if isinstance(row, dict) else None
            added_at = _moment(row.get("added_at")) if isinstance(row, dict) else None
            if isinstance(thing, dict) and thing.get("type") == "episode":
                name = _text(thing.get("name"))
                title = name or "An episode"
                episode_id = _text(thing.get("id")) or title
                key = _key("episode", list_id, episode_id, nth("episode", episode_id))
                detail = f"Podcast episode in {list_name}"
                by_hand.append(ByHand("episode", title, detail, key, is_named=bool(name)))
                episodes += 1
            elif isinstance(thing, dict) and thing.get("is_local") is True:
                name = _text(thing.get("name"))
                title = name or "A local file"
                artists = _names(thing.get("artists"))
                key = _key("local", list_id, title, artists, nth("local", title, *artists))
                detail = f"Local file in {list_name}"
                by_hand.append(ByHand("song", title, detail, key, is_named=bool(name)))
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
                title = "A song that is no longer on Spotify"
                by_hand.append(ByHand("song", title, f"In {list_name}", key, is_named=False))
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

    async def _read_collection(
        self,
        progress: Callable[[str], None],
        path: str,
        field: str,
        kind: str,
        noun: str,
        heading: str,
        list_name: str,
        detail: Callable[[dict[str, Any]], str],
    ) -> list[ByHand]:
        def show(count: int, total: int) -> None:
            progress(f"Reading {heading}: {count:,} of {total:,}")

        result = await self._stable(
            lambda: self._offset_rows(path, OTHER_PAGE, show), path, list_name, kind
        )
        return _by_hand_from(result, field, kind, noun, detail)

    async def _read_albums(self, progress: Callable[[str], None]) -> list[ByHand]:
        def artists(album: dict[str, Any]) -> str:
            return ", ".join(_names(album.get("artists")))

        return await self._read_collection(
            progress,
            "/me/albums",
            "album",
            "album",
            "album",
            "saved albums",
            "Saved albums",
            artists,
        )

    async def _read_shows(self, progress: Callable[[str], None]) -> list[ByHand]:
        return await self._read_collection(
            progress,
            "/me/shows",
            "show",
            "podcast",
            "podcast",
            "saved podcasts",
            "Saved podcasts",
            lambda show: _text(show.get("publisher")) or "",
        )

    async def _read_artists(self, progress: Callable[[str], None]) -> list[ByHand]:
        def show(count: int, total: int) -> None:
            progress(f"Reading followed artists: {count:,} of {total:,}")

        result = await self._stable(
            lambda: self._cursor_rows(show), "artists", "Followed artists", "artist"
        )
        found = _by_hand_from(result, None, "artist", "artist", lambda _artist: "Followed artist")
        return found

    # ---- talking to Spotify

    async def _stable(
        self, once: Callable[[], Awaitable["_Rows"]], list_id: str, name: str, kind: str
    ) -> "_Result":
        """Read a whole list. It was read cleanly when Spotify's `total` was the same on every
        page and equals the rows read: otherwise something moved while reading, so read again."""
        for _ in range(MAX_READS):
            got = await once()
            totals = set(got.totals)
            if len(totals) == 1 and next(iter(totals)) == len(got.rows):
                return _Result(got.rows, [])
        reported = got.totals[-1]
        said = f"{reported:,}" if isinstance(reported, int) else "an unknown number of"
        note = ByHand(
            kind,
            f"{name}: some entries may be missing",
            f"Spotify said {said} entries but only {len(got.rows):,} could be read. "
            "Check this by hand.",
            _key(SHORT, list_id, reported, len(got.rows)),
            is_problem=True,
        )
        return _Result(got.rows, [note])

    async def _offset_rows(
        self,
        path: str,
        limit: int,
        show: Callable[[int, int], None],
        *,
        openable: bool = False,
    ) -> "_Rows":
        rows: list[Any] = []
        totals: list[Any] = []
        offset = 0
        while True:
            response = await self._get(path, {"limit": limit, "offset": offset})
            if openable and response.status_code in (403, 404):
                raise _NotOpenable
            page = await self._json(response)
            items = page.get("items")
            if not isinstance(items, list):
                raise _unknown()
            rows.extend(items)
            totals.append(page.get("total"))
            show(len(rows), _shown(page.get("total"), len(rows)))
            if not page.get("next"):
                return _Rows(rows, totals)
            if not items:
                raise _unknown()  # a next page promised but nothing given: never loop forever
            offset += limit

    async def _cursor_rows(self, show: Callable[[int, int], None]) -> "_Rows":
        """Followed artists page by a cursor (`after`), not by offset."""
        rows: list[Any] = []
        totals: list[Any] = []
        after: str | None = None
        while True:
            params: dict[str, Any] = {"type": "artist", "limit": OTHER_PAGE}
            if after:
                params["after"] = after
            body = await self._json(await self._get("/me/following", params))
            artists = body.get("artists")
            items = artists.get("items") if isinstance(artists, dict) else None
            if not isinstance(artists, dict) or not isinstance(items, list):
                raise _unknown()
            rows.extend(items)
            totals.append(artists.get("total"))
            show(len(rows), _shown(artists.get("total"), len(rows)))
            if not artists.get("next"):
                return _Rows(rows, totals)
            cursors = artists.get("cursors")
            next_after = _text(cursors.get("after")) if isinstance(cursors, dict) else None
            if not items or next_after is None or next_after == after:
                raise _unknown()  # more was promised but there is no way to ask for it
            after = next_after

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
            except httpx.TransportError as error:  # includes timeouts
                failures += 1
                problem = NoConnection("Spotify") if isinstance(error, CANNOT_CONNECT) else _busy()
                await self._wait_or_give_up(failures, 2**failures, problem)
                continue
            except httpx.HTTPError:
                raise _unknown() from None
            status = response.status_code
            if status == 401:
                if refreshed:
                    raise ServiceError("signed_out", "Sign in to Spotify again.")
                refreshed = True
                token = await self._sign_ins.token("spotify", rejected=token)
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

    async def _wait_or_give_up(
        self, failures: int, seconds: float, problem: ServiceError | None = None
    ) -> None:
        if failures >= MAX_TRIES:
            raise problem or _busy()
        await self._sleep(seconds)

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        try:
            return max(0.0, float(response.headers.get("retry-after", DEFAULT_WAIT)))
        except ValueError:
            return float(DEFAULT_WAIT)


def _shown(total: Any, seen: int) -> int:
    return max(total, seen) if isinstance(total, int) else seen


@dataclass
class _Rows:
    rows: list[Any]
    totals: list[Any]  # the `total` of each page


@dataclass
class _Result:
    rows: list[Any]
    notes: list[ByHand]  # a by-hand note if the list could not be read cleanly


def _unreadable(
    kind: str, noun: str, name: str | None, counts: dict[tuple[str, ...], int]
) -> ByHand:
    """An entry Spotify gave without an ID (or not as an object): listed so it is not lost."""
    label = name or f"A {noun} that could not be read"
    counts[(kind, label)] = counts.get((kind, label), 0) + 1
    detail = f"Spotify gave no ID for this {noun}"
    key = _key(kind, "no-id", label, counts[(kind, label)])
    return ByHand(kind, label, detail, key, is_named=name is not None)


def _without_id(name: str | None, counts: dict[tuple[str, ...], int]) -> ByHand:
    """A playlist that cannot be read. It may be one of the user's own."""
    return replace(_unreadable("playlist", "playlist", name, counts), is_problem=True)


def _by_hand_from(
    result: _Result,
    field: str | None,
    kind: str,
    noun: str,
    detail: Callable[[dict[str, Any]], str],
) -> list[ByHand]:
    found: dict[str, ByHand] = {}
    counts: dict[tuple[str, ...], int] = {}
    for row in result.rows:
        thing = row.get(field) if field and isinstance(row, dict) else row
        thing_id = _text(thing.get("id")) if isinstance(thing, dict) else None
        if thing_id is None:
            name = _text(thing.get("name")) if isinstance(thing, dict) else None
            item = _unreadable(kind, noun, name, counts)
            found.setdefault(item.key, item)
        else:
            name = _text(thing.get("name"))  # type: ignore[union-attr]
            item = ByHand(
                kind,
                name or f"A {noun}",
                detail(thing),  # type: ignore[arg-type]
                _key(kind, thing_id),
                is_named=bool(name),
            )
            found.setdefault(item.key, item)
    return [*found.values(), *result.notes]
