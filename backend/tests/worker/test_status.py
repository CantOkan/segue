import re
from collections.abc import Iterator
from itertools import count
from pathlib import Path
from typing import Any, get_args

import pytest
from sqlalchemy.orm import Session

from segue.db import open_database
from segue.errors import ErrorKind
from segue.models import Match, SourceList, Track, Write
from segue.worker.status import failure_text, failures_of_songs, song_status, song_statuses


def test_failure_text() -> None:
    assert failure_text("busy", None) == "YouTube did not respond."
    assert failure_text("video_removed", None) == "Removed from YouTube."
    assert failure_text("playlist_full", "Road trip") == "The YouTube playlist “Road trip” is full."
    assert (
        failure_text("playlist_gone", "Road trip")
        == "The YouTube playlist “Road trip” no longer exists."
    )


@pytest.mark.parametrize("playlist", [None, "Road trip"])
@pytest.mark.parametrize("kind", get_args(ErrorKind))
def test_every_failure_has_a_plain_sentence(kind: ErrorKind, playlist: str | None) -> None:
    text = failure_text(kind, playlist)
    assert text[0].isupper() and text.endswith(".")
    assert "None" not in text and "_" not in text
    assert ("Road trip" in text) == (playlist is not None)  # a failed entry names its playlist


@pytest.mark.parametrize("is_repeat", [False, True])
@pytest.mark.parametrize("playlist", [None, "Road trip"])
@pytest.mark.parametrize("kind", get_args(ErrorKind))
def test_a_reason_fits_one_song_and_many(
    kind: ErrorKind, playlist: str | None, is_repeat: bool
) -> None:
    """The interface shows it once above all songs that failed for it."""
    text = failure_text(kind, playlist, is_repeat=is_repeat)
    assert not re.search(r"\b(the|this) (song|video)\b", text, re.IGNORECASE)


def test_a_missing_repeat_does_not_say_that_the_song_is_missing() -> None:
    def text(kind: ErrorKind) -> str:
        return failure_text(kind, "Mix", is_repeat=True)

    copy = "One more copy is not in “Mix” yet."
    assert text("busy") == f"YouTube did not respond. {copy}"
    assert text("playlist_full") == f"The YouTube playlist “Mix” is full. {copy}"
    assert text("not_found_at_check") == copy
    assert text("playlist_gone") == "The YouTube playlist “Mix” no longer exists."


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    sessions = open_database(tmp_path / "status.db")
    with sessions.begin() as opened:
        yield opened
    sessions.kw["bind"].dispose()


numbers = count()


def add_list(session: Session, *, selected: bool = True, movable: str = "yes") -> int:
    name = f"list-{next(numbers)}"
    row = SourceList(
        kind="playlist",
        spotify_id=name,
        name=name,
        movable=movable,
        selected=selected,
        ref_code=name,
    )
    session.add(row)
    session.flush()
    return row.id


def add_song(session: Session, match: str | None, *writes: str, list_id: int | None = None) -> int:
    track = Track(
        spotify_id=f"sp-{next(numbers)}", title="T", artists=["A"], album="B", duration_ms=1
    )
    session.add(track)
    session.flush()
    if match is not None:
        session.add(Match(track_id=track.id, state=match))
    list_id = list_id or add_list(session)
    for number, state in enumerate(writes):
        key = f"{track.id}-{number}"
        session.add(Write(key=key, kind="entry", track_id=track.id, list_id=list_id, state=state))
    session.flush()
    return track.id


@pytest.mark.parametrize(
    "match,writes,expected",
    [
        ("skipped", ["waiting"], "skipped"),
        ("review", ["waiting"], "review"),
        ("failed", ["waiting"], "failed"),
        ("failed", ["done"], "failed"),
        (None, ["waiting"], "waiting"),
        ("waiting", ["waiting"], "waiting"),
        ("matched", ["done", "waiting"], "waiting"),
        ("matched", ["failed", "sending"], "waiting"),
        ("matched", ["done", "failed"], "failed"),
        ("waiting", ["failed"], "failed"),
        ("matched", ["done", "already_there"], "moved"),
    ],
)
def test_song_status(session: Session, match: str | None, writes: list[str], expected: str) -> None:
    add_song(session, "matched", "failed")  # another song changes nothing
    track_id = add_song(session, match, *writes)
    assert song_status(session, track_id) == expected


@pytest.mark.parametrize("left_out", [{"selected": False}, {"movable": "made_by_other"}])
@pytest.mark.parametrize("state", ["waiting", "failed"])
def test_a_list_that_is_not_moved_changes_nothing(
    session: Session, left_out: dict[str, Any], state: str
) -> None:
    track_id = add_song(session, "matched", "done")
    other = add_list(session, **left_out)
    session.add(Write(key="x", kind="entry", track_id=track_id, list_id=other, state=state))
    session.flush()
    assert song_status(session, track_id) == "moved"
    assert failures_of_songs(session) == {}


def test_statuses_of_many_songs(session: Session) -> None:
    states = ["done", "failed", "waiting"] * 400
    list_id = add_list(session)
    ids = [add_song(session, "matched", state, list_id=list_id) for state in states]
    expected = {"done": "moved", "failed": "failed", "waiting": "waiting"}
    assert song_statuses(session, ids) == {i: expected[s] for i, s in zip(ids, states, strict=True)}
    assert song_statuses(session, []) == {}
