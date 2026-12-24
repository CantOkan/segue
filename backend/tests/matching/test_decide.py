import pytest

from segue.matching.choose import (
    ACCEPT,
    CHANNEL_PREFERENCE_MARGIN,
    accept_from_other_search,
    decide,
)
from segue.matching.clean import clean_title, parts_differ
from segue.matching.score import Song, Video, score

CASES = [  # title, artists, seconds, video title, channel, seconds, accepted
    ("Umbrella (feat. JAY-Z)", ["Rihanna"], 275, "Umbrella", "Rihanna - Topic", 276, True),
    (
        "Umbrella (feat. JAY-Z)",
        ["Rihanna"],
        275,
        "Rihanna - Umbrella (Orange Version) (Official Music Video) ft. JAY-Z",
        "RihannaVEVO",
        254,
        False,
    ),
    (
        "Bohemian Rhapsody - Remastered 2011",
        ["Queen"],
        354,
        "Queen – Bohemian Rhapsody (Official Video Remastered)",
        "Queen Official",
        360,
        True,
    ),
    (
        "Blinding Lights",
        ["The Weeknd"],
        200,
        "The Weeknd - Blinding Lights (Official Audio)",
        "TheWeekndVEVO",
        202,
        True,
    ),
    ("Şımarık", ["Tarkan"], 192, "Simarik", "Tarkan - Topic", 193, True),
    ("夜に駆ける", ["YOASOBI"], 261, "夜に駆ける", "YOASOBI - Topic", 261, True),
    (
        "Dancing Queen",
        ["ABBA"],
        230,
        "Dancing Queen (Karaoke Version)",
        "Sing King",
        231,
        False,
    ),
    (
        "Creep",
        ["Radiohead"],
        238,
        "Radiohead - Creep (Live at Glastonbury)",
        "Radiohead",
        240,
        False,
    ),
    ("Strobe", ["deadmau5"], 637, "deadmau5 - Strobe (Club Edit)", "deadmau5", 636, False),
    ("Bad Habit", ["Steve Lacy"], 232, "Steve Lacy - Bad Habit (sped up)", "xyz", 190, False),
    ("Hallelujah", ["Jeff Buckley"], 413, "Hallelujah", "Pentatonix - Topic", 269, False),
    (
        "Layla - Acoustic; Live at MTV Unplugged",
        ["Eric Clapton"],
        286,
        "Layla (Acoustic Live)",
        "Eric Clapton - Topic",
        290,
        False,
    ),
    ("Live", ["Some Band"], 200, "Live", "Some Band - Topic", 200, True),
    ("Video", ["India.Arie"], 244, "Video", "India.Arie - Topic", 245, True),
    (
        "Live Forever",
        ["Oasis"],
        276,
        "Oasis - Live Forever (Official Video)",
        "OasisVEVO",
        277,
        True,
    ),
    ("Clean", ["Some Band"], 200, "Clean", "Some Band - Topic", 200, True),
    ("Extended Play", ["Some Band"], 200, "Extended Play", "Some Band - Topic", 200, True),
    ("What Am I", ["Some Band"], 200, "What Am I", "Some Band - Topic", 200, True),
    ("505", ["Arctic Monkeys"], 253, "505", "Arctic Monkeys - Topic", 253, True),
    ("7 Years", ["Lukas Graham"], 237, "7 Years", "Lukas Graham - Topic", 237, True),
    ("1979", ["The Smashing Pumpkins"], 265, "1979", "The Smashing Pumpkins - Topic", 265, True),
    ("P.I.M.P.", ["50 Cent"], 254, "P.I.M.P.", "50 Cent - Topic", 254, True),
    ("Malcolm X", ["Some Band"], 200, "Malcolm X", "Some Band - Topic", 200, True),
    ("Moonlight, Pt. II", ["Some Band"], 200, "Moonlight Pt. 2", "Some Band - Topic", 200, True),
    ("Interlude", ["Some Band"], 90, "Interlude II", "Some Band - Topic", 90, False),
    ("Interlude I", ["Some Band"], 90, "Interlude II", "Some Band - Topic", 90, False),
    ("Interlude II", ["Some Band"], 90, "Interlude I", "Some Band - Topic", 90, False),
    ("Interlude II", ["Some Band"], 90, "Interlude", "Some Band - Topic", 90, False),
    ("Interlude", ["Some Band"], 90, "Interlude Part 2", "Some Band - Topic", 90, False),
    ("Night Drive", ["Some Band"], 200, "Night Drive", "Some Band - Topic", 200, True),
    (
        "Night Drive - Live",
        ["Some Band"],
        200,
        "Night Drive (En Vivo)",
        "Some Band - Topic",
        200,
        True,
    ),
    ("Night Drive - Live", ["Some Band"], 200, "Night Drive", "Some Band - Topic", 200, False),
    ("Night Drive", ["Some Band"], 200, "Night Drive (Clean)", "Some Band - Topic", 200, False),
    (
        "Night Drive",
        ["Some Band"],
        200,
        "Night Drive (Extended Mix)",
        "Some Band - Topic",
        200,
        False,
    ),
    (
        "Night Drive",
        ["Some Band"],
        200,
        "Night Drive (A Cappella)",
        "Some Band - Topic",
        200,
        False,
    ),
]


