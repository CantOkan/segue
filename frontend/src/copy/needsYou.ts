// What waits for the user.

import type { MoveState } from "../api/client";
import { count, number } from "./words";

export function needsYouTitle(review: number, failed: number): string {
  const choice = count(review, "song needs your choice", "songs need your choice");
  const missing = "could not be moved";
  if (failed === 0) return review === 0 ? "Nothing needs you right now." : choice;
  return review === 0
    ? `${count(failed, "song")} ${missing}`
    : `${choice}, ${number(failed)} ${missing}`;
}

/** Above the songs, for one that is no longer among them. */
export function decidedElsewhere(title: string): string {
  return `“${title}” was already decided in another window.`;
}

/** Songs whose video was removed. Whether YouTube has it again decides what a retry does. */
export function leftOut(songs: number): string {
  const [were, them] = songs === 1 ? ["was", "it"] : ["were", "them"];
  return `${count(songs, "song")} ${were} left out because YouTube didn’t answer. Try ${them} again in a few minutes.`;
}

/** What the rest of the move does meanwhile. */
export function needsYouLead(state: MoveState, hasSongs: boolean): string | undefined {
  if (!hasSongs) {
    return state === "finished"
      ? undefined
      : "If Segue isn’t sure about a song, you’ll find it here.";
  }
  switch (state) {
    case "running":
    case "checking":
      return "Everything else keeps moving.";
    case "paused":
      return "The move is paused. What you choose now is added after you resume it.";
    case "finished":
      return "Everything else is done. When you choose a video, the move goes on with that song.";
    default:
      return undefined;
  }
}
