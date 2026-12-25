import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Move } from "../../api/client";
import { aShelf } from "../../test/fakeApi";
import { latestSong } from "./latest";

const once = {
  title: "Once in a Lifetime",
  artist: "Talking Heads",
  at: "2026-12-24T13:41:55Z",
};
const creep = { title: "Creep", artist: "Radiohead", at: "2026-12-24T13:41:52Z" };
const none: Move["latest"] = { moving: null, moved: null };

beforeEach(() => {
  vi.stubEnv("TZ", "Europe/Istanbul");
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
  vi.useFakeTimers({ now: new Date("2026-12-24T18:00Z") });
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

test("the song that is moving, since when", () => {
  expect(latestSong({ moving: once, moved: creep }, aShelf(["moved"]).boards)).toEqual({
    when: "16:41:55",
    what: "Moving",
    title: "Once in a Lifetime",
    artist: "Talking Heads",
  });
});

test("between two days, the last one that has moved", () => {
  expect(latestSong({ moving: null, moved: creep }, aShelf(["moved"]).boards)).toEqual({
    when: "16:41:52",
    what: "Moved",
    title: "Creep",
    artist: "Radiohead",
  });
});

test("if that was on another day, the day is there too", () => {
  vi.setSystemTime(new Date("2026-12-25T06:00Z"));
  expect(latestSong({ moving: null, moved: creep }, [])?.when).toBe("Thu 24 Dec, 16:41:52");
});

test("after a restart nobody knows the time any more, but the shelf knows the song and its day", () => {
  const { boards } = aShelf(["moved", "moved", "failed", "waiting"], ["waiting"]);
  expect(latestSong(none, boards)).toEqual({
    when: "Today",
    what: "Moved",
    title: "Tune 2",
    artist: "Paper Lanterns",
  });
  vi.setSystemTime(new Date("2026-12-26T06:00Z"));
  expect(latestSong(none, boards)?.when).toBe("Thu 24 Dec");
});

test("a day on which nothing arrived is passed over", () => {
  const { boards } = aShelf(["moved"], ["review", "waiting"]);
  expect(latestSong(none, boards)?.title).toBe("Tune 1");
});

test("before the first song there is none", () => {
  expect(latestSong(none, aShelf(["waiting"], ["waiting"]).boards)).toBeUndefined();
});
