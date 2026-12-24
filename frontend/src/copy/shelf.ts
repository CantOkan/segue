// The words on the shelf: what became of songs, and of the songs of a day.

import type { ShelfSong } from "../api/client";
import { dayOf } from "./days";
import { count, number } from "./words";

type Status = ShelfSong["status"];

/** In the order in which a board counts them. */
const STATES: [Status, string][] = [
  ["moved", "moved"],
  ["review", "to review"],
  ["failed", "failed"],
  ["skipped", "skipped"],
  ["waiting", "waiting"],
];
const WORDS = Object.fromEntries(STATES) as Record<Status, string>;

/** "93 moved", "2 to review", "1 failed" */
export function boardCounts(songs: Pick<ShelfSong, "status">[]): string[] {
  return STATES.map(([status, word]) => ({
    word,
    songs: songs.filter((song) => song.status === status).length,
  }))
    .filter((one) => one.songs > 0)
    .map((one) => `${number(one.songs)} ${one.word}`);
}

/** What a screen reader says about a spine: "Creep, Radiohead, moved" */
export function spineLabel({
  title,
  artist,
  status,
}: Pick<ShelfSong, "title" | "artist" | "status">): string {
  return `${title}, ${artist}, ${WORDS[status]}`;
}

export function stateName(status: Status): string {
  return WORDS[status].charAt(0).toUpperCase() + WORDS[status].slice(1);
}

/** For the past days that are not drawn at first. */
export function earlierDays(days: number, areShown: boolean): string {
  return `${areShown ? "Hide" : "Show"} ${count(days, "earlier day")}`;
}

/** Stands for the planned days that are not drawn. */
export function daysAfter(days: number, last: Date): string {
  const until = days === 1 ? "" : "until ";
  return `and ${count(days, "more day")}, ${until}${dayOf(last)}`;
}
