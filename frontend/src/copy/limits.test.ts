import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import * as copy from "./limits";

const LIMITS = { searches_per_day: 100, writes_per_day: 196 };

describe("length of the move", () => {
  test("length", () => {
    expect(copy.length(12, 100, 84)).toBe(
      "This will take about 12 days. YouTube lets each person search 100 times a day, and some songs need two searches, so about 84 songs move each day.",
    );
  });

  test("one day", () => {
    expect(copy.length(1, 100, 84)).toBe("This will take one day.");
    expect(copy.lengthByWrites(1, 196)).toBe("This will take one day.");
  });

  test("a limit of 1", () => {
    expect(copy.length(3, 1, 1)).toBe(
      "This will take about 3 days. YouTube lets each person search once a day, and some songs need two searches, so about 1 song moves each day.",
    );
    expect(copy.lengthByWrites(3, 1)).toBe(
      "This will take about 3 days. YouTube allows about 1 like or playlist addition a day, and songs in several playlists need more than one.",
    );
    expect(copy.dailyWrites(1)).toBe(
      "YouTube also allows about 1 like or playlist addition a day.",
    );
  });

  test("nothing left", () => {
    expect(copy.length(0, 100, 84)).toBe("Everything you chose is already done.");
    expect(copy.lengthByWrites(0, 196)).toBe("Everything you chose is already done.");
  });

  test("when the writes are the limit", () => {
    expect(copy.lengthByWrites(12, 196)).toBe(
      "This will take about 12 days. YouTube allows about 196 likes and playlist additions a day, and songs in several playlists need more than one.",
    );
  });
});

