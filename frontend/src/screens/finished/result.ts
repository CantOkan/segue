import type { Move, Shelf } from "../../api/client";

/** How a move has ended, from its final check and from the shelf. */
export interface Result {
  moved: number;
  total: number;
  /** Songs that are not moved, each of them in one of these. */
  waiting: number;
  review: number;
  failed: number;
  /** Were on YouTube, and the final check did not find them there. */
  missing: number;
  skipped: number;
  /** Nothing says why, as after the clean-up. */
  left: number;
  isSpotifyChecked: boolean;
  isYouTubeChecked: boolean;
}

/** The shelf is newer than the report: the user can have skipped songs since the check. Where the
 * two do not agree, the worse one counts. */
export function resultOf({ report, cleaned_up }: Move, shelf: Shelf): Result {
  const songs = shelf.boards.flatMap((board) => board.songs);
  const count = (status: (typeof songs)[number]["status"]) =>
    songs.filter((song) => song.status === status).length;
  const moved = Math.min(shelf.moved, report?.songs_moved ?? shelf.moved);
  const total = Math.max(shelf.total, report?.songs_total ?? 0);
  const skipped = cleaned_up ? (report?.songs_skipped ?? 0) : count("skipped");
  const [waiting, review] = [count("waiting"), count("review")];
  const others = Math.max(0, total - moved - skipped - waiting - review);
  const missing = Math.min(report?.missing ?? 0, others);
  const failed = Math.max(0, Math.min(count("failed"), others) - missing);
  return {
    moved,
    total,
    waiting,
    review,
    failed,
    missing,
    skipped,
    left: others - missing - failed,
    isSpotifyChecked: report?.spotify_checked ?? false,
    isYouTubeChecked: report?.youtube_checked ?? false,
  };
}

export interface Reason {
  kind: "spotify" | "youtube" | "empty" | "waiting" | "review" | "failed" | "missing" | "left";
  /** How many songs it is about. 0 if it is about none in particular. */
  songs: number;
}

/** After the last sentence of a move the user cancels Spotify for good. So whatever Segue does not
 * know is a reason too. Songs that the user has skipped are none. */
export function reasonsToKeepSpotify(result: Result): Reason[] {
  const { isSpotifyChecked, isYouTubeChecked, total } = result;
  const songs = (["waiting", "review", "failed", "missing", "left"] as const).map((kind) => ({
    kind,
    songs: result[kind],
  }));
  return [
    ...(isSpotifyChecked ? [] : [{ kind: "spotify" as const, songs: 0 }]),
    ...(isYouTubeChecked ? [] : [{ kind: "youtube" as const, songs: 0 }]),
    ...(total > 0 ? [] : [{ kind: "empty" as const, songs: 0 }]),
    ...songs.filter((reason) => reason.songs > 0),
  ];
}

/** Whether the page may say "You can cancel Spotify Premium now." */
export function canCancelSpotify(result: Result): boolean {
  return reasonsToKeepSpotify(result).length === 0;
}
