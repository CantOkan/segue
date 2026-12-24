import pytest

from segue.matching.clean import (
    artist_search_query,
    clean_title,
    fold,
    part_numbers,
    search_query,
    version_words,
)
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


def test_artist_search_query_adds_the_quoted_phrase() -> None:
    song = Song("Şımarık (feat. X)", ("Tarkan", "X"), 192)
    assert artist_search_query(song) == 'Şımarık Tarkan "Provided to YouTube by"'
    assert artist_search_query(song) == search_query(song) + ' "Provided to YouTube by"'
    assert search_query(song) == "Şımarık Tarkan"  # unchanged


def test_artist_search_query_removes_double_quotes_of_the_song() -> None:
    song = Song('Say "Hello" Again', ('The "Mock" Band',), 200)
    assert artist_search_query(song) == 'Say Hello Again The Mock Band "Provided to YouTube by"'
    assert artist_search_query(song).count('"') == 2
    assert artist_search_query(Song("Creep", (), 238)) == 'Creep "Provided to YouTube by"'


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Song - Live", "live"),
        ("Song (En Vivo)", "live"),
        ("Song (Ao Vivo)", "live"),
        ("Şarkı (Canlı)", "live"),
        ("Song (Acústico)", "acoustic"),
        ("Song (Acústica)", "acoustic"),
        ("Song (Akustik)", "acoustic"),
        ("Song (Enstrümantal)", "instrumental"),
        ("Song (Altyapı)", "instrumental"),
        ("Song (Acapella)", "acapella"),
        ("Song (A Cappella)", "acapella"),
        ("Song (Acappella)", "acapella"),
        ("Song (A Capella)", "acapella"),
        ("Song (Lo-Fi)", "lofi"),
        ("Song (Lo Fi)", "lofi"),
        ("Song (Lofi)", "lofi"),
        ("Song (Clean)", "clean"),
        ("Song [ clean ]", "clean"),
        ("Song (Clean Version)", "clean"),
        ("Album Version (Edited)", "clean"),
        ("Song (Radio Edit)", "edit"),
        ("Song (Radio Mix)", "radio mix"),
        ("Song (Extended)", "extended"),
        ("Song (Piano Version)", "piano version"),
        ("Song (Orchestral Version)", "orchestral version"),
        ("Song (Bass Boosted)", "bass boosted"),
        ("Song Type Beat", "type beat"),
        ("Song (Reprise)", "reprise"),
        ("Song (Piano Cover)", "cover"),
    ],
)
def test_version_words_map_to_one_canonical_word(title: str, expected: str) -> None:
    assert version_words(title) == {expected}


def test_version_words_do_not_fire_on_ordinary_titles() -> None:
    assert version_words("Clean") == frozenset()
    assert version_words("Clean Bandit") == frozenset()
    assert version_words("Cleaner") == frozenset()
    assert version_words("Edited") == {"clean"}
    assert "edit" not in version_words("Song (Edited)")
    assert version_words("Deliver Me") == frozenset()


def test_version_words_agree_across_languages() -> None:
    assert version_words("Song - Live") == version_words("Song (En Vivo)")
    assert version_words("Song (Acoustic)") == version_words("Song (Akustik)")


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Interlude II", {2}),
        ("Interlude 2", {2}),
        ("Song, Pt. II", {2}),
        ("Song Pt. 2", {2}),
        ("Interlude I", {1}),
        ("Malcolm X", {10}),
        ("Part XIV", {14}),
        ("What Am I", {1}),
        ("I", set()),
        ("I Love You", set()),
        ("V for Victory", set()),
        ("X Gon Give It", set()),
        ("505", {505}),
        ("Tune 100", {100}),
        ("Song 999", {999}),
        ("Song 1000", set()),
        ("1979", set()),
        ("Song (1971)", set()),
        ("Song 148 BPM", {148}),
        ("Song 360°", {360}),
        ("Song 4K", set()),
        ("Song 8D", set()),
        ("Song 2022", set()),
        ("Mix", set()),
        ("7 Years", {7}),
        ("P.I.M.P.", set()),
        ("I'm", set()),
    ],
)
def test_part_numbers(title: str, expected: set[int]) -> None:
    assert part_numbers(clean_title(title)) == expected
