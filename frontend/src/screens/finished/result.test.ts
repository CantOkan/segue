import { describe, expect, test } from "vitest";
import type { ByHandItem, Move, Report, Shelf } from "../../api/client";
import { aMove, aReport, aShelf, anItem } from "../../test/fakeApi";
import { canCancelSpotify, reasonsToKeepSpotify, resultOf } from "./result";

type Status = Shelf["boards"][number]["songs"][number]["status"];

/** A finished move with these songs, whose report says so too. */
function finished(
  songs: Status[],
  report: Partial<Report> = {},
  move: Partial<Move> = {},
  byHand: ByHandItem[] = [],
) {
  const shelf = aShelf(songs);
  const said = aReport({
    songs_moved: shelf.moved,
    songs_total: shelf.total,
    songs_skipped: songs.filter((status) => status === "skipped").length,
    ...report,
  });
  return resultOf(aMove({ state: "finished", report: said, ...move }), shelf, byHand);
}

/** The same after the clean-up of a move with 10 songs, of which 7 were moved and the user skipped
 * one. All that is left are the report and the by-hand list. */
function cleanedUp(byHand: ByHandItem[], report: Partial<Report> = {}) {
  const said = aReport({ songs_moved: 7, songs_total: 10, songs_skipped: 1, ...report });
  const shelf = { ...aShelf(), moved: said.songs_moved, total: said.songs_total };
  return resultOf(aMove({ state: "finished", cleaned_up: true, report: said }), shelf, byHand);
}
const notMoved = (done: boolean) => anItem("song", "One", { cause: "not_moved", done });
const skipped = (done = false) => anItem("song", "Two", { cause: "skipped", done });
const album = anItem("album", "Three");
/** Spotify says that there are more songs in it than it shows. */
const short = (done: boolean) =>
  anItem("playlist", "Mix", { cause: "problem", tick_settles: true, done });
const unopened = anItem("playlist", "Gym", { cause: "problem" });

const MOVED: Status[] = ["moved", "moved", "moved"];
const GONE = {
  spotify_read_at: "2026-12-30T08:20:00Z",
  spotify_not_read_at: "2027-01-02T12:03:00Z",
};

describe("“You can cancel Spotify Premium now.” is only for", () => {
  test.each([
    ["everything moved, and both checks", finished(MOVED)],
    ["one song", finished(["moved"])],
    ["songs that were new on Spotify, and moved too", finished(MOVED, { new_from_spotify: 2 })],
    ["repeats that YouTube refused", finished(MOVED, { repeats_refused: 2 })],
    ["songs that the user skipped", finished([...MOVED, "skipped"])],
    [
      "a song that was missing, and that the user has skipped since then",
      finished([...MOVED, "skipped"], { missing: 1, songs_skipped: 0 }),
    ],
    [
      "the same after the clean-up, when only the report is left",
      cleanedUp([skipped(), album], { songs_total: 8 }),
    ],
    ["Spotify read in full once, and gone at a later check", finished(MOVED, GONE)],
    [
      "a list that the user has compared",
      finished(MOVED, { lists_checked_by_user: 1 }, {}, [short(true)]),
    ],
    [
      "that, after Spotify is gone and no playlist opens any more",
      finished(MOVED, { ...GONE, lists_checked_by_user: 1 }, {}, [short(true), unopened]),
    ],
    [
      "a list that was read in full once, and not at a later check",
      finished(MOVED, GONE, {}, [short(false)]),
    ],
    ["the same with a skipped song", finished([...MOVED, "skipped"], GONE)],
    ["the same after the clean-up", cleanedUp([skipped()], { songs_total: 8, ...GONE })],
    [
      "songs that the user has ticked off after the clean-up",
      cleanedUp([notMoved(true), notMoved(true), skipped(), album]),
    ],
    [
      "a song that was gone, and that the user has ticked off after the clean-up",
      cleanedUp([notMoved(true), notMoved(true), skipped()], { missing: 1 }),
    ],
  ])("%s", (_, result) => {
    expect(reasonsToKeepSpotify(result)).toEqual([]);
    expect(canCancelSpotify(result)).toBe(true);
  });
});

