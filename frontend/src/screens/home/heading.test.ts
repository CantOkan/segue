import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Move, Shelf } from "../../api/client";
import { aMove, aShelf, limits } from "../../test/fakeApi";
import { headingOf } from "./heading";

const planned = Array.from({ length: 84 }, () => "waiting" as const);
const shelf: Shelf = {
  ...aShelf(["moved", "waiting"], planned),
  moved: 244,
  total: 1000,
  finishes_at: "2027-01-02T08:05:00Z",
};

function heading(
  changes: Partial<Move>,
  more: { shelf?: Partial<Shelf>; isSignedIn?: boolean } = {},
) {
  return headingOf({
    move: aMove({ state: "running", test_passed: true, ...changes }),
    shelf: { ...shelf, ...more.shelf },
    isSignedIn: more.isSignedIn ?? true,
    nextReset: new Date(limits.next_reset),
  });
}

beforeEach(() => {
  vi.stubEnv("TZ", "Europe/Istanbul");
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
  vi.useFakeTimers({ now: new Date("2026-12-24T18:00Z") });
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

describe("while the move is on", () => {
  test("songs move", () => {
    expect(heading({})).toEqual({
      title: "Today’s songs are moving.",
      lead: "244 of 1,000 songs moved. Expected to finish on Sat 2 Jan.",
    });
  });

  test("today’s songs are done: the number and the time are those of the next board", () => {
    expect(heading({ waiting_for: "tomorrow" }).title).toBe(
      "Today’s songs are done. The next 84 start at 11:00.",
    );
  });

  test("YouTube wants a break", () => {
    expect(heading({ waiting_for: "youtube" }).title).toBe(
      "YouTube asked Segue to slow down. It goes on by itself in a few minutes.",
    );
  });

  test("the last day is today", () => {
    expect(heading({}, { shelf: { finishes_at: "2026-12-24T18:00:00Z" } }).lead).toBe(
      "244 of 1,000 songs moved. Expected to finish today.",
    );
  });
});

describe("while it checks", () => {
  const atTheEnd = { ...aShelf(["moved", "review", "review"]), finishes_at: null };

  test("songs that wait only for a choice are why there is no date", () => {
    expect(heading({ state: "checking" }, { shelf: atTheEnd })).toEqual({
      title: "Checking that everything arrived.",
      lead: "1 of 3 songs moved. 2 songs wait for your choice.",
    });
  });

  test("everything has moved", () => {
    const all = { ...aShelf(["moved", "moved"]), finishes_at: null };
    expect(heading({ state: "checking" }, { shelf: all }).lead).toBe("2 of 2 songs moved.");
  });

  test("a check that waits for the next day does not look stuck", () => {
    const { title, lead } = heading(
      { state: "checking", waiting_for: "tomorrow" },
      { shelf: atTheEnd },
    );
    expect(title).toBe("Checking that everything arrived.");
    expect(lead).toMatch(/^YouTube’s limit for today is used up\. The check goes on at 11:05\. /);
  });
});

describe("while it is paused", () => {
  const PROGRESS = "244 of 1,000 songs moved. If it goes on now, it should finish on Sat 2 Jan.";

  test("by the user", () => {
    expect(heading({ state: "paused" })).toEqual({ title: "The move is paused.", lead: PROGRESS });
  });

  test("because the access to Google has ended", () => {
    const signedOut = { state: "paused", pause_reason: "signed_out" } as const;
    expect(heading(signedOut, { isSignedIn: false })).toEqual({
      title: "Sign in to Google again to continue.",
      lead: PROGRESS,
    });
    expect(heading(signedOut, { isSignedIn: true })).toEqual({
      title: "The move is paused.",
      lead: `You’re signed in to Google again. Resume to go on. ${PROGRESS}`,
    });
  });

  test("the access ended after the user had paused", () => {
    expect(heading({ state: "paused" }, { isSignedIn: false }).title).toBe(
      "Sign in to Google again to continue.",
    );
  });

  test("after 10 failures in a row: the reason, then what to do", () => {
    expect(heading({ state: "paused", pause_reason: "busy" })).toEqual({
      title: "YouTube didn’t respond several times in a row.",
      lead: `Wait a few minutes, then resume. ${PROGRESS}`,
    });
    expect(heading({ state: "paused", pause_reason: "rating_disabled" })).toEqual({
      title: "10 songs in a row failed because likes are turned off for the video.",
      lead: `Resume to go on with the next songs. ${PROGRESS}`,
    });
  });
});
