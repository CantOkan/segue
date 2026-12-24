import type { QueryClient } from "@tanstack/react-query";

/** Longer than it takes to slide into place */
const SHOWN_FOR = 1000;

const arrivals = new WeakMap<QueryClient, Set<number>>();

/** The songs that have moved a moment ago. This is always the same set. A spine cannot know it by
 * itself: on another board it is a new one. */
export function arrivalsOf(client: QueryClient): Set<number> {
  const known = arrivals.get(client) ?? new Set();
  arrivals.set(client, known);
  return known;
}

export function rememberArrival(client: QueryClient, song: number): void {
  const songs = arrivalsOf(client);
  songs.add(song);
  setTimeout(() => songs.delete(song), SHOWN_FOR);
}
