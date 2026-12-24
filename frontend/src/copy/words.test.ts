import { expect, test } from "vitest";
import { count, list, number } from "./words";

test("numbers and plurals", () => {
  expect(number(12345)).toBe("12,345");
  expect([0, 1, 2, 1000].map((n) => count(n, "song"))).toEqual([
    "0 songs",
    "1 song",
    "2 songs",
    "1,000 songs",
  ]);
});

test("lists", () => {
  expect(list(["a"])).toBe("a");
  expect(list(["a", "b"])).toBe("a and b");
  expect(list(["a", "b", "c"])).toBe("a, b and c");
});
