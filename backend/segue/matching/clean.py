"""Turn song and video titles into comparable text."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from segue.matching.score import Song

# Words that make a recording a different version of the song. Each kind has one canonical
# word and the spellings that mean it, as patterns on folded text (accents and the dotless i
# are already gone there). Spellings in other languages map to the same word.
_VERSION_KINDS: tuple[tuple[str, str], ...] = (
    ("live", r"live|canli|en vivo|ao vivo"),
    ("karaoke", r"karaoke"),
    ("remix", r"remix"),
    ("acoustic", r"acoustic|akustik|acustico|acustica"),
    ("instrumental", r"instrumental|enstrumantal|altyapi"),
    ("sped up", r"sped up"),
    ("slowed", r"slowed"),
    ("cover", r"cover"),
    ("edit", r"edit"),
    ("demo", r"demo"),
    ("unplugged", r"unplugged"),
    ("nightcore", r"nightcore"),
    ("8d", r"8d"),
    ("reaction", r"reaction"),
    ("tutorial", r"tutorial"),
    ("mashup", r"mashup"),
    ("acapella", r"a ?cap{1,2}ella"),
    ("piano version", r"piano version"),
    ("orchestral version", r"orchestral version"),
    ("bass boosted", r"bass boosted"),
    ("type beat", r"type beat"),
    ("reprise", r"reprise"),
    ("extended", r"extended"),
    ("radio mix", r"radio mix"),
    ("lofi", r"lo[- ]?fi"),
    ("clean", r"clean version|edited"),
)
_VERSION_PATTERNS = tuple(
    (word, re.compile(rf"(?<!\w)(?:{spellings})(?!\w)")) for word, spellings in _VERSION_KINDS
)
# "Clean" is also an ordinary song title, so it only counts as the whole content of a bracket.
_BRACKETED_CLEAN = re.compile(r"[(\[【]\s*clean\s*[)\]】]")

# Words that mark a bracketed part of a title as packaging, not part of the song name.
_NOISE = (
    r"official|lyrics?|lyric video|audio|visuali[sz]er|video|hd|hq|4k|mv|m/v"
    r"|remaster(?:ed)?|feat\.?|ft\.?|featuring|with|explicit|clip"
)
_BRACKETED_NOISE = re.compile(
    rf"\s*[(\[【][^)\]】]*(?<!\w)(?:{_NOISE})(?!\w)[^)\]】]*[)\]】]", re.IGNORECASE
)
_TRAILING_REMASTER = re.compile(
    r"\s+-\s+(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*$", re.IGNORECASE
)
_TRAILING_FEATURING = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s.*$", re.IGNORECASE)
_TRAILING_PIPE_PART = re.compile(r"\s*\|.*$")
_WHITESPACE = re.compile(r"\s+")
_EDGE_PUNCTUATION = " -–—|\"'“”"
_DASHES = "-–—"


def fold(text: str) -> str:
    """Lowercase text and drop accents from Latin letters only.

    Japanese voiced marks and similar are kept, so が and か stay different.
    """
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    kept: list[str] = []
    base = ""
    for char in decomposed:
        if unicodedata.combining(char):
            if "LATIN" in unicodedata.name(base, ""):
                continue
        else:
            base = char
        kept.append(char)
    return unicodedata.normalize("NFC", "".join(kept))


def _strip_noise(text: str) -> str:
    """Remove bracketed packaging, remaster notes and featuring credits."""
    text = _BRACKETED_NOISE.sub("", text)
    text = _TRAILING_REMASTER.sub("", text)
    return _TRAILING_FEATURING.sub("", text)


def clean_title(title: str, artists: Sequence[str] = ()) -> str:
    """Reduce a title to the song name for comparison.

    Never returns an empty string for a non-blank title: when everything would
    be removed, the folded original is returned.
    """
    folded = fold(title)
    text = _strip_noise(folded)
    for artist in artists:
        name = re.escape(fold(artist))
        if not name:
            continue
        text = re.sub(rf"^\s*{name}\s*[{_DASHES}:|]\s*", "", text)
        text = re.sub(rf"\s*[{_DASHES}|]\s*{name}\s*$", "", text)
    without_pipe_part = _TRAILING_PIPE_PART.sub("", text)
    if without_pipe_part.strip():
        text = without_pipe_part
    text = _WHITESPACE.sub(" ", text).strip(_EDGE_PUNCTUATION)
    return text or folded.strip()


def version_words(title: str) -> frozenset[str]:
    """Return the canonical version words (live, remix, ...) found in a title."""
    folded = fold(title)
    found = {word for word, pattern in _VERSION_PATTERNS if pattern.search(folded)}
    if _BRACKETED_CLEAN.search(folded):
        found.add("clean")
    return frozenset(found)


_TITLE_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_SEGMENT_BREAK = re.compile(r"[()\[\]【】|\-–—]")
_ROMAN_NUMERALS = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x") + (
    "xi",
    "xii",
    "xiii",
    "xiv",
    "xv",
    "xvi",
    "xvii",
    "xviii",
    "xix",
    "xx",
)
_ROMAN = {numeral: value for value, numeral in enumerate(_ROMAN_NUMERALS, 1)}
_BRACKETED = re.compile(r"[(\[【][^)\]】]*[)\]】]")
_PART_MARKERS = frozenset({"pt", "part", "vol"})


def _number(word: str, *, allow_single_letter: bool) -> int | None:
    """The part number a word stands for, or None. Years and other long numbers are not parts."""
    if word.isascii() and word.isdigit():
        value = int(word)
        return value if 1 <= value <= 99 else None
    if len(word) == 1 and not allow_single_letter:
        return None
    return _ROMAN.get(word)


def _words_numbers(words: Sequence[str]) -> set[int]:
    """Part numbers in a run of words; a single letter counts only as the last, after a word."""
    found: set[int] = set()
    for index, word in enumerate(words):
        last_after_word = index == len(words) - 1 and index > 0
        number = _number(word, allow_single_letter=last_after_word)
        if number is not None:
            found.add(number)
    return found


def part_numbers(cleaned_title: str) -> frozenset[int]:
    """The part numbers (2, II, Pt. 2) in a cleaned title; a single I, V or X only at the end."""
    return frozenset(_words_numbers(_TITLE_WORD.findall(cleaned_title)))


def _numbers_anywhere(title: str) -> set[int]:
    """Part numbers in a folded title, also at the end of each bracketed or dashed segment."""
    found: set[int] = set()
    for segment in _SEGMENT_BREAK.split(title):
        found |= _words_numbers(_TITLE_WORD.findall(segment))
    return found


def _own_numbers(video_cleaned: str) -> set[int]:
    """The video's own part numbers: its cleaned title without brackets, any I, V or X counted."""
    words = _TITLE_WORD.findall(_BRACKETED.sub(" ", video_cleaned))
    return {n for word in words if (n := _number(word, allow_single_letter=True)) is not None}


