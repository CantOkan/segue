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

// What jsdom does not have
Element.prototype.scrollIntoView = () => {};
let opener: Element | null = null;
HTMLDialogElement.prototype.showModal = function () {
  opener = document.activeElement;
  this.open = true;
};
HTMLDialogElement.prototype.close = function () {
  this.open = false;
  if (opener instanceof HTMLElement) opener.focus();
  this.dispatchEvent(new Event("close"));
};

/** The timers of this test. Segue saves a choice up to 300 ms later, also when its page is closed by
 * then. Without an end to them, that would reach the server of the next test. */
const timers = new Set<ReturnType<typeof setTimeout>>();
const startTimer = globalThis.setTimeout;
globalThis.setTimeout = Object.assign((...given: Parameters<typeof startTimer>) => {
  const timer = startTimer(...given);
  timers.add(timer);
  return timer;
}, startTimer);

async function endTimers() {
  await new Promise((resolve) => startTimer(resolve, 0)); // what has its answer may start one more
  timers.forEach(clearTimeout);
  timers.clear();
}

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

afterEach(async () => {
  cleanup();
  vi.useRealTimers();
  await endTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
