import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { useSettled } from "./useSettled";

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

test("only the last of many texts is heard, and soon", () => {
  const { result, rerender } = renderHook(({ text }) => useSettled(text), {
    initialProps: { text: "14 days" },
  });
  expect(result.current).toBe("");
  wait(1000);
  expect(result.current).toBe("14 days");
  const heard = new Set<string>();
  for (const text of ["13 days", "12 days", "11 days"]) {
    rerender({ text });
    wait(400);
    heard.add(result.current);
  }
  wait(600);
  expect([...heard, result.current]).toEqual(["14 days", "11 days"]);
});
