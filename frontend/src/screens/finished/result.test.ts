import { describe, expect, test } from "vitest";
import type { Move, Report, Shelf } from "../../api/client";
import { aMove, aReport, aShelf } from "../../test/fakeApi";
import { canCancelSpotify, reasonsToKeepSpotify, resultOf } from "./result";

type Status = Shelf["boards"][number]["songs"][number]["status"];

/** A finished move with these songs, whose report says so too. */
function finished(songs: Status[], report: Partial<Report> = {}, move: Partial<Move> = {}) {
  const shelf = aShelf(songs);
  const said = aReport({
    songs_moved: shelf.moved,
    songs_total: shelf.total,
    songs_skipped: songs.filter((status) => status === "skipped").length,
    ...report,
  });
  return resultOf(aMove({ state: "finished", report: said, ...move }), shelf);
}

const MOVED: Status[] = ["moved", "moved", "moved"];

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
      resultOf(
        aMove({
          state: "finished",
          cleaned_up: true,
          report: aReport({ songs_moved: 9, songs_total: 10, songs_skipped: 1 }),
        }),
        { ...aShelf(), moved: 9, total: 10 },
      ),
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
      resultOf(
        aMove({
          state: "finished",
          cleaned_up: true,
          report: aReport({ songs_moved: 5, songs_total: 10, songs_skipped: 1, missing: 1 }),
        }),
        { ...aShelf(), moved: 5, total: 10 },
      ),
      [
        ["missing", 1],
        ["left", 3],
      ],
    ],
  ])("%s", (_, result, expected) => {
    const reasons = reasonsToKeepSpotify(result);
    expect(reasons.map(({ kind, songs }) => [kind, songs])).toEqual(expected);
    expect(canCancelSpotify(result)).toBe(false);
  });
});
