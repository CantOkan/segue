// What each board is called at this moment, and how high it stands.

import type { Board, Move } from "../api/client";
import { type BoardName, dayNumber } from "../copy/days";

export interface Day {
  board: Board;
  name: BoardName;
  /** "low" for days that are long past, so that today stays on the first screen. */
  size: "tall" | "usual" | "low";
}

/** So many past boards are as high as the others. */
const RECENT = 2;

/** `today` is a `dayNumber`. YouTube's day begins at midnight in California, which is late in the
 * morning in Istanbul. So after midnight the current board is yesterday's, and the next one begins
 * later today. */
export function daysOf(boards: Board[], waitingFor: Move["waiting_for"], today: number): Day[] {
  const days = boards.map((board): Day => {
    const isMoving = board.kind === "today" && waitingFor !== "tomorrow" && hasSongsLeft(board);
    const isToday = dayNumber(new Date(board.starts_at)) === today;
    const name = isMoving || isToday ? (board.kind === "planned" ? "later" : "today") : "date";
    return { board, name, size: "usual" };
  });
  const tall = days.find((day) => day.name === "today") ?? days.find((day) => day.name === "later");
  const past = days.filter(({ board, name }) => board.kind !== "planned" && name === "date").length;
  return days.map((day, index) => {
    if (day === tall) return { ...day, size: "tall" };
    return index < past - RECENT ? { ...day, size: "low" } : day;
  });
}

function hasSongsLeft({ songs }: Board): boolean {
  return songs.some((song) => song.status === "waiting");
}
