// How long songs and videos are.

import { count, list } from "./words";

/** From here on, two lengths are not the same recording any more. */
const SAME_LENGTH = 10;

/** "4:46", "1:02:03" */
export function playingTime(seconds: number): string {
  const [hours, minutes, rest] = [
    Math.floor(seconds / 3600),
    Math.floor(seconds / 60) % 60,
    seconds % 60,
  ];
  const twoDigits = (n: number) => String(n).padStart(2, "0");
  return hours > 0
    ? `${hours}:${twoDigits(minutes)}:${twoDigits(rest)}`
    : `${minutes}:${twoDigits(rest)}`;
}

/** "18 seconds longer". Nothing if a video is as long as the song, or almost. */
export function difference(video: number, song: number): string | undefined {
  const apart = Math.abs(video - song);
  if (apart <= SAME_LENGTH) return undefined;
  const [hours, minutes, seconds] = [
    Math.floor(apart / 3600),
    Math.floor(apart / 60) % 60,
    apart % 60,
  ];
  const parts = [
    hours > 0 && count(hours, "hour"),
    minutes > 0 && count(minutes, "minute"),
    seconds > 0 && hours === 0 && count(seconds, "second"),
  ].filter((part) => part !== false);
  return `${list(parts)} ${video > song ? "longer" : "shorter"}`;
}
