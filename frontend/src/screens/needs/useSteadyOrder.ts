import { useState } from "react";

interface Song {
  track_id: number;
}

/** The same songs, each where it was when it was seen first. What the server adds later comes at
 * the end, so that nothing moves under the hands of someone who is about to click. */
export function useSteadyOrder<T extends Song>(songs: T[]): T[] {
  const [known, setKnown] = useState<number[]>([]);
  const added = songs.map((song) => song.track_id).filter((id) => !known.includes(id));
  const order = added.length === 0 ? known : [...known, ...added];
  if (order !== known) setKnown(order);
  return songs.toSorted((a, b) => order.indexOf(a.track_id) - order.indexOf(b.track_id));
}
