import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { useSpoken } from "./useSpoken";

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

const wait = (ms: number) => {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
};

test("a text that changes all the time is spoken every 10 seconds, always the newest one", () => {
  const { result, rerender } = renderHook(({ text }) => useSpoken(text), {
    initialProps: { text: "" },
  });
  const heard: string[] = [];
  for (let second = 1; second <= 25; second += 1) {
    rerender({ text: `${second * 50} songs` });
    wait(1000);
    if (result.current !== heard.at(-1)) heard.push(result.current);
  }
  expect(heard).toEqual(["50 songs", "500 songs", "1000 songs"]);
});

test("the last text is not left out", () => {
  const { result, rerender } = renderHook(({ text }) => useSpoken(text), {
    initialProps: { text: "one" },
  });
  wait(0);
  rerender({ text: "two" });
  wait(9000);
  expect(result.current).toBe("one");
  wait(1000);
  expect(result.current).toBe("two");
});

test("an end is quiet at once", () => {
  const { result, rerender } = renderHook(({ text }) => useSpoken(text), {
    initialProps: { text: "one" },
  });
  wait(0);
  rerender({ text: "" });
  wait(0);
  expect(result.current).toBe("");
});
