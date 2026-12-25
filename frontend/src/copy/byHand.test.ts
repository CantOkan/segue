import { expect, test } from "vitest";
import type { ByHandItem } from "../api/client";
import { byHandTitle, leftToYou } from "./byHand";

const items = (kinds: Partial<Record<ByHandItem["kind"], number>>, done = false) =>
  Object.entries(kinds).flatMap(([kind, count]) =>
    Array.from({ length: count }, () => ({ kind: kind as ByHandItem["kind"], cause: null, done })),
  );
/** Entries that say what could not be read. */
const notes = (count: number, done = false) =>
  Array.from({ length: count }, () => ({ kind: "album", cause: "problem", done }) as const);

test.each([
  [{ album: 23, podcast: 4 }, "23 albums and 4 podcasts to add yourself"],
  [{ album: 1 }, "1 album to add yourself"],
  [{ song: 2, artist: 1_031 }, "1,031 artists and 2 songs to add yourself"],
  [
    { episode: 1, song: 1, playlist: 2, artist: 31, podcast: 4, album: 23 },
    "23 albums, 4 podcasts, 31 artists, 2 playlists, 1 song and 1 podcast episode to add yourself",
  ],
  [{}, "There is nothing to add yourself."],
])("%o", (kinds, title) => {
  expect(byHandTitle(items(kinds)).replaceAll("\u00a0", " ")).toBe(title);
});

test("what is ticked off does not count any more", () => {
  const done = items({ album: 2, podcast: 1 }, true);
  expect(byHandTitle([...items({ album: 1 }), ...done])).toBe("1\u00a0album to add yourself");
  expect(byHandTitle(done)).toBe("You have ticked off everything.");
});

test("what could not be read is nothing to add", () => {
  const say = (...some: Parameters<typeof byHandTitle>[0]) =>
    byHandTitle(some).replaceAll("\u00a0", " ");
  expect(say(...notes(1))).toBe("1 list to check yourself");
  expect(say(...items({ album: 2 }), ...notes(2))).toBe(
    "2 albums to add yourself, 2 lists to check",
  );
  expect(say(...items({ album: 2 }), ...notes(2, true))).toBe("2 albums to add yourself");
  expect(say(...notes(2, true))).toBe("You have ticked off everything.");
});

test("how many things are left for the user", () => {
  const one = items({ album: 1 });
  expect(leftToYou(one)).toBe("1 thing is left for you to add yourself.");
  expect(leftToYou([...items({ album: 3, playlist: 1 }), ...items({ song: 5 }, true)])).toBe(
    "4 things are left for you to add yourself.",
  );
  expect(leftToYou([...items({ album: 1_200 }), ...notes(1)])).toBe(
    "1,200 things are left for you to add yourself, and 1 list to check.",
  );
  expect(leftToYou(notes(2))).toBe("2 lists are left for you to check yourself.");
  expect(leftToYou(items({ album: 3 }, true))).toBeUndefined();
  expect(leftToYou([])).toBeUndefined();
});
