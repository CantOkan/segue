import csv
import io
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from segue.db import open_database
from segue.library import export_csv, export_json, save_library
from segue.models import ByHandItem, Entry, Match, Migration, SourceList, Track, Write
from segue.sources.base import ByHand, Library, ReadList, SourceSong


@pytest.fixture
def sessions(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    made = open_database(tmp_path / "library.db")
    yield made
    made.kw["bind"].dispose()


def song(number: int, title: str | None = None) -> SourceSong:
    return SourceSong(
        f"id-{number}",
        title or f"Song {number}",
        ("Artist A", "Artist B"),
        "Album",
        200_000 + number,
        datetime(2024, 1, 1, tzinfo=UTC),
    )


def playlist(
    spotify_id: str, songs: list[SourceSong], movable: str = "yes", name: str | None = None
) -> ReadList:
    return ReadList("playlist", spotify_id, name or spotify_id.title(), "", movable, tuple(songs))


def liked(songs: list[SourceSong]) -> ReadList:
    return ReadList("liked", "liked", "Liked Songs", "", "yes", tuple(songs))


def library(*lists: ReadList, by_hand: tuple[ByHand, ...] = ()) -> Library:
    return Library(tuple(lists), by_hand, complete=True)


def count(sessions: sessionmaker[Session], model: type) -> int:
    with sessions() as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def entries_of(sessions: sessionmaker[Session], spotify_id: str) -> list[tuple[int, str, int]]:
    with sessions() as session:
        rows = session.execute(
            select(Entry.position, Track.spotify_id, Entry.occurrence)
            .join(Track, Track.id == Entry.track_id)
            .join(SourceList, SourceList.id == Entry.list_id)
            .where(SourceList.spotify_id == spotify_id)
            .order_by(Entry.position)
        ).all()
    return [(row[0], row[1], row[2]) for row in rows]


def test_same_song_in_three_lists_is_one_track(sessions: sessionmaker[Session]) -> None:
    added = save_library(
        sessions,
        library(liked([song(1)]), playlist("a", [song(1)]), playlist("b", [song(1), song(2)])),
    )
    assert added == 4
    assert count(sessions, Track) == 2
    assert count(sessions, Entry) == 4


def test_repeated_song_in_playlist_keeps_both_entries(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(playlist("a", [song(1), song(2), song(1)])))
    assert entries_of(sessions, "a") == [(0, "id-1", 1), (1, "id-2", 1), (2, "id-1", 2)]


def test_saving_twice_adds_nothing(sessions: sessionmaker[Session]) -> None:
    content = library(liked([song(1)]), playlist("a", [song(1), song(1)]), by_hand=(by_hand("k1"),))
    assert save_library(sessions, content) == 3
    assert save_library(sessions, content) == 0
    assert (count(sessions, Entry), count(sessions, Track), count(sessions, SourceList)) == (
        3,
        1,
        2,
    )
    assert count(sessions, ByHandItem) == 1


def test_second_read_adds_new_songs_at_the_end(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(playlist("a", [song(1), song(2)])))
    before = entries_of(sessions, "a")
    added = save_library(sessions, library(playlist("a", [song(3), song(1), song(2), song(1)])))
    assert added == 2
    after = entries_of(sessions, "a")
    assert after[:2] == before
    assert after[2:] == [(2, "id-3", 1), (3, "id-1", 2)]


def test_second_read_ignores_removals(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(playlist("a", [song(1), song(2)]), playlist("b", [song(3)])))
    assert save_library(sessions, library(playlist("a", [song(1)]))) == 0
    assert count(sessions, Entry) == 3
    assert count(sessions, SourceList) == 2


def test_positions_start_at_zero_without_gaps(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(liked([song(n) for n in range(5)])))
    assert [row[0] for row in entries_of(sessions, "liked")] == [0, 1, 2, 3, 4]


def by_hand(
    key: str, kind: str = "album", name: str = "Rumours", detail: str = "Fleetwood Mac"
) -> ByHand:
    return ByHand(kind, name, detail, key)


def test_by_hand_links_search_youtube_music(sessions: sessionmaker[Session]) -> None:
    save_library(
        sessions,
        library(
            by_hand=(
                by_hand("album:1"),
                by_hand("artist:1", "artist", "Sezen Aksu", "Followed artist"),
                by_hand("playlist:1", "playlist", "Daily Mix", "Made by Spotify"),
                by_hand("local:1", "song", "Garage Tape", "Local file in Mix"),
                replace(
                    by_hand("short:1", "album", "Saved albums: some may be missing"),
                    is_problem=True,
                ),
                replace(by_hand("song:gone", "song", "A song that is gone"), is_named=False),
            )
        ),
    )
    with sessions() as session:
        urls = {item.key: item.url for item in session.scalars(select(ByHandItem))}
    assert urls["album:1"] == "https://music.youtube.com/search?q=Rumours%20Fleetwood%20Mac"
    assert urls["artist:1"] == "https://music.youtube.com/search?q=Sezen%20Aksu"
    assert urls["playlist:1"] == "https://music.youtube.com/search?q=Daily%20Mix"
    assert urls["local:1"] == "https://music.youtube.com/search?q=Garage%20Tape"
    assert (urls["short:1"], urls["song:gone"]) == (None, None)  # nobody can search for these


def test_by_hand_done_marks_survive_a_second_read(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(by_hand=(by_hand("album:1"), by_hand("album:2", name="Tusk"))))
    with sessions.begin() as session:
        session.scalars(select(ByHandItem).where(ByHandItem.key == "album:1")).one().done = True
    save_library(
        sessions, library(by_hand=(by_hand("album:1", name="Rumours (Deluxe)"), by_hand("album:3")))
    )
    with sessions() as session:
        items = {item.key: item for item in session.scalars(select(ByHandItem))}
    assert set(items) == {"album:1", "album:2", "album:3"}
    assert items["album:1"].done is True and items["album:1"].name == "Rumours (Deluxe)"
    assert items["album:2"].done is False


def test_new_lists_start_selected_only_when_movable(sessions: sessionmaker[Session]) -> None:
    save_library(
        sessions,
        library(
            liked([song(1)]),
            playlist("a", [], "yes"),
            playlist("b", [], "made_by_spotify"),
            playlist("c", [], "made_by_other"),
        ),
    )
    with sessions() as session:
        rows = {
            row.spotify_id: (row.selected, row.mode) for row in session.scalars(select(SourceList))
        }
    assert rows == {
        "liked": (True, "new"),
        "a": (True, "new"),
        "b": (False, "new"),
        "c": (False, "new"),
    }


def test_the_users_choices_survive_a_second_read(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(playlist("a", [song(1)], name="Old name")))
    with sessions.begin() as session:
        row = session.scalars(select(SourceList)).one()
        row.selected, row.mode = False, "append"
    changed = ReadList("playlist", "a", "New name", "New description", "yes", (song(1),))
    save_library(sessions, library(changed))
    with sessions() as session:
        row = session.scalars(select(SourceList)).one()
    assert (row.selected, row.mode) == (False, "append")
    assert (row.name, row.description) == ("New name", "New description")


def test_second_read_updates_a_track_but_not_its_handled_date(
    sessions: sessionmaker[Session],
) -> None:
    save_library(sessions, library(liked([song(1, "Old title")])))
    with sessions.begin() as session:
        session.scalars(select(Track)).one().handled_on = date(2026, 12, 20)
    renamed = SourceSong("id-1", "New title", ("Someone",), "New album", 123, None)
    save_library(sessions, library(liked([renamed])))
    with sessions() as session:
        track = session.scalars(select(Track)).one()
    assert (track.title, track.artists, track.album, track.duration_ms) == (
        "New title",
        ["Someone"],
        "New album",
        123,
    )
    assert track.handled_on == date(2026, 12, 20)


def test_ref_codes_are_random_unique_and_kept(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(*[playlist(f"p{n}", []) for n in range(40)]))
    with sessions() as session:
        codes = {row.spotify_id: row.ref_code for row in session.scalars(select(SourceList))}
    assert len(set(codes.values())) == 40
    assert all(
        len(code) == 8 and code.isalnum() and code == code.lower() for code in codes.values()
    )
    save_library(sessions, library(*[playlist(f"p{n}", []) for n in range(40)]))
    with sessions() as session:
        assert {r.spotify_id: r.ref_code for r in session.scalars(select(SourceList))} == codes


def test_a_save_that_fails_halfway_saves_nothing(sessions: sessionmaker[Session]) -> None:
    save_library(sessions, library(playlist("a", [song(1)])))
    broken = library(
        playlist("a", [song(1), song(2)]),
        playlist("new", [song(3)]),
        playlist("bad", [song(4)], movable="nonsense"),
        by_hand=(by_hand("album:9"),),
    )
    with pytest.raises(IntegrityError):
        save_library(sessions, broken)
    assert (count(sessions, Entry), count(sessions, Track), count(sessions, SourceList)) == (
        1,
        1,
        1,
    )
    assert count(sessions, ByHandItem) == 0


def test_another_account_replaces_the_library_or_changes_nothing(
    sessions: sessionmaker[Session],
) -> None:
    save_library(
        sessions,
        library(liked([song(1), song(2)]), playlist("a", [song(2)]), by_hand=(by_hand("album:1"),)),
        account="listener-1",
    )
    with sessions.begin() as session:
        for track in session.scalars(select(Track)).all():
            session.add(Match(track_id=track.id))
        listed = session.scalars(select(SourceList)).first()
        assert listed is not None
        session.add(Write(key="playlist:1", kind="playlist", list_id=listed.id))
        session.get_one(Migration, 1).first_lists = [listed.id]
    everything = (SourceList, Entry, Track, Match, Write, ByHandItem)
    before = [count(sessions, table) for table in everything]
    assert before == [2, 3, 2, 2, 1, 1]
    with pytest.raises(IntegrityError):
        save_library(
            sessions, library(playlist("bad", [song(4)], movable="wrong")), account="listener-2"
        )
    assert [count(sessions, table) for table in everything] == before

    assert save_library(sessions, library(liked([song(2)])), account="listener-2") == 1
    assert [count(sessions, table) for table in everything] == [1, 1, 1, 0, 0, 0]
    with sessions() as session:
        move = session.get_one(Migration, 1)
    assert (move.library_account, move.first_lists) == ("listener-2", None)


def test_an_empty_library(sessions: sessionmaker[Session]) -> None:
    assert save_library(sessions, library()) == 0
    assert export_json(sessions)["lists"] == []
    assert export_csv(sessions).splitlines() == [
        "\ufefflist,list_id,position,title,artists,album,spotify_id,added_at"
    ]


# ---- export ----------------------------------------------------------------------------------


def test_json_export_holds_everything_in_order(sessions: sessionmaker[Session]) -> None:
    save_library(
        sessions,
        library(
            liked([song(1)]),
            playlist("a", [song(2), song(1), song(2)], name="Mix"),
            by_hand=(by_hand("album:1"),),
        ),
    )
    exported = export_json(sessions)
    assert [item["name"] for item in exported["lists"]] == ["Liked Songs", "Mix"]
    mix = exported["lists"][1]
    assert [(s["position"], s["spotify_id"], s["occurrence"]) for s in mix["songs"]] == [
        (0, "id-2", 1),
        (1, "id-1", 1),
        (2, "id-2", 2),
    ]
    first = mix["songs"][0]
    assert first["title"] == "Song 2" and first["artists"] == ["Artist A", "Artist B"]
    assert first["added_at"] == "2024-01-01T00:00:00+00:00"
    assert {"kind", "spotify_id", "description", "movable", "selected", "mode"} <= set(mix)
    assert exported["by_hand"][0]["url"].endswith("Rumours%20Fleetwood%20Mac")
    assert exported["by_hand"][0]["done"] is False


def test_csv_keeps_turkish_characters_and_neutralises_formulas(
    sessions: sessionmaker[Session],
) -> None:
    tricky = [
        SourceSong("t1", "Şımarık", ("Tarkan",), "Ölürüm Sana", 1, None),
        SourceSong("t2", "=1+1", ("+evil",), "-minus", 1, None),
        SourceSong("t3", "@home", ("\tTab",), "\rReturn", 1, None),
        SourceSong(
            "t4", "Fine, with comma", ("A", "B"), 'Say "hi"', 1, datetime(2024, 5, 6, tzinfo=UTC)
        ),
    ]
    save_library(sessions, library(playlist("a", tricky, name="Çalma listesi")))
    text = export_csv(sessions)
    assert text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(text.removeprefix("\ufeff"))))
    songs = [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]
    assert songs[0] == {
        "list": "Çalma listesi",
        "list_id": "a",
        "position": "1",
        "title": "Şımarık",
        "artists": "Tarkan",
        "album": "Ölürüm Sana",
        "spotify_id": "t1",
        "added_at": "",
    }
    assert rows[2][3:6] == ["'=1+1", "'+evil", "'-minus"]
    assert rows[3][3:6] == ["'@home", "'\tTab", "'\rReturn"]
    assert rows[4][3:6] == ["Fine, with comma", "A; B", 'Say "hi"']
    assert songs[3]["added_at"] == "2024-05-06T00:00:00+00:00"


def test_csv_tells_two_lists_of_the_same_name_apart(sessions: sessionmaker[Session]) -> None:
    mixes = [playlist("a", [song(1)], name="Mix"), playlist("b", [song(1)], name="Mix")]
    save_library(sessions, library(liked([song(1)]), *mixes))
    rows = list(csv.DictReader(io.StringIO(export_csv(sessions).removeprefix("\ufeff"))))
    assert [(row["list"], row["list_id"], row["position"]) for row in rows] == [
        ("Liked Songs", "liked", "1"),
        ("Mix", "a", "1"),
        ("Mix", "b", "1"),
    ]
    ids = [one["spotify_id"] for one in export_json(sessions)["lists"]]
    assert ids == ["liked", "a", "b"]  # the same ones as in the other file
