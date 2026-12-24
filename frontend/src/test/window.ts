import { vi } from "vitest";

/** The only media query that the code itself asks for is the one for a phone. */
export function setWindow(size: "wide" | "phone"): void {
  vi.stubGlobal("matchMedia", (media: string) => ({
    media,
    matches: size === "phone",
    addEventListener() {},
    removeEventListener() {},
  }));
}
