import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { FakeEventSource } from "./fakeApi";
import { setWindow } from "./window";

/** Nothing has a size here. */
class NoResizes {
  observe() {}
  disconnect() {}
}

Element.prototype.scrollIntoView = () => {}; // jsdom has none

beforeEach(() => {
  // Always the day before Christmas 2026, 15:00 in Istanbul: the days in `fakeApi.ts` are around it.
  vi.useFakeTimers({
    now: new Date("2026-12-24T12:00Z"),
    toFake: ["Date"],
    shouldAdvanceTime: true,
  });
  FakeEventSource.opened = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("ResizeObserver", NoResizes);
  setWindow("wide");
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
