"""Turn song and video titles into comparable text."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from segue.matching.score import Song

# Words that make a recording a different version of the song.
_VERSION_WORDS = (
    "live",
    "karaoke",
    "remix",
    "acoustic",
    "instrumental",
    "sped up",
    "slowed",
    "cover",
    "edit",
    "demo",
    "unplugged",
    "nightcore",
    "8d",
    "reaction",
    "tutorial",
    "mashup",
)
_VERSION_WORD_PATTERN = re.compile(
    r"(?<!\w)(" + "|".join(re.escape(word) for word in _VERSION_WORDS) + r")(?!\w)"
)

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
    """Return the version words (live, remix, ...) that appear as whole words."""
    return frozenset(_VERSION_WORD_PATTERN.findall(fold(title)))


def search_query(song: Song) -> str:
    """Build a search text from the song title without noise, plus the first artist.

    Keeps the original letters, including accents.
    """
    title = _strip_noise(song.title).strip() or song.title.strip()
    parts = [title, song.artists[0]] if song.artists else [title]
    return " ".join(part for part in parts if part)
