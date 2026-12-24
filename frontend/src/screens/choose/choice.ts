import type { Library, PlanRequest } from "../../api/client";
import { browserCountry } from "./countries";

export type List = Library["lists"][number];
type Mode = List["mode"];

/** What is chosen on the page. */
export interface Choice {
  ticked: ReadonlySet<number>;
  /** For playlists whose name YouTube has already: what was decided, by ID. */
  modes: ReadonlyMap<number, Mode>;
  /** The lists whose songs go before all others, in this order. Undefined: the usual order. */
  first: readonly number[] | undefined;
  country: string | null;
}

/** What the page starts with: the usual choice, or the one that was saved.
 *
 * `known`: the lists there were before the library was read again. The server ticks a new one, but
 * nobody has decided yet what to do about its name. */
export function startingChoice(library: Library, known?: ReadonlySet<number>): Choice {
  const movable = library.lists.filter((one) => one.movable === "yes");
  if (!library.chosen) {
    return {
      ticked: idsOf(movable),
      modes: new Map(),
      first: undefined,
      country: browserCountry(),
    };
  }
  const decided = movable.filter(
    (one) => (one.same_name || one.mode === "append") && known?.has(one.id) !== false,
  );
  return {
    ticked: idsOf(movable.filter((one) => one.selected)),
    modes: new Map(decided.map((one) => [one.id, one.mode])),
    first: library.first.length > 0 ? library.first : undefined,
    country: library.country,
  };
}

export function idsOf(lists: readonly List[]): ReadonlySet<number> {
  return new Set(lists.map((one) => one.id));
}

/** Whether there is a playlist of this name to add to. If YouTube could not say, an earlier
 * decision still counts. */
export function hasSameName(list: List, choice: Choice): boolean {
  return list.same_name ?? choice.modes.has(list.id);
}

export function modeOf(list: List, choice: Choice): Mode {
  return hasSameName(list, choice) ? (choice.modes.get(list.id) ?? "append") : "new";
}

export function requestFor(lists: readonly List[], choice: Choice): PlanRequest {
  const ticked = lists.filter((one) => choice.ticked.has(one.id));
  return {
    lists: ticked.map((one) => ({ id: one.id, mode: modeOf(one, choice) })),
    first: (choice.first ?? []).filter((id) => ticked.some((one) => one.id === id)),
    country: choice.country,
  };
}

/** Liked songs, then playlists in Spotify's order, then what cannot be moved. */
export function inOrder(lists: readonly List[]): List[] {
  const place = (one: List) => (one.movable !== "yes" ? 2 : one.kind === "liked" ? 0 : 1);
  return lists.toSorted((a, b) => place(a) - place(b));
}
