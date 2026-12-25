import { afterEach, describe, expect, test, vi } from "vitest";
import { boardName, clockOf, dayNumber, dayOf } from "./days";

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

describe("the time on a clock with seconds", () => {
  test.each([
    ["en-GB", "15:04:05"],
    ["tr-TR", "15:04:05"],
    ["en-US", "3:04:05 PM"],
  ])("in %s", (language, expected) => {
    browserSpeaks(language);
    expect(clockOf(new Date("2026-12-22T12:04:05Z"), "Europe/Istanbul")).toBe(expected);
  });
});

describe("a board date matches the English UI, whatever the browser speaks", () => {
  test.each(["en-US", "en-GB", "tr-TR", "ja"])("in %s", (language) => {
    vi.stubEnv("TZ", "Europe/Istanbul");
    browserSpeaks(language);
    expect(boardName("date", TUESDAY)).toBe("Tue 22 Dec");
  });
});

test("days are counted by their date and not by 24 hours", () => {
  const evening = new Date("2026-12-22T20:30Z"); // 23:30 in Istanbul
  const later = new Date("2026-12-22T21:30Z"); // 00:30
  expect(dayNumber(later, "Europe/Istanbul") - dayNumber(evening, "Europe/Istanbul")).toBe(1);
  expect(dayNumber(later, "UTC")).toBe(dayNumber(evening, "UTC"));
});
