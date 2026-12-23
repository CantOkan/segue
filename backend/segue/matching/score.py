"""Score how likely a YouTube video is the same recording as a Spotify song."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz, utils

from segue.matching.clean import clean_title, fold, parts_differ, version_words

TITLE_WEIGHT = 0.45
ARTIST_WEIGHT = 0.35
DURATION_WEIGHT = 0.20

DURATION_FULL_MARKS_S = 3.0  # at most this far apart scores 1.0
DURATION_NO_MARKS_S = 15.0  # this far apart or more scores 0.0

# Two names count as the same artist at or above this ratio.
SAME_NAME_RATIO = 0.90

CHANNEL_TOPIC = 0  # "<artist> - Topic": YouTube's own auto-generated channel
CHANNEL_ARTIST = 1  # the artist's own channel
CHANNEL_OTHER = 2

_CHANNEL_SUFFIX = re.compile(r"(?:\s*-\s*topic|vevo|\s*official(?:\s+channel)?)$")
_WORD = re.compile(r"[^\W_]+")
_TOPIC_SUFFIX = re.compile(r"\s*-\s*topic$")


@dataclass(frozen=True)
class Song:
    title: str
    artists: tuple[str, ...]  # in Spotify order; the first is the main artist
    duration_s: float


@dataclass(frozen=True)
class Video:
    id: str
    title: str
    channel: str
    duration_s: float


@dataclass(frozen=True)
class Scored:
    video: Video
    score: float
    # The video is another version: other version words, or another part (Interlude I / II).
    version_differs: bool
    channel_rank: int  # 0 Topic channel, 1 artist's own channel, 2 other


@dataclass(frozen=True)
class _ArtistName:
    folded: str
    squeezed: str  # folded, without spaces
    words: tuple[str, ...]  # what is left of the folded name once punctuation is dropped


@dataclass(frozen=True)
class _SongProfile:
    """Everything about a song that does not depend on the video, computed once."""

    clean_title: str
    folded_title: str
    version_words: frozenset[str]
    artists: tuple[_ArtistName, ...]
    artist_names: tuple[str, ...]
    # The song's own title as words (longest form first), so it can be cut out of a video
    # title before looking for the artist's name (Queen in "Killer Queen" is not the band).
    title_word_forms: tuple[tuple[str, ...], ...]


def _words(folded_text: str) -> tuple[str, ...]:
    """Split folded text into words the way the title ratio does: punctuation is a space."""
    return tuple(_WORD.findall(folded_text))


def _find_run(haystack: Sequence[str], needle: Sequence[str]) -> int:
    """Index of the first consecutive run of `needle` in `haystack`, or -1."""
    size = len(needle)
    for start in range(len(haystack) - size + 1):
        if tuple(haystack[start : start + size]) == tuple(needle):
            return start
    return -1


@lru_cache(maxsize=4096)
def _profile(song: Song) -> _SongProfile:
    artists = tuple(
        _ArtistName(folded, folded.replace(" ", ""), _words(folded))
        for folded in (fold(name) for name in song.artists)
        if folded
    )
    cleaned = clean_title(song.title)
    forms = {_words(fold(song.title)), _words(cleaned)} - {()}
    return _SongProfile(
        clean_title=cleaned,
        folded_title=fold(song.title),
        version_words=version_words(song.title),
        artists=artists,
        artist_names=song.artists,
        title_word_forms=tuple(sorted(forms, key=len, reverse=True)),
    )


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return float(fuzz.token_sort_ratio(a, b, processor=utils.default_process)) / 100


def _channel_name(channel: str) -> str:
    return _CHANNEL_SUFFIX.sub("", fold(channel)).strip()


def _is_topic_channel(channel: str) -> bool:
    return _TOPIC_SUFFIX.search(fold(channel)) is not None


def _name_ratio(artist: _ArtistName, name: str) -> float:
    return max(_ratio(artist.folded, name), _ratio(artist.squeezed, name.replace(" ", "")))


def _outside_song_title(profile: _SongProfile, video_title: str) -> list[tuple[str, ...]]:
    """The video title's words with the song's own title cut out, as separate segments.

    The words before and after the cut are never joined into one run.
    """
    words = _words(fold(video_title))
    for form in profile.title_word_forms:
        start = _find_run(words, form)
        if start >= 0:
            return [words[:start], words[start + len(form) :]]
    return [words]


def _artist_score(profile: _SongProfile, video_title: str, channel_name: str) -> float:
    segments = _outside_song_title(profile, video_title)
    best = 0.0
    for artist in profile.artists:
        if artist.words and any(_find_run(segment, artist.words) >= 0 for segment in segments):
            return 1.0
        best = max(best, _name_ratio(artist, channel_name))
    return best


def _channel_rank(profile: _SongProfile, channel: str, channel_name: str) -> int:
    matches_artist = any(
        _name_ratio(artist, channel_name) >= SAME_NAME_RATIO for artist in profile.artists
    )
    if not matches_artist:
        return CHANNEL_OTHER
    return CHANNEL_TOPIC if _is_topic_channel(channel) else CHANNEL_ARTIST


def _duration_score(song_s: float, video_s: float) -> float:
    if song_s <= 0 or video_s <= 0:
        return 0.0  # a duration of 0 means unknown
    gap = abs(song_s - video_s)
    if gap <= DURATION_FULL_MARKS_S:
        return 1.0
    if gap >= DURATION_NO_MARKS_S:
        return 0.0
    return (DURATION_NO_MARKS_S - gap) / (DURATION_NO_MARKS_S - DURATION_FULL_MARKS_S)


def score(song: Song, video: Video) -> Scored:
    profile = _profile(song)
    channel_name = _channel_name(video.channel)
    video_cleaned = clean_title(video.title, profile.artist_names)
    title_score = max(
        _ratio(profile.clean_title, video_cleaned),
        _ratio(profile.folded_title, fold(video.title)),
    )
    total = (
        TITLE_WEIGHT * title_score
        + ARTIST_WEIGHT * _artist_score(profile, video.title, channel_name)
        + DURATION_WEIGHT * _duration_score(song.duration_s, video.duration_s)
    )
    return Scored(
        video=video,
        score=round(total, 3),
        version_differs=(
            profile.version_words != version_words(video.title)
            or parts_differ(profile.clean_title, video_cleaned, video.title)
        ),
        channel_rank=_channel_rank(profile, video.channel, channel_name),
    )
