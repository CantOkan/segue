// What Segue leaves to the user, and why.

import type { ByHandItem } from "../api/client";
import { count, list } from "./words";

type Entry = Pick<ByHandItem, "kind" | "cause" | "done">;

/** What could not be read is no album or playlist that the user could add. */
type GroupId = ByHandItem["kind"] | "problem";

interface Group {
  id: GroupId;
  title: string;
  /** One of them. */
  word: string;
  why: string;
}

/** In the order of the page. The first can hide songs that Segue should have moved. */
export const GROUPS: Group[] = [
  {
    id: "problem",
    title: "Lists that Segue could not read in full",
    word: "list",
    why: "Compare them on Spotify with what you have on YouTube Music, and add what is missing.",
  },
  {
    id: "album",
    title: "Albums",
    word: "album",
    why: "YouTube doesn’t let apps save albums.",
  },
  {
    id: "podcast",
    title: "Podcasts",
    word: "podcast",
    why: "YouTube doesn’t let apps save podcasts.",
  },
  {
    id: "artist",
    title: "Artists",
    word: "artist",
    why: "To follow an artist, Segue would need one of the searches that your songs need.",
  },
  {
    id: "playlist",
    title: "Playlists",
    word: "playlist",
    why: "Segue can only move playlists that are your own and that you chose at the start.",
  },
  {
    id: "song",
    title: "Songs",
    word: "song",
    why: "Segue can’t move files from your computer or songs that Spotify no longer has.",
  },
  {
    id: "episode",
    title: "Podcast episodes",
    word: "podcast episode",
    why: "They are in your playlists, but Segue only moves songs.",
  },
];

/** After the clean-up, the songs that were not moved are on the list too. */
export const NOT_MOVED = "These songs were not moved. Each one says why.";

export function groupOf({ kind, cause }: Pick<ByHandItem, "kind" | "cause">): GroupId {
  return cause === "problem" ? "problem" : kind;
}

export function byHandTitle(items: Entry[]): string {
  if (items.length === 0) return "There is nothing to add yourself.";
  const amounts = GROUPS.map(({ id, word }) => ({
    id,
    word,
    left: items.filter((item) => groupOf(item) === id && !item.done).length,
  })).filter(({ left }) => left > 0);
  if (amounts.length === 0) return "You have ticked off everything.";
  // A line never ends between a number and what it counts.
  const say = (some: typeof amounts) =>
    list(some.map(({ left, word }) => count(left, word).replace(" ", "\u00a0")));
  const toAdd = amounts.filter(({ id }) => id !== "problem");
  const toCheck = amounts.filter(({ id }) => id === "problem");
  if (toAdd.length === 0) return `${say(toCheck)} to check yourself`;
  const title = `${say(toAdd)} to add yourself`;
  return toCheck.length === 0 ? title : `${title}, ${say(toCheck)} to check`;
}

/** For a list with entries of which none is left. */
export const allTickedOff = "You have ticked off everything you had to add yourself.";

/** The same in one sentence, without the kinds. Nothing, if nothing is left. */
export function leftToYou(items: Entry[]): string | undefined {
  const left = items.filter((item) => !item.done);
  const lists = left.filter((item) => groupOf(item) === "problem").length;
  const things = left.length - lists;
  const are = (n: number) => (n === 1 ? "is" : "are");
  if (things > 0) {
    const toAdd = `${count(things, "thing")} ${are(things)} left for you to add yourself`;
    return lists === 0 ? `${toAdd}.` : `${toAdd}, and ${count(lists, "list")} to check.`;
  }
  if (lists === 0) return undefined;
  return `${count(lists, "list")} ${are(lists)} left for you to check yourself.`;
}
