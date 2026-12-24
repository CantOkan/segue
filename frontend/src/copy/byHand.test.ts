import { expect, test } from "vitest";
import type { ByHandItem } from "../api/client";
import { byHandTitle } from "./byHand";

const items = (kinds: Partial<Record<ByHandItem["kind"], number>>, done = false) =>
  Object.entries(kinds).flatMap(([kind, count]) =>
    Array.from({ length: count }, () => ({ kind: kind as ByHandItem["kind"], done })),
  );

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
