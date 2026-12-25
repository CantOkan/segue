import { expect, test } from "vitest";
import { decidedElsewhere, leftOut, needsYouTitle } from "./needsYou";

test.each([
  [0, 0, "Nothing needs you right now."],
  [1, 0, "1 song needs your choice"],
  [5, 0, "5 songs need your choice"],
  [0, 1, "1 song could not be moved"],
  [0, 2, "2 songs could not be moved"],
  [5, 2, "5 songs need your choice, 2 could not be moved"],
  [1, 1, "1 song needs your choice, 1 could not be moved"],
  [1_200, 0, "1,200 songs need your choice"],
])("%i to review and %i failed: %s", (review, failed, title) => {
  expect(needsYouTitle(review, failed)).toBe(title);
});

test("what has become of songs that are not on the page any more", () => {
  expect(decidedElsewhere("Winter Rooms")).toBe(
    "“Winter Rooms” was already decided in another window.",
  );
  expect(leftOut(1)).toBe(
    "1 song was left out because YouTube didn’t answer. Try it again in a few minutes.",
  );
  expect(leftOut(1_200)).toBe(
    "1,200 songs were left out because YouTube didn’t answer. Try them again in a few minutes.",
  );
});
