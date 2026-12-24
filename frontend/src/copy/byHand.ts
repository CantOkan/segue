// What Segue leaves to the user, and why.

import type { ByHandItem } from "../api/client";
import { count, list } from "./words";

type Kind = ByHandItem["kind"];

interface Group {
  kind: Kind;
  title: string;
  /** One of them. */
  word: string;
  why: string;
}

/** In the order of the page. */
export const GROUPS: Group[] = [
  {
    kind: "album",
    title: "Albums",
    word: "album",
    why: "YouTube doesn’t let apps save albums.",
  },
  {
    kind: "podcast",
    title: "Podcasts",
    word: "podcast",
    why: "YouTube doesn’t let apps save podcasts.",
  },
  {
    kind: "artist",
    title: "Artists",
    word: "artist",
    why: "To follow an artist, Segue would need one of the searches that your songs need.",
  },
  {
    kind: "playlist",
    title: "Playlists",
    word: "playlist",
    why: "Segue can only move playlists that are your own and that you chose at the start.",
  },
  {
    kind: "song",
    title: "Songs",
    word: "song",
    why: "Segue can’t move files from your computer or songs that Spotify no longer has.",
  },
  {
    kind: "episode",
    title: "Podcast episodes",
    word: "podcast episode",
    why: "They are in your playlists, but Segue only moves songs.",
  },
];

/** After the clean-up, the songs that were not moved are on the list too. */
export const NOT_MOVED = "These songs were not moved. Each one says why.";

export function byHandTitle(items: Pick<ByHandItem, "kind" | "done">[]): string {
  if (items.length === 0) return "There is nothing to add yourself.";
  const amounts = GROUPS.map(({ kind, word }) => ({
    word,
    left: items.filter((item) => item.kind === kind && !item.done).length,
  })).filter(({ left }) => left > 0);
  if (amounts.length === 0) return "You have ticked off everything.";
  // A line never ends between a number and what it counts.
  const counts = amounts.map(({ left, word }) => count(left, word).replace(" ", "\u00a0"));
  return `${list(counts)} to add yourself`;
}