describe("Spotify stays with", () => {
  test.each([
    ["a song that waits", finished([...MOVED, "waiting"]), [["waiting", 1]]],
    ["a song in review", finished([...MOVED, "review"]), [["review", 1]]],
    ["failed songs", finished([...MOVED, "failed", "failed"]), [["failed", 2]]],
    ["a song that is gone", finished([...MOVED, "failed"], { missing: 1 }), [["missing", 1]]],
    [
      "one that is gone and one that never arrived",
      finished([...MOVED, "failed", "failed"], { missing: 1 }),
      [
        ["failed", 1],
        ["missing", 1],
      ],
    ],
    ["Spotify unread", finished(MOVED, { spotify_checked: false }), [["spotify", 0]]],
    [
      "Spotify read only in part",
      finished(MOVED, { spotify_checked: false, read_in_part: ["playlist"] }),
      [["spotify-in-part", 0]],
    ],
    [
      "Spotify gone, before a song was moved that the last read had found",
      finished([...MOVED, "review"], { ...GONE, new_from_spotify: 1 }),
      [["review", 1]],
    ],
    [
      "Spotify gone, and a song too",
      finished([...MOVED, "failed"], { ...GONE, missing: 1 }),
      [["missing", 1]],
    ],
    [
      "Spotify gone, and YouTube not compared",
      finished(MOVED, { ...GONE, youtube_checked: false }),
      [["youtube", 0]],
    ],
    [
      "a list that nobody has compared yet",
      finished(MOVED, { spotify_checked: false, read_in_part: ["playlist"] }, {}, [short(false)]),
      [["spotify-in-part", 0]],
    ],
    [
      "one that was compared after the check",
      finished(MOVED, { spotify_checked: false, read_in_part: ["playlist"] }, {}, [short(true)]),
      [["spotify-in-part", 0]],
    ],
    [
      "a tick that the user has taken back",
      finished(MOVED, { lists_checked_by_user: 1 }, {}, [short(false)]),
      [["spotify-in-part", 0]],
    ],
    ["YouTube not compared", finished(MOVED, { youtube_checked: false }), [["youtube", 0]]],
    [
      "no report",
      finished(MOVED, {}, { report: null }),
      [
        ["spotify", 0],
        ["youtube", 0],
      ],
    ],
    ["no song at all", finished([]), [["empty", 0]]],
    [
      "only skipped songs, but Spotify unread",
      finished(["skipped"], { spotify_checked: false }),
      [["spotify", 0]],
    ],
    [
      "a shelf that is older than the report",
      finished(MOVED, { songs_moved: 2, missing: 1 }),
      [["missing", 1]],
    ],
    ["a report that knows more songs", finished(MOVED, { songs_total: 5 }), [["left", 2]]],
    [
      "songs that were not moved before the clean-up",
      cleanedUp([notMoved(false), notMoved(false), skipped()], { missing: 1 }),
      [["left", 2]],
    ],
    [
      "one that is not ticked off yet",
      cleanedUp([notMoved(true), notMoved(false), skipped(true)]),
      [["left", 1]],
    ],
    ["songs that no list has after the clean-up", cleanedUp([skipped(true)]), [["left", 2]]],
    [
      "more songs on the list than in the report",
      cleanedUp([notMoved(true), notMoved(false), notMoved(false)], { songs_total: 9 }),
      [["left", 2]],
    ],
    [
      "checks that did not happen before the clean-up, whatever is ticked off",
      cleanedUp([notMoved(true), notMoved(true)], {
        spotify_checked: false,
        youtube_checked: false,
      }),
      [
        ["spotify", 0],
        ["youtube", 0],
      ],
    ],
  ])("%s", (_, result, expected) => {
    const reasons = reasonsToKeepSpotify(result);
    expect(reasons.map(({ kind, songs }) => [kind, songs])).toEqual(expected);
    expect(canCancelSpotify(result)).toBe(false);
  });
});

test("what the user has added after the clean-up, skipped songs too", () => {
  const { addedByUser, skipped: left } = cleanedUp([
    notMoved(true),
    notMoved(false),
    skipped(true),
    { ...album, done: true },
  ]);
  expect([addedByUser, left]).toEqual([2, 0]);
});
