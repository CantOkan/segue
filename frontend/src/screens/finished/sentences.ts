// What a finished move says. After it the user cancels Spotify for good, so nothing here says more
// than Segue knows.

import type { Library, Report, ShelfSong } from "../../api/client";
import { dayOf, timeOf } from "../../copy/days";
import { count, list, number } from "../../copy/words";
import type { Reason, Result } from "./result";

/** What nobody has looked for "was added", and that is all Segue can say about it. */
export function finishedTitle({ moved, total, isYouTubeChecked }: Result): string {
  const say = (who: string, isOne = false) => {
    const verb = isYouTubeChecked ? (isOne ? "is" : "are") : isOne ? "was added" : "were added";
    return `${who} ${verb} ${isYouTubeChecked ? "in" : "to"} YouTube Music.`;
  };
  if (total === 0) return "No songs were moved.";
  if (total === 1) {
    if (moved === 1) return say("Your song", true);
    return isYouTubeChecked
      ? "Your song is not in YouTube Music."
      : "Your song was not added to YouTube Music.";
  }
  if (total === 2 && moved !== 1) {
    return moved === 2 ? say("Both songs") : say("Neither of the 2 songs", true);
  }
  if (moved === 0) return say(`None of the ${number(total)} songs`);
  if (moved === total) return say(`All ${number(total)} songs`);
  return say(`${number(moved)} of ${number(total)} songs`, moved === 1);
}

interface Check {
  result: Result;
  report: Report | null;
  /** When it ended. Null without a report. */
  when: string | null;
  timeZone?: string;
}

/** What the user has to do about lists that Segue could not read in full, before Spotify can go.
 * Nothing, if a tick on the by-hand list does not help. */
export function toSettle({ isSpotifyChecked, toCompare, compared, unopened }: Result): Part[] {
  if (isSpotifyChecked) return [];
  if (toCompare > 0) {
    const them = toCompare === 1 ? "it" : "them";
    return [
      ` In ${count(toCompare, "list")}, Spotify says that there is more than it shows. `,
      { byHand: `Compare ${them} yourself and tick ${them} off` },
      unopened === 0 ? ", then check again. That settles it." : ".",
    ];
  }
  if (compared === 0 || unopened > 0) return [];
  return [` You have ticked off ${count(compared, "list")} since then. Check again to settle it.`];
}

/** Some words, or some that link to the by-hand list. */
export type Part = string | { byHand: string };

/** What the final check did and found. A part that did not happen comes first. */
export function checkText({ result, report, when, timeZone }: Check): Part[] {
  const { isSpotifyChecked, isSpotifyReadInPart, isYouTubeChecked } = result;
  const at = (moment: string) => dayAndTime(new Date(moment), timeZone);
  if (report === null || when === null || (!isSpotifyChecked && !isYouTubeChecked)) {
    return [
      "The move ended before its final check. Segue has not read Spotify again, and it has not looked whether the songs are really on YouTube.",
    ];
  }
  const moment = `On ${at(when)}`;
  const lastRead = lastReadOfSpotify(report, timeZone);
  const news = [...whatIsNew(report, isSpotifyChecked && lastRead === undefined), "."];
  const others = [...unreadThings(report), ...(isSpotifyChecked ? checkedByUser(report) : [])];
  const hasNews = report.new_from_spotify + report.new_by_hand > 0;
  const andDidFind = hasNews ? [" It did find ", ...news] : [];
  if (!isYouTubeChecked) {
    const start = "Segue has not looked whether the songs are really on YouTube.";
    if (lastRead !== undefined) return [`${start} It ${lastRead}`, ...andDidFind, ...others];
    const read = report.spotify_read_at === null ? moment : `On ${at(report.spotify_read_at)}`;
    return [`${start} ${read}, it read Spotify once more and found `, ...news, ...others];
  }
  const found = onYouTube(result.moved, report.missing);
  const last = refused(report.repeats_refused);
  if (lastRead !== undefined) {
    return [`Segue ${lastRead}`, ...andDidFind, ...others, found && ` ${moment}, it ${found}`, last];
  }
  if (isSpotifyChecked) {
    const start = `${moment}, Segue read Spotify once more and found `;
    return [start, ...news, ...others, found && ` Then it ${found}`, last];
  }
  const unread = isSpotifyReadInPart ? "all of Spotify" : "Spotify";
  return [
    `Segue could not read ${unread} again, so it may not know about songs you have added there since the move began.`,
    ...andDidFind,
    ...others,
    found && ` ${moment}, it ${found}`,
    last,
  ];
}

