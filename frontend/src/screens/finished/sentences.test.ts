import { beforeEach, describe, expect, test, vi } from "vitest";
import type { Report } from "../../api/client";
import { aLibrary, aPlaylist, aReport, likes } from "../../test/fakeApi";
import type { Reason, Result } from "./result";
import {
  checkText,
  finishedTitle,
  leftOut,
  leftTitle,
  reasonText,
  toSettle,
  whyLeft,
} from "./sentences";

const when = "2027-01-02T12:05:00Z";

function aResult(changes: Partial<Result> = {}): Result {
  return {
    moved: 1000,
    total: 1000,
    waiting: 0,
    review: 0,
    failed: 0,
    missing: 0,
    skipped: 0,
    left: 0,
    addedByUser: 0,
    isSpotifyChecked: true,
    isSpotifyReadInPart: false,
    isYouTubeChecked: true,
    toCompare: 0,
    compared: 0,
    unopened: 0,
    ...changes,
  };
}

describe("the heading", () => {
  test.each([
    [1000, 1000, "All 1,000 songs are in YouTube Music."],
    [988, 1000, "988 of 1,000 songs are in YouTube Music."],
    [1, 14, "1 of 14 songs is in YouTube Music."],
    [0, 14, "None of the 14 songs are in YouTube Music."],
    [2, 2, "Both songs are in YouTube Music."],
    [0, 2, "Neither of the 2 songs is in YouTube Music."],
    [1, 1, "Your song is in YouTube Music."],
    [0, 1, "Your song is not in YouTube Music."],
    [0, 0, "No songs were moved."],
  ])("%s of %s songs", (moved, total, text) => {
    expect(finishedTitle(aResult({ moved, total }))).toBe(text);
  });

  test("without a look at YouTube it only says what Segue did", () => {
    const say = (moved: number, total: number) =>
      finishedTitle(aResult({ moved, total, isYouTubeChecked: false }));
    expect(say(1000, 1000)).toBe("All 1,000 songs were added to YouTube Music.");
    expect(say(244, 1000)).toBe("244 of 1,000 songs were added to YouTube Music.");
    expect(say(1, 14)).toBe("1 of 14 songs was added to YouTube Music.");
    expect(say(0, 14)).toBe("None of the 14 songs were added to YouTube Music.");
    expect(say(1, 1)).toBe("Your song was added to YouTube Music.");
  });
});

