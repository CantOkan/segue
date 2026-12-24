import { describe, expect, test } from "vitest";
import { difference, playingTime } from "./songs";

describe("how long a song is", () => {
  test.each([
    [0, "0:00"],
    [66, "1:06"],
    [286, "4:46"],
    [3600, "1:00:00"],
    [3723, "1:02:03"],
  ])("%i seconds", (seconds, text) => {
    expect(playingTime(seconds)).toBe(text);
  });
});

describe("a video that is longer or shorter than the song", () => {
  test.each([
    [210, 210, undefined],
    [220, 210, undefined],
    [200, 210, undefined],
    [221, 210, "11 seconds longer"],
    [192, 210, "18 seconds shorter"],
    [270, 210, "1 minute longer"],
    [271, 210, "1 minute and 1 second longer"],
    [540, 210, "5 minutes and 30 seconds longer"],
    [10, 135, "2 minutes and 5 seconds shorter"],
    [36_190, 180, "10 hours longer"], // nobody needs the seconds any more
    [4_000, 180, "1 hour and 3 minutes longer"],
  ])("%i for a song of %i", (video, song, text) => {
    expect(difference(video, song)).toBe(text);
  });
});