@pytest.mark.parametrize(
    ("title", "artists", "seconds", "video_title", "channel", "video_seconds", "accepted"), CASES
)
def test_decision(
    title: str,
    artists: list[str],
    seconds: float,
    video_title: str,
    channel: str,
    video_seconds: float,
    accepted: bool,
) -> None:
    song = Song(title, tuple(artists), seconds)
    video = Video("v1", video_title, channel, video_seconds)
    assert (decide(song, [video]).accepted is not None) == accepted


def test_topic_channel_wins_over_higher_score() -> None:
    song = Song("Blinding Lights", ("The Weeknd",), 200)
    perfect_upload = Video("up", "The Weeknd - Blinding Lights", "Some Fan Channel", 200)
    topic = Video("topic", "Blinding Lights", "The Weeknd - Topic", 205)
    assert score(song, perfect_upload).score > score(song, topic).score >= ACCEPT
    decision = decide(song, [perfect_upload, topic])
    assert decision.accepted is not None
    assert decision.accepted.video.id == "topic"
    assert decision.accepted.channel_rank == 0


def test_review_keeps_five_best_candidates() -> None:
    song = Song("Blinding Lights", ("The Weeknd",), 200)
    videos = [Video(f"v{i}", f"Blinding Lights {'x' * i}", "Random", 200 + 2 * i) for i in range(8)]
    decision = decide(song, videos)
    assert decision.accepted is None
    assert len(decision.candidates) == 5
    scores = [c.score for c in decision.candidates]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] == max(score(song, v).score for v in videos)


def test_accepted_is_among_candidates() -> None:
    song = Song("Umbrella", ("Rihanna",), 275)
    good = Video("good", "Umbrella", "Rihanna - Topic", 276)
    bad = Video("bad", "Umbrella (Karaoke)", "Sing King", 275)
    decision = decide(song, [bad, good])
    assert decision.accepted is not None
    assert decision.accepted in decision.candidates
    assert decision.candidates[0].video.id == "good"


def test_equal_scores_prefer_lower_channel_rank() -> None:
    song = Song("Umbrella", ("Rihanna",), 275)
    other = Video("other", "Rihanna - Umbrella", "Random Uploader", 275)
    topic = Video("topic", "Umbrella", "Rihanna - Topic", 275)
    scored_other, scored_topic = score(song, other), score(song, topic)
    assert scored_other.score == scored_topic.score
    assert decide(song, [other, topic]).candidates[0].video.id == "topic"


