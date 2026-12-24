import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Board } from "../api/client";
import { boardName, dayNumber } from "../copy/days";
import { waiting } from "../copy/limits";
import { aShelf } from "../test/fakeApi";
import { type Day, daysOf } from "./days";

const DAY = 86_400_000;
const RESET = Date.parse("2026-12-24T08:05Z"); // midnight in California, all year round

/** What the server sends at this moment: the past days, the current one and two to come. */
function boardsAt(now: number, waitingToday: number, pastDays = 2): Board[] {
  const current = RESET + Math.floor((now - RESET) / DAY) * DAY;
  const [songs] = aShelf([
    "moved",
    ...Array.from({ length: waitingToday }, () => "waiting" as const),
  ]).boards;
  return Array.from({ length: pastDays + 3 }, (_, index) => index - pastDays).map((day) => ({
    starts_at: new Date(current + day * DAY).toISOString(),
    kind: day < 0 ? "past" : day === 0 ? "today" : "planned",
    songs: songs?.songs ?? [],
  }));
}

function at(moment: string, timeZone: string) {
  vi.stubEnv("TZ", timeZone);
  vi.setSystemTime(new Date(moment)); // read in that time zone
  const now = new Date();
  const show = (days: Day[]) =>
    days.map(({ board, name, size }) => {
      const text = boardName(name, new Date(board.starts_at));
      return size === "tall" ? `[${text}]` : text;
    });
  return {
    done: show(daysOf(boardsAt(now.getTime(), 0), "tomorrow", dayNumber(now))),
    moving: show(daysOf(boardsAt(now.getTime(), 3), null, dayNumber(now))),
    next: waiting(new Date(RESET + Math.ceil((now.getTime() - RESET) / DAY) * DAY), 86),
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

describe("a board has the date on which its songs can start, where the browser is", () => {
  test("in the evening in Istanbul, today’s board is the current one", () => {
    expect(at("2026-12-24T20:00", "Europe/Istanbul")).toEqual({
      done: ["Tue 22 Dec", "Wed 23 Dec", "[Today]", "Fri 25 Dec", "Sat 26 Dec"],
      moving: ["Tue 22 Dec", "Wed 23 Dec", "[Today]", "Fri 25 Dec", "Sat 26 Dec"],
      next: "Today’s songs are done. The next 86 start at 11:05.",
    });
  });

  test("the morning after, the current board is yesterday’s, unless its songs still move", () => {
    expect(at("2026-12-25T08:30", "Europe/Istanbul")).toEqual({
      done: ["Tue 22 Dec", "Wed 23 Dec", "Thu 24 Dec", "[Today, from 11:05]", "Sat 26 Dec"],
      moving: ["Tue 22 Dec", "Wed 23 Dec", "[Today]", "Today, from 11:05", "Sat 26 Dec"],
      next: "The next 86 songs start at 11:05.",
    });
  });

  test.each([
    {
      moment: "2026-12-25T07:30",
      timeZone: "Europe/London",
      done: ["Tue 22 Dec", "Wed 23 Dec", "Thu 24 Dec", "[Today, from 08:05]", "Sat 26 Dec"],
      next: "The next 86 songs start at 08:05.",
    },
    {
      moment: "2026-12-25T08:30",
      timeZone: "Europe/London",
      done: ["Wed 23 Dec", "Thu 24 Dec", "[Today]", "Sat 26 Dec", "Sun 27 Dec"],
      next: "Today’s songs are done. The next 86 start at 08:05.",
    },
    {
      moment: "2026-12-25T08:30",
      timeZone: "Asia/Tokyo",
      done: ["Tue 22 Dec", "Wed 23 Dec", "Thu 24 Dec", "[Today, from 17:05]", "Sat 26 Dec"],
      next: "The next 86 songs start at 17:05.",
    },
    {
      moment: "2026-12-25T20:00",
      timeZone: "Asia/Tokyo",
      done: ["Wed 23 Dec", "Thu 24 Dec", "[Today]", "Sat 26 Dec", "Sun 27 Dec"],
      next: "Today’s songs are done. The next 86 start at 17:05.",
    },
    {
      moment: "2026-12-25T20:00",
      timeZone: "Pacific/Honolulu",
      done: ["Tue 22 Dec", "Wed 23 Dec", "Thu 24 Dec", "[Today, from 22:05]", "Sat 26 Dec"],
      next: "The next 86 songs start at 22:05.",
    },
    {
      moment: "2026-12-25T23:00",
      timeZone: "Pacific/Honolulu",
      done: ["Wed 23 Dec", "Thu 24 Dec", "[Today]", "Sat 26 Dec", "Sun 27 Dec"],
      next: "Today’s songs are done. The next 86 start at 22:05.",
    },
    {
      moment: "2026-12-25T08:30",
      timeZone: "America/Los_Angeles",
      done: ["Wed 23 Dec", "Thu 24 Dec", "[Today]", "Sat 26 Dec", "Sun 27 Dec"],
      next: "Today’s songs are done. The next 86 start at 00:05.",
    },
    {
      moment: "2026-12-25T00:02",
      timeZone: "America/Los_Angeles",
      done: ["Tue 22 Dec", "Wed 23 Dec", "Thu 24 Dec", "[Today, from 00:05]", "Sat 26 Dec"],
      next: "The next 86 songs start at 00:05.",
    },
  ])("$timeZone, $moment", ({ moment, timeZone, done, next }) => {
    expect(at(moment, timeZone)).toMatchObject({ done, next });
  });
});

test("a paused day goes on, so after midnight it is still today’s", () => {
  vi.stubEnv("TZ", "Europe/Istanbul");
  vi.setSystemTime(new Date("2026-12-25T00:30"));
  const boards = boardsAt(Date.now(), 2);
  expect(daysOf(boards, null, dayNumber(new Date()))[2]).toMatchObject({
    name: "today",
    size: "tall",
  });
});

test("songs that were approved after the limit was used up do not move today", () => {
  vi.stubEnv("TZ", "Europe/Istanbul");
  vi.setSystemTime(new Date("2026-12-25T08:30"));
  const [, , current] = daysOf(boardsAt(Date.now(), 2), "tomorrow", dayNumber(new Date()));
  expect(current).toMatchObject({ name: "date", size: "usual" });
});

test("no board is today’s when the last one was yesterday", () => {
  vi.stubEnv("TZ", "Europe/Istanbul");
  vi.setSystemTime(new Date("2026-12-25T08:30"));
  const boards = boardsAt(Date.now(), 0).slice(0, 3);
  const days = daysOf(boards, null, dayNumber(new Date()));
  expect(days.map((day) => [day.name, day.size])).toEqual([
    ["date", "low"],
    ["date", "usual"],
    ["date", "usual"],
  ]);
});

describe("past boards older than the last two are low", () => {
  const sizes = (moment: string, waitingFor: "tomorrow" | null, waitingToday: number) => {
    vi.stubEnv("TZ", "Europe/Istanbul");
    vi.setSystemTime(new Date(moment));
    const boards = boardsAt(Date.now(), waitingToday, 5);
    return daysOf(boards, waitingFor, dayNumber(new Date())).map((day) => day.size);
  };

  test("while the songs of a day move", () => {
    expect(sizes("2026-12-24T20:00", null, 3)).toEqual([
      ...["low", "low", "low", "usual", "usual"],
      ...["tall", "usual", "usual"],
    ]);
  });

  test("the morning after, yesterday’s board is one of the last two", () => {
    expect(sizes("2026-12-25T08:30", "tomorrow", 0)).toEqual([
      ...["low", "low", "low", "low", "usual", "usual"],
      ...["tall", "usual"],
    ]);
  });
});
