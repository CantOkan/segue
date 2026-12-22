"""Pick the video to accept for a song, or hand the best few to review."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from segue.matching.score import CHANNEL_ARTIST, Scored, Song, Video, score

ACCEPT = 0.80
ACCEPT_FROM_OTHER_SEARCH = 0.90
MAX_CANDIDATES = 5


@dataclass(frozen=True)
class Decision:
    accepted: Scored | None
    candidates: tuple[Scored, ...]  # best 5 by score, highest first; includes accepted


def decide(song: Song, videos: Sequence[Video]) -> Decision:
    """Accept the best trustworthy video, if any.

    A video is acceptable at ACCEPT or higher with the same version words as the
    song. Among those, the lowest channel rank wins, then the highest score.
    """
    scored = sorted(
        (score(song, video) for video in videos),
        key=lambda s: (-s.score, s.channel_rank),
    )
    acceptable = [s for s in scored if s.score >= ACCEPT and not s.version_differs]
    accepted = min(acceptable, key=lambda s: (s.channel_rank, -s.score), default=None)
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