def test_no_videos() -> None:
    decision = decide(Song("Creep", ("Radiohead",), 238), [])
    assert decision.accepted is None
    assert decision.candidates == ()


def test_empty_titles_artists_and_zero_duration_do_not_crash() -> None:
    assert decide(Song("", (), 0), [Video("v", "", "", 0)]).accepted is None
    assert (
        decide(Song("Creep", (), 0), [Video("v", "Creep", "Radiohead - Topic", 0)]).accepted is None
    )
    scored = score(Song("", (), 0), Video("v", "", "", 0))
    assert 0.0 <= scored.score <= 1.0


def test_topic_channel_of_other_artist_is_rank_two() -> None:
    song = Song("Hallelujah", ("Jeff Buckley",), 413)
    assert score(song, Video("v", "Hallelujah", "Pentatonix - Topic", 413)).channel_rank == 2
    assert score(song, Video("v", "Hallelujah", "Jeff Buckley - Topic", 413)).channel_rank == 0
    assert score(song, Video("v", "Hallelujah", "Jeff Buckley Official", 413)).channel_rank == 1


def test_result_of_another_search_needs_more() -> None:
    song = Song("Umbrella", ("Rihanna",), 275)
    topic = Video("t", "Umbrella", "Rihanna - Topic", 275)
    own = Video("o", "Umbrella", "RihannaVEVO", 275)
    stranger = Video("s", "Rihanna - Umbrella", "Random Uploader", 275)
    live = Video("l", "Umbrella (Live)", "Rihanna - Topic", 275)
    weak = Video("w", "Umbrella", "Rihanna - Topic", 290)
    assert accept_from_other_search(song, topic)
    assert accept_from_other_search(song, own)
    assert not accept_from_other_search(song, stranger)  # rank 2
    assert not accept_from_other_search(song, live)  # version differs
    assert 0.80 <= score(song, weak).score < 0.90
    assert not accept_from_other_search(song, weak)  # score below 0.90


def test_artist_name_inside_song_title_gives_no_artist_credit() -> None:
    song = Song("Killer Queen", ("Queen",), 179)
    imposter = Video("v", "Killer Queen", "Random Cover Band", 180)
    assert score(song, imposter).score < ACCEPT
    assert decide(song, [imposter]).accepted is None


def test_artist_name_outside_song_title_still_gives_credit() -> None:
    song = Song("Killer Queen", ("Queen",), 179)
    upload = Video("v", "Queen - Killer Queen (Official Video)", "Random Uploader", 180)
    assert score(song, upload).score >= ACCEPT
    assert decide(song, [upload]).accepted is not None


def test_self_titled_song_on_unrelated_channel_goes_to_review() -> None:
    song = Song("Black Sabbath", ("Black Sabbath",), 380)
    unrelated = Video("v", "Black Sabbath", "Unrelated Channel", 380)
    assert decide(song, [unrelated]).accepted is None
    own = Video("t", "Black Sabbath", "Black Sabbath - Topic", 380)
    assert decide(song, [unrelated, own]).accepted == score(song, own)


@pytest.mark.parametrize(("song_s", "video_s"), [(0, 0), (0, 200), (200, 0), (-1, -1)])
def test_unknown_duration_gets_no_duration_credit(song_s: float, video_s: float) -> None:
    song = Song("Creep", ("Radiohead",), song_s)
    video = Video("v", "Radiohead - Creep", "Radiohead - Topic", video_s)
    assert score(song, video).score == pytest.approx(0.8)
    assert decide(song, [video]).accepted is not None  # 0.80 is still enough with a Topic channel


@pytest.mark.parametrize(
    "video_title",
    ["Killer-Queen", "Killer  Queen", "Killer_Queen", "Killer Queen!", "KILLER.QUEEN"],
)
def test_spacing_and_punctuation_variants_of_song_title_give_no_artist_credit(
    video_title: str,
) -> None:
    song = Song("Killer Queen", ("Queen",), 179)
    imposter = Video("v", video_title, "Random Cover Band", 180)
    assert score(song, imposter).score < ACCEPT
    assert decide(song, [imposter]).accepted is None


