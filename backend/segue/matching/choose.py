"""Pick the video to accept for a song, or hand the best few to review."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from segue.matching.score import CHANNEL_ARTIST, CHANNEL_OTHER, Scored, Song, Video, score

ACCEPT = 0.80
ACCEPT_OTHER_CHANNEL = 0.90  # a video from a channel unrelated to the artist needs more
ACCEPT_FROM_OTHER_SEARCH = 0.90
MAX_CANDIDATES = 5
# Only videos this close to the best acceptable score compete on channel rank.
CHANNEL_PREFERENCE_MARGIN = 0.10


def _thousandths(value: float) -> int:
    """Scores have 3 decimals; whole numbers keep a gap of exactly 0.10 exact."""
    return round(value * 1000)


@dataclass(frozen=True)
class Decision:
    accepted: Scored | None
    candidates: tuple[Scored, ...]  # best 5 by score, highest first; includes accepted


def is_acceptable(scored: Scored) -> bool:
    """Good enough to accept: the same version, and a score that fits the channel."""
    needed = ACCEPT_OTHER_CHANNEL if scored.channel_rank == CHANNEL_OTHER else ACCEPT
    return scored.score >= needed and not scored.version_differs


def decide(song: Song, videos: Sequence[Video]) -> Decision:
    """Accept the best trustworthy video, if any.

    A video is acceptable with the same version words as the song and a score of ACCEPT or
    higher, or ACCEPT_OTHER_CHANNEL on a channel that is neither the artist's nor a Topic
    channel. Only those within CHANNEL_PREFERENCE_MARGIN of the best of them compete: the
    lowest channel rank wins, then the highest score.
    """
    scored = sorted(
        (score(song, video) for video in videos),
        key=lambda s: (-s.score, s.channel_rank),
    )
    acceptable = [s for s in scored if is_acceptable(s)]
    best = max((_thousandths(s.score) for s in acceptable), default=0)
    margin = _thousandths(CHANNEL_PREFERENCE_MARGIN)
    contenders = [s for s in acceptable if best - _thousandths(s.score) <= margin]
    accepted = min(contenders, key=lambda s: (s.channel_rank, -s.score), default=None)
    candidates = scored[:MAX_CANDIDATES]
    if accepted is not None and accepted not in candidates:
        candidates = [*candidates[: MAX_CANDIDATES - 1], accepted]
    return Decision(accepted=accepted, candidates=tuple(candidates))


def accept_from_other_search(song: Song, video: Video) -> bool:
    """Whether a video found while searching for another song is also this song.

    Stricter than `decide`, because nothing searched for this song.
    """
    scored = score(song, video)
    return (
        not scored.version_differs
        and scored.score >= ACCEPT_FROM_OTHER_SEARCH
        and scored.channel_rank <= CHANNEL_ARTIST
    )
