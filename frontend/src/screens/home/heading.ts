import type { Move, Shelf, ShelfSong } from "../../api/client";
import { dayNumber, dayOf } from "../../copy/days";
import { checkGoesOn, waiting } from "../../copy/limits";
import { firstSentence, noConnection, pauseReason } from "../../copy/move";
import { count, number } from "../../copy/words";

interface Facts {
  move: Move;
  shelf: Shelf;
  /** To Google. */
  isSignedIn: boolean;
  nextReset: Date;
}

/** What is going on, and how far the move is. */
export function headingOf({ move, shelf, isSignedIn, nextReset }: Facts): {
  title: string;
  lead: string;
} {
  const isPaused = move.state === "paused";
  const progress = [
    `${number(shelf.moved)} of ${count(shelf.total, "song")} moved.`,
    ending(shelf, isPaused),
  ];
  const say = (title: string, ...first: string[]) => ({
    title,
    lead: [...first, ...progress].filter(Boolean).join(" "),
  });

  if (isPaused) {
    if (!isSignedIn) return say("Sign in to Google again to continue.");
    if (move.pause_reason === null) return say("The move is paused.");
    const reason = pauseReason(move.pause_reason, isSignedIn);
    if (move.pause_reason === "signed_out") {
      return say("The move is paused.", reason, "Resume to go on.");
    }
    return say(...firstSentence(reason));
  }
  if (move.state === "checking") {
    return say("Checking that everything arrived.", whyCheckWaits(move, nextReset));
  }
  if (move.waiting_for === "connection") return say(noConnection);
  if (move.waiting_for === "youtube") {
    return say("YouTube asked Segue to slow down. It goes on by itself in a few minutes.");
  }
  if (move.waiting_for === "tomorrow") {
    const { next } = shelf;
    return say(
      next === null ? "Today’s songs are done." : waiting(new Date(next.starts_at), next.songs),
    );
  }
  return say("Today’s songs are moving.");
}

function whyCheckWaits({ waiting_for }: Move, nextReset: Date): string {
  if (waiting_for === "connection") return noConnection;
  return waiting_for === "tomorrow" ? checkGoesOn(nextReset) : "";
}

/** When the move ends, or what it is that does not end by itself. */
function ending({ finishes_at, boards }: Shelf, isPaused: boolean): string {
  if (finishes_at === null) return needsYou(boards.flatMap((board) => board.songs));
  const last = new Date(finishes_at);
  const when = dayNumber(last) <= dayNumber(new Date()) ? "today" : `on ${dayOf(last)}`;
  return isPaused ? `If it goes on now, it should finish ${when}.` : `Expected to finish ${when}.`;
}

function needsYou(songs: ShelfSong[]): string {
  const [undecided = 0, failed = 0] = (["review", "failed"] as const).map(
    (status) => songs.filter((song) => song.status === status).length,
  );
  const choice = `${count(undecided, "song waits", "songs wait")} for your choice`;
  if (failed === 0) return undecided === 0 ? "" : `${choice}.`;
  const missing = "could not be moved.";
  return undecided === 0
    ? `${count(failed, "song")} ${missing}`
    : `${choice}, ${number(failed)} ${missing}`;
}
