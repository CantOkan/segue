// Days as people know them from a calendar.

/** "Tue 22 Dec", for sentences. They are in English, so this is too. */
export function dayOf(moment: Date, timeZone?: string): string {
  const part = (options: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat("en", { ...options, timeZone }).format(moment);
  return [part({ weekday: "short" }), part({ day: "numeric" }), part({ month: "short" })].join(" ");
}

/** "11:05". In English, but with 12 or 24 hours as people know them from the rest of their
 * browser. */
export function timeOf(moment: Date, timeZone?: string): string {
  const { hourCycle } = new Intl.DateTimeFormat(navigator.language, {
    hour: "numeric",
  }).resolvedOptions();
  return new Intl.DateTimeFormat("en", {
    hour: "numeric",
    minute: "2-digit",
    hourCycle,
    timeZone,
  }).format(moment);
}

/** A day for a label that stands alone, in the language of the browser. */
export function dayLabel(moment: Date): string {
  if (navigator.language.startsWith("en")) return dayOf(moment);
  return new Intl.DateTimeFormat(navigator.language, {
    weekday: "short",
    day: "numeric",
    month: "short",
  }).format(moment);
}

/** What a board is called: "Today", "Today, from 11:05", or by its date. */
export type BoardName = "today" | "later" | "date";

export function boardName(name: BoardName, startsAt: Date): string {
  if (name === "date") return dayLabel(startsAt);
  return name === "today" ? "Today" : `Today, from ${timeOf(startsAt)}`;
}

/** Counts local days, so that two moments can be compared by their date. */
export function dayNumber(moment: Date, timeZone?: string): number {
  const date = new Intl.DateTimeFormat("sv", { dateStyle: "short", timeZone }).format(moment);
  return Date.parse(date) / 86_400_000; // "2026-12-24", which is read as midnight in UTC
}