describe("waiting", () => {
  const browserSpeaks = (language: string) =>
    vi.spyOn(navigator, "language", "get").mockReturnValue(language);

  beforeEach(() => {
    vi.useFakeTimers({ now: new Date("2026-12-23T18:00Z") });
    browserSpeaks("tr-TR");
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  test("waiting", () => {
    expect(copy.waiting(new Date("2026-12-24T08:00Z"), 100, "Europe/Istanbul")).toBe(
      "Today’s songs are done. The next 100 start at 11:00.",
    );
  });

  test("usage", () => {
    const limits = {
      searches_per_day: 100,
      writes_per_day: 196,
      songs_per_day: 84,
      searches_left: 39,
      writes_left: 76,
      next_reset: "2026-12-24T08:00:00Z",
      list_size: 5000,
    };
    expect(copy.usage(limits, "Europe/Istanbul")).toBe(
      "61 of 100 searches and 120 of 196 likes and additions used today. Both start again at 11:00.",
    );
    const one = { ...limits, searches_per_day: 1, writes_per_day: 1, searches_left: 1 };
    expect(copy.usage({ ...one, writes_left: 0 }, "Europe/Istanbul")).toBe(
      "0 of 1 search and 1 of 1 like or addition used today. Both start again at 11:00.",
    );
  });

  test("the time as the browser’s language wants it, in English", () => {
    browserSpeaks("en-US");
    expect(copy.waiting(new Date("2026-12-24T08:00Z"), 1000, "America/New_York")).toBe(
      "Today’s songs are done. The next 1,000 start at 3:00 AM.",
    );
  });

  test("a single song", () => {
    expect(copy.waiting(new Date("2026-12-24T08:00Z"), 1, "Europe/Istanbul")).toBe(
      "Today’s songs are done. The next one starts at 11:00.",
    );
  });

  test("later today, which is before YouTube’s day begins", () => {
    vi.setSystemTime(new Date("2026-12-24T05:30Z")); // 08:30
    const next = (songs: number) =>
      copy.waiting(new Date("2026-12-24T08:05Z"), songs, "Europe/Istanbul");
    expect(next(86)).toBe("The next 86 songs start at 11:05.");
    expect(next(1)).toBe("The next song starts at 11:05.");
  });

  test("a start after tomorrow names the day", () => {
    // 21:30 UTC is already the 24th in Istanbul, so the 25th there is still tomorrow.
    vi.setSystemTime(new Date("2026-12-23T21:30Z"));
    const next = (iso: string) => copy.waiting(new Date(iso), 84, "Europe/Istanbul");
    expect(next("2026-12-25T20:59Z")).toBe("Today’s songs are done. The next 84 start at 23:59.");
    expect(next("2026-12-25T21:00Z")).toBe(
      "Today’s songs are done. The next 84 start on Sat 26 Dec at 00:00.",
    );
  });
});

describe("the other restrictions", () => {
  test.each([
    [copy.dailyWrites(196), "YouTube also allows about 196 likes and playlist additions a day."],
    [copy.openOnceADay, "Open Segue once a day. If you miss a day, the move takes a day longer."],
    [
      copy.albumsAndPodcasts,
      "YouTube doesn’t let apps save albums or podcasts. You’ll get a list with links so you can add them yourself.",
    ],
    [copy.madeBy.made_by_spotify, "Made by Spotify, so it can’t be moved."],
    [copy.madeBy.made_by_other, "Made by someone else, so it can’t be moved."],
    [copy.keepPremium, "Keep Spotify Premium until the final check is done."],
    [
      copy.googleAccount,
      "Sign in with the Google account that created the project. Other accounts won’t work.",
    ],
    [
      copy.sharedLikes,
      "Likes are shared with YouTube. These songs will also appear in your YouTube liked videos and can affect your recommendations.",
    ],
    [
      copy.changesDuringTheMove,
      "Songs you add on Spotify during the move are picked up at the end.",
    ],
    [copy.lateApproval, "Songs you approve now will appear nearer the top of your likes."],
    [
      copy.noBulkUndo(5),
      "Segue can’t undo this in one go. Check your 5 test songs before you continue.",
    ],
    [
      copy.noBulkUndo(1),
      "Segue can’t undo this in one go. Check your test song before you continue.",
    ],
    [copy.noBulkUndo(0), "Segue can’t undo this in one go."],
    [copy.largeList(5000), "YouTube Music may only show the newest 5,000 songs in a list."],
    [
      copy.secondProject,
      "Don’t create a second Google project to get more searches. YouTube’s rules forbid it.",
    ],
  ])("%s", (text, expected) => {
    expect(text).toBe(expected);
  });

  test("why not more songs a day", () => {
    expect(copy.whyLimit("searches", { ...LIMITS, songs_per_day: 84 })).toEqual({
      question: "Why about 84 a day?",
      answer: "YouTube lets each person search 100 times a day, and some songs need two searches.",
    });
    expect(copy.whyLimit("writes", { ...LIMITS, songs_per_day: 84 })).toEqual({
      question: "Why not more each day?",
      answer:
        "YouTube allows about 196 likes and playlist additions a day, and songs in several playlists need more than one.",
    });
  });
});

describe("the consent button", () => {
  test("says everything that will happen, and where", () => {
    expect(copy.consent({ likes: 995, new_playlists: 10, existing_playlists: 2 }, "Jane Doe")).toBe(
      "Like 995 songs, create 10 playlists and add songs to 2 existing ones on Jane Doe",
    );
  });

  test.each([
    [995, 0, 0, "Like 995 songs on Jane Doe"],
    [1, 1, 0, "Like 1 song and create 1 playlist on Jane Doe"],
    [0, 3, 1, "Create 3 playlists and add songs to 1 existing one on Jane Doe"],
    [0, 0, 1, "Add songs to 1 existing playlist on Jane Doe"],
    [5, 0, 2, "Like 5 songs and add songs to 2 existing playlists on Jane Doe"],
  ])("%i likes, %i new and %i existing playlists", (likes, fresh, existing, expected) => {
    expect(
      copy.consent({ likes, new_playlists: fresh, existing_playlists: existing }, "Jane Doe"),
    ).toBe(expected);
  });
});