/** If all of it was read once, but not at the last check. The user may have cancelled it since. */
function lastReadOfSpotify(report: Report, timeZone?: string): string | undefined {
  if (report.spotify_read_at === null || report.spotify_not_read_at === null) return undefined;
  const readAt = new Date(report.spotify_read_at);
  const again = whenAfter(readAt, new Date(report.spotify_not_read_at), timeZone);
  return `last read all of Spotify on ${dayAndTime(readAt, timeZone)}. It could not read it again ${again}, so it doesn’t know about songs you added there in between.`;
}

function dayAndTime(moment: Date, timeZone?: string): string {
  return `${dayOf(moment, timeZone)} at ${timeOf(moment, timeZone)}`;
}

/** "on Tue 5 Jan", or "at 15:05" if that is still the day of `earlier`. */
function whenAfter(earlier: Date, moment: Date, timeZone?: string): string {
  const day = dayOf(moment, timeZone);
  return day === dayOf(earlier, timeZone) ? `at ${timeOf(moment, timeZone)}` : `on ${day}`;
}

/** Since the check began. What only the user can add is on the by-hand list. Songs that are new in
 * a list the user left out are not counted, so nothing here sounds as if there were none.
 *
 * `isAll`: whether all that can be moved was read. */
function whatIsNew(
  { new_from_spotify: songs, new_by_hand: things }: Report,
  isAll: boolean,
): Part[] {
  const only = "that only you can add";
  const moved = "new in the lists you moved";
  if (songs === 0) {
    if (things === 0) return [`nothing ${moved}`];
    const toAdd = { byHand: `${count(things, "new thing")} ${only}` };
    return isAll ? [toAdd, `, and nothing else ${moved}`] : [toAdd];
  }
  const news = `${count(songs, "new song")}, which ${songs === 1 ? "is" : "are"} counted here too`;
  if (things === 0) return [news];
  return [`${news}, and `, { byHand: `${count(things, "more thing")} ${only}` }];
}

const THINGS: Partial<Record<Report["read_in_part"][number], string>> = {
  album: "saved albums",
  podcast: "saved podcasts",
  artist: "followed artists",
};

/** What Segue does not move, and could not read in full. */
function unreadThings({ read_in_part }: Report): string[] {
  const things = read_in_part.map((kind) => THINGS[kind]).filter((name) => name !== undefined);
  if (things.length === 0) return [];
  return [` Not all of your ${list(things)} could be read, so some may be missing on your list.`];
}

function checkedByUser({ lists_checked_by_user: lists }: Report): string[] {
  if (lists === 0) return [];
  return [` You checked ${count(lists, "list")} yourself that Segue could not read in full.`];
}

/** `missing`: when it looked. The user can have skipped these songs since then. */
function onYouTube(moved: number, missing: number): string {
  if (moved + missing === 0) return "";
  const songs = count(missing, "song that it had moved is", "songs that it had moved are");
  const outcome = missing > 0 ? `${songs} not there any more` : "everything it moved is there";
  return `compared YouTube with your list: ${outcome}.`;
}

/** A song that is in a playlist more than once on Spotify. */
function refused(repeats: number): string {
  if (repeats === 0) return "";
  return ` YouTube refused ${count(repeats, "repeat of a song in a playlist", "repeats of songs in playlists")}.`;
}

