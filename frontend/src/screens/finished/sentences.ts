// What a finished move says. After it the user cancels Spotify for good, so nothing here says more
// than Segue knows.

import type { Report, ShelfSong } from "../../api/client";
import { dayOf, timeOf } from "../../copy/days";
import { count, number } from "../../copy/words";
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

/** What the final check did and found. A part that did not happen comes first. */
export function checkText({ result, report, when, timeZone }: Check): string {
  const { isSpotifyChecked, isYouTubeChecked } = result;
  if (when === null || (!isSpotifyChecked && !isYouTubeChecked)) {
    return "The move ended before its final check. Segue has not read Spotify again, and it has not looked whether the songs are really on YouTube.";
  }
  const end = new Date(when);
  const moment = `On ${dayOf(end, timeZone)} at ${timeOf(end, timeZone)}`;
  const news = `read Spotify once more and found ${newSongs(report?.new_from_spotify ?? 0)}.`;
  if (!isYouTubeChecked) {
    return `Segue has not looked whether the songs are really on YouTube. ${moment}, it ${news}`;
  }
  const found = onYouTube(result.moved, report?.missing ?? 0);
  const sentences = isSpotifyChecked
    ? [`${moment}, Segue ${news}`, found && `Then it ${found}`]
    : [
        "Segue could not read all of Spotify again, so it may not know about songs you have added there since the move began.",
        found && `${moment}, it ${found}`,
      ];
  return [...sentences, refused(report?.repeats_refused ?? 0)].filter(Boolean).join(" ");
}

function newSongs(songs: number): string {
  if (songs === 0) return "nothing new";
  return `${count(songs, "new song")}, which ${songs === 1 ? "is" : "are"} counted here too`;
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
  return `YouTube refused ${count(repeats, "repeat of a song in a playlist", "repeats of songs in playlists")}.`;
}

export function reasonText({ kind, songs }: Reason): string {
  switch (kind) {
    case "spotify":
      return "Spotify was not read again.";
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

/** What "Check again" can do besides looking. */
export const checkingAdds =
  "Checking again also adds what is new on Spotify: songs in the lists you moved, and new playlists if you chose every playlist.";
/** The same, once all is well. */
export const newSongsNeedACheck =
  "Songs you add on Spotify after this check are only moved if you check again: those in the lists you moved, and new playlists if you chose every playlist.";
