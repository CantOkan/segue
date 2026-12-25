// What a move or its test adds, how long it takes, and why it stands still.

import type { ByHandItem, DailyLimits, Move, Plan, SongTest } from "../api/client";
import { groupOf } from "./byHand";
import { albumsAndPodcasts, consent, length, lengthByWrites } from "./limits";
import { count, list, number } from "./words";

/** "995 likes, 10 new playlists, 2 existing ones." */
export function additions(
  plan: Pick<Plan, "likes" | "new_playlists" | "existing_playlists">,
): string {
  const existing = plan.new_playlists > 0 ? "existing one" : "existing playlist";
  const parts = [
    plan.likes > 0 && count(plan.likes, "like"),
    plan.new_playlists > 0 && count(plan.new_playlists, "new playlist"),
    plan.existing_playlists > 0 && count(plan.existing_playlists, existing),
  ].filter((part) => part !== false);
  return parts.length === 0 ? "" : `${parts.join(", ")}.`;
}

export function lengthOf(plan: Pick<Plan, "days" | "limited_by">, limits: DailyLimits): string {
  return plan.limited_by === "searches"
    ? length(plan.days, limits.searches_per_day, limits.songs_per_day)
    : lengthByWrites(plan.days, limits.writes_per_day);
}

/** What the button of the 5-song test does. A single playlist is called by its name. */
export function testConsent({ places }: Pick<SongTest, "places">): string {
  const [place, ...others] = places;
  if (place?.kind === "playlist" && others.length === 0) {
    const songs = count(place.songs.length, "song");
    const action = isNew(place)
      ? `Create “${place.name}” with ${songs}`
      : `Add ${songs} to “${place.name}”`;
    return `${action} on YouTube`;
  }
  const playlists = places.filter((one) => one.kind === "playlist");
  const fresh = playlists.filter(isNew).length;
  return consent(
    {
      likes: places.find((one) => one.kind === "liked")?.songs.length ?? 0,
      new_playlists: fresh,
      existing_playlists: playlists.length - fresh,
    },
    "YouTube",
  );
}

/** Which playlists the songs of the test go to, unless the button says it already. */
export function testPlaylists({ places }: Pick<SongTest, "places">): string | undefined {
  const playlists = places.filter((one) => one.kind === "playlist");
  if (playlists.length === 0 || places.length === 1) return undefined;
  const names = (some: typeof playlists) => list(some.map((one) => `“${one.name}”`));
  const [fresh, there] = [playlists.filter(isNew), playlists.filter((one) => !isNew(one))];
  const actions = [
    fresh.length > 0 && `creates ${names(fresh)}`,
    there.length > 0 && `adds to ${names(there)}`,
  ].filter((action) => action !== false);
  return playlists.length < places.length
    ? `Some of these songs are in your playlists too, so Segue also ${list(actions)}.`
    : `Segue ${list(actions)}.`;
}

/** What a test may do that its button cannot say. `hasPlaylists`: whether any are chosen. */
export function ifUnsure(hasPlaylists: boolean): string {
  const next = "If Segue isn’t sure about a song, it takes the next one.";
  return hasPlaylists
    ? `${next} If that song is in a playlist you chose, Segue creates or fills that playlist too.`
    : next;
}

function isNew(place: SongTest["places"][number]): boolean {
  return place.playlist_id === null;
}

/** What Segue cannot do itself. Nothing, if there is nothing of that kind. */
export function byHand(items: Pick<ByHandItem, "kind" | "cause">[]): string | undefined {
  const [albums = 0, podcasts = 0, artists = 0, unread = 0] = (
    ["album", "podcast", "artist", "problem"] as const
  ).map((group) => items.filter((item) => groupOf(item) === group).length);
  const amounts = [
    albums > 0 && count(albums, "album"),
    podcasts > 0 && count(podcasts, "podcast"),
    artists > 0 && count(artists, "artist"),
  ].filter((amount) => amount !== false);
  const them = unread === 1 ? "it" : "them";
  if (amounts.length === 0) {
    if (unread === 0) return undefined;
    return `Segue could not read ${number(unread)} of your lists in full, so you’ll have to check ${them} yourself.`;
  }
  const why = albums + podcasts > 0 ? albumsAndPodcasts : ARTISTS_ONLY;
  const toCheck =
    unread > 0 &&
    `, and ${count(unread, "list")} to check, because Segue could not read ${them} in full`;
  return `${why} It has ${list(amounts)}${toCheck || ""}.`;
}

const ARTISTS_ONLY =
  "Segue doesn’t follow artists for you. You’ll get a list with links so you can follow them yourself.";

/** Causes that lie in the songs. The others pass by themselves. */
const SONGS_FAIL: Partial<Record<NonNullable<Move["pause_reason"]>, string>> = {
  video_removed: "their videos were removed",
  rating_disabled: "the uploaders have turned likes off",
  playlist_full: "the YouTube playlist is full",
  playlist_gone: "the YouTube playlist no longer exists",
};

/** Why nothing moves, and what to do. `isSignedIn`: to Google, which can be the case again since
 * the pause. */
export function pauseReason(reason: Move["pause_reason"], isSignedIn: boolean): string {
  if (!isSignedIn) return "Access to Google has ended.";
  switch (reason) {
    case null:
      return "You paused it.";
    case "signed_out":
      return "You’re signed in to Google again.";
    case "no_channel":
      return "This Google account has no YouTube channel. Create one on YouTube, then resume.";
    case "unknown":
      return "Something unexpected went wrong 10 times in a row. Resume to go on.";
    default: {
      const cause = SONGS_FAIL[reason];
      return cause === undefined
        ? "YouTube didn’t respond several times in a row. Wait a few minutes, then resume."
        : `10 songs in a row failed because ${cause}. Resume to go on with the next songs.`;
    }
  }
}

export const noConnection = "No connection to YouTube. Segue tries again every few minutes.";

/** The first sentence, and everything after it. */
export function firstSentence(text: string): [string, string] {
  const end = text.indexOf(". ");
  return end === -1 ? [text, ""] : [text.slice(0, end + 1), text.slice(end + 2)];
}

const ordinals = new Intl.PluralRules("en", { type: "ordinal" });
const ENDINGS: Partial<Record<Intl.LDMLPluralRule, string>> = { one: "st", two: "nd", few: "rd" };

/** "1st", "2nd" */
export function position(n: number): string {
  return `${n}${ENDINGS[ordinals.select(n)] ?? "th"}`;
}