/** `isOver`: after the clean-up. */
export function reasonText({ kind, songs }: Reason, isOver = false): string {
  if (isOver) {
    switch (kind) {
      case "spotify":
        return "Spotify was not read again, and Segue can’t do it any more.";
      case "spotify-in-part":
        return "Not all of Spotify could be read again, and Segue can’t try it once more.";
      case "youtube":
        return "YouTube was not compared with your list, and Segue can’t do it any more.";
      case "left":
        return `${count(songs, "song is", "songs are")} not in YouTube Music, and you haven’t ticked ${songs === 1 ? "it" : "them"} off yet.`;
    }
  }
  switch (kind) {
    case "spotify":
      return "Spotify was not read again.";
    case "spotify-in-part":
      return "Not all of Spotify could be read again.";
    case "youtube":
      return "YouTube was not compared with your list.";
    case "empty":
      return "No songs were moved.";
    case "waiting":
      return `${count(songs, "song has", "songs have")} not been moved yet.`;
    case "review":
      return `${count(songs, "song needs", "songs need")} your choice.`;
    case "failed":
      return `${count(songs, "song")} could not be moved.`;
    case "missing":
      return `${count(songs, "song was moved, but is", "songs were moved, but are")} not on YouTube any more.`;
    case "left":
      return `${count(songs, "song was", "songs were")} not moved.`;
  }
}

export function leftTitle(songs: number): string {
  return songs === 1 ? "The song that is left" : `The ${number(songs)} songs that are left`;
}

export function whyLeft({ status, reason }: Pick<ShelfSong, "status" | "reason">): string {
  switch (status) {
    case "review":
      return "Segue is not sure which video is right.";
    case "skipped":
      return "Skipped by you.";
    case "failed":
      return reason ?? "Could not be moved.";
    default:
      return "Not moved yet.";
  }
}

/** Why the user can cancel although some songs are left. */
export function onlySkipped(songs: number): string {
  return songs === 1
    ? "The song that is left is one you skipped."
    : `The ${number(songs)} songs that are left are ones you skipped.`;
}

/** After the clean-up no list says it any more. */
export function alsoSkipped(songs: number): string {
  return `You also skipped ${count(songs, "song")}.`;
}

/** Of what was not moved. After the clean-up only. */
export function addedByUser(songs: number): string {
  return `You added ${count(songs, "song")} yourself.`;
}

/** The lists that the user did not choose. That is no reason to keep Spotify, but it should be
 * known. What came later is not among them: it is on the by-hand list. */
export function leftOut({ lists, chosen }: Pick<Library, "lists" | "chosen">): string | undefined {
  if (!chosen) return undefined;
  const left = lists.filter(
    (one) => one.movable === "yes" && !one.selected && !one.added_later && one.songs > 0,
  );
  const liked = left.find((one) => one.kind === "liked");
  const playlists = left.filter((one) => one.kind === "playlist");
  const [first] = playlists;
  if (liked) {
    return playlists.length === 0
      ? `You left out your ${count(liked.songs, "liked song")}.`
      : `You left out your liked songs and ${count(playlists.length, "playlist")}.`;
  }
  if (first === undefined) return undefined;
  // A song can be in several playlists, so their numbers do not add up.
  const songs = playlists.length === 1 ? ` with ${count(first.songs, "song")}` : "";
  return `You left out ${count(playlists.length, "playlist")}${songs}.`;
}

/** What "Check again" can do besides looking. */
export const checkingAdds =
  "Checking again also adds what is new on Spotify: songs in the lists you moved, and new playlists if you chose every playlist.";
/** The same, once all is well. */
export const newSongsNeedACheck =
  "Songs you add on Spotify after this check are only moved if you check again: those in the lists you moved, and new playlists if you chose every playlist.";