@pytest.mark.parametrize(
    "video_title",
    ["Queen - Killer Queen (Official Video)", "Killer Queen - Queen", "Queen: Killer-Queen"],
)
def test_artist_next_to_song_title_still_gives_credit(video_title: str) -> None:
    song = Song("Killer Queen", ("Queen",), 179)
    upload = Video("v", video_title, "Random Uploader", 180)
    assert decide(song, [upload]).accepted is not None


def test_words_before_and_after_removed_title_are_not_joined() -> None:
    song = Song("Killer Queen", ("Queen",), 179)
    # Cutting the title out of "Que Killer Queen en" must not leave "Queen" behind.
    assert score(song, Video("v", "Que Killer Queen en", "Random Cover Band", 180)).score < ACCEPT


@pytest.mark.parametrize(
    ("artist", "title", "video_title"),
    [
        ("AC/DC", "Thunderstruck", "AC/DC - Thunderstruck (Official Video)"),
        ("AC/DC", "Thunderstruck", "AC-DC Thunderstruck"),
        ("a-ha", "Take On Me", "a-ha - Take On Me"),
        ("a-ha", "Take On Me", "A HA: Take On Me"),
        ("YOASOBI", "夜に駆ける", "YOASOBI - 夜に駆ける (Official Video)"),
    ],
)
def test_artists_with_punctuation_and_japanese_titles_get_credit(
    artist: str, title: str, video_title: str
) -> None:
    song = Song(title, (artist,), 200)
    assert decide(song, [Video("v", video_title, "Random Uploader", 200)]).accepted is not None


def test_japanese_title_without_spaces_gives_no_artist_credit_to_imposter() -> None:
    song = Song("夜に駆ける", ("YOASOBI",), 261)
    assert decide(song, [Video("v", "夜に駆ける", "Random Uploader", 261)]).accepted is None


def test_artist_name_that_is_the_song_title_with_punctuation() -> None:
    song = Song("A-ha", ("a-ha",), 200)
    assert decide(song, [Video("v", "A ha", "Random Uploader", 200)]).accepted is None


def _channel_song() -> tuple[Song, Video]:
    song = Song("Umbrella", ("Rihanna",), 275)
    stranger = Video("other", "Rihanna - Umbrella", "Random Uploader", 275)
    return song, stranger


def test_artist_channel_does_not_beat_clearly_better_match() -> None:
    song, stranger = _channel_song()
    other_recording = Video("own", "Umbrella", "Rihanna Official", 350)  # 75 seconds longer
    assert score(song, stranger).score == 1.0
    assert score(song, other_recording).score == 0.8
    assert score(song, other_recording).channel_rank == 1
    decision = decide(song, [other_recording, stranger])
    assert decision.accepted is not None
    assert decision.accepted.video.id == "other"


def test_artist_channel_still_wins_within_the_margin() -> None:
    song, stranger = _channel_song()
    own = Video("own", "Umbrella", "Rihanna Official", 283)  # 8 seconds off
    assert 0.90 < score(song, own).score < 0.95
    decision = decide(song, [stranger, own])
    assert decision.accepted is not None
    assert decision.accepted.video.id == "own"


def test_a_gap_of_exactly_the_margin_counts_as_inside() -> None:
    song, stranger = _channel_song()
    own = Video("own", "Umbrella", "Rihanna Official", 284)  # 9 seconds off: 0.90
    assert score(song, own).score == 0.9
    assert CHANNEL_PREFERENCE_MARGIN == 0.10
    assert decide(song, [stranger, own]).accepted == score(song, own)


