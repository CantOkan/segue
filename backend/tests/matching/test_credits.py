import pytest

from segue.matching.choose import ACCEPT, ACCEPT_OTHER_CHANNEL, decide
from segue.matching.clean import credits_from_description
from segue.matching.score import CHANNEL_OTHER, CHANNEL_TOPIC, Song, Video, score

PROVIDED = "Provided to YouTube by Some Label\n\nNight Drive · First Act · Second Act\n\nAlbum\n"


def test_credits_are_read_from_a_youtube_description() -> None:
    assert credits_from_description(PROVIDED) == ("First Act", "Second Act")


def test_credits_ignore_empty_parts_and_extra_space() -> None:
    text = "Provided to YouTube by Label\n\nSong ·  Act One  ·  · Act Two \n"
    assert credits_from_description(text) == ("Act One", "Act Two")


def test_credits_come_from_the_first_line_with_a_separator() -> None:
    text = "Provided to YouTube by Label · Inc\nSong · Act\nOther · Line"
    assert credits_from_description(text) == ("Inc",)


def test_description_without_the_youtube_start_is_not_trusted() -> None:
    assert credits_from_description("Night Drive · First Act\n\nAlbum") == ()
    assert credits_from_description("Listen now\nProvided to YouTube by Label\nSong · Act") == ()


def test_description_without_a_separator_gives_no_credits() -> None:
    assert credits_from_description("Provided to YouTube by Label\n\nSong\n") == ()
    assert credits_from_description("") == ()


SONG = Song("Night Drive", ("First Act",), 200)


def _video(title: str, channel: str, credits: tuple[str, ...], seconds: float = 200) -> Video:
    return Video("v", title, channel, seconds, credits)


def test_video_credits_default_to_nothing() -> None:
    assert Video("v", "t", "c", 1).credits == ()


def test_wrong_act_whose_title_names_the_artist_is_not_accepted() -> None:
    video = _video("First Act - Night Drive", "Zed Band - Topic", ("Zed Band",))
    scored = score(SONG, video)
    assert scored.score < ACCEPT
    assert scored.channel_rank == CHANNEL_OTHER
    assert decide(SONG, [video]).accepted is None


def test_same_video_without_credits_is_scored_as_before() -> None:
    video = _video("First Act - Night Drive", "Other Act - Topic", ())
    assert score(SONG, video).score == 1.0
    assert score(SONG, video).channel_rank == CHANNEL_OTHER


def test_release_topic_with_a_matching_credit_is_rank_zero() -> None:
    video = _video("Night Drive", "Release - Topic", ("Second Act", "First Act"))
    scored = score(SONG, video)
    assert scored.score == 1.0
    assert scored.channel_rank == CHANNEL_TOPIC
    assert decide(SONG, [video]).accepted == scored


def test_release_topic_without_a_matching_credit_is_rank_two() -> None:
    video = _video("Night Drive", "Release - Topic", ("Zed Band",))
    scored = score(SONG, video)
    assert scored.channel_rank == CHANNEL_OTHER
    assert scored.score < ACCEPT


def test_artist_topic_channel_is_rank_zero_when_credits_agree() -> None:
    video = _video("Night Drive", "First Act - Topic", ("First Act",))
    assert score(SONG, video).channel_rank == CHANNEL_TOPIC


def test_credit_of_two_artists_in_one_name_matches_either() -> None:
    song = Song("Night Drive", ("Act A", "Act B"), 200)
    for credit in ("Act A & Act B", "Act A and Act B", "Act A, Act B", "Act A x Act B"):
        video = _video("Night Drive", "Release - Topic", (credit,))
        scored = score(song, video)
        assert scored.score == 1.0, credit
        assert scored.channel_rank == CHANNEL_TOPIC, credit
    single = Song("Night Drive", ("Act B",), 200)
    assert score(single, _video("Night Drive", "Release - Topic", ("Act A & Act B",))).score == 1.0


def test_simon_and_garfunkel_is_one_name() -> None:
    song = Song("The Boxer", ("Simon & Garfunkel",), 308)
    video = _video("The Boxer", "Release - Topic", ("Simon & Garfunkel",), 308)
    scored = score(song, video)
    assert scored.score == 1.0
    assert scored.channel_rank == CHANNEL_TOPIC
    other = _video("The Boxer", "Release - Topic", ("Paul Anka",), 308)
    assert score(song, other).score < ACCEPT


def test_topic_video_credited_to_the_artist_on_another_acts_topic_channel_is_rank_two() -> None:
    video = _video("Night Drive", "Other Act - Topic", ("First Act",))
    scored = score(SONG, video)
    assert scored.score == 1.0
    assert scored.channel_rank == CHANNEL_OTHER


def test_credits_are_ignored_on_an_ordinary_channel() -> None:
    plain = _video("Night Drive", "Random Uploader", ())
    credited = _video("Night Drive", "Random Uploader", ("First Act",))
    assert score(SONG, credited).score == score(SONG, plain).score
    assert score(SONG, credited).score < ACCEPT
    assert score(SONG, credited).channel_rank == CHANNEL_OTHER


def test_credits_never_use_the_video_title_or_channel_name() -> None:
    video = _video("First Act - Night Drive", "First Act Official - Topic", ("Zed Band",))
    assert score(SONG, video).score < ACCEPT


def test_accept_other_channel_constant() -> None:
    assert ACCEPT_OTHER_CHANNEL == 0.90


def _other_channel_video(seconds: float) -> Video:
    return Video("v", "First Act - Night Drive", "Random Uploader", seconds)


def test_other_channel_is_accepted_at_exactly_point_nine() -> None:
    video = _other_channel_video(191.0)  # 9 s off: duration 0.5 -> 0.45+0.35+0.10
    scored = score(SONG, video)
    assert scored.channel_rank == CHANNEL_OTHER
    assert scored.score == 0.9
    assert decide(SONG, [video]).accepted == scored


def test_other_channel_just_below_point_nine_goes_to_review() -> None:
    video = _other_channel_video(190.9)
    assert 0.8 <= score(SONG, video).score < 0.9
    assert decide(SONG, [video]).accepted is None


@pytest.mark.parametrize(("channel", "rank"), [("First Act - Topic", 0), ("First Act Official", 1)])
def test_topic_and_artist_channels_are_accepted_at_point_eight(channel: str, rank: int) -> None:
    video = Video("v", "Night Drive", channel, 140)  # 60 s off: no duration marks
    scored = score(SONG, video)
    assert scored.channel_rank == rank
    assert scored.score == 0.8
    assert decide(SONG, [video]).accepted == scored


def test_a_weak_other_channel_never_competes_with_a_better_one() -> None:
    weak = Video("w", "First Act - Night Drive", "Random Uploader", 191.0)
    own = Video("o", "Night Drive", "First Act Official", 140)
    assert decide(SONG, [weak, own]).accepted == score(SONG, own)
