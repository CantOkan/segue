import pytest

from segue.matching.choose import ACCEPT, accept_from_other_search, decide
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
