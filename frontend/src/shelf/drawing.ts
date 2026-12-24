// From the songs of the move to what the shelf draws. Pure functions, no pixels.

import type { ShelfSong } from "../api/client";
import type { Day } from "./days";

type Lasting = Pick<ShelfSong, "duration_s">;

/** What a song without a length counts as: 3:30. */
const USUAL_LENGTH = 210;
/** No song counts for more. Otherwise ten hours of rain would push all others together. */
const LONGEST = 600;
/** A shelf has room for at least so many usual songs. Otherwise the spines of a small move would
 * be blocks. */
const FEWEST_SONGS = 40;
/** So many planned boards are drawn. The days after them are one line. */
export const PLANNED_SHOWN = 14;
/** So many low boards are drawn. The days before them are behind a button. */
const LOW_SHOWN = 10;

function lengthOf(song: Lasting): number {
  return song.duration_s > 0 ? Math.min(song.duration_s, LONGEST) : USUAL_LENGTH;
}

function totalOf(songs: Lasting[]): number {
  return songs.reduce((sum, song) => sum + lengthOf(song), 0);
}

/** How many seconds a full board holds: one scale for all boards. */
export function scaleOf(boards: { songs: Lasting[] }[]): number {
  return Math.max(FEWEST_SONGS * USUAL_LENGTH, ...boards.map((board) => totalOf(board.songs)));
}

/** The width of a spine, in percent of the board. */
export function widthOf(song: Lasting, scale: number): number {
  return (lengthOf(song) / scale) * 100;
}

/** The same for a style sheet. */
export function cssWidth(song: Lasting, scale: number): string {
  return `${widthOf(song, scale).toFixed(3)}%`;
}

/** Which of the three shades of Petrol a moved song has. Songs that share their first artist have
 * the same one, so next to each other they look like one block. */
export function shadeOf(artist: string): number {
  const [first = ""] = artist.split(", ");
  let hash = 0;
  for (const letter of first) hash = (hash * 31 + (letter.codePointAt(0) ?? 0)) % 1_000_003;
  return hash % 3;
}

/** Where the middle of a spine is, in seconds from the start of its board. */
export function middleOf(songs: Lasting[], index: number): number {
  const song = songs[index];
  return totalOf(songs.slice(0, index)) + (song === undefined ? 0 : lengthOf(song) / 2);
}

/** Which spine of another board is nearest to this place. */
export function nearestTo(middle: number, songs: Lasting[]): number {
  let end = 0;
  const found = songs.findIndex((song) => {
    end += lengthOf(song);
    return middle <= end;
  });
  return found === -1 ? songs.length - 1 : found;
}

/** The days whose boards are drawn, and those before and after them. */
export function onShelf(days: Day[]): { before: Day[]; shown: Day[]; after: Day[] } {
  const low = days.filter(({ size }) => size === "low").length;
  const begun = days.filter(({ board }) => board.kind !== "planned").length;
  const [start, end] = [Math.max(0, low - LOW_SHOWN), begun + PLANNED_SHOWN];
  return { before: days.slice(0, start), shown: days.slice(start, end), after: days.slice(end) };
}
