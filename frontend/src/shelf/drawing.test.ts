import { describe, expect, test } from "vitest";
import { aShelf } from "../test/fakeApi";
import type { Day } from "./days";
import { PLANNED_SHOWN, middleOf, nearestTo, onShelf, scaleOf, shadeOf, widthOf } from "./drawing";

const songs = (...lengths: number[]) => lengths.map((duration_s) => ({ duration_s }));
const boards = (...lengths: number[][]) => lengths.map((one) => ({ songs: songs(...one) }));
const usual = (count: number) => Array.from({ length: count }, () => 210);

describe("widths", () => {
  test("are the length of a song on one scale, on which the longest board is full", () => {
    const scale = scaleOf(boards(usual(84), usual(42)));
    expect(widthOf({ duration_s: 210 }, scale)).toBeCloseTo(100 / 84);
    expect(widthOf({ duration_s: 420 }, scale)).toBeCloseTo(200 / 84);
  });

  test("a song without a length counts as 3:30", () => {
    const scale = scaleOf(boards([0, ...usual(83)]));
    expect(scale).toBe(84 * 210);
    expect(widthOf({ duration_s: 0 }, scale)).toBe(widthOf({ duration_s: 210 }, scale));
  });

  test("one song counts for 10 minutes at most, so that it does not push the others together", () => {
    const scale = scaleOf(boards([36_000, ...usual(83)]));
    expect(scale).toBe(600 + 83 * 210);
    expect(widthOf({ duration_s: 36_000 }, scale)).toBe(widthOf({ duration_s: 600 }, scale));
    expect(middleOf(songs(36_000, 210), 1)).toBe(600 + 105);
    expect(nearestTo(650, songs(36_000, 210))).toBe(1);
  });

  test("a few songs are still spines, and not blocks as wide as the shelf", () => {
    const scale = scaleOf(boards(usual(6)));
    expect(widthOf({ duration_s: 210 }, scale)).toBe(2.5);
    expect(scaleOf([])).toBe(scale); // never 0
  });
});

describe("shades", () => {
  test("songs of one artist have the same one, also together with others", () => {
    expect(shadeOf("Ada Merritt")).toBe(shadeOf("Ada Merritt"));
    expect(shadeOf("Ada Merritt, Niko Papadakis")).toBe(shadeOf("Ada Merritt"));
  });

  test("all three are used about equally", () => {
    const shades = Array.from({ length: 300 }, (_, n) => shadeOf(`Artist ${n}`));
    for (const shade of [0, 1, 2]) {
      expect(shades.filter((one) => one === shade).length).toBeGreaterThan(70);
    }
  });

  test("any script, and no name at all", () => {
    for (const name of ["夜のドライブ", "فيروز", "Νίκος Παπαδάκης", ""]) {
      expect([0, 1, 2]).toContain(shadeOf(name));
    }
  });
});

describe("the nearest spine on another board", () => {
  test("is the one with its middle at the same place", () => {
    const [above, below] = [songs(100, 100, 100), songs(50, 50, 50, 50, 50, 50)];
    expect(middleOf(above, 1)).toBe(150);
    expect(nearestTo(middleOf(above, 0), below)).toBe(0);
    expect(nearestTo(middleOf(above, 2), below)).toBe(4);
  });

  test("is the last one if that board is shorter", () => {
    expect(nearestTo(5000, songs(100, 100))).toBe(1);
  });
});

describe("which boards are drawn", () => {
  const long = (planned: number): Day[] =>
    aShelf(...Array.from({ length: planned + 1 }, () => ["waiting" as const])).boards.map(
      (board) => ({ board, name: "date", size: "usual" }),
    );

  test("today and 14 planned ones, and the rest is counted", () => {
    const { shown, after } = onShelf(long(PLANNED_SHOWN + 21));
    expect(shown).toHaveLength(1 + 14);
    expect(after).toHaveLength(21);
  });

  test("all of them, if there are no more than that", () => {
    expect(onShelf(long(14)).after).toEqual([]);
  });

  describe("of the past ones", () => {
    const past = (count: number, size: Day["size"]) =>
      long(count - 1).map((day) => ({
        ...day,
        size,
        board: { ...day.board, kind: "past" as const },
      }));
    const withLow = (count: number) => [...past(count, "low"), ...past(2, "usual"), ...long(20)];

    test("10 low ones, and all that are not low", () => {
      const days = withLow(33);
      const { before, shown } = onShelf(days);
      expect(before).toEqual(days.slice(0, 23));
      expect(shown).toHaveLength(10 + 2 + 15);
    });

    test("all, if there are no more than that", () => {
      expect(onShelf(withLow(10))).toMatchObject({ before: [] });
      expect(onShelf(withLow(10)).shown).toHaveLength(10 + 2 + 15);
    });
  });
});
