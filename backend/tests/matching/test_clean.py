import pytest

from segue.matching.clean import clean_title, fold, search_query, version_words
from segue.matching.score import Song


@pytest.mark.parametrize(
    ("title", "artists", "expected"),
    [
        ("Umbrella (feat. JAY-Z)", [], "umbrella"),
        ("Here Comes The Sun - Remastered 2009", [], "here comes the sun"),
        ("Queen – Bohemian Rhapsody (Official Video Remastered)", ["Queen"], "bohemian rhapsody"),
        ("TARKAN - Şımarık (Official Music Video)", ["Tarkan"], "simarik"),
        ("Video", [], "video"),
        ("Lyrics (Official Audio)", [], "lyrics"),
        ("(Official Video)", [], "(official video)"),  # never returns an empty string
    ],
)
def test_clean_title(title: str, artists: list[str], expected: str) -> None:
    assert clean_title(title, artists) == expected


def test_clean_title_of_empty_text_does_not_crash() -> None:
    assert clean_title("") == ""
    assert clean_title("   ", ["Queen"]) == ""


def test_version_words() -> None:
    assert version_words("Creep (Live at Glastonbury)") == {"live"}
    assert version_words("Alive") == frozenset()


def test_version_words_finds_several_and_multiword() -> None:
    assert version_words("Bad Habit (Sped Up) Nightcore") == {"sped up", "nightcore"}


def test_fold_keeps_japanese_marks() -> None:
    assert fold("が") != fold("か")


def test_fold_drops_latin_accents_and_dotless_i() -> None:
    assert fold("Şımarık") == "simarik"
    assert fold("Beyoncé") == "beyonce"


def test_search_query() -> None:
    assert search_query(Song("Şımarık (feat. X)", ("Tarkan", "X"), 192)) == "Şımarık Tarkan"
    assert search_query(Song("Video", ("India.Arie",), 244)) == "Video India.Arie"


def test_search_query_removes_remaster_note_and_survives_no_artist() -> None:
    assert search_query(Song("Here Comes The Sun - Remastered 2009", ("The Beatles",), 185)) == (
        "Here Comes The Sun The Beatles"
    )
    assert search_query(Song("Creep", (), 238)) == "Creep"