def parts_differ(song_cleaned: str, video_cleaned: str, video_title: str) -> bool:
    """Whether two titles name different parts of a series (Interlude I and Interlude II).

    True when the video's own part numbers are not the song's, or when the video's cleaned
    title is the song's followed by a part number the song does not have. Numbers elsewhere
    in the title (a bracket, after a pipe) count only when the video has no part number of
    its own, so a stray number cannot hide a different part.
    """
    song_numbers = part_numbers(song_cleaned)
    if song_numbers:
        own = _own_numbers(video_cleaned)
        if own:
            if own != song_numbers:
                return True
        elif not song_numbers <= _numbers_anywhere(fold(video_title)):
            return True
    song_words = _TITLE_WORD.findall(song_cleaned)
    video_words = _TITLE_WORD.findall(video_cleaned)
    rest = video_words[len(song_words) :]
    if not song_words or video_words[: len(song_words)] != song_words or not 1 <= len(rest) <= 2:
        return False
    if len(rest) == 2 and rest[0] not in _PART_MARKERS:
        return False
    return _number(rest[-1], allow_single_letter=True) is not None


def search_query(song: Song) -> str:
    """Build a search text from the song title without noise, plus the first artist.

    Keeps the original letters, including accents.
    """
    title = _strip_noise(song.title).strip() or song.title.strip()
    parts = [title, song.artists[0]] if song.artists else [title]
    return " ".join(part for part in parts if part)


_ARTIST_PHRASE = '"Provided to YouTube by"'


def artist_search_query(song: Song) -> str:
    """The search text plus the quoted phrase that artist-owned uploads carry in their description.

    Double quotes in the song's own title or artist are removed first, so they cannot pair up
    with the quotes of the phrase.
    """
    plain = replace(
        song,
        title=song.title.replace('"', ""),
        artists=tuple(artist.replace('"', "") for artist in song.artists),
    )
    return f"{_WHITESPACE.sub(' ', search_query(plain)).strip()} {_ARTIST_PHRASE}"


_PROVIDED_BY_YOUTUBE = "Provided to YouTube by"
_CREDIT_SEPARATOR = " · "


def credits_from_description(description: str) -> tuple[str, ...]:
    """The artists YouTube lists in the description of one of its own uploads.

    Such a description starts with "Provided to YouTube by <label>" and has a line
    "Song Title · First Artist · Second Artist". An ordinary uploader's text is never trusted.
    """
    if not description.startswith(_PROVIDED_BY_YOUTUBE):
        return ()
    for line in description.splitlines():
        if _CREDIT_SEPARATOR in line:
            parts = line.split(_CREDIT_SEPARATOR)[1:]
            return tuple(part.strip() for part in parts if part.strip())
    return ()
