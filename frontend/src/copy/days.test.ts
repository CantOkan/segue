import { afterEach, describe, expect, test, vi } from "vitest";
import { dayLabel, dayNumber, dayOf } from "./days";

const browserSpeaks = (language: string) =>
  vi.spyOn(navigator, "language", "get").mockReturnValue(language);

const TUESDAY = new Date("2026-12-22T08:05Z");

afterEach(() => {
  vi.unstubAllEnvs();
});

test("a day in a sentence is in English, whatever the browser speaks", () => {
  browserSpeaks("tr");
  expect(dayOf(TUESDAY, "Europe/Istanbul")).toBe("Tue 22 Dec");
});

describe("a day that stands alone", () => {
  test.each([
    ["en-US", "Tue 22 Dec"],
    ["en-GB", "Tue 22 Dec"],
    ["tr-TR", "22 Ara Sal"],
    ["ja", "12月22日(火)"],
  ])("in %s", (language, expected) => {
    vi.stubEnv("TZ", "Europe/Istanbul");
    browserSpeaks(language);
    expect(dayLabel(TUESDAY)).toBe(expected);
  });

  test("has the date of the place where the browser is", () => {
    browserSpeaks("en");
    vi.stubEnv("TZ", "Pacific/Honolulu"); // YouTube's day starts at 22:05 there
    expect(dayLabel(TUESDAY)).toBe("Mon 21 Dec");
    vi.stubEnv("TZ", "Asia/Tokyo");
    expect(dayLabel(TUESDAY)).toBe("Tue 22 Dec");
  });
});

test("days are counted by their date and not by 24 hours", () => {
  const evening = new Date("2026-12-22T20:30Z"); // 23:30 in Istanbul
  const later = new Date("2026-12-22T21:30Z"); // 00:30
  expect(dayNumber(later, "Europe/Istanbul") - dayNumber(evening, "Europe/Istanbul")).toBe(1);
  expect(dayNumber(later, "UTC")).toBe(dayNumber(evening, "UTC"));
});
