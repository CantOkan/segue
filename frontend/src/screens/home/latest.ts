import type { Board, Move, SongAt } from "../../api/client";
import { clockOf, dayNumber, dayOf } from "../../copy/days";

export interface LatestSong {
  /** "16:41:55", with the day in front of it if that is not today */
  when: string;
  what: "Moving" | "Moved";
  title: string;
  artist: string;
}

/** The song that is moving, or else the last one that has moved. Segue only knows their times since
 * it was started. For a song from before, the shelf still has the day. */
export function latestSong(
  { moving, moved }: Move["latest"],
  boards: Board[],
): LatestSong | undefined {
  if (moving !== null) return { ...at(moving), what: "Moving" };
  if (moved !== null) return { ...at(moved), what: "Moved" };
  for (const { kind, songs, starts_at } of boards.toReversed()) {
    const song = songs.findLast(({ status }) => status === "moved");
    if (kind === "planned" || song === undefined) continue;
    const day = new Date(starts_at);
    const when = isToday(day) ? "Today" : dayOf(day);
    return { when, what: "Moved", title: song.title, artist: song.artist };
  }
  return undefined;
}

function at({ title, artist, at }: SongAt): Omit<LatestSong, "what"> {
  const moment = new Date(at);
  const time = clockOf(moment);
  return { when: isToday(moment) ? time : `${dayOf(moment)}, ${time}`, title, artist };
}

const isToday = (moment: Date) => dayNumber(moment) === dayNumber(new Date());