def test_a_gap_just_over_the_margin_counts_as_outside() -> None:
    song, stranger = _channel_song()
    own = Video("own", "Umbrella", "Rihanna Official", 284.1)
    assert 0.8 < score(song, own).score < 0.9
    assert decide(song, [stranger, own]).accepted == score(song, stranger)


def test_margin_is_measured_from_best_acceptable_score_only() -> None:
    song, stranger = _channel_song()
    # Better but unacceptable (version differs) must not shrink the contest.
    live = Video("live", "Rihanna - Umbrella (Live)", "Random Uploader", 275)
    own = Video("own", "Umbrella", "Rihanna Official", 350)
    assert score(song, live).version_differs
    assert decide(song, [live, own]).accepted == score(song, own)
    assert decide(song, [live, own, stranger]).accepted == score(song, stranger)


def test_part_numbers_elsewhere_in_a_video_title_do_not_differ() -> None:
    song = Song("Night Drive", ("Some Band",), 200)
    for video_title in [
        "Night Drive 148 BPM",
        "Night Drive (1971)",
        "Night Drive 2022",
        "Night Drive 4K",
    ]:
        assert not score(song, Video("v", video_title, "Some Band - Topic", 200)).version_differs
    numbered = Song("Night Drive 2", ("Some Band",), 200)
    assert not score(numbered, Video("v", "Night Drive Pt. 2", "x", 200)).version_differs
    assert score(numbered, Video("v", "Night Drive", "x", 200)).version_differs


@pytest.mark.parametrize(
    ("song_title", "video_title"),
    [
        ("Interlude II", "Interlude I"),
        ("Interlude II", "Interlude I (2)"),
        ("Interlude II", "Interlude I [Official Audio] 2"),
        ("Song Pt. 1", "Song Pt. 2 (Official Video 1)"),
        ("Song Pt. 2", "Song Pt. 1 [2]"),
        ("Song Pt. 2", "Song Pt. 1 | 2"),
    ],
)
def test_stray_number_does_not_hide_a_different_part(song_title: str, video_title: str) -> None:
    song = Song(song_title, ("Some Band",), 90)
    video = Video("v", video_title, "Some Band - Topic", 90)
    assert score(song, video).version_differs
    assert decide(song, [video]).accepted is None


@pytest.mark.parametrize(
    ("song_title", "video_title"),
    [
        ("Tune 10", "Tune 100"),
        ("Tune 100", "Tune 10"),
        ("Tune 100", "Tune 101"),
        ("Tune", "Tune 100"),
        ("Tune 100", "Tune"),
        ("Night Drive", "Night Drive 360°"),  # not another part, but nothing tells them apart
    ],
)
def test_numbers_up_to_999_tell_parts_apart(song_title: str, video_title: str) -> None:
    song = Song(song_title, ("Some Band",), 90)
    video = Video("v", video_title, "Some Band - Topic", 90)
    assert score(song, video).version_differs
    assert decide(song, [video]).accepted is None


@pytest.mark.parametrize(
    ("song_title", "video_title"),
    [
        ("Song 3", "Song | 3"),
        ("Tune 100", "Tune 100 (Official Video)"),
        ("505", "Some Band - 505"),
        ("Song", "Song 2022"),
        ("Song, Pt. II", "Song Pt. 2 (Official Video)"),
        ("Song Pt. 2", "Some Band - Song, Part 2 [4K]"),
        ("7 Years", "7 Years (Lyrics)"),
    ],
)
def test_same_part_written_differently_does_not_differ(song_title: str, video_title: str) -> None:
    song = Song(song_title, ("Some Band",), 90)
    video = Video("v", video_title, "Some Band - Topic", 90)
    assert not score(song, video).version_differs


def test_single_i_and_year_in_a_live_title_do_not_differ_by_part() -> None:
    # Live is a different version word; the part-number check alone must not object.
    video = "What Am I (Live 2019)"
    assert not parts_differ(clean_title("What Am I"), clean_title(video), video)
