import { describe, expect, test } from "vitest";
import type { SongTest } from "../api/client";
import { aPlan, aSongTest, limits } from "../test/fakeApi";
import * as copy from "./move";

describe("what a choice adds", () => {
  test.each([
    [995, 10, 2, "995 likes, 10 new playlists, 2 existing ones."],
    [1, 1, 1, "1 like, 1 new playlist, 1 existing one."],
    [995, 0, 0, "995 likes."],
    [0, 0, 1, "1 existing playlist."],
    [3, 0, 2, "3 likes, 2 existing playlists."],
    [0, 0, 0, ""],
  ])("%i likes, %i new and %i existing playlists", (likes, fresh, existing, expected) => {
    const plan = { likes, new_playlists: fresh, existing_playlists: existing };
    expect(copy.additions(plan)).toBe(expected);
  });
});

test("the length goes by what limits the move", () => {
  expect(copy.lengthOf(aPlan(), limits)).toBe(
    "This will take about 12 days. YouTube lets each person search 100 times a day, and some songs need two searches, so about 84 songs move each day.",
  );
  expect(copy.lengthOf(aPlan({ limited_by: "writes" }), limits)).toBe(
    "This will take about 12 days. YouTube allows about 196 likes and playlist additions a day, and songs in several playlists need more than one.",
  );
});

describe("the consent for the test", () => {
  const liked = { kind: "liked", name: "Liked Songs", playlist_id: null } as const;
  const fresh = { kind: "playlist", name: "Road trip", playlist_id: null } as const;
  const there = { kind: "playlist", name: "Gym", playlist_id: "PL1" } as const;

  test.each([
    ["likes", [{ ...liked, songs: [1, 2, 3, 4, 5] }], "Like 5 songs on YouTube"],
    ["a single like", [{ ...liked, songs: [1] }], "Like 1 song on YouTube"],
    [
      "a playlist that is made",
      [{ ...fresh, songs: [1, 2, 3, 4, 5] }],
      "Create “Road trip” with 5 songs on YouTube",
    ],
    [
      "a playlist that is there",
      [{ ...there, songs: [1, 2, 3, 4, 5] }],
      "Add 5 songs to “Gym” on YouTube",
    ],
    [
      "likes that are in playlists as well",
      [
        { ...liked, songs: [1, 2, 3, 4, 5] },
        { ...fresh, songs: [2] },
        { ...there, songs: [2, 4] },
      ],
      "Like 5 songs, create 1 playlist and add songs to 1 existing one on YouTube",
    ],
  ])("%s", (_, places, expected) => {
    expect(copy.testConsent(aSongTest(5, places))).toBe(expected);
  });
});

describe("the playlists that the test changes", () => {
  type Place = SongTest["places"][number];
  const liked: Place = { kind: "liked", name: "Liked Songs", playlist_id: null, songs: [1, 2] };
  const fresh: Place = { kind: "playlist", name: "Road trip", playlist_id: null, songs: [1] };
  const there: Place = { ...fresh, name: "Gym", playlist_id: "PL1" };

  test.each<[Place[], string | undefined]>([
    [[liked], undefined],
    [[fresh], undefined], // the button calls it by its name
    [
      [liked, fresh, there],
      "Some of these songs are in your playlists too, so Segue also creates “Road trip” and adds to “Gym”.",
    ],
    [[fresh, { ...fresh, name: "Slow" }], "Segue creates “Road trip” and “Slow”."],
  ])("%#", (places, expected) => {
    expect(copy.testPlaylists({ places })).toBe(expected);
  });
});

describe("what has to be done by hand", () => {
  const items = (albums: number, podcasts: number, artists: number) =>
    (["album", "podcast", "artist"] as const).flatMap((kind, index) =>
      Array.from({ length: [albums, podcasts, artists][index] ?? 0 }, () => ({
        kind,
        cause: null,
      })),
    );
  /** Entries that say what could not be read. */
  const note = { kind: "album", cause: "problem" } as const;

  test.each([
    [
      items(23, 4, 31),
      "YouTube doesn’t let apps save albums or podcasts. You’ll get a list with links so you can add them yourself. It has 23 albums, 4 podcasts and 31 artists.",
    ],
    [
      items(1, 0, 0),
      "YouTube doesn’t let apps save albums or podcasts. You’ll get a list with links so you can add them yourself. It has 1 album.",
    ],
    [
      items(0, 0, 31),
      "Segue doesn’t follow artists for you. You’ll get a list with links so you can follow them yourself. It has 31 artists.",
    ],
    [
      [...items(2, 0, 0), note],
      "YouTube doesn’t let apps save albums or podcasts. You’ll get a list with links so you can add them yourself. It has 2 albums, and 1 list to check, because Segue could not read it in full.",
    ],
    [
      [...items(0, 0, 3), note, note],
      "Segue doesn’t follow artists for you. You’ll get a list with links so you can follow them yourself. It has 3 artists, and 2 lists to check, because Segue could not read them in full.",
    ],
    [[note], "Segue could not read 1 of your lists in full, so you’ll have to check it yourself."],
    [
      [note, note],
      "Segue could not read 2 of your lists in full, so you’ll have to check them yourself.",
    ],
    [[{ kind: "song" as const, cause: null }], undefined],
    [[], undefined],
  ])("%#", (list, expected) => {
    expect(copy.byHand(list)).toBe(expected);
  });
});

test("every reason for a pause is said in a sentence", () => {
  expect(copy.pauseReason(null, true)).toBe("You paused it.");
  expect(copy.pauseReason("signed_out", false)).toBe("Access to Google has ended.");
  expect(copy.pauseReason("signed_out", true)).toBe("You’re signed in to Google again.");
  expect(copy.pauseReason("busy", true)).toMatch(/resume\.$/);
  expect(copy.pauseReason("busy", false)).toBe("Access to Google has ended."); // it ended since
  expect(copy.pauseReason("unknown", true)).toBe(
    "Something unexpected went wrong 10 times in a row. Resume to go on.",
  );
  expect(copy.pauseReason("video_removed", true)).toBe(
    "10 songs in a row failed because their videos were removed. Resume to go on with the next songs.",
  );
});

test("the first sentence and the rest", () => {
  expect(copy.firstSentence("This takes 3 days. Because. So.")).toEqual([
    "This takes 3 days.",
    "Because. So.",
  ]);
  expect(copy.firstSentence("Only one.")).toEqual(["Only one.", ""]);
});

test("positions", () => {
  expect([1, 2, 3, 4, 11, 12, 21, 22, 60].map(copy.position)).toEqual([
    "1st",
    "2nd",
    "3rd",
    "4th",
    "11th",
    "12th",
    "21st",
    "22nd",
    "60th",
  ]);
});
