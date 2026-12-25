// The restrictions that people meet during a move, in the words of the design (section 10).
// Every number comes from the API.

import type { DailyLimits, Plan } from "../api/client";
import { dayNumber, dayOf, timeOf } from "./days";
import { count, list, number } from "./words";

const DONE_ALREADY = "Everything you chose is already done.";
const ONE_DAY = "This will take one day.";

const searchLimit = (searches: number) => {
  const often = searches === 1 ? "once" : `${number(searches)} times`;
  return `YouTube lets each person search ${often} a day, and some songs need two searches`;
};

const additions = (writes: number) =>
  writes === 1 ? "1 like or playlist addition" : `${number(writes)} likes and playlist additions`;

const writeLimit = (writes: number) =>
  `YouTube allows about ${additions(writes)} a day, and songs in several playlists need more than one.`;

export function length(days: number, searches: number, songsPerDay: number): string {
  if (days === 0) return DONE_ALREADY;
  if (days === 1) return ONE_DAY;
  const songs = count(songsPerDay, "song moves", "songs move");
  return `This will take about ${number(days)} days. ${searchLimit(searches)}, so about ${songs} each day.`;
}

/** For a move of many playlist entries, where `limited_by` is "writes". */
export function lengthByWrites(days: number, writes: number): string {
  if (days === 0) return DONE_ALREADY;
  if (days === 1) return ONE_DAY;
  return `This will take about ${number(days)} days. ${writeLimit(writes)}`;
}

export function whyLimit(
  limitedBy: Plan["limited_by"],
  limits: Pick<DailyLimits, "searches_per_day" | "writes_per_day" | "songs_per_day">,
): { question: string; answer: string } {
  return limitedBy === "searches"
    ? {
        question: `Why about ${number(limits.songs_per_day)} a day?`,
        answer: `${searchLimit(limits.searches_per_day)}.`,
      }
    : { question: "Why not more each day?", answer: writeLimit(limits.writes_per_day) };
}

export function dailyWrites(writes: number): string {
  return `YouTube also allows about ${additions(writes)} a day.`;
}

/** Before YouTube's day begins, the next songs start later today. Then nothing is said about
 * those of the day before. */
export function waiting(next: Date, songs: number, timeZone?: string): string {
  const when = start(next, timeZone);
  if (dayNumber(next, timeZone) === dayNumber(new Date(), timeZone)) {
    const those = songs === 1 ? "song starts" : `${number(songs)} songs start`;
    return `The next ${those} ${when}.`;
  }
  const those = songs === 1 ? "one starts" : `${number(songs)} start`;
  return `Today’s songs are done. The next ${those} ${when}.`;
}

/** The final check reads YouTube, and that has a daily limit too. */
export function checkGoesOn(next: Date): string {
  return `YouTube’s limit for today is used up. The check goes on ${start(next)}.`;
}

/** How much of the day's limits is used, by this move and by the test before it. */
export function usage(limits: DailyLimits, timeZone?: string): string {
  const { searches_per_day: searches, writes_per_day: writes } = limits;
  const searched = `${number(searches - limits.searches_left)} of ${count(searches, "search", "searches")}`;
  const written = `${number(writes - limits.writes_left)} of ${count(writes, "like or addition", "likes and additions")}`;
  const again = start(new Date(limits.next_reset), timeZone);
  return `${searched} and ${written} used today. Both start again ${again}.`;
}

/** After a refusal of the server because of the daily limit. */
export function startsAgain(next: Date): string {
  return `It starts again ${start(next)}.`;
}

/** "at 11:00", or "on Sat 26 Dec at 11:00" if that is later than tomorrow. */
function start(moment: Date, timeZone?: string): string {
  const time = timeOf(moment, timeZone);
  if (dayNumber(moment, timeZone) - dayNumber(new Date(), timeZone) <= 1) return `at ${time}`;
  return `on ${dayOf(moment, timeZone)} at ${time}`;
}

/** What a button does that adds something to YouTube, and to which account. */
export function consent(
  plan: Pick<Plan, "likes" | "new_playlists" | "existing_playlists">,
  account: string,
): string {
  const existing = plan.new_playlists > 0 ? "existing one" : "existing playlist";
  const parts = [
    plan.likes > 0 && `like ${count(plan.likes, "song")}`,
    plan.new_playlists > 0 && `create ${count(plan.new_playlists, "playlist")}`,
    plan.existing_playlists > 0 && `add songs to ${count(plan.existing_playlists, existing)}`,
  ].filter((part) => part !== false);
  const sentence = `${list(parts)} on ${account}`;
  return sentence.charAt(0).toUpperCase() + sentence.slice(1);
}

export const madeBy = {
  made_by_spotify: "Made by Spotify, so it can’t be moved.",
  made_by_other: "Made by someone else, so it can’t be moved.",
};

export function largeList(size: number): string {
  return `YouTube Music may only show the newest ${count(size, "song")} in a list.`;
}

export const openOnceADay =
  "Open Segue once a day. If you miss a day, the move takes a day longer.";
export const albumsAndPodcasts =
  "YouTube doesn’t let apps save albums or podcasts. You’ll get a list with links so you can add them yourself.";
export const keepPremium = "Keep Spotify Premium until the final check is done.";
export const googleAccount =
  "Sign in with the Google account that created the project. Other accounts won’t work.";
export const sharedLikes =
  "Likes are shared with YouTube. These songs will also appear in your YouTube liked videos and can affect your recommendations.";
export const changesDuringTheMove =
  "Songs you add on Spotify during the move are picked up at the end.";
export const lateApproval = "Songs you approve now will appear nearer the top of your likes.";
/** `testSongs`: how many the test has added. */
export function noBulkUndo(testSongs: number): string {
  const which = testSongs === 1 ? "your test song" : `your ${number(testSongs)} test songs`;
  const check = testSongs === 0 ? "" : ` Check ${which} before you continue.`;
  return `Segue can’t undo this in one go.${check}`;
}
export const secondProject =
  "Don’t create a second Google project to get more searches. YouTube’s rules forbid it.";