describe("the final check", () => {
  beforeEach(() => {
    vi.spyOn(navigator, "language", "get").mockReturnValue("tr-TR"); // 24 hours
  });
  const say = (result: Partial<Result> = {}, report = aReport()) =>
    checkText({ result: aResult(result), report, when, timeZone: "Europe/Istanbul" })
      .map((part) => (typeof part === "string" ? part : `[${part.byHand}]`))
      .join("");

  test("all is well", () => {
    expect(say()).toBe(
      "On Sat 2 Jan at 15:05, Segue read Spotify once more and found nothing new in the lists you moved. Then it compared YouTube with your list: everything it moved is there.",
    );
  });

  test("what is new, missing and refused", () => {
    const report = aReport({ new_from_spotify: 3, repeats_refused: 2, missing: 2 });
    expect(say({ moved: 998, missing: 2 }, report)).toBe(
      "On Sat 2 Jan at 15:05, Segue read Spotify once more and found 3 new songs, which are counted here too. Then it compared YouTube with your list: 2 songs that it had moved are not there any more. YouTube refused 2 repeats of songs in playlists.",
    );
    expect(
      say(
        { moved: 999, missing: 0, skipped: 1 }, // the user has skipped it since then
        aReport({ new_from_spotify: 1, repeats_refused: 1, missing: 1 }),
      ),
    ).toBe(
      "On Sat 2 Jan at 15:05, Segue read Spotify once more and found 1 new song, which is counted here too. Then it compared YouTube with your list: 1 song that it had moved is not there any more. YouTube refused 1 repeat of a song in a playlist.",
    );
  });

  test.each([
    [
      0,
      1,
      "found [1 new thing that only you can add], and nothing else new in the lists you moved.",
    ],
    [
      0,
      2,
      "found [2 new things that only you can add], and nothing else new in the lists you moved.",
    ],
    [
      1,
      1,
      "found 1 new song, which is counted here too, and [1 more thing that only you can add].",
    ],
    [
      3,
      1_200,
      "found 3 new songs, which are counted here too, and [1,200 more things that only you can add].",
    ],
  ])("%s new songs and %s new things for the by-hand list", (songs, things, text) => {
    const report = aReport({ new_from_spotify: songs, new_by_hand: things });
    expect(say({}, report)).toBe(
      `On Sat 2 Jan at 15:05, Segue read Spotify once more and ${text} Then it compared YouTube with your list: everything it moved is there.`,
    );
  });

  test("albums, podcasts and artists that were read only in part are named", () => {
    expect(say({}, aReport({ read_in_part: ["album"] }))).toBe(
      "On Sat 2 Jan at 15:05, Segue read Spotify once more and found nothing new in the lists you moved. Not all of your saved albums could be read, so some may be missing on your list. Then it compared YouTube with your list: everything it moved is there.",
    );
    expect(say({}, aReport({ read_in_part: ["album", "artist", "podcast"] }))).toContain(
      "Not all of your saved albums, followed artists and saved podcasts could be read, so",
    );
  });

  test("lists that the user has compared", () => {
    expect(say({}, aReport({ lists_checked_by_user: 1 }))).toBe(
      "On Sat 2 Jan at 15:05, Segue read Spotify once more and found nothing new in the lists you moved. You checked 1 list yourself that Segue could not read in full. Then it compared YouTube with your list: everything it moved is there.",
    );
    expect(say({}, aReport({ lists_checked_by_user: 2 }))).toContain(
      " You checked 2 lists yourself that Segue could not read in full.",
    );
    // The user has taken a tick back.
    expect(say({ isSpotifyChecked: false }, aReport({ lists_checked_by_user: 1 }))).not.toContain(
      "You checked",
    );
  });

  test("a check that did not happen comes first", () => {
    const later =
      "On Sat 2 Jan at 15:05, it compared YouTube with your list: everything it moved is there.";
    expect(say({ isSpotifyChecked: false })).toBe(
      `Segue could not read Spotify again, so it may not know about songs you have added there since the move began. ${later}`,
    );
    const inPart = { isSpotifyChecked: false, isSpotifyReadInPart: true };
    const start =
      "Segue could not read all of Spotify again, so it may not know about songs you have added there since the move began.";
    expect(say(inPart, aReport({ read_in_part: ["playlist"] }))).toBe(`${start} ${later}`);
    // What it did find is news all the same.
    const found = { new_from_spotify: 1, new_by_hand: 2 };
    expect(say(inPart, aReport({ read_in_part: ["playlist", "album"], ...found }))).toBe(
      `${start} It did find 1 new song, which is counted here too, and [2 more things that only you can add]. Not all of your saved albums could be read, so some may be missing on your list. ${later}`,
    );
    // Without all of Spotify nothing is said about what else there is.
    expect(say(inPart, aReport({ read_in_part: ["playlist"], new_by_hand: 1 }))).toBe(
      `${start} It did find [1 new thing that only you can add]. ${later}`,
    );
    expect(say({ isSpotifyChecked: false, isYouTubeChecked: false })).toBe(
      "The move ended before its final check. Segue has not read Spotify again, and it has not looked whether the songs are really on YouTube.",
    );
    expect(say({ isYouTubeChecked: false })).toBe(
      "Segue has not looked whether the songs are really on YouTube. On Sat 2 Jan at 15:03, it read Spotify once more and found nothing new in the lists you moved.",
    );
  });

  describe("after Spotify was cancelled", () => {
    const report = (changes: Partial<Report> = {}) =>
      aReport({
        spotify_read_at: "2026-12-30T08:20:00Z",
        spotify_not_read_at: "2027-01-02T12:03:00Z",
        ...changes,
      });
    const start =
      "Segue last read all of Spotify on Wed 30 Dec at 11:20. It could not read it again on Sat 2 Jan, so it doesn’t know about songs you added there in between.";
    const compared =
      "On Sat 2 Jan at 15:05, it compared YouTube with your list: everything it moved is there.";

    test("both days are named", () => {
      expect(say({}, report())).toBe(`${start} ${compared}`);
    });

    test("on the same day the time is", () => {
      expect(say({}, report({ spotify_read_at: "2027-01-02T08:20:00Z" }))).toBe(
        `Segue last read all of Spotify on Sat 2 Jan at 11:20. It could not read it again at 15:03, so it doesn’t know about songs you added there in between. ${compared}`,
      );
    });

    test("what this check did find is news all the same", () => {
      expect(say({}, report({ new_from_spotify: 1, read_in_part: ["album"] }))).toBe(
        `${start} It did find 1 new song, which is counted here too. Not all of your saved albums could be read, so some may be missing on your list. ${compared}`,
      );
    });

    test("nothing is said about what else there is", () => {
      expect(say({}, report({ new_by_hand: 1 }))).toBe(
        `${start} It did find [1 new thing that only you can add]. ${compared}`,
      );
    });

    test("a check that was ended before it looked at YouTube", () => {
      expect(say({ isYouTubeChecked: false }, report())).toBe(
        `Segue has not looked whether the songs are really on YouTube. ${start.replace("Segue", "It")}`,
      );
      expect(say({ isYouTubeChecked: false }, report({ spotify_not_read_at: null }))).toBe(
        "Segue has not looked whether the songs are really on YouTube. On Wed 30 Dec at 11:20, it read Spotify once more and found nothing new in the lists you moved.",
      );
    });
  });

  test("nothing was moved", () => {
    expect(say({ moved: 0 })).toBe(
      "On Sat 2 Jan at 15:05, Segue read Spotify once more and found nothing new in the lists you moved.",
    );
  });
});

