import { expect, test } from "vitest";
import { aShelf } from "../test/fakeApi";
import { boardCounts, daysAfter, earlierDays, spineLabel, stateName } from "./shelf";

const songsOf = (...statuses: Parameters<typeof aShelf>[0]) =>
  aShelf(statuses).boards[0]?.songs ?? [];

test("a board is summed up by what became of its songs, the good news first", () => {
  const some = songsOf("waiting", "moved", "failed", "review", "skipped", "moved");
  expect(boardCounts(some)).toEqual([
    "2 moved",
    "1 to review",
    "1 failed",
    "1 skipped",
    "1 waiting",
  ]);
  expect(boardCounts(songsOf("waiting"))).toEqual(["1 waiting"]);
});

test("a spine is read out with its title, artist and state", () => {
  const song = { title: "Creep", artist: "Radiohead" };
  expect(spineLabel({ ...song, status: "moved" })).toBe("Creep, Radiohead, moved");
  expect(spineLabel({ ...song, status: "review" })).toBe("Creep, Radiohead, to review");
});

test("a state on its own begins with a capital letter", () => {
  expect(stateName("review")).toBe("To review");
});

test("the button for days that are long past", () => {
  expect(earlierDays(23, false)).toBe("Show 23 earlier days");
  expect(earlierDays(23, true)).toBe("Hide 23 earlier days");
  expect(earlierDays(1, false)).toBe("Show 1 earlier day");
});

test("the days that are not drawn", () => {
  const last = new Date("2027-01-30T08:05Z");
  expect(daysAfter(21, last)).toBe("and 21 more days, until Sat 30 Jan");
  expect(daysAfter(1, last)).toBe("and 1 more day, Sat 30 Jan");
});
