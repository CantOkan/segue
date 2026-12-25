import type { ByHandItem, Move, Report, Shelf } from "../../api/client";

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
  /** Nothing says why, or it is after the clean-up: Segue can do nothing for them any more. */
  left: number;
  /** After the clean-up: what was not moved, and what the user has ticked off since then. */
  addedByUser: number;
  isSpotifyChecked: boolean;
  /** It is not checked then. */
  isSpotifyReadInPart: boolean;
  /** Of the lists with less in them than Spotify says. A tick on the by-hand list means that the
   * user has compared one, and the next check counts it. */
  toCompare: number;
  compared: number;
  /** Lists that Segue could not even open. A tick does not help there, only another try. */
  unopened: number;
  isYouTubeChecked: boolean;
}

/** The shelf is newer than the report: the user can have skipped songs since the check. Where the
 * two do not agree, the worse one counts. */
export function resultOf(
  { report, cleaned_up }: Move,
  shelf: Shelf,
  byHand: Pick<ByHandItem, "kind" | "cause" | "done" | "tick_settles">[],
): Result {
  const unread = byHand.filter((item) => item.cause === "problem" && item.kind === "playlist");
  const short = unread.filter((item) => item.tick_settles);
  const toCompare = short.filter((item) => !item.done).length;
  // The user can have taken back a tick that the last check has counted.
  const isUndone = toCompare > 0 && (report?.lists_checked_by_user ?? 0) > 0;
  const checks = {
    isSpotifyChecked: (report?.spotify_checked ?? false) && !isUndone,
    isSpotifyReadInPart: (report?.read_in_part.includes("playlist") ?? false) || isUndone,
    isYouTubeChecked: report?.youtube_checked ?? false,
    toCompare,
    compared: short.length - toCompare,
    unopened: unread.length - short.length,
  };
  if (cleaned_up) return { ...afterCleanUp(report, shelf, byHand), ...checks };
  const songs = shelf.boards.flatMap((board) => board.songs);
  const count = (status: (typeof songs)[number]["status"]) =>
    songs.filter((song) => song.status === status).length;
  const moved = Math.min(shelf.moved, report?.songs_moved ?? shelf.moved);
  const total = Math.max(shelf.total, report?.songs_total ?? 0);
  const skipped = count("skipped");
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
    addedByUser: 0,
    ...checks,
  };
}

/** The shelf has only numbers then, and each song that was not moved is on the by-hand list. */
function afterCleanUp(
  report: Report | null,
  { moved, total }: Shelf,
  byHand: Pick<ByHandItem, "cause" | "done">[],
) {
  const count = (cause: ByHandItem["cause"], isDone: boolean) =>
    byHand.filter((item) => item.cause === cause && item.done === isDone).length;
  const skipped = report?.songs_skipped ?? 0;
  const [added, addedAfterAll] = [count("not_moved", true), count("skipped", true)];
  return {
    moved,
    total,
    waiting: 0,
    review: 0,
    failed: 0,
    missing: 0,
    skipped: Math.max(0, skipped - addedAfterAll),
    left: Math.max(total - moved - skipped - added, count("not_moved", false)),
    addedByUser: added + addedAfterAll,
  };
}

export interface Reason {
  kind:
    | "spotify"
    | "spotify-in-part"
    | "youtube"
    | "empty"
    | "waiting"
    | "review"
    | "failed"
    | "missing"
    | "left";
  /** How many songs it is about. 0 if it is about none in particular. */
  songs: number;
}

/** After the last sentence of a move the user cancels Spotify for good. So whatever Segue does not
 * know is a reason too. Songs that the user has skipped are none, and neither are those that the
 * user has added after the clean-up. */
export function reasonsToKeepSpotify(result: Result): Reason[] {
  const { isSpotifyChecked, isSpotifyReadInPart, isYouTubeChecked, total } = result;
  const unread = isSpotifyReadInPart ? "spotify-in-part" : "spotify";
  const songs = (["waiting", "review", "failed", "missing", "left"] as const).map((kind) => ({
    kind,
    songs: result[kind],
  }));
  return [
    ...(isSpotifyChecked ? [] : [{ kind: unread, songs: 0 } as const]),
    ...(isYouTubeChecked ? [] : [{ kind: "youtube" as const, songs: 0 }]),
    ...(total > 0 ? [] : [{ kind: "empty" as const, songs: 0 }]),
    ...songs.filter((reason) => reason.songs > 0),
  ];
}

/** Whether the page may say "You can cancel Spotify Premium now." */
export function canCancelSpotify(result: Result): boolean {
  return reasonsToKeepSpotify(result).length === 0;
}