test("the reasons to keep Spotify", () => {
  const say = (kind: Reason["kind"], songs = 0) => reasonText({ kind, songs });
  expect(say("spotify")).toBe("Spotify was not read again.");
  expect(say("spotify-in-part")).toBe("Not all of Spotify could be read again.");
  expect(say("youtube")).toBe("YouTube was not compared with your list.");
  expect(say("empty")).toBe("No songs were moved.");
  expect(say("waiting", 1)).toBe("1 song has not been moved yet.");
  expect(say("waiting", 2)).toBe("2 songs have not been moved yet.");
  expect(say("review", 1)).toBe("1 song needs your choice.");
  expect(say("review", 7)).toBe("7 songs need your choice.");
  expect(say("failed", 1)).toBe("1 song could not be moved.");
  expect(say("missing", 1)).toBe("1 song was moved, but is not on YouTube any more.");
  expect(say("missing", 2)).toBe("2 songs were moved, but are not on YouTube any more.");
  expect(say("left", 1)).toBe("1 song was not moved.");
  expect(say("left", 1200)).toBe("1,200 songs were not moved.");
});

test("the same after the clean-up, when Segue can do nothing any more", () => {
  const say = (kind: Reason["kind"], songs = 0) => reasonText({ kind, songs }, true);
  expect(say("spotify")).toBe("Spotify was not read again, and Segue can’t do it any more.");
  expect(say("spotify-in-part")).toBe(
    "Not all of Spotify could be read again, and Segue can’t try it once more.",
  );
  expect(say("youtube")).toBe(
    "YouTube was not compared with your list, and Segue can’t do it any more.",
  );
  expect(say("empty")).toBe("No songs were moved.");
  expect(say("left", 1)).toBe("1 song is not in YouTube Music, and you haven’t ticked it off yet.");
  expect(say("left", 1200)).toBe(
    "1,200 songs are not in YouTube Music, and you haven’t ticked them off yet.",
  );
});

describe("lists that Segue could not read in full", () => {
  const say = (changes: Partial<Result>) =>
    toSettle(aResult({ isSpotifyChecked: false, isSpotifyReadInPart: true, ...changes }))
      .map((part) => (typeof part === "string" ? part : `[${part.byHand}]`))
      .join("");

  test.each<[string, Partial<Result>, string]>([
    [
      "one",
      { toCompare: 1 },
      " In 1 list, Spotify says that there is more than it shows. [Compare it yourself and tick it off], then check again. That settles it.",
    ],
    [
      "several",
      { toCompare: 2, compared: 1 },
      " In 2 lists, Spotify says that there is more than it shows. [Compare them yourself and tick them off], then check again. That settles it.",
    ],
    [
      "and one that could not be opened",
      { toCompare: 1, unopened: 1 },
      " In 1 list, Spotify says that there is more than it shows. [Compare it yourself and tick it off].",
    ],
    [
      "ticked off after the check",
      { compared: 1 },
      " You have ticked off 1 list since then. Check again to settle it.",
    ],
    ["ticked off, but another one could not be opened", { compared: 1, unopened: 1 }, ""],
    ["none", { unopened: 1 }, ""],
    ["all is settled", { compared: 1, isSpotifyChecked: true }, ""],
  ])("%s", (_, result, text) => {
    expect(say(result)).toBe(text);
  });
});

describe("what the user left out", () => {
  const all = { ...likes, selected: true };
  const old = (songs: number, id = 2) => aPlaylist(id, "Old", { songs });
  test.each([
    ["one playlist", [all, old(12)], "You left out 1 playlist with 12 songs."],
    ["one song", [all, old(1)], "You left out 1 playlist with 1 song."],
    ["several playlists", [all, old(12), old(3, 3)], "You left out 2 playlists."],
    ["the likes", [likes], "You left out your 1,000 liked songs."],
    ["a single like", [{ ...likes, songs: 1 }], "You left out your 1 liked song."],
    ["both", [likes, old(12), old(1, 3)], "You left out your liked songs and 2 playlists."],
    ["both, once each", [likes, old(12)], "You left out your liked songs and 1 playlist."],
    ["nothing", [all, aPlaylist(2, "Mix", { selected: true })], undefined],
    ["empty lists", [{ ...likes, songs: 0 }, old(0)], undefined],
    [
      "what is on the by-hand list",
      [
        all,
        aPlaylist(2, "Late", { added_later: true }),
        aPlaylist(3, "Discover Weekly", { movable: "made_by_spotify" }),
      ],
      undefined,
    ],
  ])("%s", (_, lists, text) => {
    expect(leftOut(aLibrary({ chosen: true, lists }))).toBe(text);
  });

  test("before any choice nothing is left out", () => {
    expect(leftOut(aLibrary({ chosen: false, lists: [likes, old(12)] }))).toBeUndefined();
  });
});

test("the songs that are left", () => {
  expect(leftTitle(1)).toBe("The song that is left");
  expect(leftTitle(12)).toBe("The 12 songs that are left");
  expect(whyLeft({ status: "failed", reason: "Removed from YouTube." })).toBe(
    "Removed from YouTube.",
  );
  expect(whyLeft({ status: "failed", reason: null })).toBe("Could not be moved.");
  expect(whyLeft({ status: "review", reason: null })).toBe(
    "Segue is not sure which video is right.",
  );
  expect(whyLeft({ status: "skipped", reason: null })).toBe("Skipped by you.");
  expect(whyLeft({ status: "waiting", reason: null })).toBe("Not moved yet.");
});
